# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Bronze ingestion (raw JSON → Delta)
# MAGIC
# MAGIC **Bronze = the raw data, loaded once into Delta tables, unchanged in structure.**
# MAGIC
# MAGIC | Source (Volume) | Target table | How |
# MAGIC |---|---|---|
# MAGIC | `facts/brand=rmh/dt=*/checks.json` (115 files, ~10 GB) | `bronze_checks` | **Auto Loader**, incremental |
# MAGIC | `dimensions/*/*.json` (4 small files) | `bronze_locations`, `bronze_items`, `bronze_revenue_centers`, `bronze_employees` | Batch read, overwrite |
# MAGIC
# MAGIC **Key facts about the files:**
# MAGIC - Each `checks.json` is **one JSON array on a single line**. That's why we need `multiLine = true`: it tells Spark
# MAGIC   to parse the whole file as one JSON document and turn each array element (one check) into one row.
# MAGIC - Nested objects become `STRUCT`s and lists become `ARRAY<STRUCT>` columns. We keep that nesting in bronze;
# MAGIC   notebook 02 flattens it.
# MAGIC - **Auto Loader** (`cloudFiles`) remembers which files it already loaded (in the checkpoint folder). If we upload
# MAGIC   new days and re-run this notebook, only the new files are read. `trigger(availableNow=True)` = "process everything
# MAGIC   new, then stop" — it behaves like a batch job but is incremental.

# COMMAND ----------

# MAGIC %run ./00_setup

# COMMAND ----------

from pyspark.sql import functions as F

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Facts → `bronze_checks` (Auto Loader)

# COMMAND ----------

checks_stream = (
    spark.readStream.format("cloudFiles")
    .option("cloudFiles.format", "json")
    .option("multiLine", "true")                 # whole file = one JSON array
    .option("pathGlobFilter", "checks.json")     # ignore .DS_Store and other stray files
    .option("cloudFiles.partitionColumns", "")   # we derive brand/dt ourselves from the path
    .option("rescuedDataColumn", "_rescued_data")
    .schema(CHECKS_SCHEMA_DDL)                   # explicit schema from 00_setup (no expensive inference)
    .load(FACTS_PATH)
)

bronze_checks = (
    checks_stream
    .select(
        "*",
        F.col("_metadata.file_path").alias("_source_file"),
        F.current_timestamp().alias("_ingested_at"),
    )
    .withColumn("brand", F.regexp_extract("_source_file", r"brand=([^/]+)", 1))
    .withColumn("dt", F.expr(r"try_cast(regexp_extract(_source_file, 'dt=([0-9]{4}-[0-9]{2}-[0-9]{2})', 1) AS DATE)"))
)

query = (
    bronze_checks.writeStream
    .option("checkpointLocation", f"{CHECKPOINT_ROOT}/bronze_checks")
    .trigger(availableNow=True)
    .toTable(f"{CATALOG}.{SCHEMA}.bronze_checks")
)
query.awaitTermination()
print("bronze_checks loaded")

# COMMAND ----------

spark.sql("""
  COMMENT ON TABLE bronze_checks IS
  'Raw POS checks (1 row per check) loaded by Auto Loader from /Volumes/workspace/applebees/raw/facts. Nested arrays kept as-is. Key = (LocationId, BusinessDate, Id).'
""")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Quick sanity check — files and checks per day
# MAGIC Expect ~115 days and roughly 15–20k checks per day once everything is uploaded.

# COMMAND ----------

display(spark.sql("""
  SELECT dt, count(*) AS checks, count(DISTINCT LocationId) AS locations,
         sum(CASE WHEN _rescued_data IS NOT NULL THEN 1 ELSE 0 END) AS rows_with_rescued_data
  FROM bronze_checks
  GROUP BY dt ORDER BY dt
"""))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Dimensions → `bronze_*` (batch)
# MAGIC Small files (pretty-printed JSON arrays), so schema inference is fine here.
# MAGIC
# MAGIC **PII:** `employees.json` contains employee **names and dates of birth**. We never need them for fraud analytics,
# MAGIC so they are dropped *before* anything is written (data minimization). Employees are identified only by `Id`.

# COMMAND ----------

DIM_FILES = {
    "locations": "locations/locations.json",
    "items": "items/items.json",
    "revenue_centers": "revenue_centers/revenueCenters.json",
    "employees": "employees/employees.json",
}
PII_COLUMNS = {"employees": ["Name", "DateOfBirth"]}

for name, rel_path in DIM_FILES.items():
    df = (
        spark.read.option("multiLine", "true").json(f"{DIMS_PATH}/{rel_path}")
        .drop(*PII_COLUMNS.get(name, []))
        .withColumn("_ingested_at", F.current_timestamp())
    )
    (df.write.mode("overwrite").option("overwriteSchema", "true")
       .saveAsTable(f"{CATALOG}.{SCHEMA}.bronze_{name}"))
    print(f"bronze_{name}: {spark.table(f'bronze_{name}').count():,} rows")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Peek at the nested structure
# MAGIC One check, with its arrays still nested. Expand the cells in the output to explore `ItemsSold`, `Payments`, etc.

# COMMAND ----------

display(spark.table("bronze_checks").limit(5))
