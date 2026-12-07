-- GOLD · mv_store_control_scorecard — DECISION TABLE #2: "Which stores have weak controls?"
-- Users: Sun Holdings BI team → area / store managers. One row per store for the whole period: every control metric
-- compared with the chain, a RED / AMBER / GREEN status, plain-English top issues and a priority rank.
-- Manager-level signals live here (self-approvals, unapproved discounts, single-approver reliance, manager comps)
-- because they are fixed with store PROCESSES (e.g. managers approve with their own PIN), not by auditing one person.
--
-- A flag must be BOTH large AND not explainable by chance:
--   Rare control events (self-approved discounts and voids, staff discounts with no manager, checks open > 6 h
--   (rule H2), comp & tip (rule P1)):
--     expected = chain rate x the store's volume; excess z = (observed - expected) / sqrt(expected)  (Poisson)
--     RED   = observed >= 2.0x expected AND z >= 3      AMBER = observed >= 1.5x expected AND z >= 2
--   Money and share metrics (discretionary discounts vs chain for the same weekdays/dayparts, voided value,
--   manager comps, single-approver share):
--     RED   = >= 1.5x chain AND among the top 10% of stores   AMBER = >= 1.25x chain AND among the top 25%
-- Store status: RED (act now) = 2+ red flags OR one SEVERE flag (rare events >= 5x and z >= 5; money >= 2.5x and top 10%)
-- Priority within each status: control_risk_score = sum of (ratio - 1, capped at 10) over flags; red x1, amber x0.5
--               AMBER (watch) = any other flag · GREEN = in line with the chain
CREATE OR REFRESH MATERIALIZED VIEW mv_store_control_scorecard
COMMENT 'GOLD decision table. Store control scorecard: each control metric vs the chain, RED/AMBER/GREEN only when the excess is large and statistically significant, plain-English top issues and a priority rank. Grain: brand x location (whole period).'
AS WITH s AS (
  SELECT brand, location_id, first(location_name) AS location_name,
         min(week_start) AS period_start, date_add(max(week_start), 6) AS period_end,
         sum(n_checks) AS n_checks, sum(gross_sales) AS gross_sales, sum(n_discounts) AS n_discounts,
         sum(n_self_approved) AS n_self_approved, sum(n_no_manager) AS n_no_manager,
         sum(checks_open_over_6h) AS checks_open_over_6h, sum(comp_and_tip_checks) AS comp_and_tip_checks,
         sum(risky_discount_amt) AS risky_discount_amt, sum(chain_expected_risky_amt) AS chain_expected_risky_amt,
         sum(void_amt) AS void_amt, sum(manager_comp_amt) AS manager_comp_amt,
         sum(n_voids) AS n_voids, sum(n_self_approved_voids) AS n_self_approved_voids
  FROM mv_store_control_weekly GROUP BY brand, location_id
),
approver AS (   -- share of a store's approved discounts that come from its single busiest approver
  SELECT location_id, try_divide(max(n), sum(n)) AS top_approver_share
  FROM (SELECT location_id, manager_id, count(*) AS n FROM st_discounts WHERE NOT no_manager AND has_value GROUP BY ALL)
  GROUP BY location_id
),
base AS (
  SELECT s.*, coalesce(a.top_approver_share, 0) AS top_approver_share,
         try_divide(n_self_approved, n_discounts)                     AS self_approval_rate,
         try_divide(n_no_manager, n_discounts)                        AS no_manager_rate,
         try_divide(n_self_approved_voids, n_voids)                   AS void_self_approval_rate,
         1000 * checks_open_over_6h / n_checks                        AS open_over_6h_per_1k_checks,
         1000 * comp_and_tip_checks / n_checks                        AS comp_and_tip_per_1k_checks,
         try_divide(void_amt, gross_sales)                            AS void_rate,
         try_divide(manager_comp_amt, gross_sales)                    AS manager_comp_rate,
         -- expected counts if the store behaved like the chain (rare events)
         n_discounts * sum(n_self_approved) OVER () / sum(n_discounts) OVER ()      AS exp_self_approved,
         n_discounts * sum(n_no_manager) OVER () / sum(n_discounts) OVER ()         AS exp_no_manager,
         n_voids * sum(n_self_approved_voids) OVER () / sum(n_voids) OVER ()        AS exp_self_approved_voids,
         n_checks * sum(checks_open_over_6h) OVER () / sum(n_checks) OVER ()        AS exp_open_over_6h,
         n_checks * sum(comp_and_tip_checks) OVER () / sum(n_checks) OVER ()        AS exp_comp_and_tip
  FROM s LEFT JOIN approver a USING (location_id)
),
ratios AS (
  SELECT *,
         -- rare events: ratio to expected + Poisson excess z
         coalesce(try_divide(n_self_approved, exp_self_approved), 0)                   AS self_approval_x_chain,
         try_divide(n_self_approved - exp_self_approved, sqrt(exp_self_approved))      AS self_approval_z,
         coalesce(try_divide(n_no_manager, exp_no_manager), 0)                         AS no_manager_x_chain,
         try_divide(n_no_manager - exp_no_manager, sqrt(exp_no_manager))              AS no_manager_z,
         coalesce(try_divide(n_self_approved_voids, exp_self_approved_voids), 0)       AS void_self_approval_x_chain,
         try_divide(n_self_approved_voids - exp_self_approved_voids, sqrt(exp_self_approved_voids)) AS void_self_approval_z,
         coalesce(try_divide(checks_open_over_6h, exp_open_over_6h), 0)                AS open_over_6h_x_chain,
         try_divide(checks_open_over_6h - exp_open_over_6h, sqrt(exp_open_over_6h))    AS open_over_6h_z,
         coalesce(try_divide(comp_and_tip_checks, exp_comp_and_tip), 0)               AS comp_and_tip_x_chain,
         try_divide(comp_and_tip_checks - exp_comp_and_tip, sqrt(exp_comp_and_tip))   AS comp_and_tip_z,
         -- money / share metrics: ratio to chain (then ranked among stores)
         coalesce(try_divide(risky_discount_amt, chain_expected_risky_amt), 0)        AS discretionary_x_chain,
         coalesce(try_divide(void_rate, sum(void_amt) OVER () / sum(gross_sales) OVER ()), 0) AS void_x_chain,
         coalesce(try_divide(manager_comp_rate, sum(manager_comp_amt) OVER () / sum(gross_sales) OVER ()), 0)
                                                                                      AS manager_comp_x_chain,
         coalesce(try_divide(top_approver_share, avg(top_approver_share) OVER ()), 0) AS top_approver_x_chain
  FROM base
),
ranked AS (
  SELECT *,
         percent_rank() OVER (ORDER BY discretionary_x_chain) AS discretionary_pct_rank,
         percent_rank() OVER (ORDER BY void_x_chain)          AS void_pct_rank,
         percent_rank() OVER (ORDER BY manager_comp_x_chain)  AS manager_comp_pct_rank,
         percent_rank() OVER (ORDER BY top_approver_x_chain)  AS top_approver_pct_rank
  FROM ratios
),
flagged AS (
  SELECT *,
         filter(array(
           named_struct('issue', 'self-approved discounts', 'ratio', self_approval_x_chain,
             'status', CASE WHEN self_approval_x_chain >= 2 AND self_approval_z >= 3 THEN 'RED' WHEN self_approval_x_chain >= 1.5 AND self_approval_z >= 2 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(self_approval_x_chain >= 5 AND self_approval_z >= 5, false)),
           named_struct('issue', 'self-approved voids', 'ratio', void_self_approval_x_chain,
             'status', CASE WHEN void_self_approval_x_chain >= 2 AND void_self_approval_z >= 3 THEN 'RED' WHEN void_self_approval_x_chain >= 1.5 AND void_self_approval_z >= 2 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(void_self_approval_x_chain >= 5 AND void_self_approval_z >= 5, false)),
           named_struct('issue', 'staff discounts without manager approval', 'ratio', no_manager_x_chain,
             'status', CASE WHEN no_manager_x_chain >= 2 AND no_manager_z >= 3 THEN 'RED' WHEN no_manager_x_chain >= 1.5 AND no_manager_z >= 2 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(no_manager_x_chain >= 5 AND no_manager_z >= 5, false)),
           named_struct('issue', 'checks held open over 6 hours', 'ratio', open_over_6h_x_chain,
             'status', CASE WHEN open_over_6h_x_chain >= 2 AND open_over_6h_z >= 3 THEN 'RED' WHEN open_over_6h_x_chain >= 1.5 AND open_over_6h_z >= 2 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(open_over_6h_x_chain >= 5 AND open_over_6h_z >= 5, false)),
           named_struct('issue', 'comp-and-tip checks', 'ratio', comp_and_tip_x_chain,
             'status', CASE WHEN comp_and_tip_x_chain >= 2 AND comp_and_tip_z >= 3 THEN 'RED' WHEN comp_and_tip_x_chain >= 1.5 AND comp_and_tip_z >= 2 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(comp_and_tip_x_chain >= 5 AND comp_and_tip_z >= 5, false)),
           named_struct('issue', 'discretionary discounts (same weekdays and dayparts)', 'ratio', discretionary_x_chain,
             'status', CASE WHEN discretionary_x_chain >= 1.5 AND discretionary_pct_rank >= 0.9 THEN 'RED' WHEN discretionary_x_chain >= 1.25 AND discretionary_pct_rank >= 0.75 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(discretionary_x_chain >= 2.5 AND discretionary_pct_rank >= 0.9, false)),
           named_struct('issue', 'voided value', 'ratio', void_x_chain,
             'status', CASE WHEN void_x_chain >= 1.5 AND void_pct_rank >= 0.9 THEN 'RED' WHEN void_x_chain >= 1.25 AND void_pct_rank >= 0.75 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(void_x_chain >= 2.5 AND void_pct_rank >= 0.9, false)),
           named_struct('issue', 'manager comps', 'ratio', manager_comp_x_chain,
             'status', CASE WHEN manager_comp_x_chain >= 1.5 AND manager_comp_pct_rank >= 0.9 THEN 'RED' WHEN manager_comp_x_chain >= 1.25 AND manager_comp_pct_rank >= 0.75 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(manager_comp_x_chain >= 2.5 AND manager_comp_pct_rank >= 0.9, false)),
           named_struct('issue', 'approvals concentrated in one manager', 'ratio', top_approver_x_chain,
             'status', CASE WHEN top_approver_x_chain >= 1.5 AND top_approver_pct_rank >= 0.9 THEN 'RED' WHEN top_approver_x_chain >= 1.25 AND top_approver_pct_rank >= 0.75 THEN 'AMBER' ELSE 'GREEN' END,
             'severe', coalesce(top_approver_x_chain >= 2.5 AND top_approver_pct_rank >= 0.9, false))
         ), x -> x.status <> 'GREEN') AS issues
  FROM ranked
)
SELECT
  brand, location_id, location_name, period_start, period_end, n_checks, gross_sales, n_discounts,
  -- metric values
  self_approval_rate, n_self_approved, n_voids, void_self_approval_rate, n_self_approved_voids, no_manager_rate, n_no_manager, open_over_6h_per_1k_checks, checks_open_over_6h,
  comp_and_tip_per_1k_checks, comp_and_tip_checks, top_approver_share, risky_discount_amt, void_rate, manager_comp_rate,
  -- comparison with the chain (1.0 = same as the chain)
  round(self_approval_x_chain, 2) AS self_approval_x_chain, round(void_self_approval_x_chain, 2) AS void_self_approval_x_chain,
  round(no_manager_x_chain, 2) AS no_manager_x_chain,
  round(open_over_6h_x_chain, 2) AS open_over_6h_x_chain, round(comp_and_tip_x_chain, 2) AS comp_and_tip_x_chain,
  round(discretionary_x_chain, 2) AS discretionary_x_chain, round(void_x_chain, 2) AS void_x_chain,
  round(manager_comp_x_chain, 2) AS manager_comp_x_chain, round(top_approver_x_chain, 2) AS top_approver_x_chain,
  -- decision columns
  size(filter(issues, x -> x.status = 'RED'))   AS n_red_flags,
  size(filter(issues, x -> x.status = 'AMBER')) AS n_amber_flags,
  -- RED = act now: 2+ independent red flags, or one severe flag. AMBER = watch. GREEN = in line with the chain.
  CASE WHEN size(filter(issues, x -> x.status = 'RED')) >= 2 OR exists(issues, x -> x.severe) THEN 'RED'
       WHEN size(issues) > 0 THEN 'AMBER' ELSE 'GREEN' END AS overall_status,
  CASE WHEN size(issues) = 0 THEN 'No control metric significantly above chain levels'
       ELSE concat_ws('; ', transform(
              slice(array_sort(issues, (a, b) ->
                      CASE WHEN a.status = 'RED' AND b.status <> 'RED' THEN -1
                           WHEN b.status = 'RED' AND a.status <> 'RED' THEN 1
                           WHEN a.ratio > b.ratio THEN -1 WHEN a.ratio < b.ratio THEN 1 ELSE 0 END), 1, 3),
              x -> concat(x.issue, ' at ', format_number(x.ratio, 1), 'x the chain (', lower(x.status), ')')))
  END AS top_issues,
  -- severity: how far above the chain each flag is (capped at 10x per flag); red counts double vs amber
  round(aggregate(issues, 0D, (acc, x) -> acc + least(x.ratio - 1, 10D) * CASE WHEN x.status = 'RED' THEN 1D ELSE 0.5D END), 2)
                                                AS control_risk_score,
  row_number() OVER (ORDER BY CASE WHEN size(filter(issues, x -> x.status = 'RED')) >= 2 OR exists(issues, x -> x.severe)
                                   THEN 0 WHEN size(issues) > 0 THEN 1 ELSE 2 END,
                              aggregate(issues, 0D, (acc, x) -> acc + least(x.ratio - 1, 10D) * CASE WHEN x.status = 'RED' THEN 1D ELSE 0.5D END) DESC)
                                                AS priority_rank
FROM flagged;
