"""BRONZE · st_bronze_checks — raw POS checks, exactly as they arrived (1 row per check, nested arrays kept).

Why a STREAMING TABLE: new daily files land in the volume; Auto Loader reads only the files it has not seen yet
(exactly-once, tracked by the pipeline checkpoint), so each run processes just the new days instead of all 10 GB.
"""
from pyspark import pipelines as dp
from pyspark.sql import functions as F

FACTS_PATH = spark.conf.get("applebees.facts_path")
# Each file is ONE JSON document of 60-170 MB, and Photon reserves ~768 MB to parse one. Parsing many files at once
# exhausted the memory of the Free Edition serverless pipeline, so files are ingested a few at a time (configurable).
MAX_FILES_PER_TRIGGER = spark.conf.get("applebees.max_files_per_trigger", "1")

# Explicit schema (data contract): the files mix 6 and 6.5 for the same field, so every money/quantity field is
# DOUBLE and every id is BIGINT. Anything that does not fit lands in _rescued_data instead of being silently lost.
DISCOUNT_STRUCT = "STRUCT<DiscountId: BIGINT, Amount: DOUBLE, EmployeeId: BIGINT, ManagerId: BIGINT, DiscountName: STRING>"
CHECKS_SCHEMA_DDL = f"""
  Id BIGINT, LocationId BIGINT, BusinessDate STRING, TableName STRING, OpenTime STRING, CloseTime STRING,
  TrafficCount DOUBLE, ServiceCharge DOUBLE, LoyaltyId STRING, RevenueCenterId BIGINT,
  Tax ARRAY<STRUCT<TaxCategoryId: BIGINT, Amount: DOUBLE, TaxCategoryName: STRING>>,
  Discounts ARRAY<{DISCOUNT_STRUCT}>,
  Payments ARRAY<STRUCT<PaymentCategoryId: BIGINT, Amount: DOUBLE, Gratuity: DOUBLE, EmployeeId: BIGINT,
                        PosSourceId: BIGINT, PayCatNo: BIGINT, PayCatName: STRING, IsCreditCard: BOOLEAN,
                        IsGiftCard: BOOLEAN, IsGiftCert: BOOLEAN, IsPettyCash: BOOLEAN, IsNonPOS: BOOLEAN,
                        IsCashDebit: BOOLEAN>>,
  ItemsSold ARRAY<STRUCT<ItemId: BIGINT, Quantity: DOUBLE, GrossPrice: DOUBLE, SoldPrice: DOUBLE, EmployeeId: BIGINT,
                         RevenueCenterId: BIGINT, OrderTime: STRING, Seat: BIGINT, Sequence: BIGINT,
                         ParentSequence: BIGINT, PosSourceId: BIGINT, ItemName: STRING, ItemPLU: BIGINT,
                         ItemMajorCatId: BIGINT, ItemMajorCatName: STRING, ItemSubCatId: BIGINT,
                         ItemSubCatName: STRING, Discounts: ARRAY<{DISCOUNT_STRUCT}>>>,
  Voids ARRAY<STRUCT<ItemId: BIGINT, Quantity: DOUBLE, Amount: DOUBLE, EmployeeId: BIGINT, ManagerId: BIGINT,
                     VoidCategoryId: BIGINT, VoidCategoryName: STRING, ItemName: STRING, ItemPLU: BIGINT>>
"""


@dp.table(
    name="st_bronze_checks",
    comment="BRONZE. Raw POS checks loaded incrementally by Auto Loader (1 row per check, nested arrays kept). "
            "Source: daily checks.json files in the raw volume. Key: (LocationId, BusinessDate, Id).",
    cluster_by=["dt"],
    table_properties={"quality": "bronze"},
)
@dp.expect("schema_contract_respected", "_rescued_data IS NULL")
@dp.expect("file_date_parsed", "dt IS NOT NULL")
def st_bronze_checks():
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "json")
        .option("multiLine", "true")                 # each file is ONE JSON array on a single line
        .option("pathGlobFilter", "checks.json")     # ignore stray files (.DS_Store, etc.)
        .option("cloudFiles.partitionColumns", "")   # brand/dt are derived from the path below
        .option("rescuedDataColumn", "_rescued_data")
        .option("cloudFiles.maxFilesPerTrigger", MAX_FILES_PER_TRIGGER)   # bounded memory per micro-batch
        .schema(CHECKS_SCHEMA_DDL)
        .load(FACTS_PATH)
        .select("*", F.col("_metadata.file_path").alias("_source_file"),
                F.current_timestamp().alias("_ingested_at"))
        .withColumn("brand", F.regexp_extract("_source_file", r"brand=([^/]+)", 1))
        .withColumn("dt", F.expr(r"try_cast(regexp_extract(_source_file, 'dt=([0-9]{4}-[0-9]{2}-[0-9]{2})', 1) AS DATE)"))
    )
