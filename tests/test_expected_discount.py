"""The expected-discount model on synthetic checks where the 'normal' discount is known."""
import numpy as np
import pandas as pd
import pytest

from common.expected_discount import (FEATURES, TARGET, baseline_fit, baseline_predict, build_features, d6_flags,
                                      daypart, evaluate, fit, predict, server_scores, store_stats,
                                      stratified_sample_sql)


def synthetic(n=6000, seed=0, start="2026-06-01"):
    """Checks whose normal discount depends on things a store x weekday x shift average cannot see: big parties and
    one channel get more (a birthday table, a to-go order fixed after a mistake), plus noise."""
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({
        "check_key": [f"k{i}" for i in range(n)],
        "location_id": rng.integers(1, 6, n),
        "business_date": pd.to_datetime(start) + pd.to_timedelta(rng.integers(0, 30, n), unit="D"),
        "open_hour": rng.integers(10, 24, n),
        "revenue_center_id": rng.integers(1, 3, n),
        "guest_count": rng.integers(1, 6, n),
        "gross_sales": rng.uniform(10, 120, n).round(2),
        "n_item_lines": rng.integers(1, 10, n),
        "n_items_qty": rng.integers(1, 12, n),
        "server_employee_id": rng.integers(100, 140, n),
    })
    df["day_of_week"] = df["business_date"].dt.dayofweek + 1
    normal = 0.02 * df["gross_sales"] * np.where(df["guest_count"] >= 5, 4, 1) + 3.0 * (df["revenue_center_id"] == 2)
    df[TARGET] = np.clip(normal + rng.normal(0, 0.5, n), 0, None)
    return df


def test_daypart_matches_the_pipeline():
    assert list(daypart([5, 14, 15, 17, 21, 3])) == ["LUNCH", "LUNCH", "AFTERNOON", "DINNER", "LATE", "LATE"]


def test_features_never_include_who_or_the_discount():
    banned = {"server_employee_id", "manager_id", TARGET, "total_discount_amt", "check_discount_amt"}
    assert not banned & set(FEATURES)


def test_unseen_store_gets_the_chain_median():
    train = synthetic()
    x = build_features(synthetic(n=10).assign(location_id=999), store_stats(train))
    assert x.notna().all().all()


def test_forest_beats_the_average_rate_when_party_size_and_channel_matter():
    train, test = synthetic(seed=1), synthetic(seed=2, start="2026-08-01")
    model, stats = fit(train)
    m = evaluate(test, predict(model, stats, test), baseline_predict(baseline_fit(train), test))
    assert m["rf_mae"] < m["baseline_mae"]
    assert m["winner"] == "rf"


def test_predictions_are_never_negative():
    train = synthetic(seed=3)
    model, stats = fit(train)
    assert (predict(model, stats, train) >= 0).all()


def test_server_score_shrinks_small_servers_toward_one():
    df = pd.DataFrame({"server_employee_id": [1] * 30 + [2] * 30, TARGET: [1.0] * 30 + [10.0] * 30})
    s = server_scores(df, np.full(60, 1.0), min_checks=30, shrink=25)
    assert s.loc[1, "oe"] == pytest.approx(1.0)
    assert s.loc[2, "oe"] == pytest.approx((300 + 25) / (30 + 25))
    assert len(server_scores(df, np.full(60, 1.0), min_checks=31)) == 0


def test_d6_needs_both_dollars_and_ratio():
    assert list(d6_flags([30, 30, 60, 10], [2, 10, 30, 0])) == [True, False, False, False]


def test_sample_sql_is_stratified_and_reproducible():
    sql = stratified_sample_sql("t", "2026-07-31")
    assert "PARTITION BY location_id, day_of_week, daypart" in sql and "xxhash64(check_key" in sql
    assert "DATE'2026-07-31'" in sql
