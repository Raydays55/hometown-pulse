-- SQL alert "Hometown Pulse: stores to review this week" — created in Databricks SQL → Alerts (schedule: daily, after the job).
-- Condition: alert when the query returns at least 1 row (Alert on: COUNT of rows > 0). Email: the BI team.
--
-- A store is listed when, in the last 7 days of data, either:
--   1. CONTROL FAILURE: any self-approved void or discount (the POS let a server approve their own adjustment), or
--   2. RED-FLAG SPIKE: red-flag points per 100 checks at 2x the chain median or more, on at least 300 checks
--      (so a small store's quiet week cannot trigger it).
-- On the Aug 14-20 data it lists the 3 void-approval stores (87, 1, 141) and 4 stores at 2x the chain or more (54, 174, 65, 113).
WITH last7 AS (
  SELECT * FROM workspace.applebees_prod.mv_check_flags
  WHERE business_date > (SELECT max(business_date) FROM workspace.applebees_prod.mv_check_flags) - INTERVAL 7 DAYS
),
stores AS (
  SELECT brand, location_id, count(*) AS checks,
         count_if(flag_v1_self_approved_void OR flag_d2_self_approved_discount) AS self_approvals,
         100.0 * sum(flag_points) / count(*) AS points_per_100,
         sum(CASE WHEN n_flags >= 1 THEN money_questioned ELSE 0 END) AS money_on_flagged_checks
  FROM last7 GROUP BY brand, location_id
),
chain AS (SELECT percentile_approx(points_per_100, 0.5) AS median_points FROM stores)
SELECT s.location_id, l.location_name, s.checks, s.self_approvals,
       round(s.points_per_100 / c.median_points, 1) AS times_chain_median,
       round(s.money_on_flagged_checks) AS money_on_flagged_checks,
       CASE WHEN s.self_approvals > 0 THEN 'Control failure: self-approved voids or discounts'
            ELSE 'Red-flag spike vs the chain' END AS reason
FROM stores s CROSS JOIN chain c
LEFT JOIN workspace.applebees_prod.mv_dim_location l ON s.brand = l.brand AND s.location_id = l.location_id
WHERE s.self_approvals > 0 OR (s.points_per_100 >= 2 * c.median_points AND s.checks >= 300)
ORDER BY s.self_approvals DESC, times_chain_median DESC;
