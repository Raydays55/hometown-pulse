"""The signal catalog is a business decision: these tests pin down each red flag with a small handmade check.

The rule SQL is the same one the pipeline runs (src/common/signal_rules.py); here it runs in DuckDB on tiny tables.
"""
import re

import pytest

from common.signal_rules import (FAMILIES, SEVERITY_POINTS, SIGNALS, THRESHOLDS_BY_BRAND, catalog_rows,
                                 check_flags_sql, column_name, flagged_sql, severe_expressions, thresholds_for)

duckdb = pytest.importorskip("duckdb")

# A plain, clean check: $40 dinner, paid by card with a $6 tip, 45 minutes, no discounts or voids.
BASE_CHECK = {
    "brand": "rmh", "check_key": "k", "location_id": 1, "check_id": 1, "business_date": "2026-07-02",
    "open_ts": "2026-07-02 19:00:00", "open_hour": 19, "day_of_week": 5, "server_employee_id": 7,
    "revenue_center_id": 1, "gross_sales": 40.0, "net_sales": 40.0, "total_discount_amt": 0.0, "tip_amt": 6.0,
    "payment_amt": 49.2, "paid_cash": False, "duration_min": 45.0, "n_item_lines": 3,
}
BASE_PAYMENT = {"payment_group": "CARD", "tip_amt": 6.0, "amount_ex_tip": 43.2}


def run(check=None, discounts=(), voids=(), payments=(BASE_PAYMENT,), overrides=None):
    """Build the 4 silver tables with one check and return the set of flag ids that fire on it."""
    con = duckdb.connect()
    c = {**BASE_CHECK, **(check or {})}
    con.execute("CREATE TABLE st_checks_cleaned AS SELECT " + ", ".join(
        f"CAST({_lit(v)} AS {_type(k, v)}) AS {k}" for k, v in c.items()))
    con.execute("""CREATE TABLE st_discounts (check_key VARCHAR, discount_category VARCHAR, discount_amt DOUBLE,
                   is_self_approved BOOLEAN, is_round_amount BOOLEAN, discount_name VARCHAR, has_value BOOLEAN)""")
    for d in discounts:
        d = {"discount_category": "MANAGER_COMP", "discount_amt": 5.0, "is_self_approved": False,
             "is_round_amount": False, "discount_name": "MANAGER", "has_value": True, **d}
        con.execute("INSERT INTO st_discounts VALUES ('k', ?, ?, ?, ?, ?, ?)",
                    [d["discount_category"], d["discount_amt"], d["is_self_approved"], d["is_round_amount"],
                     d["discount_name"], d["has_value"]])
    con.execute("CREATE TABLE st_voids (check_key VARCHAR, void_amt DOUBLE, is_self_approved BOOLEAN)")
    for v in voids:
        con.execute("INSERT INTO st_voids VALUES ('k', ?, ?)", [v.get("void_amt", 5.0), v.get("self", False)])
    con.execute("CREATE TABLE st_payments (check_key VARCHAR, payment_group VARCHAR, tip_amt DOUBLE, "
                "amount_ex_tip DOUBLE)")
    for p in payments:
        con.execute("INSERT INTO st_payments VALUES ('k', ?, ?, ?)", [p["payment_group"], p["tip_amt"],
                                                                     p["amount_ex_tip"]])
    con.execute("CREATE TABLE mv_dim_revenue_center (brand VARCHAR, revenue_center_id BIGINT, channel VARCHAR)")
    con.execute("INSERT INTO mv_dim_revenue_center VALUES ('rmh', 1, 'DINE_IN'), ('rmh', 2, 'TO_GO'), "
                "('rmh', 2, 'TO_GO')")   # a repeated id must not double the check
    df = con.execute(flagged_sql("rmh", overrides=overrides)).fetchdf()
    assert len(df) == 1, "one row per check"
    row = df.iloc[0]
    fired = {s["id"] for s in SIGNALS if bool(row[column_name(s)])}
    fired |= {s["id"] + "+" for s in SIGNALS if "severe" in s and bool(row[column_name(s) + "_severe"])}
    return fired


def _lit(v):
    return "'" + v + "'" if isinstance(v, str) else str(v).upper() if isinstance(v, bool) else str(v)


def _type(k, v):
    if k == "business_date":
        return "DATE"
    if k == "open_ts":
        return "TIMESTAMP"
    return {bool: "BOOLEAN", int: "BIGINT", float: "DOUBLE", str: "VARCHAR"}[type(v)]


def test_clean_check_has_no_flags():
    assert run() == set()


def test_d1_heavy_manager_comp():
    assert "D1" in run(discounts=[{"discount_amt": 25.0}], check={"total_discount_amt": 25.0})
    # below $25: not flagged even at 50%+ of a small check
    assert "D1" not in run(discounts=[{"discount_amt": 20.0}], check={"gross_sales": 30.0, "total_discount_amt": 20.0})
    # an employee meal is staff-decided but not a manager comp
    assert "D1" not in run(discounts=[{"discount_amt": 30.0, "discount_category": "EMPLOYEE_MEAL"}])


def test_d2_self_approved_discount():
    assert "D2" in run(discounts=[{"is_self_approved": True}])
    # a $0 line (free add-on) does not count
    assert "D2" not in run(discounts=[{"is_self_approved": True, "has_value": False}])


def test_d3_round_dollar_comp():
    assert "D3" in run(discounts=[{"discount_amt": 10.0, "is_round_amount": True}])
    assert "D3" not in run(discounts=[{"discount_amt": 5.0, "is_round_amount": True}])
    assert "D3" not in run(discounts=[{"discount_amt": 10.0, "is_round_amount": True,
                                       "discount_category": "PROMO_LOYALTY"}])
    assert "D3" not in run(discounts=[{"discount_amt": 10.0, "is_round_amount": True,
                                       "discount_category": "EMPLOYEE_MEAL"}])   # the staff member's own meal


def test_d4_late_night_comp():
    assert "D4" in run(check={"open_hour": 23}, discounts=[{}])
    assert "D4" in run(check={"open_hour": 1}, discounts=[{}])
    assert "D4" not in run(check={"open_hour": 21}, discounts=[{}])
    assert "D4" not in run(check={"open_hour": 23})  # late, but no discount
    assert "D4" not in run(check={"open_hour": 23}, discounts=[{"discount_category": "EMPLOYEE_MEAL"}])  # end-of-shift meal


def test_d5_walkout():
    assert "D5" in run(discounts=[{"discount_name": " walkout ", "discount_category": "SERVICE_RECOVERY"}])
    # the write-off of an unpaid bill is the walkout itself, not a comp: it must not also fire D1 / P3 / D3
    walkout = {"discount_name": "WALKOUT", "discount_category": "SERVICE_RECOVERY", "discount_amt": 40.0,
               "is_round_amount": True}
    assert run(check={"paid_cash": True, "payment_amt": 0.0, "tip_amt": 0.0, "total_discount_amt": 40.0},
               discounts=[walkout], payments=()) == {"D5"}


def test_v1_self_approved_void():
    assert "V1" in run(voids=[{"self": True}])


def test_v2_big_void():
    assert "V2" in run(voids=[{"void_amt": 30.0}])
    assert "V2" not in run(voids=[{"void_amt": 15.0}])                      # under $30
    assert "V2" not in run(voids=[{"void_amt": 35.0}], check={"gross_sales": 100.0})  # under half the check


def test_p1_comp_and_tip():
    assert "P1" in run(discounts=[{"discount_amt": 20.0}])
    assert "P1" not in run(discounts=[{"discount_amt": 20.0}], check={"tip_amt": 0.0})
    # a promotion is not staff-decided: guests on a promo tip normally (this caught a promo week in July)
    assert "P1" not in run(discounts=[{"discount_amt": 20.0, "discount_category": "PROMO_LOYALTY"}])
    # an employee meal tipped to a coworker is courtesy, not a sweetheart deal (52% of P1 before the Dec 5 review)
    assert "P1" not in run(discounts=[{"discount_amt": 20.0, "discount_category": "EMPLOYEE_MEAL"}])
    assert "P1" in run(discounts=[{"discount_amt": 20.0, "discount_category": "SERVICE_RECOVERY"}])


def test_p2_oversized_card_tip():
    assert "P2" in run(payments=[{"payment_group": "CARD", "tip_amt": 25.0, "amount_ex_tip": 43.2}])
    assert "P2" not in run(payments=[{"payment_group": "CARD", "tip_amt": 15.0, "amount_ex_tip": 20.0}])  # < $20
    assert "P2" not in run(payments=[{"payment_group": "CASH", "tip_amt": 25.0, "amount_ex_tip": 43.2}])


def test_p3_cash_heavy_comp():
    assert "P3" in run(check={"paid_cash": True}, discounts=[{"discount_amt": 25.0}])
    assert "P3" not in run(check={"paid_cash": False}, discounts=[{"discount_amt": 25.0}])
    assert "P3" not in run(check={"paid_cash": True}, discounts=[{"discount_amt": 25.0, "discount_category": "EMPLOYEE_MEAL"}])


def test_h1_quick_close_adjusted():
    assert "H1" in run(check={"duration_min": 2.0}, voids=[{"void_amt": 5.0}])
    assert "H1" not in run(check={"duration_min": 2.0})  # fast but clean (bar, to-go)
    assert "H1" not in run(check={"duration_min": 2.0}, voids=[{"void_amt": 0.6}])  # a $0.60 void is not worth an audit
    assert "H1" not in run(check={"duration_min": 2.0, "revenue_center_id": 2}, voids=[{"void_amt": 5.0}])  # to-go
    assert "H1" not in run(check={"duration_min": 2.0}, discounts=[{"discount_category": "EMPLOYEE_MEAL"}])


def test_h2_open_over_6h():
    assert "H2" in run(check={"duration_min": 400.0})
    # a staff member's own meal check, opened at the start of the shift, is not a reused check
    assert "H2" not in run(check={"duration_min": 400.0}, discounts=[{"discount_category": "EMPLOYEE_MEAL"}])
    assert "H2" in run(check={"duration_min": 400.0}, discounts=[{"discount_category": "EMPLOYEE_MEAL"}, {}])


def test_h3_paid_no_items():
    assert "H3" in run(check={"n_item_lines": 0})


def test_severe_levels():
    assert run(discounts=[{"discount_amt": 30.0}]) >= {"D1"} and "D1+" not in run(discounts=[{"discount_amt": 30.0}])
    assert "D1+" in run(discounts=[{"discount_amt": 40.0}], check={"gross_sales": 60.0})
    assert "V2+" in run(voids=[{"void_amt": 50.0}], check={"gross_sales": 60.0})
    assert "H2+" in run(check={"duration_min": 500.0})
    assert "H2+" not in run(check={"duration_min": 400.0})
    # a severe level always implies the flag itself
    assert {"P2", "P2+"} <= run(payments=[{"payment_group": "CARD", "tip_amt": 35.0, "amount_ex_tip": 43.2}])


def test_overrides_change_a_threshold():
    """Sensitivity analysis re-runs the same rules with other thresholds."""
    assert "D1" not in run(discounts=[{"discount_amt": 25.0}], overrides={"heavy_comp_min_usd": 40})


def test_catalog_is_complete_and_consistent():
    ids = [s["id"] for s in SIGNALS]
    assert len(ids) == len(set(ids)) == 13
    assert {s["family"] for s in SIGNALS} == set(FAMILIES)
    assert {s["severity"] for s in SIGNALS} <= set(SEVERITY_POINTS)
    used = set().union(*(re.findall(r"{(\w+)}", s["rule"]) for s in SIGNALS)) | {"walkout_names"}
    used |= {v for s in SIGNALS for v in s.get("severe", {}).values()}
    assert all(k in s["rule"] for s in SIGNALS for k in s.get("severe", {})), "severe replaces a threshold in the rule"
    for brand, t in THRESHOLDS_BY_BRAND.items():
        assert used == set(t), f"{brand}: every threshold is used and every placeholder has a value"
    rows = catalog_rows("rmh")
    assert all("{" not in r["rule"] for r in rows)
    assert len(rows) == 14 and {r["source"] for r in rows} == {"rule", "model"}  # 13 rules + the forest's D6


def test_unknown_brand_fails_loudly():
    with pytest.raises(ValueError):
        thresholds_for("nope")


def test_full_sql_names_every_flag():
    sql = check_flags_sql("rmh", prefix="workspace.x.")
    assert all(column_name(s) in sql for s in SIGNALS)
    assert all(col in sql for col, _ in severe_expressions("rmh"))
    assert "workspace.x.st_discounts" in sql


# ---- Manager-servers: their own self-approvals are a store control gap, not their personal tier ----------------------
def _server_flags(checks, approvals):
    """Run server_flags_sql in DuckDB on handmade check flags. checks: (server, d2, v1, d1) per check;
    approvals: (approver, employee) discount lines."""
    from common.signal_rules import _top_flags, server_flags_sql
    con = duckdb.connect()
    con.execute("CREATE MACRO try_divide(a, b) AS a / b")
    con.execute("CREATE MACRO percentile_approx(x, q) AS quantile_cont(x, q)")
    cols = ", ".join(f"{column_name(s)} BOOLEAN" for s in SIGNALS)
    con.execute(f"""CREATE TABLE mv_check_flags (brand VARCHAR, server_employee_id BIGINT, location_id BIGINT,
                    business_date DATE, n_flags INT, n_severe INT, flag_points INT, money_questioned DOUBLE,
                    gross_sales DOUBLE, {cols})""")
    points = {s["id"]: SEVERITY_POINTS[s["severity"]] for s in SIGNALS}
    for server, d2, v1, d1 in checks:
        fired = {"D2": d2, "V1": v1, "D1": d1}
        values = [bool(fired.get(s["id"], False)) for s in SIGNALS]
        n = sum(values)
        pts = sum(points[k] for k, v in fired.items() if v)
        con.execute(f"INSERT INTO mv_check_flags VALUES ('rmh', ?, 1, DATE '2026-07-02', ?, 0, ?, 5.0, 40.0, "
                    f"{', '.join('?' for _ in SIGNALS)})", [server, n, pts, *values])
    con.execute("CREATE TABLE st_discounts (manager_id BIGINT, employee_id BIGINT, has_value BOOLEAN)")
    con.execute("CREATE TABLE st_voids (manager_id BIGINT, employee_id BIGINT)")
    for approver, employee in approvals:
        con.execute("INSERT INTO st_discounts VALUES (?, ?, TRUE)", [approver, employee])
    sql = server_flags_sql().replace(_top_flags().replace("n_", "r.n_"), "NULL")
    df = con.execute(sql).fetchdf().set_index("server_employee_id")
    return df


def _store(manager_checks):
    """Store 1: 10 regular servers with 60 clean checks and 1 comp each, plus server 99 with `manager_checks`."""
    checks = [(sid, False, False, i == 0) for sid in range(1, 11) for i in range(60)]
    return checks + manager_checks


def test_manager_server_self_approvals_leave_their_tier():
    mine = [(99, True, False, False)] * 30 + [(99, False, False, False)] * 30
    df = _server_flags(_store(mine), approvals=[(99, 1)] * 25)          # approves 25 lines for others
    assert bool(df.loc[99, "is_manager_server"])
    assert df.loc[99, "flag_tier"] == "GREEN"
    assert df.loc[99, "n_d2"] == 0 and df.loc[99, "self_approval_checks"] == 30


def test_regular_server_self_approvals_still_count():
    mine = [(99, True, False, False)] * 30 + [(99, False, False, False)] * 30
    df = _server_flags(_store(mine), approvals=[(99, 1)] * 5)           # below the threshold: a regular server
    assert not bool(df.loc[99, "is_manager_server"])
    assert df.loc[99, "flag_tier"] == "RED"
    assert df.loc[99, "n_d2"] == 30


def test_manager_server_other_flags_still_count():
    mine = [(99, True, False, True)] * 30 + [(99, False, False, False)] * 30   # self-approved AND a heavy comp
    df = _server_flags(_store(mine), approvals=[(99, 1)] * 25)
    assert df.loc[99, "flag_tier"] == "RED"                              # the comps are still theirs
    assert df.loc[99, "n_d1"] == 30 and df.loc[99, "n_d2"] == 0


def test_approving_your_own_line_is_not_approving_others():
    mine = [(99, True, False, False)] * 30 + [(99, False, False, False)] * 30
    df = _server_flags(_store(mine), approvals=[(99, 99)] * 50)
    assert df.loc[99, "approvals_for_others"] == 0 and df.loc[99, "flag_tier"] == "RED"
