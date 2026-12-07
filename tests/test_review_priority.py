"""The review list: priority = how many of the 3 methods flag a server. Runs the real SELECT in DuckDB."""
import pytest

from common.review_priority import FOREST_TOP_N, review_priority_select, review_priority_view_sql

duckdb = pytest.importorskip("duckdb")


def build(servers):
    """servers: list of (id, tier, in_queue, forest_rank or None)."""
    con = duckdb.connect()
    con.execute("""CREATE TABLE mv_server_flags (server_employee_id BIGINT, primary_location_id BIGINT,
                   flag_tier VARCHAR, ratio_vs_peers DOUBLE, n_checks BIGINT, n_flagged_checks BIGINT,
                   money_questioned_flagged DOUBLE, top_flags VARCHAR[])""")
    con.execute("""CREATE TABLE gold_audit_queue (employee_id BIGINT, audit_rank INT, risk_level VARCHAR,
                   reasons VARCHAR, in_audit_queue BOOLEAN)""")
    con.execute("""CREATE TABLE gold_rf_server_scores (server_employee_id BIGINT, given DOUBLE, expected_rf DOUBLE,
                   oe_rf DOUBLE, rank_rf BIGINT, period VARCHAR)""")
    con.execute("CREATE TABLE mv_dim_location (location_id BIGINT, location_name VARCHAR)")
    con.execute("INSERT INTO mv_dim_location VALUES (1, 'Store A')")
    for i, (sid, tier, queued, rank) in enumerate(servers):
        con.execute("INSERT INTO mv_server_flags VALUES (?, 1, ?, 1.0, 100, 5, 50.0, ['D2'])", [sid, tier])
        con.execute("INSERT INTO gold_audit_queue VALUES (?, ?, 'HIGH', 'why', ?)", [sid, i + 1, queued])
        if rank is not None:
            con.execute("INSERT INTO gold_rf_server_scores VALUES (?, 300, 100, 3, ?, 'all_days')", [sid, rank])
            con.execute("INSERT INTO gold_rf_server_scores VALUES (?, 1, 1, 1, 1, 'test_aug')", [sid])
    rows = con.execute(review_priority_select() + " ORDER BY server_employee_id").fetchall()
    cols = [d[0] for d in con.description]
    return {r[0]: dict(zip(cols, r)) for r in rows}


def test_priority_counts_the_methods_that_agree():
    out = build([(1, "RED", True, 3), (2, "AMBER", False, 10), (3, "GREEN", True, None), (4, "GREEN", False, 500)])
    assert out[1]["priority"].startswith("P1") and out[1]["flagged_by"] == "Red flags · Audit queue · Random Forest"
    assert out[2]["priority"].startswith("P2") and out[2]["flagged_by"] == "Red flags · Random Forest"
    assert out[3]["priority"].startswith("P3") and out[3]["flagged_by"] == "Audit queue"
    assert out[4]["priority"] == "none" and out[4]["flagged_by"] == ""


def test_forest_counts_only_its_top_n_over_all_days():
    out = build([(1, "GREEN", False, FOREST_TOP_N), (2, "GREEN", False, FOREST_TOP_N + 1)])
    assert out[1]["by_forest"] == 1 and out[2]["by_forest"] == 0   # the test_aug row (rank 1) is ignored


def test_queue_rows_outside_the_queue_do_not_count():
    out = build([(1, "GREEN", False, None)])
    assert out[1]["by_audit_queue"] == 0 and out[1]["audit_rank"] is None


def test_money_above_expected_and_store_name():
    out = build([(1, "RED", True, 3)])
    assert out[1]["discount_above_expected"] == 200 and out[1]["location_name"] == "Store A"


def test_view_statement_is_namespaced():
    sql = review_priority_view_sql("workspace.applebees_prod.")
    assert sql.startswith("CREATE OR REPLACE VIEW workspace.applebees_prod.gold_review_priority")
    assert "FROM workspace.applebees_prod.mv_server_flags" in sql
