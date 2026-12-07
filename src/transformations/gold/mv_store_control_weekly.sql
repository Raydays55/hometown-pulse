-- GOLD · mv_store_control_weekly — weekly control metrics per store (numerators + denominators).
-- Value: trends per store and the base for automated alerts ("did a control metric jump this week?").
-- The discretionary-discount comparison is FAIR: each store is compared with what the whole chain would have
-- discounted on the same days of week and dayparts (chain_expected_risky_amt).
CREATE OR REFRESH MATERIALIZED VIEW mv_store_control_weekly
COMMENT 'GOLD. Weekly store control metrics (counts and amounts) for trends and alerts. Grain: brand x location x week_start (Monday).'
AS WITH chain_cell AS (
  SELECT day_of_week, daypart, try_divide(sum(risky_discount_amt), sum(gross_sales)) AS chain_rate
  FROM mv_check_context GROUP BY ALL
),
ctx AS (
  SELECT c.brand, c.location_id, CAST(date_trunc('WEEK', c.business_date) AS DATE) AS week_start,
         count(*)                                                AS n_checks,
         sum(c.gross_sales)                                      AS gross_sales,
         sum(c.risky_discount_amt)                               AS risky_discount_amt,
         sum(c.gross_sales * coalesce(cc.chain_rate, 0))         AS chain_expected_risky_amt,
         sum(c.void_amt)                                         AS void_amt
  FROM mv_check_context c JOIN chain_cell cc USING (day_of_week, daypart)
  GROUP BY ALL
),
flags AS (   -- the SAME rules as the red flags (H2, P1 in src/common/signal_rules.py), so a store's count and its
            -- checks' flags always agree (before Dec 5 the scorecard had its own looser versions, which counted
            -- promotions and employee meals)
  SELECT location_id, CAST(date_trunc('WEEK', business_date) AS DATE) AS week_start,
         sum(CASE WHEN flag_h2_open_over_6h THEN 1 ELSE 0 END)   AS checks_open_over_6h,
         sum(CASE WHEN flag_p1_comp_and_tip THEN 1 ELSE 0 END)   AS comp_and_tip_checks
  FROM mv_check_flags GROUP BY ALL
),
disc AS (
  SELECT location_id, CAST(date_trunc('WEEK', business_date) AS DATE) AS week_start,
         count(*)                                                AS n_discounts,
         sum(CASE WHEN is_self_approved THEN 1 ELSE 0 END)       AS n_self_approved,
         -- staff-decided discounts with no manager at all (src/common/discount_rules.py RISKY_CATEGORIES); promotions
         -- applied by the system (online loyalty, gift-card bonus) need no manager and do not count
         sum(CASE WHEN no_manager AND discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL')
                  THEN 1 ELSE 0 END)                             AS n_no_manager,
         sum(CASE WHEN discount_category = 'MANAGER_COMP' THEN discount_amt ELSE 0 END) AS manager_comp_amt
  FROM st_discounts WHERE has_value GROUP BY ALL
),
voids AS (
  SELECT location_id, CAST(date_trunc('WEEK', business_date) AS DATE) AS week_start,
         count(*)                                                AS n_voids,
         sum(CASE WHEN is_self_approved THEN 1 ELSE 0 END)       AS n_self_approved_voids
  FROM st_voids GROUP BY ALL
)
SELECT ctx.brand, ctx.location_id, l.location_name, ctx.week_start,
       ctx.n_checks, ctx.gross_sales, ctx.risky_discount_amt, ctx.chain_expected_risky_amt, ctx.void_amt,
       coalesce(f.checks_open_over_6h, 0)  AS checks_open_over_6h,
       coalesce(f.comp_and_tip_checks, 0)  AS comp_and_tip_checks,
       coalesce(d.n_discounts, 0)          AS n_discounts,
       coalesce(d.n_self_approved, 0)      AS n_self_approved,
       coalesce(d.n_no_manager, 0)         AS n_no_manager,
       coalesce(d.manager_comp_amt, 0)     AS manager_comp_amt,
       coalesce(v.n_voids, 0)              AS n_voids,
       coalesce(v.n_self_approved_voids, 0) AS n_self_approved_voids,
       try_divide(ctx.risky_discount_amt, ctx.chain_expected_risky_amt) AS discretionary_discount_vs_chain,
       try_divide(d.n_self_approved, d.n_discounts)                     AS self_approval_rate,
       try_divide(d.n_no_manager, d.n_discounts)                        AS no_manager_rate,
       try_divide(ctx.void_amt, ctx.gross_sales)                        AS void_rate
FROM ctx
LEFT JOIN flags f USING (location_id, week_start)
LEFT JOIN disc d  USING (location_id, week_start)
LEFT JOIN voids v USING (location_id, week_start)
LEFT JOIN mv_dim_location l ON ctx.location_id = l.location_id;
