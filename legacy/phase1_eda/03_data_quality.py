# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Data quality layer
# MAGIC
# MAGIC Every rule is a SQL query that returns **one number**, compared against an expectation. Results are stored in
# MAGIC `dq_results` (one row per rule per run) so we keep a history and can show it on the dashboard.
# MAGIC
# MAGIC | Status | Meaning |
# MAGIC |---|---|
# MAGIC | `PASS` | Matches the expectation |
# MAGIC | `WARN` | Deviation we can live with, but must document / handle downstream |
# MAGIC | `FAIL` | Breaks an assumption — investigate before trusting the analysis |
# MAGIC | `INFO` | A measured fact about the data (no expectation) |
# MAGIC
# MAGIC Dimensions follow the challenge rubric: **completeness, consistency, validity, integrity (joins), reliability**.

# COMMAND ----------

# MAGIC %run ./00_setup

# COMMAND ----------

from datetime import datetime
from pyspark.sql import Row

def status_eq(expected):            # PASS only if exactly the expected value
    return lambda v: "PASS" if v == expected else "FAIL"

def status_max(warn_above, fail_above=None):   # lower is better
    def f(v):
        if fail_above is not None and v > fail_above:
            return "FAIL"
        return "WARN" if v > warn_above else "PASS"
    return f

def status_min(warn_below, fail_below=None):   # higher is better
    def f(v):
        if fail_below is not None and v < fail_below:
            return "FAIL"
        return "WARN" if v < warn_below else "PASS"
    return f

info = lambda v: "INFO"

# (rule_id, dimension, description, SQL returning one numeric value, status function)
RULES = [
    # --- Completeness ---------------------------------------------------------------------------------------------
    ("days_loaded", "completeness", "Distinct business dates loaded (expected 115)",
     "SELECT count(DISTINCT business_date) FROM silver_checks", status_eq(115)),
    ("location_days_missing_pct", "completeness",
     "% of (location, day) pairs with zero checks, among locations active in the data",
     """WITH l AS (SELECT DISTINCT location_id FROM silver_checks), d AS (SELECT DISTINCT business_date FROM silver_checks),
             a AS (SELECT DISTINCT location_id, business_date FROM silver_checks)
        SELECT 100 * (1 - (SELECT count(*) FROM a) / ((SELECT count(*) FROM l) * (SELECT count(*) FROM d)))""",
     status_max(1, 5)),
    ("loyalty_id_null_pct", "completeness", "% of checks without LoyaltyId (field unusable if ~100%)",
     "SELECT 100 * avg(CASE WHEN loyalty_id IS NULL THEN 1 ELSE 0 END) FROM silver_checks", status_max(50)),
    ("checks_without_items", "completeness", "Checks with zero item lines",
     "SELECT count(*) FROM silver_checks WHERE n_item_lines = 0", status_max(0)),
    ("checks_without_payments", "completeness", "Checks with no payment",
     "SELECT count(*) FROM silver_checks WHERE n_payments = 0", status_max(0)),
    ("null_timestamps", "completeness", "Checks whose OpenTime or CloseTime could not be parsed",
     "SELECT count(*) FROM silver_checks WHERE open_ts IS NULL OR close_ts IS NULL", status_max(0, 1000)),

    # --- Uniqueness / consistency ---------------------------------------------------------------------------------
    ("duplicate_check_key", "consistency", "Duplicated (LocationId, BusinessDate, Id) keys — must be 0",
     "SELECT count(*) - count(DISTINCT check_key) FROM silver_checks", status_eq(0)),
    ("check_id_shared_across_locations", "consistency",
     "Check Ids reused by more than one location (why the key must include LocationId)",
     "SELECT count(*) FROM (SELECT check_id FROM silver_checks GROUP BY check_id HAVING count(DISTINCT location_id) > 1)",
     info),
    ("check_id_reused_across_days", "consistency",
     "Same (LocationId, Id) appearing on more than one day — why the key must include BusinessDate",
     "SELECT count(*) FROM (SELECT location_id, check_id FROM silver_checks GROUP BY ALL HAVING count(DISTINCT business_date) > 1)",
     info),
    ("business_date_vs_folder", "consistency", "Checks whose BusinessDate differs from the dt= folder",
     "SELECT count(*) FROM silver_checks WHERE business_date <> source_dt", status_max(0)),
    ("payment_reconciliation_pct", "consistency",
     "% of checks where payments - tips differs from net sales + tax + service charge by > $0.05",
     "SELECT 100 * avg(CASE WHEN abs(reconciliation_diff) > 0.05 THEN 1 ELSE 0 END) FROM silver_checks WHERE n_payments > 0",
     status_max(1, 5)),
    ("void_reason_spelling_variants", "consistency", "Raw void reasons that were normalized (spelling variants)",
     "SELECT count(DISTINCT void_reason_raw) - count(DISTINCT void_reason) FROM silver_voids", status_max(0)),
    ("mixed_int_float_traffic", "consistency", "Checks with a non-integer TrafficCount (guest count)",
     "SELECT count(*) FROM silver_checks WHERE guest_count <> floor(guest_count)", status_max(0)),

    # --- Validity -------------------------------------------------------------------------------------------------
    ("close_before_open", "validity", "Checks closed before they were opened",
     "SELECT count(*) FROM silver_checks WHERE close_ts < open_ts", status_max(0)),
    ("checks_open_over_6h", "validity", "Checks open more than 6 hours",
     "SELECT count(*) FROM silver_checks WHERE duration_min > 360", status_max(0)),
    ("negative_sold_price_lines", "validity", "Item lines with a negative sold price",
     "SELECT count(*) FROM silver_item_sales WHERE sold_price < 0", status_max(0)),
    ("discount_exceeds_item_price", "validity", "Item-level discounts larger than the item's gross price",
     "SELECT count(*) FROM silver_discounts WHERE discount_level = 'ITEM' AND discount_amt > item_gross_price + 0.01",
     status_max(0)),
    ("positive_gratuity", "validity", "Payments with positive Gratuity (expected sign is negative)",
     "SELECT count(*) FROM silver_payments WHERE tip_amt < 0", status_max(0, 100)),
    ("rescued_rows", "validity", "Bronze rows with values that did not fit the schema (_rescued_data)",
     "SELECT count(*) FROM bronze_checks WHERE _rescued_data IS NOT NULL", status_eq(0)),

    # --- Integrity (joins to dimensions) --------------------------------------------------------------------------
    ("item_join_pct", "integrity", "% of item lines whose item_id exists in dim_item",
     "SELECT 100 * avg(CASE WHEN d.item_id IS NOT NULL THEN 1 ELSE 0 END) FROM silver_item_sales s LEFT JOIN dim_item d USING (item_id)",
     status_min(99, 95)),
    ("server_join_pct", "integrity", "% of checks whose server employee exists in dim_employee",
     "SELECT 100 * avg(CASE WHEN d.employee_id IS NOT NULL THEN 1 ELSE 0 END) FROM silver_checks c LEFT JOIN dim_employee d ON c.server_employee_id = d.employee_id",
     status_min(99, 95)),
    ("discount_manager_join_pct", "integrity", "% of approved discounts (manager_id <> 0) whose manager exists in dim_employee",
     "SELECT 100 * avg(CASE WHEN d.employee_id IS NOT NULL THEN 1 ELSE 0 END) FROM silver_discounts s LEFT JOIN dim_employee d ON s.manager_id = d.employee_id WHERE NOT s.no_manager",
     status_min(99, 80)),
    ("discounts_without_manager_pct", "integrity", "% of discounts with ManagerId = 0 (no approval recorded)",
     "SELECT 100 * avg(CASE WHEN no_manager THEN 1 ELSE 0 END) FROM silver_discounts", status_max(1, 10)),
    ("location_join_pct", "integrity", "% of checks whose location exists in dim_location",
     "SELECT 100 * avg(CASE WHEN d.location_id IS NOT NULL THEN 1 ELSE 0 END) FROM silver_checks c LEFT JOIN dim_location d USING (location_id)",
     status_eq(100)),
    ("activity_after_close", "integrity", "Checks at locations after their ClosedDate",
     "SELECT count(*) FROM silver_checks c JOIN dim_location d USING (location_id) WHERE d.closed_date IS NOT NULL AND c.business_date > d.closed_date",
     status_max(0)),
    ("discount_category_other_pct", "integrity", "% of discount $ that the category rules could not classify (OTHER)",
     "SELECT 100 * try_divide(sum(CASE WHEN discount_category = 'OTHER' THEN discount_amt END), sum(discount_amt)) FROM silver_discounts",
     status_max(2, 10)),

    # --- Reliability / facts worth knowing ------------------------------------------------------------------------
    ("total_checks", "reliability", "Total checks", "SELECT count(*) FROM silver_checks", info),
    ("total_item_lines", "reliability", "Total item lines", "SELECT count(*) FROM silver_item_sales", info),
    ("self_approved_discounts", "reliability", "Discounts where the employee approved their own discount",
     "SELECT count(*) FROM silver_discounts WHERE is_self_approved", info),
]

# COMMAND ----------

run_ts = datetime.now()
results = []
for rule_id, dimension, description, sql, status_fn in RULES:
    value = spark.sql(sql).collect()[0][0]
    value = float(value) if value is not None else None
    status = status_fn(value) if value is not None else "FAIL"
    results.append(Row(run_ts=run_ts, rule_id=rule_id, dimension=dimension, description=description,
                       value=value, status=status))

dq = spark.createDataFrame(results)
dq.write.mode("append").option("mergeSchema", "true").saveAsTable("dq_results")
spark.sql("COMMENT ON TABLE dq_results IS 'Data-quality rule results, one row per rule per run (history kept).'")

display(dq.orderBy("dimension", "rule_id"))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Summary for the slides
# MAGIC Copy this table (or a screenshot) into the **Data Quality** slide. Every `WARN`/`FAIL` should be paired with how
# MAGIC we handle it (e.g., *"Check Id is not unique → we use LocationId + Id as the key"*).

# COMMAND ----------

display(dq.groupBy("dimension", "status").count().orderBy("dimension", "status"))
