# Databricks notebook source
# MAGIC %md
# MAGIC # 00 · Setup — Applebee's Fraud Detection (RMH)
# MAGIC
# MAGIC Shared configuration for every notebook. Other notebooks load it with `%run ./00_setup`, so all of them use the
# MAGIC same catalog, schema, paths and the explicit JSON schema.
# MAGIC
# MAGIC **What it creates (idempotent — safe to re-run):**
# MAGIC - Schema `workspace.applebees` (Unity Catalog: `catalog.schema.table`)
# MAGIC - Volume `workspace.applebees.raw` → where the raw JSON files are uploaded
# MAGIC - Folders inside the volume for Auto Loader checkpoints and exported charts

# COMMAND ----------

CATALOG = "workspace"   # default catalog in Databricks Free Edition
SCHEMA = "applebees"
VOLUME = "raw"

VOLUME_ROOT = f"/Volumes/{CATALOG}/{SCHEMA}/{VOLUME}"
FACTS_PATH = f"{VOLUME_ROOT}/facts"                 # .../facts/brand=rmh/dt=YYYY-MM-DD/checks.json
DIMS_PATH = f"{VOLUME_ROOT}/dimensions"             # .../dimensions/<name>/<name>.json
CHECKPOINT_ROOT = f"{VOLUME_ROOT}/_checkpoints"     # Auto Loader bookkeeping (which files were already loaded)
CHARTS_PATH = f"{VOLUME_ROOT}/charts"               # PNG exports for the slides

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{SCHEMA} COMMENT \"Applebee's (RMH) fraud detection challenge\"")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {CATALOG}.{SCHEMA}.{VOLUME} COMMENT 'Raw JSON landing zone'")
spark.sql(f"USE {CATALOG}.{SCHEMA}")

import os
for p in (CHECKPOINT_ROOT, CHARTS_PATH):
    os.makedirs(p, exist_ok=True)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Explicit schema for `checks.json`
# MAGIC Why explicit instead of letting Spark infer it?
# MAGIC 1. **Cost** — inference reads all ~10 GB once just to guess types (burns the Free Edition compute quota).
# MAGIC 2. **Stability** — the files mix `6` and `6.5` for the same field; we force all money/quantity fields to `DOUBLE`
# MAGIC    and all IDs to `BIGINT`, so every day loads with identical types.
# MAGIC 3. Values that do not fit go to the `_rescued_data` column instead of being silently lost.

# COMMAND ----------

DISCOUNT_STRUCT = "STRUCT<DiscountId: BIGINT, Amount: DOUBLE, EmployeeId: BIGINT, ManagerId: BIGINT, DiscountName: STRING>"

CHECKS_SCHEMA_DDL = f"""
  Id BIGINT,
  LocationId BIGINT,
  BusinessDate STRING,
  TableName STRING,
  OpenTime STRING,
  CloseTime STRING,
  TrafficCount DOUBLE,
  ServiceCharge DOUBLE,
  LoyaltyId STRING,
  RevenueCenterId BIGINT,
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

# COMMAND ----------

# MAGIC %md
# MAGIC ## Business rules (assumptions — confirm with Sun Holdings)
# MAGIC Discount names were grouped from a sample of 5 days (70 distinct names). Anything unmatched falls into `OTHER`,
# MAGIC and `gold_discount_catalog` lists every name with its category so the team can review the mapping.

# COMMAND ----------

# SQL CASE expression reused by silver/gold. Order matters: first match wins.
DISCOUNT_CATEGORY_SQL = """
CASE
  WHEN dn RLIKE '^EMP[ 0-9]' OR dn IN ('MIT MEAL', 'TRAINER')                                   THEN 'EMPLOYEE_MEAL'
  WHEN dn IN ('MANAGER', 'HQ DISC', 'RMH-CC') OR dn LIKE 'COMP BALANCE%'                          THEN 'MANAGER_COMP'
  WHEN dn IN ('TASTE', 'GST CORECT', 'SERVERERR', 'KITCHNERR', 'WALKOUT', 'TEMP', 'SPEED', 'WAIT',
              'NOSHOW', 'WRNG DRINK', 'WRNG STORE', '2F20STKCMP')                                 THEN 'SERVICE_RECOVERY'
  WHEN dn LIKE 'PUNCHH%' OR dn LIKE 'LRM%' OR dn LIKE 'MIL%' OR dn LIKE 'CLUB APPLEBEE%'
       OR dn LIKE 'LOYALTY%' OR dn LIKE '%BOGO%' OR dn LIKE 'FREE%' OR dn LIKE 'HOTEL%'
       OR dn LIKE 'MAIL%' OR dn RLIKE '^[0-9]+ ?OFF ?[0-9]+$'
       OR dn IN ('KIDS FREE', 'MARKETING', '2/20 QUAL', 'PRIDE', 'BIRTHDAY', 'GC BONUS',
                 'ENTRE CARD', 'ROLLOUT')                                                         THEN 'PROMO_LOYALTY'
  ELSE 'OTHER'
END
"""

def discount_category(col_name: str) -> str:
    """Returns the SQL expression that classifies a discount-name column."""
    return DISCOUNT_CATEGORY_SQL.replace("dn", f"upper(trim({col_name}))")

# Discount categories considered "high risk" for fraud screening (discretionary, no customer-facing promo behind them)
RISKY_DISCOUNT_CATEGORIES = ("MANAGER_COMP", "SERVICE_RECOVERY", "EMPLOYEE_MEAL")

MIN_CHECKS_FOR_MODEL = 30   # employees with fewer checks are too noisy to profile

print(f"Config loaded → {CATALOG}.{SCHEMA} | raw files at {VOLUME_ROOT}")
