"""Risk scoring must (1) rank an obvious outlier at the top, (2) explain it in plain English, (3) be deterministic,
and (4) compare servers with peers in their own store."""
import numpy as np
import pandas as pd

from common.risk import FEATURES, UNUSUAL_COMBINATION, robust_z, score_employees


def make_servers(n_locations=10, per_location=30, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for loc in range(n_locations):
        for i in range(per_location):
            row = {"employee_id": loc * 1000 + i, "primary_location_id": loc, "n_checks": 300}
            for f in FEATURES:
                if f.endswith("_oe"):
                    row[f] = rng.normal(1.0, 0.1)
                else:
                    row[f] = abs(rng.normal(0.05, 0.02))
            row["self_approved_rate"] = 0.0
            rows.append(row)
    return pd.DataFrame(rows)


def test_obvious_void_outlier_is_ranked_first_with_a_readable_reason():
    df = make_servers()
    target = df.index[5]
    df.loc[target, ["void_oe", "void_count_oe"]] = [4.0, 5.0]
    scored, meta = score_employees(df)
    top = scored.sort_values("risk_rank").iloc[0]
    assert top["employee_id"] == df.loc[target, "employee_id"]
    assert top["risk_level"] == "HIGH"
    assert "void" in top["reasons"].lower()
    assert "for their shifts" in top["reasons"]
    assert set(top["reason_codes"]) & {"void_oe", "void_count_oe"}


def test_scores_are_deterministic_and_ranks_are_complete():
    df = make_servers()
    a, _ = score_employees(df)
    b, _ = score_employees(df)
    assert (a["risk_rank"].values == b["risk_rank"].values).all()
    assert sorted(a["risk_rank"]) == list(range(1, len(df) + 1))
    assert set(a["risk_level"]) <= {"HIGH", "MEDIUM", "LOW"}


def test_normal_servers_get_the_isolation_forest_fallback_reason():
    scored, _ = score_employees(make_servers())
    assert (scored["reasons"].str.len() > 0).all()
    assert (scored["reasons"] == UNUSUAL_COMBINATION[0].upper() + UNUSUAL_COMBINATION[1:]).any()


def test_robust_z_compares_with_peers_in_the_same_store():
    # Store A has naturally high values; a server who is normal for store A must not look extreme.
    df = pd.DataFrame({
        "primary_location_id": ["A"] * 10 + ["B"] * 10,
        "x": [10, 11, 9, 10, 12, 10, 11, 9, 10, 11] + [1, 1.1, 0.9, 1, 1.2, 1, 1.1, 0.9, 1, 1.1],
    })
    z = robust_z(df, ["x"])["z_x"]
    assert abs(z.iloc[0]) < 2     # 10 in store A is normal
    assert abs(z.iloc[10]) < 2    # 1 in store B is normal


def test_behavior_profiles_have_names():
    scored, meta = score_employees(make_servers())
    assert scored["behavior_profile"].notna().all()
    assert len(meta["cluster_names"]) == meta["best_k"]
