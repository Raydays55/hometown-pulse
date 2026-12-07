"""Expected-discount model: a Random Forest that learns the NORMAL staff discount for a check from its situation only.

The question: for this check, how much staff-decided discount (manager comps, service recovery, employee meals) is
normal, given its store, weekday, hour, channel, party size and size of the bill? A server is then judged on what they
gave versus what the model expected for those same checks (observed ÷ expected), so a busy Friday-night server is not
penalized for their schedule.

Rules (decided Nov 19, Phase 3 deck):
- Context only. The model never sees who the server or manager was, nor anything computed from the discount itself.
- Train on Apr 28 – Jul 31 (a stratified sample), test on Aug 1 – 20 (every check), so the test is truly unseen.
- Challenger: it replaces today's method (the store × weekday × daypart average rate) only if it wins on August.
- Its check-level output is signal D6 of the catalog: a discount far above the model's expectation.

Pure pandas / scikit-learn (no Spark): the notebook 40_expected_discount.py reads and writes the tables.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

TARGET = "staff_discount_amt"     # a setting: a void model later = "void_amt"
TRAIN_END = "2026-07-31"          # train on everything up to this day; test on what comes after
SEED = 42

# Stratified training sample: store x weekday x daypart, so rare situations (a quiet late Monday) are still learned.
SAMPLE_TARGET_ROWS = 400_000
SAMPLE_MIN_PER_STRATUM = 30

RF_PARAMS = {"n_estimators": 200, "max_depth": 14, "min_samples_leaf": 40, "max_features": 0.6,
             "n_jobs": -1, "random_state": SEED}
TARGET_CLIP_QUANTILE = 0.999      # training only: a handful of $500 comps must not drive every split

# D6 "above-expected discount": at least $25 more than expected AND at least 3x the expectation.
D6_MIN_EXCESS_USD = 25
D6_MIN_RATIO = 3.0

# Server score = (given + k) / (expected + k): the $k "prior" shrinks servers with few checks toward 1.0.
SHRINK_USD = 25
MIN_CHECKS = 30

# US holidays inside the data window (restaurant demand changes on these days).
HOLIDAYS = ["2026-05-10", "2026-05-25", "2026-06-19", "2026-06-21", "2026-07-03", "2026-07-04"]

FEATURES = ["store_discount_rate", "store_avg_check", "store_checks_per_day", "day_of_week", "open_hour",
            "daypart_code", "revenue_center_id", "guest_count", "gross_sales", "n_item_lines", "n_items_qty",
            "is_holiday"]
FEATURE_TEXT = {  # plain words for the SHAP explanations
    "store_discount_rate": "the store's usual discount level", "store_avg_check": "the store's usual check size",
    "store_checks_per_day": "how busy the store is", "day_of_week": "the weekday", "open_hour": "the hour",
    "daypart_code": "the shift", "revenue_center_id": "the channel (dine-in, to-go…)", "guest_count": "party size",
    "gross_sales": "the size of the bill", "n_item_lines": "number of items", "n_items_qty": "item quantity",
    "is_holiday": "a holiday",
}
DAYPARTS = {"LUNCH": 0, "AFTERNOON": 1, "DINNER": 2, "LATE": 3}


def daypart(hour):
    """Same dayparts as mv_check_context: LUNCH 5-14 · AFTERNOON 15-16 · DINNER 17-20 · LATE 21-4."""
    h = pd.Series(hour)
    return np.select([h.between(5, 14), h.between(15, 16), h.between(17, 20)], ["LUNCH", "AFTERNOON", "DINNER"],
                     default="LATE")


def stratified_sample_sql(source, until, target_rows=SAMPLE_TARGET_ROWS, min_per_stratum=SAMPLE_MIN_PER_STRATUM,
                          seed=SEED):
    """Spark SQL for the training sample: in every store x weekday x daypart group, keep the group's proportional
    share of target_rows, but never fewer than min_per_stratum rows (or the whole group if it is smaller). The order
    inside a group is a hash of the check key, so the sample is random but reproducible."""
    dp = ("CASE WHEN open_hour BETWEEN 5 AND 14 THEN 'LUNCH' WHEN open_hour BETWEEN 15 AND 16 THEN 'AFTERNOON' "
          "WHEN open_hour BETWEEN 17 AND 20 THEN 'DINNER' ELSE 'LATE' END")
    return f"""
WITH base AS (SELECT *, {dp} AS daypart FROM {source} WHERE business_date <= DATE'{until}'),
ranked AS (
  SELECT *, row_number() OVER (PARTITION BY location_id, day_of_week, daypart ORDER BY xxhash64(check_key, {seed})) AS rk,
         count(*) OVER (PARTITION BY location_id, day_of_week, daypart) AS n_stratum,
         count(*) OVER () AS n_all
  FROM base
)
SELECT * FROM ranked
WHERE rk <= greatest({min_per_stratum}, ceil(n_stratum * {target_rows} / n_all))
"""


def store_stats(train):
    """Store-level context learned on the TRAINING period only (applied unchanged to August)."""
    days = train.groupby("location_id")["business_date"].nunique()
    g = train.groupby("location_id")
    stats = pd.DataFrame({
        "store_discount_rate": g[TARGET].sum() / g["gross_sales"].sum().replace(0, np.nan),
        "store_avg_check": g["gross_sales"].mean(),
        "store_checks_per_day": g.size() / days,
    }).fillna(0.0)
    return stats


def build_features(df, stats):
    """The model's inputs. Stores unseen in training get the chain median (a new store is treated as typical)."""
    x = df.copy()
    x = x.join(stats, on="location_id")
    for c in stats.columns:
        x[c] = x[c].fillna(stats[c].median())
    x["daypart_code"] = pd.Series(daypart(x["open_hour"]), index=x.index).map(DAYPARTS)
    x["is_holiday"] = pd.to_datetime(x["business_date"]).dt.strftime("%Y-%m-%d").isin(HOLIDAYS).astype(int)
    for c in ["revenue_center_id", "guest_count", "n_items_qty", "n_item_lines", "day_of_week", "open_hour"]:
        x[c] = pd.to_numeric(x[c], errors="coerce").fillna(0)
    return x[FEATURES].astype(float)


def fit(train):
    """Train the forest. Returns (model, store_stats)."""
    stats = store_stats(train)
    y = train[TARGET].clip(upper=train[TARGET].quantile(TARGET_CLIP_QUANTILE))
    model = RandomForestRegressor(**RF_PARAMS).fit(build_features(train, stats), y)
    return model, stats


def predict(model, stats, df):
    return np.clip(model.predict(build_features(df, stats)), 0, None)


def baseline_fit(train):
    """Today's method: the store x weekday x daypart average discount RATE (falls back to the store, then the chain)."""
    t = train.assign(daypart=daypart(train["open_hour"]))
    def rate(keys):
        g = t.groupby(keys)
        return (g[TARGET].sum() / g["gross_sales"].sum().replace(0, np.nan)).rename("rate")
    return {"cell": rate(["location_id", "day_of_week", "daypart"]), "store": rate(["location_id"]),
            "chain": float(t[TARGET].sum() / t["gross_sales"].sum())}


def baseline_predict(base, df):
    d = df.assign(daypart=daypart(df["open_hour"]))
    r = d.join(base["cell"], on=["location_id", "day_of_week", "daypart"])["rate"]
    r = r.fillna(d.join(base["store"], on="location_id")["rate"]).fillna(base["chain"])
    return (r * d["gross_sales"]).to_numpy()


def server_scores(df, expected, actual_col=TARGET, min_checks=MIN_CHECKS, shrink=SHRINK_USD):
    """Per server: given vs expected on the same checks, shrunk toward 1.0 for servers with little money at stake."""
    d = df.assign(expected=expected)
    g = d.groupby("server_employee_id").agg(n_checks=(actual_col, "size"), given=(actual_col, "sum"),
                                            expected=("expected", "sum"))
    g = g[g["n_checks"] >= min_checks]
    g["oe"] = (g["given"] + shrink) / (g["expected"] + shrink)
    return g


def d6_flags(actual, expected):
    """Signal D6: a discount far above what is normal for that check's situation."""
    actual, expected = np.asarray(actual), np.asarray(expected)
    return (actual - expected >= D6_MIN_EXCESS_USD) & (actual >= D6_MIN_RATIO * np.maximum(expected, 0.01))


def evaluate(test, pred_rf, pred_base, stability_frames=None):
    """Challenger metrics on the unseen test period. stability_frames = (july_df, july_rf, july_base) adds how stable
    each method's server ranking is from July to August (Spearman correlation of server O/E)."""
    y = test[TARGET].to_numpy()
    out = {}
    for name, p in [("rf", pred_rf), ("baseline", pred_base)]:
        err = p - y
        out[f"{name}_mae"] = float(np.mean(np.abs(err)))
        out[f"{name}_rmse"] = float(np.sqrt(np.mean(err ** 2)))
        out[f"{name}_mae_on_discounted"] = float(np.mean(np.abs(err[y > 0]))) if (y > 0).any() else float("nan")
    if stability_frames is not None:
        jul, jul_rf, jul_base = stability_frames
        for name, p_aug, p_jul in [("rf", pred_rf, jul_rf), ("baseline", pred_base, jul_base)]:
            a = server_scores(test, p_aug)["oe"]
            j = server_scores(jul, p_jul)["oe"]
            both = pd.concat([j.rename("jul"), a.rename("aug")], axis=1, join="inner")
            out[f"{name}_rank_stability"] = float(both["jul"].rank().corr(both["aug"].rank()))
            out[f"{name}_servers_compared"] = int(len(both))
    out["winner"] = "rf" if out["rf_mae"] < out["baseline_mae"] and out["rf_rmse"] <= out["baseline_rmse"] else "baseline"
    return out
