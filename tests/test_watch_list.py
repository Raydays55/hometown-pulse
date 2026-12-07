"""The watch list is a prediction: these tests pin down the leakage guard, the windows, the labels and the metrics.

The SQL is the same one the job runs (src/common/watch_list.py); here it runs in DuckDB on a tiny mv_check_flags.
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from common import watch_list as wl
from common.signal_rules import SEVERITY_POINTS, SIGNALS, column_name

duckdb = pytest.importorskip("duckdb")

CUTOFF = "2026-06-22"
DATA_START = "2026-04-28"
FLAG_COLS = [column_name(s) for s in SIGNALS]
POINTS = {column_name(s): SEVERITY_POINTS[s["severity"]] for s in SIGNALS}
D2 = column_name(next(s for s in SIGNALS if s["id"] == "D2"))   # HIGH, 3 points
D3 = column_name(next(s for s in SIGNALS if s["id"] == "D3"))   # LOW, 1 point


def check(server, day, flags=(), store=1, gross=40.0, discount=2.0, hour=19):
    d = date.fromisoformat(day)
    row = {"server_employee_id": server, "location_id": store, "business_date": d,
           "day_of_week": d.isoweekday() % 7 + 1, "open_hour": hour, "gross_sales": gross,
           "staff_discount_amt": discount, "n_flags": len(flags), "n_severe": 0,
           "flag_points": sum(POINTS[f] for f in flags)}
    row.update({c: c in flags for c in FLAG_COLS})
    return row


def days(start, n):
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i % 21)).isoformat() for i in range(n)]


def server_checks(server, hist_flags=2, next_flags=2, next_flag=D3, n=40, store=1, next_discount=2.0):
    """n checks in the history (Jun 1-21) and n in the next window (Jun 22 - Jul 12); the first few flagged."""
    rows = [check(server, d, (D3,) if i < hist_flags else (), store) for i, d in enumerate(days("2026-06-01", n))]
    rows += [check(server, d, (next_flag,) if i < next_flags else (), store, discount=next_discount)
             for i, d in enumerate(days("2026-06-22", n))]
    return rows


def run(rows, cutoff=CUTOFF):
    con = duckdb.connect()
    df = pd.DataFrame(rows)
    con.register("mv_check_flags", df)
    out = con.execute(wl.rows_sql(cutoff, DATA_START)).fetchdf()
    return out.set_index("server_employee_id")


def store_with(*extra):
    """Five ordinary servers (2 low flags in each window: 5 points per 100 checks) plus the given rows."""
    rows = []
    for sid in range(10, 15):
        rows += server_checks(sid)
    for r in extra:
        rows += r
    return rows


# ---- leakage guard -------------------------------------------------------------------------------------------------
def test_training_cutoffs_never_overlap_the_scored_window():
    assert wl.training_cutoffs(wl.TEST_CUTOFF)[-1] == "2026-06-22"
    assert wl.training_cutoffs(wl.VALIDATION_CUTOFF)[-1] == "2026-06-08"
    for s in wl.WALK_FORWARD_CUTOFFS + [wl.TEST_CUTOFF, "2026-08-21"]:
        for c in wl.training_cutoffs(s):
            assert date.fromisoformat(c) + timedelta(days=wl.HORIZON_DAYS) <= date.fromisoformat(s)


def test_every_cutoff_label_window_ends_inside_the_data():
    last_day = date(2026, 8, 20)
    for c in wl.CUTOFFS:
        assert date.fromisoformat(wl.windows(c, DATA_START)["n1"]) <= last_day + timedelta(days=1)


def test_history_window_is_capped_by_the_data_start():
    w = wl.windows("2026-05-25", DATA_START)
    assert w["h0"] == DATA_START and w["r0"] == "2026-04-28"


# ---- windows and labels --------------------------------------------------------------------------------------------
def test_new_high_risk_server_gets_label_a_and_is_not_high_now():
    out = run(store_with(server_checks(1, hist_flags=2, next_flags=10, next_flag=D2)))
    assert out.loc[1, "label_a"] == 1 and out.loc[1, "is_high_a_now"] == 0
    assert out.loc[10, "label_a"] == 0 and out.loc[10, "is_high_a_now"] == 0


def test_already_high_server_is_marked_high_now():
    rows = store_with([check(2, d, (D2,) if i < 10 else ()) for i, d in enumerate(days("2026-06-01", 40))]
                      + [check(2, d) for d in days("2026-06-22", 40)])
    out = run(rows)
    assert out.loc[2, "is_high_a_now"] == 1 and out.loc[2, "label_a"] == 0


def test_the_cutoff_day_belongs_to_the_future_not_the_history():
    # 30 checks before the cut-off; flags only ON the cut-off day: no flag may reach the features
    rows = store_with([check(3, d) for d in days("2026-06-01", 30)]
                      + [check(3, CUTOFF, (D2,)) for _ in range(10)] + [check(3, d) for d in days("2026-06-23", 30)])
    out = run(rows)
    assert out.loc[3, "pts100_8w"] == 0 and out.loc[3, "n_checks_8w"] == 30
    assert out.loc[3, "flagged_next"] == 10


def test_checks_after_the_label_window_are_ignored():
    rows = store_with(server_checks(4, next_flags=0), [check(4, "2026-07-20", (D2,)) for _ in range(20)])
    out = run(rows)
    assert out.loc[4, "flagged_next"] == 0 and out.loc[4, "label_a"] == 0


def test_servers_without_enough_history_are_left_out():
    rows = store_with([check(5, d) for d in days("2026-06-01", wl.MIN_CHECKS_HISTORY - 1)])
    assert 5 not in run(rows).index


def test_label_b_discount_far_above_the_same_shifts():
    out = run(store_with(server_checks(6, next_discount=10.0)))   # $10 vs ~$2 normal on 40 checks: +$320
    assert out.loc[6, "label_b"] == 1 and out.loc[6, "is_high_b_now"] == 0
    assert out.loc[10, "label_b"] == 0


# ---- smoothing -----------------------------------------------------------------------------------------------------
def test_smoothing_pulls_a_small_sample_toward_the_store():
    out = run(store_with(server_checks(7, hist_flags=10)))      # 10 of 40 checks flagged: 25 points per 100
    raw = out.loc[7, "pts100_8w"] / out.loc[7, "store_med_8w"]
    assert out.loc[7, "ratio_smooth_8w"] < raw
    prior = out.loc[7, "store_med_8w"]
    expected = (100 * (10 + wl.SMOOTH_K * prior / 100) / (40 + wl.SMOOTH_K)) / prior
    assert out.loc[7, "ratio_smooth_8w"] == pytest.approx(expected)
    assert out.loc[10, "ratio_smooth_8w"] == pytest.approx(1.0)


# ---- metrics -------------------------------------------------------------------------------------------------------
def test_precision_at_k_and_ties():
    y = np.array([1, 0, 1, 0, 0])
    assert wl.precision_at_k(y, [5, 4, 3, 2, 1], k=2) == 0.5
    assert wl.precision_at_k(y, [1, 1, 1, 1, 1], k=1) == 1.0   # ties keep row order: deterministic
    assert wl.precision_at_k(y, [5, 4, 3, 2, 1], k=10) == 0.4   # k larger than the rows


def test_evaluate_counts_jumpers():
    df = pd.DataFrame({"label_a": [1, 1, 0, 0], "ratio_smooth_8w": [3.0, 1.0, 2.0, 0.5]})
    ev = wl.evaluate(df, "a", {"rule": df["ratio_smooth_8w"]}, k=2)
    assert ev.loc[0, "jumpers"] == 1 and ev.loc[0, "jumpers_in_top"] == 0
    assert ev.loc[0, "precision_top2"] == 0.5 and ev.loc[0, "base_rate"] == 0.5


def test_bands_are_ranks_not_probabilities():
    assert list(wl.bands([1, 25, 26, 50, 51])) == ["High", "High", "Medium", "Medium", None]


@pytest.mark.parametrize("kind", ["logit", "hgb", "poisson"])
def test_models_fit_and_rank(kind):
    rng = np.random.default_rng(0)
    n = 600
    df = pd.DataFrame({f: rng.normal(size=n) for f in wl.FEATURES})
    df["label_a"] = (df["ratio_smooth_8w"] + rng.normal(scale=0.5, size=n) > 1.5).astype(int)
    df["n_checks_next"] = 50
    df["flagged_next"] = (df["label_a"] * 8 + rng.poisson(1, n))
    s = wl.fit_model(kind, df, "a").score(df)
    assert len(s) == n and wl.average_precision(df["label_a"], s) > df["label_a"].mean()


# ---- evidence for the action plan ----------------------------------------------------------------------------------
def test_store_repeat_counts_stores_that_stay_high():
    """4 stores; store 1 high before and after, store 2 high before only, stores 3-4 normal throughout."""
    rows = []
    for store, (before_flags, after_flags) in {1: (10, 10), 2: (10, 0), 3: (1, 1), 4: (1, 1)}.items():
        rows += [check(100 + store, d, (D2,) if i < before_flags else (), store)
                 for i, d in enumerate(days("2026-05-25", 40))]                     # 4 weeks before Jun 22
        rows += [check(100 + store, d, (D2,) if i < after_flags else (), store)
                 for i, d in enumerate(days("2026-06-22", 40))]                     # 4 weeks after
    con = duckdb.connect()
    con.register("mv_check_flags", pd.DataFrame(rows))
    n, n_cont, repeat, base = con.execute(wl.store_repeat_sql(CUTOFF, DATA_START)).fetchone()
    assert (n, n_cont) == (2, 1) and repeat == pytest.approx(0.5) and base == pytest.approx(0.0)


def test_server_repeat_measures_high_now_still_high_next():
    df = pd.DataFrame({"cutoff": pd.to_datetime([CUTOFF] * 5 + ["2026-07-06"]),
                       "n_checks_next": [50, 50, 50, 50, 10, 50],
                       "is_high_a_now": [1, 1, 0, 0, 1, 1], "label_a": [1, 0, 1, 0, 1, 1]})
    r = wl.server_repeat(df, CUTOFF, "a")
    assert r["n"] == 2 and r["repeat_rate"] == 0.5 and r["base_rate"] == 0.5   # the server with 10 checks is left out


def test_wilson_interval_is_wide_for_small_samples():
    lo, hi = wl.wilson_interval(13, 15)
    assert 0.6 < lo < 0.65 and 0.95 < hi < 0.97          # 87% from 15 stores: roughly 62-96%
    lo2, hi2 = wl.wilson_interval(22, 85)
    assert 0.17 < lo2 < 0.19 and 0.35 < hi2 < 0.37       # 26% from 85 servers: roughly 18-36%
    assert hi2 < lo                                       # the two ranges do not overlap
    assert np.isnan(wl.wilson_interval(0, 0)[0])
