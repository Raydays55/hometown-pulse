-- GOLD · mv_location_profile — store busyness (avg checks per day) and baseline rates.
-- Value: shows the second context bias (quieter stores discount more) and lets the BI team segment stores.
CREATE OR REFRESH MATERIALIZED VIEW mv_location_profile
COMMENT 'GOLD. Store busyness (avg checks/day; quartile 1 = quietest, 4 = busiest) and baseline discretionary discount and void rates.'
AS WITH l AS (
  SELECT first(brand) AS brand, location_id,
         count(*) / count(DISTINCT business_date)                AS avg_checks_per_day,
         try_divide(sum(risky_discount_amt), sum(gross_sales))   AS risky_discount_rate,
         try_divide(sum(void_amt), sum(gross_sales))             AS void_rate
  FROM mv_check_context GROUP BY location_id
)
SELECT l.*, d.location_name, ntile(4) OVER (ORDER BY avg_checks_per_day) AS busyness_quartile
FROM l LEFT JOIN mv_dim_location d USING (location_id);
