# Databricks notebook source
# MAGIC %md
# MAGIC # 60 · Watch list — "who is likely to BECOME high-risk in the next 4 weeks?"
# MAGIC
# MAGIC **Hometown Pulse: detect → prioritize → anticipate → act.** This notebook is *anticipate*: a prediction, tested
# MAGIC like one (`src/common/watch_list.py`, unit-tested).
# MAGIC
# MAGIC - **Rows:** one per server × weekly cut-off date. Features use only the 8 weeks **before** the cut-off; the label
# MAGIC   only the 4 weeks **after**. A model scored at a cut-off learns only from rows whose label window had already
# MAGIC   ended (time-based splits; random splits would leak the future).
# MAGIC - **Two labels, two behaviors:** A · red flags (≥ 3× the store's median, ≥ 5 flagged checks) and B · staff
# MAGIC   discount (≥ 2× normal for the same store × weekday × shift, ≥ $50 above). Both are *new*: servers already
# MAGIC   high-risk are on the review list, not the watch list.
# MAGIC - **Splits:** train cut-offs May 25 – Jun 22 · validation Jul 6 (choose the model) · **test Jul 20, used once** ·
# MAGIC   walk-forward over 4 cut-offs · production = the day after the last data.
# MAGIC - **Ladder:** persistence (raw 4-week ratio) → **smoothed-ratio rule (the challenger to beat)** → logistic →
# MAGIC   gradient-boosted trees → Poisson (label A).
# MAGIC - **Decision rule, fixed before the test:** the model replaces the rule only if, on the Jul 20 test, it beats
# MAGIC   the rule on BOTH top-50 precision and PR-AUC. Otherwise the rule scores the watch list, and we say so.
# MAGIC
# MAGIC **Output tables:** `gold_watch_list` (one row per active server, both labels, rank, band, reasons, $),
# MAGIC `gold_watch_evaluation` (every model × split), `gold_watch_importance` (what drives the prediction).
# MAGIC
# MAGIC ⚠️ **A watch list is for coaching and monitoring, never an accusation.** Ranks, not probabilities.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "applebees_prod")      # where mv_check_flags is read
dbutils.widgets.text("out_schema", "")                # where the gold_watch_* tables are written (default: schema)
dbutils.widgets.text("brand", "rmh")
dbutils.widgets.text("src_path", "")
CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
OUT_SCHEMA = dbutils.widgets.get("out_schema") or SCHEMA
BRAND = dbutils.widgets.get("brand")
SRC_PATH = dbutils.widgets.get("src_path")
OUT = f"{CATALOG}.{OUT_SCHEMA}."

import os
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

sys.path.append(SRC_PATH or os.path.abspath(".."))   # src/ folder: makes `common` importable
from common import watch_list as wl  # noqa: E402

SCORED_AT = datetime.now()
print(f"read {CATALOG}.{SCHEMA} · write {OUT}")

# COMMAND ----------

# MAGIC %md ## 1 · Rows: features before each cut-off, labels after it

# COMMAND ----------

spark.sql(f"""CREATE OR REPLACE TEMP VIEW wl_checks AS
              SELECT * FROM {CATALOG}.{SCHEMA}.mv_check_flags WHERE brand = '{BRAND}'""")
first_day, last_day = spark.sql("SELECT min(business_date), max(business_date) FROM wl_checks").first()
PROD_CUTOFF = (last_day + timedelta(days=1)).isoformat()
print(f"data {first_day} → {last_day} · production cut-off {PROD_CUTOFF}")

for c in wl.CUTOFFS:   # every label window must end inside the data
    assert wl.windows(c, first_day)["n1"] <= PROD_CUTOFF, f"cut-off {c}: label window runs past the data"

frames = [spark.sql(wl.rows_sql(c, first_day, source="wl_checks")).toPandas() for c in wl.CUTOFFS + [PROD_CUTOFF]]
rows = wl.prepare(pd.concat(frames, ignore_index=True))
summary = (rows.assign(eligible=rows["n_checks_next"] >= wl.MIN_CHECKS_NEXT)
           .groupby("cutoff").agg(servers=("server_employee_id", "size"), eligible=("eligible", "sum"),
                                  high_a_now=("is_high_a_now", "sum"), new_a=("label_a", "sum"),
                                  high_b_now=("is_high_b_now", "sum"), new_b=("label_b", "sum")))
display(summary.reset_index())

# COMMAND ----------

# MAGIC %md ## 2 · Validation (Jul 6): choose the model, trained only on cut-offs ≤ Jun 8

# COMMAND ----------

def check_no_leak(train_cutoffs, score_cutoff):
    for c in train_cutoffs:
        assert pd.Timestamp(c) + pd.Timedelta(days=wl.HORIZON_DAYS) <= pd.Timestamp(score_cutoff), (c, score_cutoff)


def ladder_scores(key, train, test, kinds, hgb_params, features=wl.FEATURES):
    """Scores of every rung of the ladder on `test`, all models trained on `train`."""
    n_pos = int(train[wl.LABELS[key]["label"]].sum())
    assert n_pos >= 10, f"label {key}: only {n_pos} positives to learn from; check the cut-offs and the data"
    scores ={"persistence": wl.rule_score(test, key, "persistence"), "rule": wl.rule_score(test, key, "rule")}
    fitted = {}
    for kind in kinds:
        m = wl.fit_model(kind, train, key, features, hgb_params if kind == "hgb" else None)
        scores[kind], fitted[kind] = m.score(test), m
    return scores, fitted


KINDS = {"a": ["logit", "hgb", "poisson"], "b": ["logit", "hgb"]}
results, chosen = [], {}
val_train_cuts = wl.training_cutoffs(wl.VALIDATION_CUTOFF)
check_no_leak(val_train_cuts, wl.VALIDATION_CUTOFF)
for key in wl.LABELS:
    train = wl.population(rows, key, val_train_cuts)
    val = wl.population(rows, key, [wl.VALIDATION_CUTOFF])
    y = val[wl.LABELS[key]["label"]]
    # 1) the gradient-boosted trees' settings, by PR-AUC on validation
    grid = [(i, wl.average_precision(y, wl.fit_model("hgb", train, key, params=p).score(val)))
            for i, p in enumerate(wl.HGB_GRID)]
    best_i = max(grid, key=lambda t: np.nan_to_num(t[1], nan=-1))[0]
    hgb_params = wl.HGB_GRID[best_i]
    # 2) the whole ladder on validation; the model with the best PR-AUC goes to the test
    scores, _ = ladder_scores(key, train, val, KINDS[key], hgb_params)
    ev = wl.evaluate(val, key, scores).assign(label=key, split="validation", cutoff=wl.VALIDATION_CUTOFF,
                                               train_rows=len(train))
    best_kind = ev[ev["model"].isin(KINDS[key])].sort_values("pr_auc", ascending=False)["model"].iloc[0]
    chosen[key] = {"kind": best_kind, "hgb_params": hgb_params, "hgb_grid_pr_auc": grid}
    results.append(ev)
    print(f"label {key}: train {len(train):,} rows ({int(train[wl.LABELS[key]['label']].sum())} positives) · "
          f"validation {len(val):,} · hgb settings #{best_i} · chosen: {best_kind}")
    display(ev)

# COMMAND ----------

# MAGIC %md ## 3 · Test (Jul 20, used once): the chosen model vs the smoothed-ratio rule

# COMMAND ----------

test_train_cuts = wl.training_cutoffs(wl.TEST_CUTOFF)
check_no_leak(test_train_cuts, wl.TEST_CUTOFF)
decision = {}
for key in wl.LABELS:
    train = wl.population(rows, key, test_train_cuts)
    test = wl.population(rows, key, [wl.TEST_CUTOFF])
    y = test[wl.LABELS[key]["label"]].to_numpy()
    scores, fitted = ladder_scores(key, train, test, KINDS[key], chosen[key]["hgb_params"])
    ev = wl.evaluate(test, key, scores).assign(label=key, split="test", cutoff=wl.TEST_CUTOFF, train_rows=len(train))
    kind = chosen[key]["kind"]
    ci = wl.bootstrap_difference(y, scores[kind], scores["rule"])
    m_row, r_row = ev.set_index("model").loc[kind], ev.set_index("model").loc["rule"]
    wins = bool(m_row["precision_top50"] > r_row["precision_top50"] and m_row["pr_auc"] > r_row["pr_auc"])
    decision[key] = {"kind": kind, "wins": wins, "ci": ci, "model": m_row, "rule": r_row}
    ev["ci_low"] = ev["model"].map({kind: ci["model"][0], "rule": ci["rule"][0]})
    ev["ci_high"] = ev["model"].map({kind: ci["model"][1], "rule": ci["rule"][1]})
    results.append(ev)
    print(f"label {key} ({wl.LABELS[key]['name']}): {kind} top-50 {m_row['precision_top50']:.0%} vs rule "
          f"{r_row['precision_top50']:.0%} (base {m_row['base_rate']:.1%}) · PR-AUC {m_row['pr_auc']:.3f} vs "
          f"{r_row['pr_auc']:.3f} · difference 95% range {ci['diff'][0]:+.0%} to {ci['diff'][1]:+.0%} → "
          f"{'MODEL WINS' if wins else 'RULE KEEPS THE JOB'}")
    display(ev)

    if key == "a":   # circularity: is label A just "red flags predict red flags"? Refit without any red-flag input
        no_flags = [f for f in wl.FEATURES if f not in wl.RED_FLAG_FEATURES]
        m = wl.fit_model(kind if kind != "poisson" else "hgb", train, key, no_flags, chosen[key]["hgb_params"])
        results.append(wl.evaluate(test, key, {f"{kind}_without_red_flag_inputs": m.score(test)})
                       .assign(label=key, split="circularity", cutoff=wl.TEST_CUTOFF, train_rows=len(train)))

# COMMAND ----------

# MAGIC %md ## 4 · Walk-forward: does it hold on other cut-offs? (each trained only on what was known then)

# COMMAND ----------

for key in wl.LABELS:
    for c in wl.WALK_FORWARD_CUTOFFS:
        cuts = wl.training_cutoffs(c)
        check_no_leak(cuts, c)
        train, test = wl.population(rows, key, cuts), wl.population(rows, key, [c])
        if train[wl.LABELS[key]["label"]].sum() < 10 or test.empty:
            continue
        kind = chosen[key]["kind"]
        m = wl.fit_model(kind, train, key, params=chosen[key]["hgb_params"] if kind == "hgb" else None)
        results.append(wl.evaluate(test, key, {"rule": wl.rule_score(test, key), kind: m.score(test)})
                       .assign(label=key, split="walk_forward", cutoff=c, train_rows=len(train)))
evaluation = pd.concat(results, ignore_index=True)
wf = evaluation[evaluation["split"] == "walk_forward"]
display(wf.pivot_table(index=["label", "cutoff"], columns="model", values="precision_top50").reset_index())

# COMMAND ----------

# MAGIC %md ## 5 · Production: score every active server at the day after the last data

# COMMAND ----------

prod_cuts = wl.training_cutoffs(PROD_CUTOFF)
check_no_leak(prod_cuts, PROD_CUTOFF)
prod = rows[(rows["cutoff"] == pd.Timestamp(PROD_CUTOFF)) & (rows["n_checks_4w"] >= wl.ACTIVE_MIN_CHECKS_4W)].copy()
importances = []
for key, spec in wl.LABELS.items():
    d = decision[key]
    pop = prod[spec["now"]] == 0
    if d["wins"]:
        kind = d["kind"]
        train = wl.population(rows, key, prod_cuts)
        model = wl.fit_model(kind, train, key, params=chosen[key]["hgb_params"] if kind == "hgb" else None)
        score = model.score(prod[pop])
        method = f"model: {kind} (trained on cut-offs {prod_cuts[0]} – {prod_cuts[-1]})"
    else:
        model, kind = None, "rule"
        score = wl.rule_score(prod[pop], key)
        method = "rule: smoothed ratio (the model did not beat it on the Jul 20 test)"
    prod.loc[pop, f"score_{key}"] = score
    prod[f"rank_{key}"] = prod[f"score_{key}"].rank(ascending=False, method="first")
    prod[f"band_{key}"] = wl.bands(prod[f"rank_{key}"].fillna(1e9))
    prod.loc[~pop, f"band_{key}"] = "Already high (review list)"
    prod[f"method_{key}"] = method

    facts = prod.apply(lambda r: wl.fact_reasons(r, key), axis=1)
    prod[f"why_{key}"] = facts
    watched = pop & (prod[f"rank_{key}"] <= wl.TOP_K)
    if model is not None and kind == "hgb" and watched.any():
        try:
            import shap
            sv = shap.TreeExplainer(model.model).shap_values(wl._x(prod[watched], model.features))
            contrib = pd.DataFrame(np.asarray(sv).reshape(int(watched.sum()), -1), columns=model.features,
                                   index=prod.index[watched])
            prod.loc[watched, f"why_{key}"] = [f"{f} · model: {s}" for f, s in
                                                zip(facts[watched], wl.shap_reasons(contrib))]
        except Exception as e:  # SHAP problems must not stop the watch list
            print(f"SHAP skipped for label {key}: {type(e).__name__}: {e}")

    # what drives the chosen model (even when the rule keeps the job): permutation importance on the Jul 20 test,
    # i.e. how much ranking quality is lost when one input is shuffled
    from sklearn.inspection import permutation_importance
    ikind = d["kind"]
    test = wl.population(rows, key, [wl.TEST_CUTOFF])
    test_model = wl.fit_model(ikind, wl.population(rows, key, test_train_cuts), key,
                              params=chosen[key]["hgb_params"] if ikind == "hgb" else None)
    if ikind == "poisson":
        target, scoring = test["flagged_next"] / test["n_checks_next"].clip(lower=1), None
    else:
        target, scoring = test[spec["label"]], "average_precision"
    pi = permutation_importance(test_model.model, wl._x(test, test_model.features), target, scoring=scoring,
                                n_repeats=5, random_state=wl.SEED)
    importances.append(pd.DataFrame({"label": key, "model": ikind, "feature": test_model.features,
                                     "label_text": [wl.FEATURE_TEXT[f] for f in test_model.features],
                                     "importance": pi.importances_mean, "importance_sd": pi.importances_std}))

prod["on_watch"] = (prod["rank_a"] <= wl.TOP_K) | (prod["rank_b"] <= wl.TOP_K)
prod["n_labels"] = (prod["rank_a"] <= wl.TOP_K).astype(int) + (prod["rank_b"] <= wl.TOP_K).astype(int)
prod["watch_reason"] = np.select(
    [prod["n_labels"] == 2, prod["rank_a"] <= wl.TOP_K, prod["rank_b"] <= wl.TOP_K],
    ["Red flags rising + discount above peers", wl.LABELS["a"]["name"], wl.LABELS["b"]["name"]], default=None)
prod["why_watch"] = np.select(
    [prod["n_labels"] == 2, prod["rank_a"] <= wl.TOP_K, prod["rank_b"] <= wl.TOP_K],
    [prod["why_a"] + " | " + prod["why_b"], prod["why_a"], prod["why_b"]], default=None)

MODEL_VERSION = (f"watch-v1 · A {decision['a']['kind'] if decision['a']['wins'] else 'rule'} · "
                 f"B {decision['b']['kind'] if decision['b']['wins'] else 'rule'} · cut-off {PROD_CUTOFF}")
cols = ["cutoff", "server_employee_id", "location_id", "n_checks_8w", "n_checks_4w", "ratio_smooth_8w",
        "ratio_raw_4w", "pts100_trend", "oe_smooth_8w", "oe_raw_4w", "discount_4w", "expected_4w",
        "discount_above_expected_4w", "is_high_a_now", "is_high_b_now",
        "score_a", "rank_a", "band_a", "method_a", "why_a", "score_b", "rank_b", "band_b", "method_b", "why_b",
        "on_watch", "n_labels", "watch_reason", "why_watch"]
watch = prod[cols].assign(brand=BRAND, model_version=MODEL_VERSION, scored_at=SCORED_AT)
watch["cutoff"] = watch["cutoff"].dt.date
print(f"active servers scored: {len(watch):,} · on the watch list: {int(watch['on_watch'].sum())}")

# COMMAND ----------

# MAGIC %md ## 5b · Evidence for the action plan: does a problem CONTINUE if nothing is done?
# MAGIC Measured at the Jul 20 cut-off, out of sample in time (4 weeks before → the 4 weeks after). The action queue
# MAGIC (`src/common/action_queue.py`) multiplies each action's money by these rates to get the money at stake in the
# MAGIC next 4 weeks, then orders the plan by value per hour. Kept as rows of `gold_watch_evaluation`
# MAGIC (split = `action_evidence`): no extra table (Free Edition allows 100 tables per schema).

# COMMAND ----------

s_n, s_cont, s_rate, s_base = spark.sql(wl.store_repeat_sql(wl.TEST_CUTOFF, first_day, source="wl_checks")).first()
num = lambda v: float(v) if v is not None else float("nan")  # noqa: E731  (no high store before: no rate)
store = {"n": int(s_n or 0), "n_continued": int(s_cont or 0), "repeat_rate": num(s_rate), "base_rate": num(s_base)}
srv = wl.server_repeat(rows, wl.TEST_CUTOFF, "a")
periods_4w = ((last_day - first_day).days + 1) / wl.HORIZON_DAYS
evidence = [
    {"model": "REVIEW", "rows": srv["n"], "positives": srv["n_continued"], "repeat_rate": srv["repeat_rate"],
     "base_rate": srv["base_rate"],
     "basis": f"{srv['repeat_rate']:.0%} of servers high-risk in the 4 weeks before {wl.TEST_CUTOFF} were still "
              f"high-risk in the 4 weeks after (base rate {srv['base_rate']:.1%})"},
    {"model": "FIX CONTROL", "rows": int(store["n"]), "positives": int(store["n_continued"]),
     "repeat_rate": float(store["repeat_rate"]), "base_rate": float(store["base_rate"]),
     "basis": f"{float(store['repeat_rate']):.0%} of stores at >= {wl.STORE_RED_RATIO}x the median store before "
              f"{wl.TEST_CUTOFF} were still there in the 4 weeks after (base rate {float(store['base_rate']):.1%})"},
]
for key in wl.LABELS:   # the watch list's own tested hit rate: the method that scores it in production
    d = decision[key]
    used = d["model"] if d["wins"] else d["rule"]
    evidence.append({"model": f"WATCH_{key.upper()}", "rows": int(used["rows"]), "positives": int(used["positives"]),
                     "repeat_rate": float(used["precision_top50"]), "base_rate": float(used["base_rate"]),
                     "basis": f"{float(used['precision_top50']):.0%} of the watch list's top 50 on {wl.TEST_CUTOFF} "
                              f"became high-risk ({wl.LABELS[key]['name'].lower()}; base rate "
                              f"{float(used['base_rate']):.1%})"})
for ev_row in evidence:   # 95% range: a rate from ~15-20 stores is less exact than one from ~100 servers
    if ev_row["model"].startswith("WATCH"):   # hits inside the top 50, not all positives of the population
        k, n = round(ev_row["repeat_rate"] * wl.TOP_K), wl.TOP_K
    else:
        k, n = ev_row["positives"], ev_row["rows"]
    ev_row["ci_low"], ev_row["ci_high"] = wl.wilson_interval(k, n)
    ev_row["basis"] += f" · 95% range {ev_row['ci_low']:.0%}-{ev_row['ci_high']:.0%}"
evidence = pd.DataFrame(evidence).assign(split="action_evidence", cutoff=wl.TEST_CUTOFF, periods_4w=periods_4w)
evaluation = pd.concat([evaluation, evidence], ignore_index=True)
display(evidence[["model", "repeat_rate", "base_rate", "rows", "basis"]])

# COMMAND ----------

# MAGIC %md ## 6 · Write the tables and track the run in MLflow

# COMMAND ----------

def write(df, name):
    (spark.createDataFrame(df).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(OUT + name))


evaluation["selected_model"] = evaluation["label"].map({k: v["kind"] for k, v in decision.items()})
evaluation["model_wins_test"] = evaluation["label"].map({k: v["wins"] for k, v in decision.items()})
evaluation["label_name"] = evaluation["label"].map({k: v["name"] for k, v in wl.LABELS.items()})
for c in ["label", "label_name", "selected_model", "basis"]:   # text columns: real nulls, not NaN, for Spark
    evaluation[c] = evaluation[c].astype(object).where(evaluation[c].notna(), None)
evaluation["model_wins_test"] = evaluation["model_wins_test"].astype(object).where(
    evaluation["model_wins_test"].notna(), None)
write(watch, "gold_watch_list")
write(evaluation.assign(brand=BRAND, model_version=MODEL_VERSION, scored_at=SCORED_AT), "gold_watch_evaluation")
imp = pd.concat(importances, ignore_index=True).sort_values(["label", "importance"], ascending=[True, False])
write(imp.assign(brand=BRAND, model_version=MODEL_VERSION, scored_at=SCORED_AT), "gold_watch_importance")

try:
    import mlflow
    user = spark.sql("SELECT current_user()").first()[0]
    mlflow.set_experiment(f"/Users/{user}/applebees_watch_list")
    with mlflow.start_run(run_name=f"{BRAND} {MODEL_VERSION}"):
        mlflow.log_params({"cutoffs": ",".join(wl.CUTOFFS), "test_cutoff": wl.TEST_CUTOFF, "smooth_k": wl.SMOOTH_K,
                           "label_a": f">= {wl.LABEL_A_RATIO}x store median, >= {wl.LABEL_A_MIN_FLAGGED} flagged",
                           "label_b": f">= {wl.LABEL_B_RATIO}x expected, >= ${wl.LABEL_B_MIN_EXCESS_USD} above",
                           **{f"chosen_{k}": v["kind"] for k, v in chosen.items()}})
        for k, d in decision.items():
            mlflow.log_metrics({f"{k}_test_top50_model": float(d["model"]["precision_top50"]),
                                f"{k}_test_top50_rule": float(d["rule"]["precision_top50"]),
                                f"{k}_test_prauc_model": float(d["model"]["pr_auc"]),
                                f"{k}_test_prauc_rule": float(d["rule"]["pr_auc"])})
            mlflow.set_tag(f"{k}_winner", d["kind"] if d["wins"] else "rule")
except Exception as e:  # MLflow problems must not stop the tables (Free Edition limits)
    print(f"MLflow skipped: {type(e).__name__}: {e}")

# COMMAND ----------

# MAGIC %md ## 7 · Decision

# COMMAND ----------

for key, d in decision.items():
    m, r = d["model"], d["rule"]
    print(f"{wl.LABELS[key]['name']:22s} test Jul 20 · base rate {m['base_rate']:.1%} · rule top-50 "
          f"{r['precision_top50']:.0%} ({r['lift']:.1f}x) · {d['kind']} top-50 {m['precision_top50']:.0%} "
          f"({m['lift']:.1f}x) → {'MODEL' if d['wins'] else 'RULE'} scores the watch list")
display(spark.table(OUT + "gold_watch_list").where("on_watch").orderBy("n_labels", ascending=False).limit(20))
