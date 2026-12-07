"""One review list from three different methods: the answer to "which servers do we review first?".

Each method looks at the data differently and none of them sees the others' results:

- **Red flags** (`mv_server_flags`): rules broken on single checks, compared with the other servers of the same store.
  A server counts when their tier is RED or AMBER.
- **Audit queue** (`gold_audit_queue`, Phase 2): fair rates per store x weekday x shift, a robust peer z-score and an
  Isolation Forest. A server counts when they are in the queue (its top 50).
- **Random Forest** (`gold_rf_server_scores`): staff discount given / expected for the same checks. A server counts
  when they are in its top 50 over all days.

Priority = how many methods agree: P1 all three, P2 two, P3 one. The methods never see each other's results, but the red
flags and the audit queue share some behaviors (self-approvals, comp and tip), so part of their agreement is expected;
the forest, which only sees the check's situation, is the most independent of the three. Leads, never proof.

The SELECT is ANSI SQL so the same text runs in Databricks (as a view, always current) and in DuckDB (unit tests).
"""

FOREST_TOP_N = 50
FOREST_PERIOD = "all_days"
RED_FLAG_TIERS = ("RED", "AMBER")

PRIORITY_LABELS = {3: "P1 · all three agree", 2: "P2 · two methods", 1: "P3 · one method", 0: "none"}

VIEW_NAME = "gold_review_priority"
VIEW_COMMENT = ("GOLD. One row per server: which of the 3 different methods (red flags, Phase 2 audit queue, "
                "Random Forest) flag them, and the review priority (P1 = all three agree). Leads, never proof.")


def review_priority_select(prefix: str = "") -> str:
    """The review list for every server with checks. `prefix` is 'catalog.schema.' (or '' in tests)."""
    tiers = ", ".join(f"'{t}'" for t in RED_FLAG_TIERS)
    priority = " ".join(f"WHEN {n} THEN '{label}'" for n, label in PRIORITY_LABELS.items())
    return f"""
WITH q AS (
  SELECT employee_id AS server_employee_id, audit_rank, risk_level, reasons AS queue_reasons
  FROM {prefix}gold_audit_queue WHERE in_audit_queue
), r AS (
  SELECT server_employee_id, given, expected_rf, oe_rf, rank_rf
  FROM {prefix}gold_rf_server_scores WHERE period = '{FOREST_PERIOD}'
), base AS (
  SELECT f.server_employee_id, f.primary_location_id AS location_id, f.flag_tier, f.ratio_vs_peers, f.n_checks,
         f.n_flagged_checks, f.money_questioned_flagged, f.top_flags,
         q.audit_rank, q.risk_level, q.queue_reasons,
         r.given AS discount_given, r.expected_rf AS discount_expected, r.oe_rf AS given_vs_expected, r.rank_rf,
         CASE WHEN f.flag_tier IN ({tiers}) THEN 1 ELSE 0 END AS by_red_flags,
         CASE WHEN q.audit_rank IS NOT NULL THEN 1 ELSE 0 END AS by_audit_queue,
         CASE WHEN r.rank_rf <= {FOREST_TOP_N} THEN 1 ELSE 0 END AS by_forest
  FROM {prefix}mv_server_flags f
  LEFT JOIN q ON q.server_employee_id = f.server_employee_id
  LEFT JOIN r ON r.server_employee_id = f.server_employee_id
), scored AS (
  SELECT *, by_red_flags + by_audit_queue + by_forest AS n_methods FROM base
)
SELECT s.server_employee_id, s.location_id, l.location_name,
       CASE s.n_methods {priority} END AS priority,
       s.n_methods,
       concat_ws(' · ', CASE WHEN s.by_red_flags = 1 THEN 'Red flags' END,
                        CASE WHEN s.by_audit_queue = 1 THEN 'Audit queue' END,
                        CASE WHEN s.by_forest = 1 THEN 'Random Forest' END) AS flagged_by,
       s.by_red_flags, s.by_audit_queue, s.by_forest,
       s.flag_tier, s.ratio_vs_peers, s.n_checks, s.n_flagged_checks, s.money_questioned_flagged, s.top_flags,
       s.audit_rank, s.risk_level, s.queue_reasons,
       s.discount_given, s.discount_expected, s.given_vs_expected, s.rank_rf,
       CASE WHEN s.discount_given > s.discount_expected THEN s.discount_given - s.discount_expected ELSE 0 END
         AS discount_above_expected
FROM scored s
LEFT JOIN {prefix}mv_dim_location l ON l.location_id = s.location_id
"""


def review_priority_view_sql(prefix: str) -> str:
    """CREATE OR REPLACE VIEW statement for Databricks (a view: always reads the latest tables)."""
    comment = VIEW_COMMENT.replace("'", "''")
    return f"CREATE OR REPLACE VIEW {prefix}{VIEW_NAME} COMMENT '{comment}' AS {review_priority_select(prefix)}"
