-- AI/BI dashboard "Applebee's Loss Prevention: Red Flags" — dataset queries.
-- In the dashboard editor: Data → Create from SQL → paste one query per dataset, named as below.
-- All read the production schema (workspace.applebees_prod). Employees appear by ID only.

-- ── Dataset 1 · kpis ── one row: the headline numbers (counter widgets) ─────────────────────────────────────────
SELECT
  min(business_date)                                            AS first_day,
  max(business_date)                                            AS last_day,
  count(*)                                                      AS checks,
  count_if(n_flags >= 1)                                        AS flagged_checks,
  count_if(n_flags >= 1) / count(*)                             AS flagged_share,
  count_if(n_severe >= 1)                                       AS severe_checks,
  sum(CASE WHEN n_flags >= 1 THEN money_questioned END)         AS money_on_flagged_checks,
  sum(money_questioned)                                         AS money_all_checks,
  sum(CASE WHEN n_flags >= 1 THEN money_questioned END) / sum(money_questioned) AS money_share_flagged,
  (SELECT count_if(flag_tier = 'RED') FROM workspace.applebees_prod.mv_store_flags)  AS red_stores,
  (SELECT count_if(flag_tier = 'RED') FROM workspace.applebees_prod.mv_server_flags) AS red_servers
FROM workspace.applebees_prod.mv_check_flags;

-- ── Dataset 2 · stores ── one row per store (ranked table, tier filter) ──────────────────────────────────────────
SELECT s.flag_rank, s.location_id, l.location_name, s.flag_tier,
       round(s.points_per_100, 1)        AS points_per_100_checks,
       round(s.ratio_vs_chain, 2)        AS times_chain_median,
       s.n_checks, s.n_flagged_checks, s.n_severe_checks, s.n_servers,
       round(s.money_questioned_flagged) AS money_on_flagged_checks,
       array_join(s.top_flags, ' · ')    AS top_flags,
       s.n_d2 + s.n_v1                   AS self_approvals
FROM workspace.applebees_prod.mv_store_flags s
LEFT JOIN workspace.applebees_prod.mv_dim_location l ON s.brand = l.brand AND s.location_id = l.location_id;

-- ── Dataset 3 · servers ── one row per ranked server (compared with their own store) ─────────────────────────────
SELECT v.server_employee_id, v.primary_location_id AS location_id, l.location_name, v.flag_tier,
       round(v.points_per_100, 1)              AS points_per_100_checks,
       round(v.peer_median_points_per_100, 1)  AS store_peer_median,
       round(v.ratio_vs_peers, 1)              AS times_store_peers,
       v.n_checks, v.n_flagged_checks, v.n_multi_flag_checks, v.n_severe_checks,
       round(v.money_questioned_flagged)       AS money_on_flagged_checks,
       array_join(v.top_flags, ' · ')          AS top_flags
FROM workspace.applebees_prod.mv_server_flags v
LEFT JOIN workspace.applebees_prod.mv_dim_location l ON v.brand = l.brand AND v.primary_location_id = l.location_id
WHERE v.flag_tier <> 'NOT_RANKED';

-- ── Dataset 4 · flagged_checks ── the evidence: every flagged check (filters: store, server, family, date) ─────────
SELECT c.business_date, c.open_ts, c.location_id, l.location_name, c.server_employee_id, c.check_id, c.check_key,
       c.n_flags, c.n_severe, c.flag_points,
       array_join(c.flags, ' · ')           AS flags,
       array_join(c.flag_families, ', ')    AS families,
       round(c.gross_sales, 2)              AS gross_sales,
       round(c.total_discount_amt, 2)       AS discounts,
       round(c.void_amt, 2)                 AS voids,
       round(c.tip_amt, 2)                  AS tip,
       round(c.money_questioned, 2)         AS money_questioned,
       c.paid_cash, round(c.duration_min)   AS minutes_open
FROM workspace.applebees_prod.mv_check_flags c
LEFT JOIN workspace.applebees_prod.mv_dim_location l ON c.brand = l.brand AND c.location_id = l.location_id
WHERE c.n_flags >= 1;

-- ── Dataset 5 · flag_weekly ── each rule's weekly rate (line chart: stability and what changed) ─────────────────
-- Full weeks only, so partial first/last weeks do not look like changes.
SELECT week_start, signal_id, concat(signal_id, ' ', label) AS red_flag, family, n_days,
       n_flagged, n_severe, pct_checks_flagged / 100 AS share_of_checks
FROM workspace.applebees_prod.mv_flag_weekly
WHERE n_days = 7;

-- ── Dataset 6 · flag_mix ── how many checks each red flag caught, all weeks (bar chart) ──────────────────────────
SELECT w.signal_id, concat(w.signal_id, ' ', w.label) AS red_flag, w.family, c.severity,
       sum(w.n_flagged) AS checks_flagged, sum(w.n_severe) AS checks_severe,
       sum(w.n_flagged) / sum(w.n_checks) AS share_of_checks
FROM workspace.applebees_prod.mv_flag_weekly w
JOIN workspace.applebees_prod.mv_signal_catalog c ON w.brand = c.brand AND w.signal_id = c.signal_id
GROUP BY ALL;

-- ── Dataset 7 · catalog ── the legend: what each flag means (table) ─────────────────────────────────────────────
SELECT signal_id, label, family, severity, why_it_matters, rule, severe_rule
FROM workspace.applebees_prod.mv_signal_catalog ORDER BY signal_id;

-- ── Dataset 8 · audit_sample ── the 60 checks for the BI team to review (table) ──────────────────────────────────
SELECT stratum, draw_rank, round(sample_weight) AS represents_checks, business_date, location_id, server_employee_id,
       check_id, array_join(flags, ' · ') AS flags, round(money_questioned, 2) AS money_questioned,
       review_outcome, review_note
FROM workspace.applebees_prod.mv_audit_sample ORDER BY stratum, draw_rank;

-- ── Dataset 9 · review_priority ── the review list: how many of the 3 methods flag each server (table) ─────────
SELECT priority, server_employee_id, location_name, flagged_by, flag_tier,
       round(ratio_vs_peers, 1)              AS times_store_peers,
       n_flagged_checks,
       round(money_questioned_flagged)       AS money_on_flagged_checks,
       audit_rank                            AS phase2_queue_rank,
       round(discount_given)                 AS discount_given,
       round(discount_expected)              AS discount_expected_by_forest,
       round(given_vs_expected, 2)           AS given_vs_expected,
       round(discount_above_expected)        AS discount_above_expected,
       array_join(top_flags, ', ')           AS top_flags,
       queue_reasons
FROM workspace.applebees_prod.gold_review_priority
WHERE n_methods >= 1
ORDER BY n_methods DESC, discount_above_expected DESC;

-- ── Dataset 10 · forest_servers ── every server: discount given vs what the forest expects (scatter) ────────────
SELECT server_employee_id, location_name, priority, flag_tier,
       round(discount_expected) AS discount_expected_by_forest,
       round(discount_given)    AS discount_given
FROM workspace.applebees_prod.gold_review_priority
WHERE discount_expected IS NOT NULL;

-- ── Dataset 11 · forest_scorecard ── the challenger test on August (unseen data): forest vs today's method ─────
SELECT measure, forest, todays_method,
       CASE WHEN better_is_lower THEN forest < todays_method ELSE forest > todays_method END AS forest_wins
FROM (
  SELECT m.measure, m.better_is_lower,
         round(max(CASE WHEN e.metric = m.rf_metric THEN CAST(e.value AS DOUBLE) END), 3)   AS forest,
         round(max(CASE WHEN e.metric = m.base_metric THEN CAST(e.value AS DOUBLE) END), 3) AS todays_method
  FROM workspace.applebees_prod.gold_rf_evaluation e
  CROSS JOIN (VALUES ('1 · Average error per check ($)',            'rf_mae',              'baseline_mae',              true),
                     ('2 · Average error on discounted checks ($)', 'rf_mae_on_discounted','baseline_mae_on_discounted',true),
                     ('3 · RMSE, big misses weigh more ($)',        'rf_rmse',             'baseline_rmse',             true),
                     ('4 · Server ranking July → August (0–1)',     'rf_rank_stability',   'baseline_rank_stability',   false))
             AS m(measure, rf_metric, base_metric, better_is_lower)
  GROUP BY m.measure, m.better_is_lower
)
ORDER BY measure;

-- ── Dataset 12 · forest_drivers ── what makes a discount "normal" (SHAP, bar) ──────────────────────────────────
SELECT label AS driver, round(mean_abs_shap_usd, 3) AS usd_per_check, round(forest_importance, 3) AS forest_importance
FROM workspace.applebees_prod.gold_rf_feature_importance
ORDER BY usd_per_check DESC;

-- ── Dataset 13 · review_funnel ── the funnel: from every server to the 10 that all 3 methods agree on (funnel chart) ───
WITH p AS (SELECT n_methods FROM workspace.applebees_prod.gold_review_priority)
SELECT 1 AS step, 'All servers with checks' AS stage, count(*) AS servers FROM p
UNION ALL SELECT 2, 'Flagged by at least 1 method', count_if(n_methods >= 1) FROM p
UNION ALL SELECT 3, 'Flagged by 2 or 3 methods', count_if(n_methods >= 2) FROM p
UNION ALL SELECT 4, 'All 3 methods agree: review first', count_if(n_methods = 3) FROM p
ORDER BY step;

-- ── Dataset 14 · method_flow ── which method sends servers to which priority (Sankey) ──────────────────────────────
SELECT m.method, p.priority, count(*) AS servers
FROM workspace.applebees_prod.gold_review_priority p
LATERAL VIEW explode(filter(array(CASE WHEN p.by_red_flags = 1 THEN 'Red flags' END,
                                  CASE WHEN p.by_audit_queue = 1 THEN 'Audit queue' END,
                                  CASE WHEN p.by_forest = 1 THEN 'Random Forest' END), x -> x IS NOT NULL)) m AS method
WHERE p.n_methods >= 1
GROUP BY ALL ORDER BY p.priority, servers DESC;

-- ── Dataset 15 · store_flag_heatmap ── each top-15 store's fingerprint: red flags per 1,000 checks (heatmap) ───────
WITH top AS (
  SELECT s.location_id, s.flag_rank, s.n_checks,
         concat(lpad(string(s.flag_rank), 2, '0'), ' · ', coalesce(l.location_name, string(s.location_id))) AS store
  FROM workspace.applebees_prod.mv_store_flags s
  LEFT JOIN workspace.applebees_prod.mv_dim_location l ON l.location_id = s.location_id
  WHERE s.flag_rank <= 15
), hits AS (
  SELECT c.location_id, left(f, 2) AS signal_id, count(*) AS n
  FROM workspace.applebees_prod.mv_check_flags c LATERAL VIEW explode(c.flags) e AS f
  WHERE c.n_flags >= 1 AND c.location_id IN (SELECT location_id FROM top)
  GROUP BY ALL
)
SELECT t.store, t.flag_rank, concat(k.signal_id, ' ', k.label) AS red_flag, k.family,
       coalesce(h.n, 0) AS checks_flagged,
       round(1000 * coalesce(h.n, 0) / t.n_checks, 1) AS per_1000_checks
FROM top t
CROSS JOIN (SELECT signal_id, label, family FROM workspace.applebees_prod.mv_signal_catalog WHERE signal_id <> 'D6') k
LEFT JOIN hits h ON h.location_id = t.location_id AND h.signal_id = k.signal_id
ORDER BY t.flag_rank, red_flag;

-- ── Dataset 16 · when_heatmap ── when red flags happen: weekday x hour, % of checks flagged (heatmap) ──────────────
SELECT day_of_week AS weekday_no,
       CASE day_of_week WHEN 1 THEN '7 Sun' WHEN 2 THEN '1 Mon' WHEN 3 THEN '2 Tue' WHEN 4 THEN '3 Wed'
                        WHEN 5 THEN '4 Thu' WHEN 6 THEN '5 Fri' ELSE '6 Sat' END AS weekday,
       open_hour AS hour, count(*) AS checks, count_if(n_flags >= 1) AS flagged_checks,
       round(100 * count_if(n_flags >= 1) / count(*), 2) AS pct_flagged
FROM workspace.applebees_prod.mv_check_flags
WHERE open_hour IS NOT NULL
GROUP BY ALL HAVING count(*) >= 200
ORDER BY weekday, hour;

-- ── Dataset 17 · findings ── one row: the 3 headline findings for page 1 (counters) ────────────────────────────────
WITH c AS (
  SELECT count_if(n_flags >= 1) / count(*) AS flagged_share,
         sum(CASE WHEN n_flags >= 1 THEN money_questioned END) / sum(money_questioned) AS money_share_flagged,
         sum(CASE WHEN n_flags >= 1 THEN money_questioned END) AS money_on_flagged_checks,
         sum(money_questioned) AS money_all_checks
  FROM workspace.applebees_prod.mv_check_flags
), sa AS (
  SELECT sum(CASE WHEN rk <= 3 THEN n END) / sum(n) AS self_approval_share_top3, count(*) AS n_stores
  FROM (SELECT n_v1 + n_d2 AS n, row_number() OVER (ORDER BY n_v1 + n_d2 DESC) AS rk
        FROM workspace.applebees_prod.mv_store_flags)
), p AS (
  SELECT count(*) AS servers_all, count_if(n_methods = 3) AS servers_p1,
         avg(CASE WHEN n_methods = 3 THEN discount_above_expected END) AS p1_above_normal_per_server,
         avg(CASE WHEN n_methods = 0 THEN discount_above_expected END) AS unflagged_above_normal_per_server
  FROM workspace.applebees_prod.gold_review_priority
)
SELECT c.*, sa.*, p.*,
       p.p1_above_normal_per_server / p.unflagged_above_normal_per_server AS p1_vs_unflagged
FROM c CROSS JOIN sa CROSS JOIN p;

-- ── Dataset 18 · self_approval_stores ── 3 stores vs the other 124: self-approved voids and discounts (bar) ────────
WITH s AS (
  SELECT coalesce(l.location_name, string(f.location_id)) AS store, f.n_v1 + f.n_d2 AS self_approvals,
         row_number() OVER (ORDER BY f.n_v1 + f.n_d2 DESC) AS rk
  FROM workspace.applebees_prod.mv_store_flags f
  LEFT JOIN workspace.applebees_prod.mv_dim_location l ON l.location_id = f.location_id
)
SELECT CASE WHEN rk <= 3 THEN store ELSE concat('All other ', (SELECT count(*) - 3 FROM s), ' stores') END AS store,
       min(rk) AS sort_order, sum(self_approvals) AS self_approvals,
       sum(self_approvals) / (SELECT sum(self_approvals) FROM s) AS share_of_chain
FROM s GROUP BY 1 ORDER BY sort_order;

-- ── Dataset 19 · weekly_trend ── the red-flag rate week by week, full weeks only (area chart) ──────────────────────
-- Full weeks only (Monday to Sunday), so the partial first and last weeks do not look like changes.
SELECT week_start, count(*) AS checks, count_if(n_flags >= 1) AS flagged_checks,
       count_if(n_flags >= 1) / count(*) AS flagged_share,
       sum(CASE WHEN n_flags >= 1 THEN money_questioned END) AS money_on_flagged_checks
FROM workspace.applebees_prod.mv_check_flags
GROUP BY week_start HAVING count(DISTINCT business_date) = 7
ORDER BY week_start;

-- ── Dataset 20 · above_normal_by_priority ── the more methods agree, the further above normal (bar) ────────────────
-- Staff discount above what the forest expects for the same checks, per server, by review priority.
SELECT priority, n_methods, count(*) AS servers,
       sum(discount_above_expected) AS above_normal_usd,
       avg(discount_above_expected) AS above_normal_per_server,
       sum(discount_given) / sum(discount_expected) AS given_vs_expected
FROM workspace.applebees_prod.gold_review_priority
GROUP BY priority, n_methods ORDER BY n_methods DESC;

-- ── Dataset 21 · p1_servers ── the 8 servers all 3 methods agree on: expected vs given (custom dumbbell chart) ────
SELECT concat(coalesce(location_name, string(location_id)), ' · ', string(server_employee_id)) AS server_label,
       server_employee_id, location_name,
       round(discount_expected) AS expected, round(discount_given) AS given,
       round(discount_above_expected) AS above_normal,
       concat(format_number(given_vs_expected, 1), 'x normal') AS times_label
FROM workspace.applebees_prod.gold_review_priority
WHERE n_methods = 3
ORDER BY above_normal DESC;

-- ── Dataset 22 · action_summary ── one row: the 3 cards of page 1 (Review / Fix / Watch: how many, $ at stake) ────
-- Counters need one value per card, so the 3 kinds of action are side by side. Rows add up (a store's FIX CONTROL
-- dollars exclude its servers under REVIEW). expected_* = money at stake in the next 4 weeks if nothing is done.
SELECT count_if(action_type = 'REVIEW') AS review_actions,
       round(sum(CASE WHEN action_type = 'REVIEW' THEN dollars END)) AS review_dollars,
       round(sum(CASE WHEN action_type = 'REVIEW' THEN expected_next_4w END)) AS review_expected_4w,
       count_if(action_type = 'FIX CONTROL') AS fix_actions,
       round(sum(CASE WHEN action_type = 'FIX CONTROL' THEN dollars END)) AS fix_dollars,
       round(sum(CASE WHEN action_type = 'FIX CONTROL' THEN expected_next_4w END)) AS fix_expected_4w,
       count_if(action_type = 'WATCH') AS watch_actions,
       round(sum(CASE WHEN action_type = 'WATCH' THEN dollars END)) AS watch_dollars,
       round(sum(CASE WHEN action_type = 'WATCH' THEN expected_next_4w END)) AS watch_expected_4w
FROM workspace.applebees_prod.gold_action_queue;

-- ── Dataset 23 · action_queue ── every action, in order: who does what, why, and the dollars at stake (table) ──────
SELECT queue_rank, action_type, owner, subject_type, subject_id, location_name, why, next_step,
       round(dollars) AS dollars, dollars_meaning
FROM workspace.applebees_prod.gold_action_queue
ORDER BY queue_rank;

-- ── Dataset 24 · watch_list ── servers more likely than others to become high-risk in the next 4 weeks (table; coach, never accuse) ─
SELECT w.server_employee_id, coalesce(l.location_name, string(w.location_id)) AS location_name, w.watch_reason,
       w.band_a AS red_flags_band, w.band_b AS discount_band, w.why_watch,
       round(w.ratio_smooth_8w, 1) AS red_flags_vs_store, round(w.oe_smooth_8w, 1) AS discount_vs_normal,
       round(w.discount_above_expected_4w) AS above_normal_last_4_weeks, w.method_a, w.method_b, w.cutoff
FROM workspace.applebees_prod.gold_watch_list w
LEFT JOIN workspace.applebees_prod.mv_dim_location l ON l.location_id = w.location_id
WHERE w.on_watch
ORDER BY w.n_labels DESC, least(coalesce(w.rank_a, 1e9), coalesce(w.rank_b, 1e9));

-- ── Dataset 25 · watch_scorecard ── the honest test: on Jul 20 (never seen), model vs the simple rule (table) ──────
-- precision_top50 = of the 50 servers each method put on the watch list, the share who really became high-risk.
SELECT label_name, model, positives AS became_high_risk, rows AS servers, round(base_rate, 3) AS base_rate,
       round(precision_top50, 2) AS precision_top50, round(lift, 1) AS times_better_than_chance,
       round(pr_auc, 3) AS pr_auc, ci_low, ci_high, selected_model, model_wins_test
FROM workspace.applebees_prod.gold_watch_evaluation
WHERE split IN ('test', 'circularity')
ORDER BY label_name, precision_top50 DESC;

-- ── Dataset 26 · watch_walk_forward ── does it hold week after week? top-50 precision on 4 cut-offs (line chart) ───
SELECT label_name, cutoff, model, round(precision_top50, 2) AS precision_top50, round(base_rate, 3) AS base_rate
FROM workspace.applebees_prod.gold_watch_evaluation
WHERE split = 'walk_forward'
ORDER BY label_name, cutoff, model;

-- ── Dataset 27 · action_plan ── this week's plan: the most valuable actions that fit the hours the team has ───────
-- Four parameters, so the BI team sets its own effort (Data → this dataset → add parameters, type Numeric):
--   capacity_hours (default 20) · fix_hours (2) · review_hours (1) · watch_hours (0.25)
-- Value per hour = expected money in the next 4 weeks ÷ hours of work; the plan re-orders live when hours change.
-- Sensitivity (Dec 5): the order WITHIN each action type never depends on the hours; the share of money covered does
-- (21%-85% for a fix taking 8 h-1 h), so the dashboard shows the plan, not a headline percentage.
WITH a AS (
  SELECT *, CAST(CASE action_type WHEN 'FIX CONTROL' THEN :fix_hours WHEN 'REVIEW' THEN :review_hours
                                   ELSE :watch_hours END AS DOUBLE) AS hours
  FROM workspace.applebees_prod.gold_action_queue
), p AS (
  SELECT *, expected_next_4w / hours AS dollars_per_hour,
         row_number() OVER (ORDER BY expected_next_4w / hours DESC, action_order, subject_id) AS plan_order,
         sum(hours) OVER (ORDER BY expected_next_4w / hours DESC, action_order, subject_id
                          ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS hours_so_far
  FROM a
)
SELECT plan_order, action_type, owner, coalesce(location_name, string(location_id)) AS location_name, subject_id, why,
       next_step, round(expected_next_4w) AS expected_next_4_weeks, round(repeat_rate, 2) AS chance_it_continues,
       hours, round(dollars_per_hour) AS dollars_per_hour, hours_so_far, repeat_basis
FROM p
WHERE hours_so_far <= :capacity_hours
ORDER BY plan_order;

-- ── Dataset 28 · plan_summary ── one row: what this week's plan covers (counters next to the plan) ───────────────
-- Same four parameters as dataset 27 (same names, so one set of widgets drives both).
WITH a AS (
  SELECT *, CAST(CASE action_type WHEN 'FIX CONTROL' THEN :fix_hours WHEN 'REVIEW' THEN :review_hours
                                   ELSE :watch_hours END AS DOUBLE) AS hours
  FROM workspace.applebees_prod.gold_action_queue
), p AS (
  SELECT *, sum(hours) OVER (ORDER BY expected_next_4w / hours DESC, action_order, subject_id
                             ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS hours_so_far
  FROM a
)
SELECT count_if(hours_so_far <= :capacity_hours) AS actions_in_plan,
       sum(CASE WHEN hours_so_far <= :capacity_hours THEN hours END) AS hours_in_plan,
       round(sum(CASE WHEN hours_so_far <= :capacity_hours THEN expected_next_4w END)) AS expected_covered_4w,
       count_if(hours_so_far <= :capacity_hours AND action_type = 'FIX CONTROL') AS fixes,
       count_if(hours_so_far <= :capacity_hours AND action_type = 'REVIEW') AS reviews,
       count_if(hours_so_far <= :capacity_hours AND action_type = 'WATCH') AS watches
FROM p;
