"""The action queue: REVIEW (2+ methods), FIX CONTROL (RED stores), WATCH (watch list, not already in review), and the
prescriptive plan: expected money in the next 4 weeks, value per hour, plan order, cumulative hours."""
import pytest

from common.action_queue import EFFORT_HOURS, action_queue_select, action_queue_view_sql
from common.signal_rules import SIGNALS, column_name

duckdb = pytest.importorskip("duckdb")

PERIODS = 4.0
RATES = {"REVIEW": 0.25, "FIX CONTROL": 0.9, "WATCH_A": 0.3, "WATCH_B": 0.2}


def build():
    con = duckdb.connect()
    con.execute("""CREATE TABLE gold_review_priority (server_employee_id BIGINT, location_id BIGINT,
                   location_name VARCHAR, priority VARCHAR, flagged_by VARCHAR, n_methods INT,
                   money_questioned_flagged DOUBLE)""")
    con.execute("""INSERT INTO gold_review_priority VALUES
                   (1, 10, 'Store A', 'P1 · all three agree', 'Red flags · Audit queue · Random Forest', 3, 900),
                   (2, 10, 'Store A', 'P2 · two methods', 'Red flags · Random Forest', 2, 400),
                   (3, 20, 'Store B', 'P3 · one method', 'Audit queue', 1, 100)""")
    con.execute("""CREATE TABLE mv_store_control_scorecard (brand VARCHAR, location_id BIGINT, location_name VARCHAR,
                   overall_status VARCHAR, top_issues VARCHAR, n_red_flags INT)""")
    con.execute("""INSERT INTO mv_store_control_scorecard VALUES
                   ('rmh', 10, 'Store A', 'RED', 'self-approved voids at 39.2x the chain (red)', 2),
                   ('rmh', 20, 'Store B', 'AMBER', 'manager comps at 1.3x the chain (amber)', 0),
                   ('rmh', 30, 'Store C', 'RED', 'voided value at 1.9x the chain (red)', 1),
                   ('rmh', 40, 'Store D', 'RED', 'approvals concentrated in one manager at 1.9x the chain (red)', 1)""")
    con.execute("CREATE TABLE mv_store_flags (brand VARCHAR, location_id BIGINT, money_questioned_flagged DOUBLE)")
    con.execute("INSERT INTO mv_store_flags VALUES ('rmh', 10, 5000), ('rmh', 20, 800), ('rmh', 30, 200)")
    flags = [column_name(x) for x in SIGNALS]
    con.execute("CREATE TABLE mv_check_flags (brand VARCHAR, location_id BIGINT, server_employee_id BIGINT, "
                "business_date DATE, n_flags INT, money_questioned DOUBLE, "
                + ", ".join(f"{f} BOOLEAN" for f in flags) + ")")

    def chk(store, server, day, money, *ids):
        on = {column_name(x) for x in SIGNALS if x["id"] in ids}
        con.execute(f"INSERT INTO mv_check_flags VALUES ('rmh', ?, ?, ?, ?, ?, {', '.join('?' for _ in flags)})",
                    [store, server, day, len(ids), money] + [f in on for f in flags])
    chk(10, 1, "2026-08-01", 900, "V1")    # Store A, a server under REVIEW: excluded from the fix
    chk(10, 9, "2026-08-02", 300, "V1")    # self-approved void: the gap the reason names -> counted
    chk(10, 9, "2026-08-03", 50, "H2")     # open over 6 h: not named in Store A's reason -> not counted
    chk(30, 8, "2026-08-04", 200, "V2")    # Store C, voided value -> counted
    chk(40, 7, "2026-08-05", 999, "D2")    # Store D's only gap has no check-level flag -> $0, "not priced"
    chk(20, 3, "2026-08-10", 120, "P1")    # watch server 3: flagged, last 4 weeks
    chk(20, 4, "2026-08-20", 30, "D1")     # watch server 4: flagged, last 4 weeks (last day of data)
    chk(20, 4, "2026-06-01", 500, "D1")    # ... and long before: outside the 4 weeks
    con.execute("""CREATE TABLE gold_watch_list (server_employee_id BIGINT, location_id BIGINT, watch_reason VARCHAR,
                   why_watch VARCHAR, discount_above_expected_4w DOUBLE, n_labels INT, on_watch BOOLEAN,
                   rank_a DOUBLE, rank_b DOUBLE)""")
    con.execute("""INSERT INTO gold_watch_list VALUES
                   (2, 10, 'Red flags rising', 'x', 50, 1, true, 3, NULL),
                   (3, 20, 'Discount above peers', 'y', 120, 1, true, NULL, 7),
                   (4, 20, 'Red flags rising + discount above peers', 'z', 30, 2, true, 10, 20),
                   (5, 20, 'Red flags rising', 'w', 10, 1, false, NULL, NULL)""")
    con.execute("CREATE TABLE mv_dim_location (location_id BIGINT, location_name VARCHAR)")
    con.execute("INSERT INTO mv_dim_location VALUES (10, 'Store A'), (20, 'Store B'), (30, 'Store C')")
    con.execute("""CREATE TABLE gold_watch_evaluation (split VARCHAR, model VARCHAR, repeat_rate DOUBLE, basis VARCHAR,
                   periods_4w DOUBLE)""")
    con.execute("INSERT INTO gold_watch_evaluation VALUES ('test', 'rule', NULL, NULL, NULL)")   # other rows ignored
    for k, r in RATES.items():
        con.execute("INSERT INTO gold_watch_evaluation VALUES ('action_evidence', ?, ?, ?, ?)",
                    [k, r, f"basis {k}", PERIODS])
    rows = con.execute(action_queue_select()).fetchall()
    cols = [d[0] for d in con.description]
    return [dict(zip(cols, r)) for r in rows]


def by_queue(q):
    return sorted(q, key=lambda r: r["queue_rank"])


def test_three_kinds_of_action_in_queue_order():
    q = by_queue(build())
    assert [r["action_type"] for r in q] == ["REVIEW", "REVIEW"] + ["FIX CONTROL"] * 3 + ["WATCH", "WATCH"]
    assert [r["queue_rank"] for r in q] == list(range(1, 8))


def test_review_takes_p1_and_p2_only():
    review = [r for r in by_queue(build()) if r["action_type"] == "REVIEW"]
    assert [r["server_employee_id"] for r in review] == [1, 2]
    assert review[0]["owner"] == "Loss prevention" and review[0]["dollars"] == 900


def test_fix_control_is_credited_only_with_the_money_behind_its_named_gaps():
    fix = {r["location_id"]: r for r in build() if r["action_type"] == "FIX CONTROL"}
    assert set(fix) == {10, 30, 40}                     # Store B is AMBER: no fix
    assert fix[10]["dollars"] == 300                    # V1 checks only, servers under review excluded
    assert fix[30]["dollars"] == 200                    # V2 checks for "voided value"
    assert fix[40]["dollars"] == 0 and "not priced" in fix[40]["why"]
    assert fix[10]["subject_type"] == "store" and "self-approved" in fix[10]["why"]


def test_fix_control_next_step_matches_its_own_gaps():
    fix = {r["location_id"]: r["next_step"] for r in build() if r["action_type"] == "FIX CONTROL"}
    assert "PIN from a second manager" in fix[10] and "weekly self-approval report" in fix[10]   # Store A: self-approved voids
    assert "reason on every void" in fix[30] and "PIN" not in fix[30]                      # Store C: voided value
    assert "share approvals" in fix[40]                                                     # Store D: one approver
    assert all(s.endswith("escalate to the district manager.") for s in fix.values())


def test_watch_skips_servers_already_in_review_and_off_watch():
    watch = [r for r in by_queue(build()) if r["action_type"] == "WATCH"]
    ids = [r["server_employee_id"] for r in watch]
    assert 2 not in ids and 5 not in ids          # 2 is already under REVIEW; 5 is not on the watch list
    assert ids == [4, 3]                          # both labels first, then dollars
    assert watch[1]["location_name"] == "Store B" and watch[1]["why"].startswith("Discount above peers")


def test_expected_money_uses_the_measured_repeat_rates():
    q = {(r["action_type"], r["subject_id"]): r for r in build()}
    assert q[("REVIEW", "1")]["money_per_4w"] == pytest.approx(900 / PERIODS)
    assert q[("REVIEW", "1")]["expected_next_4w"] == pytest.approx(900 / PERIODS * RATES["REVIEW"])
    assert q[("FIX CONTROL", "10")]["expected_next_4w"] == pytest.approx(300 / PERIODS * RATES["FIX CONTROL"])
    assert q[("WATCH", "3")]["repeat_rate"] == RATES["WATCH_B"]
    assert q[("WATCH", "4")]["repeat_rate"] == max(RATES["WATCH_A"], RATES["WATCH_B"])   # on both lists
    assert q[("WATCH", "3")]["dollars"] == 120 and q[("WATCH", "4")]["dollars"] == 30    # last 4 weeks only
    assert q[("WATCH", "3")]["expected_next_4w"] == pytest.approx(120 * RATES["WATCH_B"])  # already a 4-week figure


def test_plan_orders_by_value_per_hour_and_adds_up_the_hours():
    plan = sorted(build(), key=lambda r: r["plan_rank"])
    values = [r["value_per_hour"] for r in plan]
    assert values == sorted(values, reverse=True)
    assert (plan[0]["action_type"], plan[0]["subject_id"]) == ("WATCH", "3")   # 120 x 0.2 / 0.25 h = $96 per hour
    hours = 0.0
    for r in plan:
        assert r["effort_hours"] == EFFORT_HOURS[r["action_type"]]
        hours += r["effort_hours"]
        assert r["cumulative_hours"] == pytest.approx(hours)


def test_view_statement_escapes_the_comment():
    sql = action_queue_view_sql("workspace.applebees_prod.")
    assert sql.startswith("CREATE OR REPLACE VIEW workspace.applebees_prod.gold_action_queue")
    assert "workspace.applebees_prod.gold_watch_list" in sql
    assert "workspace.applebees_prod.gold_watch_evaluation" in sql
