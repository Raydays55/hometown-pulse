"""Action queue: one list of what to DO next, each action with an owner, a reason, the dollars at stake and its value
per hour, so a team with limited time knows where to start (Hometown Pulse: "act").

Three kinds of action, from three different outputs:

- **REVIEW** a server: priority P1 or P2 on the review list (two or more different methods agree). Owner: loss
  prevention. Dollars: discounts + voids on the server's flagged checks.
- **FIX CONTROL** in a store: the store control scorecard is RED (a control gap such as self-approved voids, found by a
  generic detector that compares every store with the chain). One fix covers every server in the store: a POS
  setting where the POS has one, otherwise a regular exception review (CONTROL_STEPS: the next step matches the
  store's own gaps). Owner: store GM + POS admin. Dollars: discounts + voids on the store's checks flagged for the
  gaps its reason names (GAP_FLAGS: e.g. self-approval -> D2/V1 checks), excluding servers already under REVIEW, so a
  fix is credited only with the money it can reach and rows add up.
- **WATCH** a server: top 50 of either watch-list label (more likely than other servers to become high-risk in the
  next 4 weeks: 16-26% of the last test's top 50 did) and not
  already under REVIEW. Owner: store manager (coach and monitor; no accusation). Dollars: discounts + voids on the
  server's flagged checks in the last 4 weeks (the same measure as REVIEW and FIX CONTROL).

**Prescriptive ordering.** expected_next_4w = money per 4 weeks x the chance the pattern continues, measured out of
sample in time by notebook 60 (gold_watch_evaluation rows with split = 'action_evidence': e.g. stores high-risk before Jul 20 were still high-risk after it
84% of the time, servers 25%). It is the money at stake in the next 4 weeks if nothing is done: never "money saved",
never a probability of fraud. value_per_hour = expected_next_4w / effort_hours; plan_rank orders by it, and
cumulative_hours lets the dashboard cut the plan at the hours the team has this week.

Leads for people to act on, never proof. Employees by ID only. ANSI SQL: runs in Databricks (a view, always current)
and in DuckDB (unit tests).
"""
from common.signal_rules import SIGNALS, column_name

REVIEW_MIN_METHODS = 2   # P1 (3 methods) and P2 (2 methods)

# A control fix only reaches the money behind the gap it fixes. Each control-scorecard issue -> the check-level red
# flags that show that gap. A FIX CONTROL action's dollars = money questioned on the store's checks flagged for the
# gaps named in its reason (top 3 issues), excluding servers already under REVIEW. Issues with no check-level flag
# (staff discounts with no manager, approvals concentrated in one manager) have no dollar figure: they are listed, not priced.
GAP_FLAGS = {
    "self-approved discounts": ["D2"],
    "self-approved voids": ["V1"],
    "checks held open over 6 hours": ["H2"],
    "comp-and-tip checks": ["P1"],
    "manager comps": ["D1"],
    "voided value": ["V2"],
    "discretionary discounts (same weekdays and dayparts)": ["D1", "D3", "D4"],
    "staff discounts without manager approval": [],
    "approvals concentrated in one manager": [],
}

# What a FIX CONTROL action asks the store to do, by gap: honest about the POS. Every staff comp already needs a manager
# (0 of ~170K comp lines lack one), and many POS systems cannot stop a manager from approving their own discount, so the
# step turns on what the POS can do (reason codes, a second manager's PIN where it exists) and reviews what it cannot
# stop (daily or weekly exception reviews). Fixed order; a store gets the steps for the gaps its reason names.
CONTROL_STEPS = [
    (("self-approved discounts", "self-approved voids"),
     "Self-approvals: a PIN from a second manager if the POS has one; if not, the district manager signs a weekly "
     "self-approval report and managers ring checks under a server login."),
    (("manager comps", "discretionary discounts (same weekdays and dayparts)"),
     "Comps: a reason code on every comp; each morning the GM reviews the flagged comps of the day before."),
    (("voided value",),
     "Voids: a reason on every void; each morning the GM reviews the big voids of the day before."),
    (("checks held open over 6 hours",),
     "Open checks: the GM reviews the open-check report at closing (auto-close alert if the POS has one)."),
    (("comp-and-tip checks",),
     "Comp-and-tip: loss prevention reviews the flagged checks each week."),
    (("staff discounts without manager approval",),
     "Staff discounts: require a manager on staff discounts (a POS setting)."),
    (("approvals concentrated in one manager",),
     "One approving manager: share approvals across managers; the district manager reviews the approvals of "
     "that manager weekly."),
]
CONTROL_FOLLOW_UP = ("Then compare the next 2 weeks with the median store of the chain; if it has not come down, escalate "
                     "to the district manager.")
RECENT_DAYS = 28         # WATCH dollars: money on the server's flagged checks in the last 4 weeks of data

# Hours of work per action. ASSUMPTIONS for the BI team to set: a review = pull the flagged checks, receipts and camera
# footage and talk to the manager; a control fix = turn on the POS setting or set up the exception review in
# CONTROL_STEPS, and check the next 2 weeks;
# a watch = one coaching conversation and a look at next month's numbers.
EFFORT_HOURS = {"REVIEW": 1.0, "FIX CONTROL": 2.0, "WATCH": 0.25}

VIEW_NAME = "gold_action_queue"
VIEW_COMMENT = ("GOLD. One row per action: REVIEW a server (2+ methods agree), FIX CONTROL in a store (control "
                "scorecard RED), WATCH a server (watch list top 50, not already in review), with owner, why, dollars "
                "(rows add up), expected money in the next 4 weeks if nothing is done, effort, value per hour and the "
                "plan order. Leads for people to act on, never proof.")


def _flag_col(signal_id):
    return column_name(next(x for x in SIGNALS if x["id"] == signal_id))


def _gap_sql():
    """(columns marking which gaps a store's reason names, the condition 'this check shows a named gap', the count of
    named gaps that have no check-level flag)."""
    marks, conds = [], []
    for i, (issue, flags) in enumerate(GAP_FLAGS.items()):
        marks.append(f"CASE WHEN c.top_issues LIKE '%{issue}%' THEN 1 ELSE 0 END AS gap_{i}")
        if flags:
            either = " OR ".join(f"f.{_flag_col(x)}" for x in flags)
            conds.append(f"(g.gap_{i} = 1 AND ({either}))")
    unpriced = " + ".join(f"g.gap_{i}" for i, (_, fl) in enumerate(GAP_FLAGS.items()) if not fl)
    return ",\n         ".join(marks), " OR ".join(conds), unpriced


def _control_step_sql():
    """The FIX CONTROL next step: the CONTROL_STEPS for the gaps the store's reason names, then the follow-up.
    No apostrophes in these texts: Databricks reads 'a''b' as two strings glued together ('ab'), so a doubled quote
    silently drops the apostrophe."""
    assert all("'" not in t for _, t in CONTROL_STEPS) and "'" not in CONTROL_FOLLOW_UP
    parts = []
    for issues, step in CONTROL_STEPS:
        named = " OR ".join(f"g.top_issues LIKE '%{i}%'" for i in issues)
        parts.append(f"CASE WHEN {named} THEN '{step}' END")
    return f"concat_ws(' ', concat_ws(' · ', {', '.join(parts)}), '{CONTROL_FOLLOW_UP}')"


def action_queue_select(prefix: str = "") -> str:
    """The action queue. `prefix` is 'catalog.schema.' (or '' in tests)."""
    p = prefix
    e = EFFORT_HOURS
    gap_marks, gap_cond, gap_unpriced = _gap_sql()
    control_step = _control_step_sql()
    return f"""
WITH ev AS (   -- measured by notebook 60, kept in gold_watch_evaluation (split = 'action_evidence'): no extra table
  SELECT model AS evidence_key, repeat_rate, basis FROM {p}gold_watch_evaluation WHERE split = 'action_evidence'
),
periods AS (SELECT max(periods_4w) AS p FROM {p}gold_watch_evaluation WHERE split = 'action_evidence'),
review AS (
  SELECT 'REVIEW' AS action_type, 1 AS action_order, 'server' AS subject_type,
         CAST(r.server_employee_id AS STRING) AS subject_id, r.server_employee_id, r.location_id, r.location_name,
         'Loss prevention' AS owner,
         concat(r.priority, ': ', r.flagged_by) AS why,
         'Pull the flagged checks, receipts and camera footage; confirm or explain each one.' AS next_step,
         coalesce(r.money_questioned_flagged, 0) AS dollars,
         'discounts + voids on the flagged checks of the server (all days)' AS dollars_meaning,
         coalesce(r.money_questioned_flagged, 0) / pr.p AS money_per_4w,
         'REVIEW' AS evidence_key,
         r.n_methods AS strength
  FROM {p}gold_review_priority r CROSS JOIN periods pr
  WHERE r.n_methods >= {REVIEW_MIN_METHODS}
),
gap_stores AS (   -- RED stores and the gaps their reason names
  SELECT c.brand, c.location_id, c.location_name, c.top_issues, c.n_red_flags,
         {gap_marks}
  FROM {p}mv_store_control_scorecard c
  WHERE c.overall_status = 'RED'
),
gap_money AS (   -- money behind the named gaps, from servers not already under REVIEW
  SELECT g.location_id,
         sum(CASE WHEN {gap_cond} THEN f.money_questioned ELSE 0 END) AS gap_dollars,
         sum(CASE WHEN {gap_cond} THEN 1 ELSE 0 END) AS gap_checks
  FROM gap_stores g
  JOIN {p}mv_check_flags f ON f.brand = g.brand AND f.location_id = g.location_id
  LEFT JOIN review rv ON rv.server_employee_id = f.server_employee_id
  WHERE rv.server_employee_id IS NULL
  GROUP BY g.location_id
),
fix AS (
  SELECT 'FIX CONTROL' AS action_type, 2 AS action_order, 'store' AS subject_type,
         CAST(g.location_id AS STRING) AS subject_id, CAST(NULL AS BIGINT) AS server_employee_id, g.location_id,
         g.location_name,
         'Store GM + POS admin' AS owner,
         CASE WHEN {gap_unpriced} > 0
              THEN concat(g.top_issues, ' · not priced: no check-level flag for manager-approval gaps')
              ELSE g.top_issues END AS why,
         {control_step} AS next_step,
         coalesce(gm.gap_dollars, 0) AS dollars,
         'discounts + voids on the checks of the store flagged for the gaps in the reason, servers under review excluded (all days)'
           AS dollars_meaning,
         coalesce(gm.gap_dollars, 0) / pr.p AS money_per_4w,
         'FIX CONTROL' AS evidence_key,
         g.n_red_flags AS strength
  FROM gap_stores g
  LEFT JOIN gap_money gm ON gm.location_id = g.location_id
  CROSS JOIN periods pr
),
last_day AS (SELECT max(business_date) AS d FROM {p}mv_check_flags),
recent_flagged AS (   -- money on each server's flagged checks in the last 4 weeks: the same measure as REVIEW
  SELECT f.server_employee_id, sum(f.money_questioned) AS money_4w
  FROM {p}mv_check_flags f CROSS JOIN last_day ld
  WHERE f.n_flags >= 1 AND f.business_date > ld.d - INTERVAL {RECENT_DAYS} DAYS
  GROUP BY f.server_employee_id
),
watch AS (
  SELECT 'WATCH' AS action_type, 3 AS action_order, 'server' AS subject_type,
         CAST(w.server_employee_id AS STRING) AS subject_id, w.server_employee_id, w.location_id, l.location_name,
         'Store manager' AS owner,
         concat(w.watch_reason, ': ', w.why_watch) AS why,
         'Coach and monitor for 4 weeks; no accusation. Escalate to review if it keeps rising.' AS next_step,
         coalesce(rf.money_4w, 0) AS dollars,
         'discounts + voids on the flagged checks of the server, last 4 weeks' AS dollars_meaning,
         coalesce(rf.money_4w, 0) AS money_per_4w,
         CASE WHEN w.rank_a <= 50 AND w.rank_b <= 50 THEN 'WATCH_BOTH'
              WHEN w.rank_a <= 50 THEN 'WATCH_A' ELSE 'WATCH_B' END AS evidence_key,
         w.n_labels AS strength
  FROM {p}gold_watch_list w
  LEFT JOIN {p}mv_dim_location l ON l.location_id = w.location_id
  LEFT JOIN recent_flagged rf ON rf.server_employee_id = w.server_employee_id
  LEFT JOIN review rv ON rv.server_employee_id = w.server_employee_id
  WHERE w.on_watch AND rv.server_employee_id IS NULL
),
actions AS (
  SELECT * FROM review UNION ALL SELECT * FROM fix UNION ALL SELECT * FROM watch
),
valued AS (
  SELECT a.*,
         CASE WHEN a.evidence_key = 'WATCH_BOTH' THEN greatest(wa.repeat_rate, wb.repeat_rate)
              ELSE ev.repeat_rate END AS repeat_rate,
         CASE WHEN a.evidence_key = 'WATCH_BOTH' THEN concat(wa.basis, ' / ', wb.basis) ELSE ev.basis END
           AS repeat_basis,
         CAST(CASE a.action_type WHEN 'REVIEW' THEN {e['REVIEW']} WHEN 'FIX CONTROL' THEN {e['FIX CONTROL']}
              ELSE {e['WATCH']} END AS DOUBLE) AS effort_hours
  FROM actions a
  LEFT JOIN ev ON ev.evidence_key = a.evidence_key
  LEFT JOIN ev wa ON wa.evidence_key = 'WATCH_A'
  LEFT JOIN ev wb ON wb.evidence_key = 'WATCH_B'
),
scored AS (
  SELECT *, money_per_4w * coalesce(repeat_rate, 0) AS expected_next_4w,
         money_per_4w * coalesce(repeat_rate, 0) / effort_hours AS value_per_hour
  FROM valued
),
planned AS (
  SELECT *,
         row_number() OVER (ORDER BY action_order, strength DESC, dollars DESC, subject_id) AS queue_rank,
         row_number() OVER (ORDER BY value_per_hour DESC, action_order, subject_id) AS plan_rank
  FROM scored
)
SELECT queue_rank, plan_rank, action_type, action_order, subject_type, subject_id, server_employee_id, location_id,
       location_name, owner, why, next_step, dollars, dollars_meaning, money_per_4w, repeat_rate, repeat_basis,
       expected_next_4w, effort_hours, value_per_hour,
       sum(effort_hours) OVER (ORDER BY plan_rank ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cumulative_hours,
       strength
FROM planned
"""


def action_queue_view_sql(prefix: str) -> str:
    """CREATE OR REPLACE VIEW statement for Databricks (a view: always reads the latest tables)."""
    comment = VIEW_COMMENT.replace("'", "''")
    return f"CREATE OR REPLACE VIEW {prefix}{VIEW_NAME} COMMENT '{comment}' AS {action_queue_select(prefix)}"
