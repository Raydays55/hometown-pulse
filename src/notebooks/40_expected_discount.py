# Databricks notebook source
# MAGIC %md
# MAGIC # 40 · Expected discount (Random Forest) — "how much discount is NORMAL for this check?"
# MAGIC
# MAGIC **Question:** for each check, how much staff-decided discount is normal given only its situation (store, weekday,
# MAGIC hour, channel, party size, size of the bill)? The model never sees who the server or manager was.
# MAGIC
# MAGIC **Method** (`src/common/expected_discount.py`): a Random Forest trained on a **stratified sample** of Apr 28 – Jul 31
# MAGIC (store × weekday × shift groups, so rare situations are learned too), tested on **every check of Aug 1 – 20**
# MAGIC (unseen). Challenger rule: it replaces today's method (the store × weekday × shift average rate) only if it wins
# MAGIC on August. SHAP explains, in plain words, why a check's expected discount is what it is.
# MAGIC
# MAGIC **Output tables:**
# MAGIC - `gold_rf_check_scores`: every check with its actual and expected discount and signal **D6** (far above expected)
# MAGIC - `gold_rf_server_scores`: per server, discount given ÷ expected (out-of-sample on August, and on all days)
# MAGIC - `gold_rf_evaluation`: forest vs today's method on August, and the winner
# MAGIC - `gold_rf_explanations` + `gold_rf_feature_importance`: SHAP, for the checks of the top servers
# MAGIC
# MAGIC ⚠️ **Leads, not proof.** A discount above what is normal is a reason to look, not evidence of fraud.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "applebees_prod")
dbutils.widgets.text("brand", "rmh")
dbutils.widgets.text("src_path", "")
dbutils.widgets.text("train_end", "2026-07-31")   # dev week: 2026-07-05 (train Jul 2-5, test Jul 6-8)
CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
BRAND = dbutils.widgets.get("brand")
SRC_PATH = dbutils.widgets.get("src_path")
spark.sql(f"USE {CATALOG}.{SCHEMA}")

import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.append(SRC_PATH or os.path.abspath(".."))   # src/ folder: makes `common` importable
from common import expected_discount as ed  # noqa: E402

ed.TRAIN_END = dbutils.widgets.get("train_end") or ed.TRAIN_END

MODEL_VERSION = f"rf-v1 · {ed.RF_PARAMS['n_estimators']} trees · train ≤ {ed.TRAIN_END} · target {ed.TARGET}"
SCORED_AT = datetime.now()

# COMMAND ----------

# MAGIC %md ## 1 · Data: one row per check, context columns + the staff discount (target)

# COMMAND ----------

CHECKS_SQL = f"""
SELECT c.brand, c.check_key, c.location_id, c.business_date, c.day_of_week, c.open_hour, c.revenue_center_id,
       c.server_employee_id, c.gross_sales, c.n_item_lines, s.guest_count, s.n_items_qty,
       c.staff_discount_amt
FROM mv_check_flags c JOIN st_checks_cleaned s ON c.check_key = s.check_key
WHERE c.brand = '{BRAND}' AND c.gross_sales > 0 AND c.open_hour IS NOT NULL
"""
spark.sql(CHECKS_SQL).createOrReplaceTempView("rf_checks")

train = spark.sql(ed.stratified_sample_sql("rf_checks", ed.TRAIN_END)).toPandas()
everything = spark.table("rf_checks").toPandas()
everything["business_date"] = pd.to_datetime(everything["business_date"])
train["business_date"] = pd.to_datetime(train["business_date"])
is_test = everything["business_date"] > pd.Timestamp(ed.TRAIN_END)
test = everything[is_test]
july = everything[(everything["business_date"] >= pd.Timestamp(ed.TRAIN_END) - pd.Timedelta(days=30)) & ~is_test]
n_train_period = int((~is_test).sum())
print(f"train sample {len(train):,} of {n_train_period:,} checks (stratified) · test {len(test):,} checks (Aug, all)")

# COMMAND ----------

# MAGIC %md ## 2 · Train the forest and today's method on the same months; compare them on August

# COMMAND ----------

model, stats = ed.fit(train)
base = ed.baseline_fit(everything[~is_test])        # today's method uses every training check (it is just averages)

everything["expected_rf"] = ed.predict(model, stats, everything)
everything["expected_baseline"] = ed.baseline_predict(base, everything)
test = everything[is_test]
july = everything[(everything["business_date"] >= pd.Timestamp(ed.TRAIN_END) - pd.Timedelta(days=30)) & ~is_test]

metrics = ed.evaluate(test, test["expected_rf"].to_numpy(), test["expected_baseline"].to_numpy(),
                      stability_frames=(july, july["expected_rf"].to_numpy(), july["expected_baseline"].to_numpy()))
for k, v in metrics.items():
    print(f"{k:32s} {v}")

# COMMAND ----------

# MAGIC %md ## 3 · Track the run in MLflow (parameters, metrics, the model)

# COMMAND ----------

try:
    import mlflow
    import mlflow.sklearn
    user = spark.sql("SELECT current_user()").first()[0]
    mlflow.set_experiment(f"/Users/{user}/applebees_expected_discount")
    with mlflow.start_run(run_name=f"{BRAND} {MODEL_VERSION}") as run:
        mlflow.log_params({**ed.RF_PARAMS, "target": ed.TARGET, "train_end": ed.TRAIN_END,
                           "train_rows": len(train), "test_rows": len(test), "features": ",".join(ed.FEATURES)})
        mlflow.log_metrics({k: v for k, v in metrics.items() if isinstance(v, (int, float))})
        mlflow.set_tag("winner", metrics["winner"])
        mlflow.sklearn.log_model(model, artifact_path="model",
                                 input_example=ed.build_features(test.head(5), stats))
        MLFLOW_RUN = run.info.run_id
    print(f"MLflow run {MLFLOW_RUN}")
except Exception as e:  # MLflow problems must not stop the scores (Free Edition limits)
    MLFLOW_RUN = None
    print(f"MLflow skipped: {type(e).__name__}: {e}")

# COMMAND ----------

# MAGIC %md ## 4 · Scores: every check (signal D6) and every server (given ÷ expected)

# COMMAND ----------

everything["excess_over_expected"] = everything[ed.TARGET] - everything["expected_rf"]
everything["flag_d6_above_expected"] = ed.d6_flags(everything[ed.TARGET], everything["expected_rf"])
everything["split"] = np.where(is_test, "test_aug", "train_period")

check_scores = everything[["brand", "check_key", "location_id", "business_date", "server_employee_id",
                           ed.TARGET, "expected_rf", "expected_baseline", "excess_over_expected",
                           "flag_d6_above_expected", "split"]].rename(columns={ed.TARGET: "actual_discount"})
check_scores = check_scores.assign(model_version=MODEL_VERSION, scored_at=SCORED_AT, mlflow_run_id=MLFLOW_RUN)
(spark.createDataFrame(check_scores).write.mode("overwrite").option("overwriteSchema", "true")
 .saveAsTable("gold_rf_check_scores"))
print(f"D6 above-expected discount: {check_scores['flag_d6_above_expected'].mean():.3%} of checks "
      f"({check_scores['flag_d6_above_expected'].sum():,})")

frames = []
for period, d in [("test_aug", test), ("all_days", everything)]:
    rf = ed.server_scores(d, d["expected_rf"].to_numpy())
    bl = ed.server_scores(d, d["expected_baseline"].to_numpy())
    s = rf.rename(columns={"expected": "expected_rf", "oe": "oe_rf"}).join(
        bl[["expected", "oe"]].rename(columns={"expected": "expected_baseline", "oe": "oe_baseline"}))
    s["rank_rf"] = s["oe_rf"].rank(ascending=False, method="min").astype(int)
    s["rank_baseline"] = s["oe_baseline"].rank(ascending=False, method="min").astype(int)
    frames.append(s.reset_index().assign(period=period))
server_scores = pd.concat(frames).assign(brand=BRAND, model_version=MODEL_VERSION, scored_at=SCORED_AT)
(spark.createDataFrame(server_scores).write.mode("overwrite").option("overwriteSchema", "true")
 .saveAsTable("gold_rf_server_scores"))

evaluation = pd.DataFrame([{"metric": k, "value": str(v)} for k, v in metrics.items()]).assign(
    brand=BRAND, model_version=MODEL_VERSION, scored_at=SCORED_AT, mlflow_run_id=MLFLOW_RUN)
(spark.createDataFrame(evaluation).write.mode("overwrite").option("overwriteSchema", "true")
 .saveAsTable("gold_rf_evaluation"))

# COMMAND ----------

# MAGIC %md ## 5 · Why? SHAP explanations for the checks of the top servers (not all 2.1M checks)

# COMMAND ----------

try:
    import shap
except ImportError:
    import subprocess
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "shap"], check=False)
    try:
        import shap
    except ImportError:
        shap = None

TOP_SERVERS = 50
test = everything[is_test]   # re-slice: picks up the columns added in section 4
top = (server_scores[server_scores["period"] == "test_aug"].nsmallest(TOP_SERVERS, "rank_rf")["server_employee_id"])
focus = test[test["server_employee_id"].isin(top) & (test[ed.TARGET] > 0)]
focus = focus.sort_values("excess_over_expected", ascending=False).head(3000)
X_focus = ed.build_features(focus, stats)

if shap is not None and len(focus):
    explainer = shap.TreeExplainer(model)
    sv = explainer.shap_values(X_focus, check_additivity=False)
    contrib = pd.DataFrame(sv, columns=ed.FEATURES, index=focus.index)

    def top_reasons(row, k=3):
        r = row.sort_values(key=np.abs, ascending=False).head(k)
        return " · ".join(f"{ed.FEATURE_TEXT[f]} ({v:+.2f} $)" for f, v in r.items())

    explanations = focus[["check_key", "server_employee_id", "location_id", "business_date", ed.TARGET,
                          "expected_rf"]].rename(columns={ed.TARGET: "actual_discount"})
    explanations["why_expected"] = contrib.apply(top_reasons, axis=1)
    explanations["model_baseline_usd"] = float(np.ravel(explainer.expected_value)[0])
    importance = pd.DataFrame({"feature": ed.FEATURES, "label": [ed.FEATURE_TEXT[f] for f in ed.FEATURES],
                               "mean_abs_shap_usd": np.abs(sv).mean(axis=0),
                               "forest_importance": model.feature_importances_})
    method = "SHAP (TreeExplainer)"
else:
    explanations = focus[["check_key", "server_employee_id", "location_id", "business_date"]].assign(
        why_expected="SHAP unavailable on this compute")
    importance = pd.DataFrame({"feature": ed.FEATURES, "label": [ed.FEATURE_TEXT[f] for f in ed.FEATURES],
                               "mean_abs_shap_usd": np.nan, "forest_importance": model.feature_importances_})
    method = "forest importance only (shap not installed)"

for name, df in [("gold_rf_explanations", explanations),
                 ("gold_rf_feature_importance", importance.sort_values("forest_importance", ascending=False))]:
    (spark.createDataFrame(df.assign(brand=BRAND, model_version=MODEL_VERSION, scored_at=SCORED_AT))
     .write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(name))
print(f"explanations: {len(explanations):,} checks of the top {TOP_SERVERS} servers · {method}")
display(importance.sort_values("forest_importance", ascending=False))

# COMMAND ----------

# MAGIC %md ## 6 · Decision
# MAGIC The audit queue keeps today's method unless `gold_rf_evaluation.winner = 'rf'`. Either way, D6 is published as a
# MAGIC signal and the forest's server scores are shown next to the red flags, so the BI team sees both.

# COMMAND ----------

print(f"WINNER on August: {metrics['winner'].upper()}  "
      f"(MAE forest {metrics['rf_mae']:.3f} vs today {metrics['baseline_mae']:.3f} $ per check)")
