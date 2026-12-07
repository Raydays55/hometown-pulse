# Databricks notebook source
# MAGIC %md
# MAGIC # 20 · Audit queue — DECISION TABLE #1: "Whose checks should be audited this period?"
# MAGIC
# MAGIC **User:** Sun Holdings BI team → Applebee's audit / operations.
# MAGIC **Output:**
# MAGIC - `gold_audit_queue`: one row per server: rank, risk level, behavior profile and **plain-English reasons**.
# MAGIC   `in_audit_queue = true` for the top N (parameter `top_n`).
# MAGIC - `gold_audit_evidence`: for each queued server, **the exact checks to review** (comp & tip, self-approved
# MAGIC   discounts, unapproved discretionary discounts, voids, checks open > 6 h).
# MAGIC - `gold_audit_queue_history`: every run appended, to follow who stays on the list.
# MAGIC
# MAGIC **Method** (`src/common/risk.py`): context-adjusted features (observed ÷ expected for the shifts worked) →
# MAGIC robust z-score vs same-store peers + Isolation Forest → combined risk score; K-Means describes the behavior profile.
# MAGIC Runs as a job task because scikit-learn models are not part of the declarative pipeline.
# MAGIC
# MAGIC ⚠️ **Leads, not proof.** Each lead must be confirmed with a check audit.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "applebees_prod")
dbutils.widgets.text("src_path", "")
dbutils.widgets.text("top_n", "50")
dbutils.widgets.text("min_checks", "30")
CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
SRC_PATH = dbutils.widgets.get("src_path")
TOP_N = int(dbutils.widgets.get("top_n"))
MIN_CHECKS = int(dbutils.widgets.get("min_checks"))
spark.sql(f"USE {CATALOG}.{SCHEMA}")

import os
import sys

sys.path.append(SRC_PATH or os.path.abspath(".."))   # src/ folder: makes `common` importable
from common.risk import FEATURES, score_employees  # noqa: E402

MODEL_VERSION = "v1 · context-adjusted peer z-score + Isolation Forest (+ K-Means profiles)"

# COMMAND ----------

from datetime import datetime

import pandas as pd

feat = spark.sql(f"SELECT * FROM mv_employee_features WHERE n_checks >= {MIN_CHECKS} AND gross_sales > 0").toPandas()
scored, meta = score_employees(feat)
print(f"{len(scored):,} servers scored · k = {meta['best_k']} profiles · silhouette {meta['silhouette'][meta['best_k']]:.3f}")
for c, name in meta["cluster_names"].items():
    print(f"  profile {c}: {name}")

# COMMAND ----------

scored_at = datetime.now()
queue = pd.DataFrame({
    "brand": scored["brand"],
    "scored_at": scored_at,
    "period_start": pd.to_datetime(feat["first_date"]).min().date(),
    "period_end": pd.to_datetime(feat["last_date"]).max().date(),
    "model_version": MODEL_VERSION,
    "audit_rank": scored["risk_rank"].astype(int),
    "in_audit_queue": scored["risk_rank"] <= TOP_N,
    "risk_level": scored["risk_level"],
    "risk_score": scored["risk_score"].round(4),
    "employee_id": scored["employee_id"].astype("int64"),
    "primary_location_id": scored["primary_location_id"].astype("int64"),
    "primary_location_name": scored["primary_location_name"],
    "behavior_profile": scored["behavior_profile"],
    "reasons": scored["reasons"],
    "reason_codes": scored["reason_codes"],
    "n_checks": scored["n_checks"].astype("int64"),
    "gross_sales": scored["gross_sales"].round(2),
    "risky_discount_amt": scored["risky_discount_amt"].round(2),
    "void_amt": scored["void_amt"].round(2),
    "n_self_approved": scored["n_self_approved"].astype("int64"),
    "risky_discount_rate": scored["risky_discount_rate"],
    "void_rate": scored["void_rate"],
    **{f: scored[f] for f in FEATURES},
    "peer_risk_score": scored["peer_risk_score"].round(4),
    "anomaly_score": scored["anomaly_score"].round(4),
    "behavior_cluster": scored["cluster"].astype("int64"),
})
spark.createDataFrame(queue).createOrReplaceTempView("queue_now")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Evidence: the exact checks to review for each queued server (top 10 per evidence type)

# COMMAND ----------

spark.sql("""
CREATE OR REPLACE TABLE gold_audit_evidence
COMMENT 'Decision table #1 (detail). For each server in the audit queue, the specific checks to review, by evidence type, with amounts and a plain-English detail. Top 10 per server and type.'
AS WITH q AS (SELECT employee_id, audit_rank FROM queue_now WHERE in_audit_queue),
ev AS (
  SELECT c.server_employee_id AS employee_id, 'COMP_AND_TIP' AS evidence_type, c.check_key, c.location_id,
         c.business_date, c.open_ts, c.total_discount_amt AS amount,
         concat('Check ', CAST(round(100 * c.total_discount_amt / c.gross_sales) AS INT), '% discounted, yet tipped $',
                format_number(c.tip_amt, 2), ' on a $', format_number(c.gross_sales, 2), ' bill') AS detail
  FROM st_checks_cleaned c JOIN q ON c.server_employee_id = q.employee_id
  WHERE c.gross_sales > 0 AND c.total_discount_amt >= 0.5 * c.gross_sales AND c.tip_amt >= 0.2 * c.gross_sales
  UNION ALL
  SELECT d.employee_id, 'SELF_APPROVED_DISCOUNT', d.check_key, d.location_id, d.business_date, d.open_ts, d.discount_amt,
         concat(upper(trim(d.discount_name)), ' (', d.discount_category, ') applied and approved by the same employee')
  FROM st_discounts d JOIN q ON d.employee_id = q.employee_id
  WHERE d.is_self_approved AND d.has_value
  UNION ALL
  SELECT d.employee_id, 'UNAPPROVED_DISCRETIONARY_DISCOUNT', d.check_key, d.location_id, d.business_date, d.open_ts,
         d.discount_amt, concat(upper(trim(d.discount_name)), ' (', d.discount_category, ') with no manager approval')
  FROM st_discounts d JOIN q ON d.employee_id = q.employee_id
  WHERE d.no_manager AND d.has_value AND d.discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL')
  UNION ALL
  SELECT v.employee_id, 'VOID', v.check_key, v.location_id, v.business_date, v.open_ts, v.void_amt,
         concat(coalesce(v.item_name, 'item'), ' voided — reason: ', coalesce(v.void_reason, 'none'))
  FROM st_voids v JOIN q ON v.employee_id = q.employee_id
  WHERE v.void_amt > 0
  UNION ALL
  SELECT c.server_employee_id, 'CHECK_OPEN_OVER_6H', c.check_key, c.location_id, c.business_date, c.open_ts,
         c.net_sales, concat('Check open ', CAST(round(c.duration_min / 60, 1) AS STRING), ' hours')
  FROM st_checks_cleaned c JOIN q ON c.server_employee_id = q.employee_id
  WHERE c.duration_min > 360
),
ranked AS (
  SELECT ev.*, row_number() OVER (PARTITION BY employee_id, evidence_type ORDER BY amount DESC, business_date DESC) AS rn
  FROM ev
)
SELECT q.audit_rank, r.employee_id, r.evidence_type, r.check_key, r.location_id, l.location_name, r.business_date,
       r.open_ts, round(r.amount, 2) AS amount, r.detail
FROM ranked r
JOIN q ON r.employee_id = q.employee_id
LEFT JOIN mv_dim_location l ON r.location_id = l.location_id
WHERE r.rn <= 10
""")

# COMMAND ----------

# Add evidence counts to the queue, then keep history
spark.sql("""
CREATE OR REPLACE TABLE gold_audit_queue
COMMENT 'Decision table #1. Audit queue: one row per server (>= min_checks checks) with audit_rank, risk_level, behavior_profile and plain-English reasons. in_audit_queue = top N. Leads, not proof. Evidence checks in gold_audit_evidence.'
AS SELECT q.*, coalesce(e.n_evidence_checks, 0) AS n_evidence_checks
FROM queue_now q
LEFT JOIN (SELECT employee_id, count(*) AS n_evidence_checks FROM gold_audit_evidence GROUP BY employee_id) e
  ON q.employee_id = e.employee_id
""")
spark.table("gold_audit_queue").write.mode("append").option("mergeSchema", "true").saveAsTable("gold_audit_queue_history")

display(spark.sql("""
  SELECT audit_rank, risk_level, employee_id, primary_location_name, behavior_profile, reasons, n_evidence_checks
  FROM gold_audit_queue WHERE in_audit_queue ORDER BY audit_rank LIMIT 25
"""))
