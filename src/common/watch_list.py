"""Watch list: which servers are likely to BECOME high-risk in the next 4 weeks (Hometown Pulse: "anticipate").

The review list (review_priority.py) answers "who do we review now?". The watch list answers "who should a store
manager keep an eye on before it becomes a review?". It is a prediction, so it is tested like one:

- **Time-based splits only.** Every row is a (server, cut-off date). Features use only the 8 weeks BEFORE the cut-off;
  the label uses only the 4 weeks AFTER it. A model scored at cut-off C is trained only on rows whose label window
  ended on or before C (`training_cutoffs`), so the future never leaks into training. Random or month-mixed splits
  would leak it.
- **Two labels, two behaviors** (measured Dec 5: they catch different servers):
  A · red flags  : flag points per 100 checks >= 3x the store's median AND >= 5 flagged checks (the RED tier rule).
  B · discount   : staff discount >= 2x what is normal for the same store x weekday x shift, and >= $50 above it.
  Both are NEW: a server who is already high-risk in the 4 weeks before the cut-off is already on the review list,
  so they are left out of that label's population.
- **Challenger.** The model must beat a simple, honest rule (the smoothed ratio, ranked) on top-50 precision on a
  cut-off it never saw (Jul 20). If it does not, the rule scores the watch list and we say so.
- **Smoothed ratios.** A server with 40 checks and 2 flags is not "5x the store": ratios are shrunk toward the store
  median with k = 150 checks of prior weight (empirical Bayes), which made the rule 2.4x more precise (Dec 5).

Source: mv_check_flags only (per-check rules: no future data). mv_server_flags, mv_employee_features and the forest's
scores are computed over the whole period, so they are never used here. Known small leak: the flag thresholds were
tuned on the dev week (Jul 2-8). Employees by ID only; is_minor is never a feature.

The SQL is ANSI (runs in Databricks and in DuckDB for the tests); the modelling is pure pandas / scikit-learn.
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd

from common.signal_rules import FAMILIES, SEVERITY_POINTS, SIGNALS, TIER_MIN_FLAGGED, TIER_RED_RATIO, column_name

SEED = 42

# ---- Windows and cut-offs ------------------------------------------------------------------------------------------
HISTORY_DAYS = 56        # features: up to 8 weeks before the cut-off (fewer for the earliest cut-offs)
RECENT_DAYS = 28         # "now": the last 4 weeks before the cut-off
HORIZON_DAYS = 28        # label: the 4 weeks after the cut-off

# Weekly cut-offs (Mondays). Train May 25 - Jun 22 · validate Jul 6 · test Jul 20 (used once) · production = the day
# after the last data. Each cut-off's label window [C, C + 28) ends inside the data (last day Aug 20).
CUTOFFS = ["2026-05-25", "2026-06-01", "2026-06-08", "2026-06-15", "2026-06-22", "2026-06-29",
           "2026-07-06", "2026-07-13", "2026-07-20"]
VALIDATION_CUTOFF = "2026-07-06"
TEST_CUTOFF = "2026-07-20"
WALK_FORWARD_CUTOFFS = ["2026-06-22", "2026-07-06", "2026-07-13", "2026-07-20"]

# ---- Populations and labels ----------------------------------------------------------------------------------------
MIN_CHECKS_HISTORY = 30  # enough history to say anything
MIN_CHECKS_NEXT = 30     # still working in the next 4 weeks (uses the future: we predict "if they keep working")
ACTIVE_MIN_CHECKS_4W = 10  # production: only servers still working (10+ checks in the last 4 weeks) are watched
PEER_MIN_CHECKS = 20     # servers with fewer checks in a 4-week window do not set the store's median
SMOOTH_K = 150           # prior weight, in checks, of the store median (empirical Bayes)
LABEL_A_RATIO = TIER_RED_RATIO           # 3x the store median ...
LABEL_A_MIN_FLAGGED = TIER_MIN_FLAGGED   # ... and at least 5 flagged checks: the RED tier rule
LABEL_B_RATIO = 2.0                      # staff discount >= 2x expected for the same store x weekday x shift ...
LABEL_B_MIN_EXCESS_USD = 50              # ... and at least $50 above it
JUMPER_RATIO = 1.5       # a positive who started below 1.5x the store: a "jumper" (not just persistence)

TOP_K = 50               # the watch list holds the top 50 of each label
BAND_HIGH = 25           # rank 1-25 = High, 26-50 = Medium (ranks, never "probabilities": they are not calibrated)
N_BOOTSTRAP = 1000

LABELS = {
    "a": {"label": "label_a", "now": "is_high_a_now", "name": "Red flags rising",
          "persistence": "ratio_raw_4w", "rule": "ratio_smooth_8w"},
    "b": {"label": "label_b", "now": "is_high_b_now", "name": "Discount above peers",
          "persistence": "oe_raw_4w", "rule": "oe_smooth_8w"},
}

FEATURES = ["ratio_smooth_8w", "ratio_raw_4w", "pts100_8w", "pts100_4w", "pts100_trend",
            "oe_smooth_8w", "oe_raw_4w", "pts100_discounts", "pts100_voids", "pts100_payments_tips",
            "pts100_check_handling", "n_checks_8w", "n_checks_4w", "flagged_share_8w", "severe_share_8w",
            "late_share", "weekend_share", "n_locations_8w", "days_worked_4w", "tenure_days",
            "store_ratio_chain", "store_med_8w"]
RED_FLAG_FEATURES = ["ratio_smooth_8w", "ratio_raw_4w", "pts100_8w", "pts100_4w", "pts100_trend", "pts100_discounts",
                     "pts100_voids", "pts100_payments_tips", "pts100_check_handling", "flagged_share_8w",
                     "severe_share_8w", "store_med_8w"]
MONOTONE_UP = {"a": ["ratio_smooth_8w", "ratio_raw_4w"], "b": ["oe_smooth_8w", "oe_raw_4w"]}

FEATURE_TEXT = {  # plain words for the reasons shown to a store manager
    "ratio_smooth_8w": "red flags vs store peers (8 weeks)", "ratio_raw_4w": "red flags vs store peers (4 weeks)",
    "pts100_8w": "red-flag points per 100 checks (8 weeks)", "pts100_4w": "red-flag points per 100 checks (4 weeks)",
    "pts100_trend": "red flags rising week over week", "oe_smooth_8w": "staff discount vs normal (8 weeks)",
    "oe_raw_4w": "staff discount vs normal (4 weeks)", "pts100_discounts": "discount red flags",
    "pts100_voids": "void red flags", "pts100_payments_tips": "payment and tip red flags",
    "pts100_check_handling": "check-handling red flags", "n_checks_8w": "number of checks (8 weeks)",
    "n_checks_4w": "number of checks (4 weeks)", "flagged_share_8w": "share of checks flagged",
    "severe_share_8w": "share of checks with a severe flag", "late_share": "late-night share of checks",
    "weekend_share": "weekend share of checks", "n_locations_8w": "stores worked", "days_worked_4w": "days worked",
    "tenure_days": "time since first check", "store_ratio_chain": "the store's own red-flag level",
    "store_med_8w": "the store's usual red-flag level",
}

LOGIT_PARAMS = {"C": 0.5, "class_weight": "balanced", "max_iter": 2000}
HGB_GRID = [  # small grid, chosen on the validation cut-off by PR-AUC (steadier than top-50 precision)
    {"learning_rate": 0.05, "max_iter": 200, "max_leaf_nodes": 15, "min_samples_leaf": 40, "l2_regularization": 1.0},
    {"learning_rate": 0.05, "max_iter": 300, "max_leaf_nodes": 7, "min_samples_leaf": 80, "l2_regularization": 1.0},
    {"learning_rate": 0.03, "max_iter": 400, "max_leaf_nodes": 31, "min_samples_leaf": 60, "l2_regularization": 3.0},
]
POISSON_PARAMS = {"loss": "poisson", "learning_rate": 0.05, "max_iter": 300, "max_leaf_nodes": 15,
                  "min_samples_leaf": 60, "l2_regularization": 1.0}


# ---- Dates ---------------------------------------------------------------------------------------------------------
def _d(x):
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def windows(cutoff, data_start):
    """The 4 windows of a cut-off as ISO dates, all half-open [start, end):
    history [h0, C) · recent [r0, C) · prior [h0, r0) · next [C, n1)."""
    c = _d(cutoff)
    h0 = max(c - timedelta(days=HISTORY_DAYS), _d(data_start))
    r0 = max(c - timedelta(days=RECENT_DAYS), _d(data_start))
    n1 = c + timedelta(days=HORIZON_DAYS)
    return {"h0": h0.isoformat(), "r0": r0.isoformat(), "c": c.isoformat(), "n1": n1.isoformat()}


def training_cutoffs(score_cutoff, cutoffs=CUTOFFS):
    """Cut-offs whose label window [C, C + 28) has fully ended by score_cutoff: the only rows a model scored at
    score_cutoff may learn from. This is the leakage guard."""
    s = _d(score_cutoff)
    return [c for c in cutoffs if _d(c) + timedelta(days=HORIZON_DAYS) <= s]


# ---- SQL: one row per server for one cut-off -----------------------------------------------------------------------
def _family_points_sql(family):
    return " + ".join(f"CASE WHEN {column_name(s)} THEN {SEVERITY_POINTS[s['severity']]} ELSE 0 END"
                      for s in SIGNALS if s["family"] == family)


def rows_sql(cutoff, data_start, prefix="", source="mv_check_flags"):
    """Features (history before the cut-off) + labels (4 weeks after) for every server with enough history.
    Production cut-off: the label columns are 0 and n_checks_next = 0 (no future yet)."""
    w = windows(cutoff, data_start)
    fam = ",\n         ".join(f"{_family_points_sql(f)} AS pts_{f.lower()}" for f in FAMILIES)
    fam_sum = ",\n    ".join(f"sum(in_h * pts_{f.lower()}) AS pts_{f.lower()}_h" for f in FAMILIES)
    fam_out = ",\n  ".join(f"100.0 * s.pts_{f.lower()}_h / s.n_h AS pts100_{f.lower()}" for f in FAMILIES)
    k = SMOOTH_K

    def med(win):
        return f"""med_{win} AS (
  SELECT store_{win} AS location_id, median(100.0 * pts_{win} / n_{win}) AS med
  FROM srv WHERE n_{win} >= {PEER_MIN_CHECKS} GROUP BY store_{win}
)"""

    def high_a(win, m):
        return (f"CASE WHEN s.n_{win} > 0 AND s.flagged_{win} >= {LABEL_A_MIN_FLAGGED} AND 100.0 * s.pts_{win} / s.n_{win}"
                f" >= {LABEL_A_RATIO} * coalesce(nullif({m}.med, 0), 1e9) THEN 1 ELSE 0 END")

    def high_b(win):
        return (f"CASE WHEN s.n_{win} > 0 AND s.disc_{win} >= {LABEL_B_RATIO} * s.exp_{win} "
                f"AND s.disc_{win} - s.exp_{win} >= {LABEL_B_MIN_EXCESS_USD} THEN 1 ELSE 0 END")

    return f"""
WITH base AS (
  SELECT server_employee_id AS server_id, location_id, business_date, day_of_week, open_hour,
         gross_sales, staff_discount_amt, n_flags, n_severe, flag_points,
         {fam},
         CASE WHEN open_hour BETWEEN 5 AND 14 THEN 'LUNCH' WHEN open_hour BETWEEN 15 AND 16 THEN 'AFTERNOON'
              WHEN open_hour BETWEEN 17 AND 20 THEN 'DINNER' ELSE 'LATE' END AS daypart,
         CASE WHEN open_hour >= 22 OR open_hour < 4 THEN 1 ELSE 0 END AS is_late,
         CASE WHEN day_of_week IN (1, 6, 7) THEN 1 ELSE 0 END AS is_weekend,
         CASE WHEN n_flags >= 1 THEN 1 ELSE 0 END AS is_flagged,
         CASE WHEN n_severe >= 1 THEN 1 ELSE 0 END AS is_severe,
         CASE WHEN business_date >= DATE '{w['h0']}' AND business_date < DATE '{w['c']}' THEN 1 ELSE 0 END AS in_h,
         CASE WHEN business_date >= DATE '{w['r0']}' AND business_date < DATE '{w['c']}' THEN 1 ELSE 0 END AS in_r,
         CASE WHEN business_date >= DATE '{w['h0']}' AND business_date < DATE '{w['r0']}' THEN 1 ELSE 0 END AS in_p,
         CASE WHEN business_date >= DATE '{w['c']}' AND business_date < DATE '{w['n1']}' THEN 1 ELSE 0 END AS in_n
  FROM {prefix}{source}
  WHERE server_employee_id IS NOT NULL
    AND business_date >= DATE '{w['h0']}' AND business_date < DATE '{w['n1']}'
),
cells AS (   -- normal staff-discount rate of each store x weekday x shift, separately in each window
  SELECT location_id, day_of_week, daypart,
         sum(in_h * staff_discount_amt) / nullif(sum(in_h * gross_sales), 0) AS rate_h,
         sum(in_r * staff_discount_amt) / nullif(sum(in_r * gross_sales), 0) AS rate_r,
         sum(in_n * staff_discount_amt) / nullif(sum(in_n * gross_sales), 0) AS rate_n
  FROM base GROUP BY location_id, day_of_week, daypart
),
chk AS (
  SELECT b.*, b.gross_sales * coalesce(c.rate_h, 0) AS exp_h_chk, b.gross_sales * coalesce(c.rate_r, 0) AS exp_r_chk,
         b.gross_sales * coalesce(c.rate_n, 0) AS exp_n_chk
  FROM base b JOIN cells c ON b.location_id = c.location_id AND b.day_of_week = c.day_of_week
                          AND b.daypart = c.daypart
),
srv AS (
  SELECT server_id,
    mode(CASE WHEN in_h = 1 THEN location_id END) AS store_h,
    mode(CASE WHEN in_r = 1 THEN location_id END) AS store_r,
    mode(CASE WHEN in_n = 1 THEN location_id END) AS store_n,
    sum(in_h) AS n_h, sum(in_r) AS n_r, sum(in_p) AS n_p, sum(in_n) AS n_n,
    sum(in_h * is_flagged) AS flagged_h, sum(in_r * is_flagged) AS flagged_r, sum(in_n * is_flagged) AS flagged_n,
    sum(in_h * is_severe) AS severe_h,
    sum(in_h * flag_points) AS pts_h, sum(in_r * flag_points) AS pts_r, sum(in_p * flag_points) AS pts_p,
    sum(in_n * flag_points) AS pts_n,
    {fam_sum},
    sum(in_h * staff_discount_amt) AS disc_h, sum(in_r * staff_discount_amt) AS disc_r,
    sum(in_n * staff_discount_amt) AS disc_n,
    sum(in_h * exp_h_chk) AS exp_h, sum(in_r * exp_r_chk) AS exp_r, sum(in_n * exp_n_chk) AS exp_n,
    sum(in_h * is_late) AS late_h, sum(in_h * is_weekend) AS weekend_h,
    count(DISTINCT CASE WHEN in_h = 1 THEN location_id END) AS n_locations_h,
    count(DISTINCT CASE WHEN in_r = 1 THEN business_date END) AS days_r
  FROM chk GROUP BY server_id
),
{med('h')},
{med('r')},
{med('n')},
chain AS (SELECT median(100.0 * pts_h / n_h) AS med FROM srv WHERE n_h >= {PEER_MIN_CHECKS}),
store_rate AS (
  SELECT location_id, 100.0 * sum(in_h * flag_points) / nullif(sum(in_h), 0) AS rate
  FROM chk GROUP BY location_id
),
chain_store AS (SELECT median(rate) AS med FROM store_rate WHERE rate IS NOT NULL),
first_seen AS (
  SELECT server_employee_id AS server_id, min(business_date) AS first_date
  FROM {prefix}{source} WHERE server_employee_id IS NOT NULL AND business_date < DATE '{w['c']}'
  GROUP BY server_employee_id
),
prior AS (   -- the smoothing prior: the store's median, or the chain's when the store's is 0 / unknown
  SELECT s.server_id, coalesce(nullif(mh.med, 0), ch.med) AS p
  FROM srv s LEFT JOIN med_h mh ON mh.location_id = s.store_h CROSS JOIN chain ch
)
SELECT DATE '{w['c']}' AS cutoff, s.server_id AS server_employee_id, s.store_h AS location_id,
  s.n_h AS n_checks_8w, s.n_r AS n_checks_4w, s.n_n AS n_checks_next,
  s.flagged_h AS flagged_8w, s.severe_h AS severe_8w,
  1.0 * s.flagged_h / s.n_h AS flagged_share_8w, 1.0 * s.severe_h / s.n_h AS severe_share_8w,
  100.0 * s.pts_h / s.n_h AS pts100_8w,
  100.0 * s.pts_r / nullif(s.n_r, 0) AS pts100_4w,
  100.0 * s.pts_r / nullif(s.n_r, 0) - 100.0 * s.pts_p / nullif(s.n_p, 0) AS pts100_trend,
  mh.med AS store_med_8w, mr.med AS store_med_4w,
  (100.0 * s.pts_r / nullif(s.n_r, 0)) / nullif(mr.med, 0) AS ratio_raw_4w,
  (100.0 * (s.pts_h + {k} * pr.p / 100.0) / (s.n_h + {k})) / nullif(pr.p, 0) AS ratio_smooth_8w,
  {fam_out},
  s.disc_r / nullif(s.exp_r, 0) AS oe_raw_4w,
  (s.disc_h * s.n_h + {k} * s.exp_h) / nullif(s.exp_h * (s.n_h + {k}), 0) AS oe_smooth_8w,
  s.disc_r AS discount_4w, s.exp_r AS expected_4w,
  CASE WHEN s.disc_r > s.exp_r THEN s.disc_r - s.exp_r ELSE 0 END AS discount_above_expected_4w,
  1.0 * s.late_h / s.n_h AS late_share, 1.0 * s.weekend_h / s.n_h AS weekend_share,
  s.n_locations_h AS n_locations_8w, s.days_r AS days_worked_4w, f.first_date,
  sr.rate / nullif(cs.med, 0) AS store_ratio_chain,
  {high_a('r', 'mr')} AS is_high_a_now,
  {high_b('r')} AS is_high_b_now,
  {high_a('n', 'mn')} AS label_a,
  {high_b('n')} AS label_b,
  s.flagged_n AS flagged_next, s.pts_n AS points_next
FROM srv s
LEFT JOIN med_h mh ON mh.location_id = s.store_h
LEFT JOIN med_r mr ON mr.location_id = s.store_r
LEFT JOIN med_n mn ON mn.location_id = s.store_n
LEFT JOIN prior pr ON pr.server_id = s.server_id
LEFT JOIN store_rate sr ON sr.location_id = s.store_h
CROSS JOIN chain_store cs
LEFT JOIN first_seen f ON f.server_id = s.server_id
WHERE s.n_h >= {MIN_CHECKS_HISTORY}
"""


# ---- Evidence for the action plan: does a problem CONTINUE? (measured out of sample in time) -----------------------
STORE_RED_RATIO = 1.5    # a store is "high" when its red-flag points per 100 checks >= 1.5x the median store (as in
                         # mv_store_flags' RED tier), measured separately in each 4-week window


def store_repeat_sql(cutoff, data_start, prefix="", source="mv_check_flags"):
    """One row: of the stores that were high in the 4 weeks before the cut-off, how many were still high in the 4
    weeks after (repeat_rate), against stores that were not high before (base_rate)."""
    w = windows(cutoff, data_start)
    before = f"business_date >= DATE '{w['r0']}' AND business_date < DATE '{w['c']}'"
    after = f"business_date >= DATE '{w['c']}' AND business_date < DATE '{w['n1']}'"
    return f"""
WITH s AS (
  SELECT location_id,
         100.0 * sum(CASE WHEN {before} THEN flag_points ELSE 0 END)
               / nullif(sum(CASE WHEN {before} THEN 1 ELSE 0 END), 0) AS rate_before,
         100.0 * sum(CASE WHEN {after} THEN flag_points ELSE 0 END)
               / nullif(sum(CASE WHEN {after} THEN 1 ELSE 0 END), 0) AS rate_after
  FROM {prefix}{source}
  WHERE business_date >= DATE '{w['r0']}' AND business_date < DATE '{w['n1']}'
  GROUP BY location_id
),
m AS (SELECT median(rate_before) AS med_before, median(rate_after) AS med_after FROM s),
f AS (
  SELECT CASE WHEN s.rate_before >= {STORE_RED_RATIO} * m.med_before THEN 1 ELSE 0 END AS high_before,
         CASE WHEN s.rate_after >= {STORE_RED_RATIO} * m.med_after THEN 1 ELSE 0 END AS high_after
  FROM s CROSS JOIN m
  WHERE s.rate_before IS NOT NULL AND s.rate_after IS NOT NULL
)
SELECT sum(high_before) AS n,
       sum(high_before * high_after) AS n_continued,
       1.0 * sum(high_before * high_after) / nullif(sum(high_before), 0) AS repeat_rate,
       1.0 * sum((1 - high_before) * high_after) / nullif(sum(1 - high_before), 0) AS base_rate
FROM f
"""


def wilson_interval(k, n, z=1.96):
    """95% range for a share k / n (Wilson score interval: honest for small n, never outside 0-1)."""
    if not n:
        return float("nan"), float("nan")
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return float(centre - half), float(centre + half)


def server_repeat(df, cutoff, key):
    """Of the servers high-risk in the 4 weeks before the cut-off (and still working after), the share still
    high-risk in the 4 weeks after; base_rate = the same share among servers who were not high-risk."""
    spec = LABELS[key]
    d = df[(df["cutoff"] == pd.Timestamp(cutoff)) & (df["n_checks_next"] >= MIN_CHECKS_NEXT)]
    high = d[spec["now"]] == 1
    return {"n": int(high.sum()), "n_continued": int(d.loc[high, spec["label"]].sum()),
            "repeat_rate": float(d.loc[high, spec["label"]].mean()) if high.any() else float("nan"),
            "base_rate": float(d.loc[~high, spec["label"]].mean()) if (~high).any() else float("nan")}


# ---- Modelling (pandas / scikit-learn) -----------------------------------------------------------------------------
def prepare(rows):
    """Types + tenure (days from the server's first check in the data to the cut-off; capped by the data start)."""
    df = rows.copy()
    df["cutoff"] = pd.to_datetime(df["cutoff"])
    df["first_date"] = pd.to_datetime(df["first_date"])
    df["tenure_days"] = (df["cutoff"] - df["first_date"]).dt.days
    for c in FEATURES:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    for c in ["label_a", "label_b", "is_high_a_now", "is_high_b_now", "flagged_next", "n_checks_next"]:
        df[c] = pd.to_numeric(df[c]).fillna(0).astype(int)
    return df


def population(df, key, cutoffs, with_label=True):
    """Rows a label is learned / measured on: the given cut-offs, not already high-risk now, and (when a label is
    needed) still working in the next 4 weeks."""
    spec = LABELS[key]
    cut = pd.to_datetime(pd.Series(cutoffs))
    m = df["cutoff"].isin(cut) & (df[spec["now"]] == 0)
    if with_label:
        m &= df["n_checks_next"] >= MIN_CHECKS_NEXT
    return df[m]


def _x(df, features):
    return df[features].replace([np.inf, -np.inf], np.nan)


def fit_model(kind, train, key, features=FEATURES, params=None):
    """kind: logit | hgb | poisson. Returns a fitted object with .score(df) -> higher = more likely."""
    from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import FunctionTransformer, StandardScaler

    y = train[LABELS[key]["label"]].to_numpy()
    X = _x(train, features)
    if kind == "logit":
        # signed log1p: ratios and counts are heavily skewed
        model = make_pipeline(SimpleImputer(strategy="median"),
                              FunctionTransformer(lambda a: np.sign(a) * np.log1p(np.abs(a))),
                              StandardScaler(), LogisticRegression(**LOGIT_PARAMS))
        model.fit(X, y)
    elif kind == "hgb":
        mono = [1 if f in MONOTONE_UP[key] else 0 for f in features]
        model = HistGradientBoostingClassifier(**(params or HGB_GRID[0]), class_weight="balanced",
                                               monotonic_cst=mono, early_stopping=False, random_state=SEED)
        model.fit(X, y)
    elif kind == "poisson":
        # predicts the flagged-check RATE of the next 4 weeks (Poisson, weighted by checks): ranks by expected volume
        rate = train["flagged_next"] / train["n_checks_next"].clip(lower=1)
        model = HistGradientBoostingRegressor(**POISSON_PARAMS, random_state=SEED)
        model.fit(X, rate, sample_weight=train["n_checks_next"].clip(lower=1))
    else:
        raise ValueError(kind)
    return _Scorer(kind, model, features)


class _Scorer:
    def __init__(self, kind, model, features):
        self.kind, self.model, self.features = kind, model, features

    def score(self, df):
        X = _x(df, self.features)
        if self.kind == "poisson":
            return self.model.predict(X)
        return self.model.predict_proba(X)[:, 1]


def rule_score(df, key, which="rule"):
    """The baselines: rank by a ratio (missing = lowest)."""
    return df[LABELS[key][which]].replace([np.inf, -np.inf], np.nan).fillna(-1).to_numpy()


def top_k_hits(y, score, k=TOP_K):
    """Positives among the k highest scores (ties broken by row order, deterministically)."""
    order = np.argsort(-np.asarray(score, dtype=float), kind="stable")[:k]
    return int(np.asarray(y)[order].sum())


def precision_at_k(y, score, k=TOP_K):
    k = min(k, len(y))
    return top_k_hits(y, score, k) / k if k else float("nan")


def average_precision(y, score):
    from sklearn.metrics import average_precision_score
    y = np.asarray(y)
    return float(average_precision_score(y, score)) if 0 < y.sum() < len(y) else float("nan")


def bootstrap_difference(y, score_model, score_rule, k=TOP_K, n=N_BOOTSTRAP, seed=SEED):
    """Resample servers with replacement; top-k precision of the model minus the rule's on the same resample.
    Returns (2.5%, 97.5%) of the difference and of each precision."""
    rng = np.random.default_rng(seed)
    y, a, b = np.asarray(y), np.asarray(score_model, dtype=float), np.asarray(score_rule, dtype=float)
    pa, pb = np.empty(n), np.empty(n)
    for i in range(n):
        idx = rng.integers(0, len(y), len(y))
        pa[i], pb[i] = precision_at_k(y[idx], a[idx], k), precision_at_k(y[idx], b[idx], k)
    q = lambda v: (float(np.quantile(v, 0.025)), float(np.quantile(v, 0.975)))  # noqa: E731
    return {"diff": q(pa - pb), "model": q(pa), "rule": q(pb)}


def evaluate(df, key, scores, k=TOP_K):
    """Every scorer on one population: top-k precision, lift over the base rate, PR-AUC, jumpers caught."""
    y = df[LABELS[key]["label"]].to_numpy()
    base_rate = float(y.mean()) if len(y) else float("nan")
    jumper = (df[LABELS[key]["rule"]].fillna(0) < JUMPER_RATIO).to_numpy() & (y == 1)
    out = []
    for name, s in scores.items():
        s = np.asarray(s, dtype=float)
        top = np.argsort(-s, kind="stable")[:k]
        p = precision_at_k(y, s, k)
        out.append({"model": name, "rows": len(y), "positives": int(y.sum()), "base_rate": base_rate,
                    f"precision_top{k}": p, "lift": p / base_rate if base_rate else float("nan"),
                    "pr_auc": average_precision(y, s),
                    "jumpers": int(jumper.sum()), "jumpers_in_top": int(jumper[top].sum())})
    return pd.DataFrame(out)


def bands(rank):
    """Rank -> High (1-25) / Medium (26-50) / None. Ranks, not probabilities: the scores are not calibrated."""
    r = pd.Series(rank)
    return np.select([r <= BAND_HIGH, r <= TOP_K], ["High", "Medium"], default=None)


def fact_reasons(row, key):
    """Plain-word reasons from the server's own numbers (used for the rule, and next to SHAP for a model)."""
    parts = []
    if key == "a":
        if pd.notna(row.get("ratio_smooth_8w")):
            parts.append(f"red flags {row['ratio_smooth_8w']:.1f}x store peers (8 weeks, smoothed)")
        if pd.notna(row.get("pts100_trend")) and row["pts100_trend"] > 0:
            parts.append(f"rising: +{row['pts100_trend']:.1f} points per 100 checks vs the 4 weeks before")
    else:
        if pd.notna(row.get("oe_smooth_8w")):
            parts.append(f"staff discount {row['oe_smooth_8w']:.1f}x normal for their shifts (8 weeks, smoothed)")
        if row.get("discount_above_expected_4w", 0) > 0:
            parts.append(f"${row['discount_above_expected_4w']:,.0f} above normal in the last 4 weeks")
    return " · ".join(parts)


def shap_reasons(contrib, k=3):
    """contrib: DataFrame of SHAP values (rows x features). Top k features pushing the score UP, in plain words."""
    out = []
    for _, r in contrib.iterrows():
        up = r[r > 0].sort_values(ascending=False).head(k)
        out.append(" · ".join(FEATURE_TEXT.get(f, f) for f in up.index))
    return out
