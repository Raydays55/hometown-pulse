# Databricks notebook source
# MAGIC %md
# MAGIC # 10 · Data-quality gate
# MAGIC
# MAGIC Runs right after the pipeline in the daily job. Two layers of evidence:
# MAGIC
# MAGIC 1. **Row-level expectations** (defined on each pipeline table): pass/fail counts are read from the pipeline
# MAGIC    **event log** for the latest update → `dq_expectation_results`.
# MAGIC 2. **Table-level rules** (completeness, uniqueness, consistency, validity, integrity) → `dq_results`.
# MAGIC
# MAGIC **Gate:** if any `CRITICAL` rule fails, this task fails, so the job does **not** build the audit queue on bad data.
# MAGIC Results are appended (history kept) so trends in data quality can be monitored.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "applebees_prod")
CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
spark.sql(f"USE {CATALOG}.{SCHEMA}")
print(f"Checking {CATALOG}.{SCHEMA}")

# COMMAND ----------

from datetime import datetime
from pyspark.sql.types import DoubleType, StringType, StructField, StructType, TimestampType, LongType

RUN_TS = datetime.now()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1 · Expectation results from the pipeline event log
# MAGIC Two scopes: `latest_update` (rows processed by this run — streaming tables only see new files) and
# MAGIC `cumulative_since_full_refresh` (every row currently in the tables).

# COMMAND ----------

EXPECTATIONS_SQL = f"""
WITH ev AS (SELECT * FROM event_log(TABLE({CATALOG}.{SCHEMA}.st_checks_cleaned))),
latest AS (
  SELECT origin.update_id AS update_id FROM ev WHERE event_type = 'create_update' ORDER BY timestamp DESC LIMIT 1
),
last_full_refresh AS (   -- cumulative metrics restart after a full refresh (tables are rebuilt from scratch)
  SELECT coalesce(max(timestamp), TIMESTAMP '1970-01-01') AS since_ts FROM ev
  WHERE event_type = 'create_update' AND lower(CAST(details:create_update:full_refresh AS STRING)) = 'true'
),
exp AS (
  SELECT origin.update_id AS update_id, timestamp,
         explode(from_json(details:flow_progress:data_quality:expectations,
           'array<struct<name: string, dataset: string, passed_records: bigint, failed_records: bigint>>')) AS e
  FROM ev WHERE event_type = 'flow_progress'
),
scoped AS (
  SELECT 'latest_update' AS scope, e FROM exp WHERE update_id = (SELECT update_id FROM latest)
  UNION ALL
  SELECT 'cumulative_since_full_refresh' AS scope, e FROM exp WHERE timestamp >= (SELECT since_ts FROM last_full_refresh)
)
SELECT scope, (SELECT update_id FROM latest) AS pipeline_update_id, e.dataset, e.name AS expectation,
       sum(e.passed_records) AS passed_records, sum(e.failed_records) AS failed_records
FROM scoped GROUP BY ALL
"""
try:
    exp_df = spark.sql(EXPECTATIONS_SQL)
    exp_df = exp_df.selectExpr(
        f"CAST('{RUN_TS.isoformat()}' AS TIMESTAMP) AS run_ts", "*",
        "round(100 * failed_records / nullif(passed_records + failed_records, 0), 3) AS failed_pct")
    exp_df.write.mode("append").option("mergeSchema", "true").saveAsTable("dq_expectation_results")
    # Latest update = what THIS run processed (streaming tables only see new files);
    # cumulative = all rows currently in the tables.
    display(exp_df.where("scope = 'cumulative_since_full_refresh'").orderBy("dataset", "expectation"))
except Exception as e:  # informational only: the gate below does not depend on it
    print(f"WARNING: could not read expectation metrics from the event log: {e}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2 · Table-level rules
# MAGIC Each rule = one SQL query returning one number + an expectation + a severity.
# MAGIC `CRITICAL` failures stop the job; `WARN` are documented findings; `INFO` are measured facts.

# COMMAND ----------

def eq(expected):
    return lambda v: v == expected, f"= {expected}"


def at_most(limit):
    return lambda v: v <= limit, f"<= {limit}"


def at_least(limit):
    return lambda v: v >= limit, f">= {limit}"


INFO = (lambda v: True, "measured")

# (rule_id, dimension, severity, description, SQL returning one number, (check, expectation text))
RULES = [
    # completeness
    ("checks_loaded", "completeness", "CRITICAL", "Checks in the silver table",
     "SELECT count(*) FROM st_checks_cleaned", at_least(1)),
    ("missing_days_in_range", "completeness", "CRITICAL", "Calendar days without any check between the first and last day",
     "SELECT datediff(max(business_date), min(business_date)) + 1 - count(DISTINCT business_date) FROM st_checks_cleaned",
     eq(0)),
    ("bronze_vs_silver_days", "completeness", "CRITICAL", "Days in bronze that did not reach silver",
     "SELECT (SELECT count(DISTINCT dt) FROM st_bronze_checks) - (SELECT count(DISTINCT business_date) FROM st_checks_cleaned)",
     at_most(0)),
    ("location_days_missing_pct", "completeness", "WARN", "% of (store, day) pairs with no checks among active stores",
     """WITH l AS (SELECT DISTINCT location_id FROM st_checks_cleaned), d AS (SELECT DISTINCT business_date FROM st_checks_cleaned),
             a AS (SELECT DISTINCT location_id, business_date FROM st_checks_cleaned)
        SELECT 100 * (1 - (SELECT count(*) FROM a) / ((SELECT count(*) FROM l) * (SELECT count(*) FROM d)))""", at_most(1)),
    ("loyalty_id_null_pct", "completeness", "WARN", "% of checks without LoyaltyId (field unusable if ~100%)",
     "SELECT 100 * avg(CASE WHEN loyalty_id IS NULL THEN 1 ELSE 0 END) FROM st_checks_cleaned", at_most(50)),
    ("checks_without_items", "completeness", "WARN", "Checks with zero item lines",
     "SELECT count(*) FROM st_checks_cleaned WHERE n_item_lines = 0", eq(0)),
    ("checks_without_payments", "completeness", "WARN", "Checks with no payment",
     "SELECT count(*) FROM st_checks_cleaned WHERE n_payments = 0", eq(0)),
    # uniqueness
    ("duplicate_check_keys", "uniqueness", "CRITICAL", "Duplicated (brand, LocationId, BusinessDate, Id) keys",
     "SELECT count(*) - count(DISTINCT check_key) FROM st_checks_cleaned", eq(0)),
    ("duplicate_employee_ids", "uniqueness", "WARN", "Duplicated employee ids in the employee dimension",
     "SELECT count(*) - count(DISTINCT employee_id) FROM mv_dim_employee", eq(0)),
    ("check_id_reused_across_days", "uniqueness", "INFO", "Same (store, check Id) on more than one day (why the key includes the date)",
     "SELECT count(*) FROM (SELECT location_id, check_id FROM st_checks_cleaned GROUP BY ALL HAVING count(DISTINCT business_date) > 1)",
     INFO),
    # consistency
    ("payment_reconciliation_pct", "consistency", "CRITICAL",
     "% of checks where payments - tips differs from net sales + tax + service charge by > $0.05",
     "SELECT 100 * avg(CASE WHEN abs(reconciliation_diff) > 0.05 THEN 1 ELSE 0 END) FROM st_checks_cleaned WHERE n_payments > 0",
     at_most(5)),
    ("business_date_vs_file", "consistency", "WARN", "Checks whose BusinessDate differs from the dt= folder",
     "SELECT count(*) FROM st_checks_cleaned WHERE business_date <> source_dt", eq(0)),
    ("void_reason_spelling_variants", "consistency", "WARN", "Raw void reasons normalized (spelling variants)",
     "SELECT count(DISTINCT void_reason_raw) - count(DISTINCT void_reason) FROM st_voids", eq(0)),
    ("category_ids_with_several_names", "consistency", "WARN",
     "Category ids the POS spelled more than one way (sum over the 5 lookup tables; the most frequent name is used)",
     """SELECT (SELECT count_if(n_name_variants > 1) FROM mv_dim_payment_category)
             + (SELECT count_if(n_name_variants > 1) FROM mv_dim_void_category)
             + (SELECT count_if(n_name_variants > 1) FROM mv_dim_tax_category)
             + (SELECT count_if(n_name_variants > 1) FROM mv_dim_item_category)
             + (SELECT count_if(n_name_variants > 1) FROM mv_dim_discount)""", eq(0)),
    ("non_integer_guest_counts", "consistency", "INFO", "Checks with a non-integer guest count (split parties)",
     "SELECT count(*) FROM st_checks_cleaned WHERE guest_count <> floor(guest_count)", INFO),
    # validity
    ("rescued_rows", "validity", "CRITICAL", "Bronze rows with values that did not fit the schema contract",
     "SELECT count(*) FROM st_bronze_checks WHERE _rescued_data IS NOT NULL", eq(0)),
    ("quarantined_checks", "validity", "WARN", "Checks rejected by critical row rules (in st_checks_quarantine)",
     "SELECT count(*) FROM st_checks_quarantine", eq(0)),
    ("close_before_open", "validity", "WARN", "Checks closed before they were opened",
     "SELECT count(*) FROM st_checks_cleaned WHERE close_ts < open_ts", eq(0)),
    ("checks_open_over_6h", "validity", "WARN", "Checks open more than 6 hours",
     "SELECT count(*) FROM st_checks_cleaned WHERE duration_min > 360", eq(0)),
    ("negative_sold_price_lines", "validity", "WARN", "Item lines with a negative sold price",
     "SELECT count(*) FROM st_item_sales WHERE sold_price < 0", eq(0)),
    ("discount_exceeds_item_price", "validity", "WARN", "Item discounts larger than the item's gross price",
     "SELECT count(*) FROM st_discounts WHERE discount_level = 'ITEM' AND discount_amt > item_gross_price + 0.01", eq(0)),
    ("positive_gratuity", "validity", "WARN", "Payments with a positive Gratuity (expected sign is negative)",
     "SELECT count(*) FROM st_payments WHERE tip_amt < 0", eq(0)),
    # integrity
    ("item_join_pct", "integrity", "CRITICAL", "% of item lines whose item exists in the catalog",
     "SELECT 100 * avg(CASE WHEN d.item_id IS NOT NULL THEN 1 ELSE 0 END) FROM st_item_sales s LEFT JOIN mv_dim_item d USING (item_id)",
     at_least(95)),
    ("server_join_pct", "integrity", "CRITICAL", "% of checks whose server exists in the employee dimension",
     "SELECT 100 * avg(CASE WHEN d.employee_id IS NOT NULL THEN 1 ELSE 0 END) FROM st_checks_cleaned c LEFT JOIN mv_dim_employee d ON c.server_employee_id = d.employee_id",
     at_least(95)),
    ("location_join_pct", "integrity", "CRITICAL", "% of checks whose store exists in the location dimension",
     "SELECT 100 * avg(CASE WHEN d.location_id IS NOT NULL THEN 1 ELSE 0 END) FROM st_checks_cleaned c LEFT JOIN mv_dim_location d USING (location_id)",
     at_least(99)),
    ("manager_join_pct", "integrity", "WARN", "% of approved discounts whose manager exists in the employee dimension",
     "SELECT 100 * avg(CASE WHEN d.employee_id IS NOT NULL THEN 1 ELSE 0 END) FROM st_discounts s LEFT JOIN mv_dim_employee d ON s.manager_id = d.employee_id WHERE NOT s.no_manager",
     at_least(99)),
    ("discounts_without_manager_pct", "integrity", "WARN", "% of discounts with no manager approval recorded",
     "SELECT 100 * avg(CASE WHEN no_manager THEN 1 ELSE 0 END) FROM st_discounts WHERE has_value", at_most(1)),
    ("sales_after_store_closed", "integrity", "WARN", "Checks at stores after their ClosedDate",
     "SELECT count(*) FROM st_checks_cleaned c JOIN mv_dim_location d USING (location_id) WHERE d.closed_date IS NOT NULL AND c.business_date > d.closed_date",
     eq(0)),
    ("other_category_discount_pct", "integrity", "WARN", "% of discount $ the category rules could not classify",
     "SELECT 100 * try_divide(sum(CASE WHEN discount_category = 'OTHER' THEN discount_amt END), sum(discount_amt)) FROM st_discounts",
     at_most(2)),
    ("self_approved_discounts", "integrity", "INFO", "Discounts approved by the same employee who applied them",
     "SELECT count(*) FROM st_discounts WHERE is_self_approved AND has_value", INFO),
    ("zero_value_discount_lines_pct", "consistency", "INFO", "% of discount lines with $0 value (free add-ons of a comped dish)",
     "SELECT 100 * avg(CASE WHEN has_value THEN 0 ELSE 1 END) FROM st_discounts", INFO),
]

# COMMAND ----------

rows = []
for rule_id, dimension, severity, description, sql, (check, expectation) in RULES:
    value = spark.sql(sql).collect()[0][0]
    value = float(value) if value is not None else None
    passed = value is not None and check(value)
    if severity == "INFO":
        status = "INFO"
    elif passed:
        status = "PASS"
    else:
        status = "FAIL" if severity == "CRITICAL" else "WARN"
    rows.append((RUN_TS, rule_id, dimension, severity, description, expectation, value, status))

schema = StructType([
    StructField("run_ts", TimestampType()), StructField("rule_id", StringType()), StructField("dimension", StringType()),
    StructField("severity", StringType()), StructField("description", StringType()),
    StructField("expectation", StringType()), StructField("value", DoubleType()), StructField("status", StringType()),
])
dq = spark.createDataFrame(rows, schema)
dq.write.mode("append").option("mergeSchema", "true").saveAsTable("dq_results")
spark.sql("COMMENT ON TABLE dq_results IS 'Table-level data-quality rule results, one row per rule per job run (history kept). CRITICAL failures stop the job.'")
display(dq.orderBy("dimension", "rule_id"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3 · Gate

# COMMAND ----------

failed = [r for r in rows if r[-1] == "FAIL"]
print(f"{len(rows)} rules · {sum(r[-1] == 'PASS' for r in rows)} PASS · {sum(r[-1] == 'WARN' for r in rows)} WARN · "
      f"{sum(r[-1] == 'INFO' for r in rows)} INFO · {len(failed)} FAIL")
if failed:
    raise Exception("Data-quality gate FAILED (critical rules): " +
                    "; ".join(f"{r[1]} = {r[6]} (expected {r[5]})" for r in failed))
print("Data-quality gate passed: downstream tasks may run.")
