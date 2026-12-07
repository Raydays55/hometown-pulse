-- GOLD · mv_employee_features — one behavioral profile per server (input to the audit queue).
-- Each feature is a known way theft hides in restaurants:
--   discretionary discounts / voids (raw and context-adjusted O/E) · self-approval, no approval, single-approver reliance
--   "comp the food, keep the tip" · cash share · fast-closed or empty checks · late-night and round-amount discounts
CREATE OR REFRESH MATERIALIZED VIEW mv_employee_features
COMMENT 'GOLD. Per-server behavioral features for fraud screening (IDs only, no PII). O/E columns are context-adjusted: 1.0 = normal for the shifts worked.'
AS WITH emp_checks AS (
  SELECT
    first(brand)                                             AS brand,
    server_employee_id                                       AS employee_id,
    mode(location_id)                                        AS primary_location_id,
    count(*)                                                 AS n_checks,
    count(DISTINCT business_date)                            AS n_days_active,
    count(DISTINCT location_id)                              AS n_locations,
    min(business_date)                                       AS first_date,
    max(business_date)                                       AS last_date,
    sum(gross_sales)                                         AS gross_sales,
    sum(net_sales)                                           AS net_sales,
    avg(net_sales)                                           AS avg_check,
    sum(tip_amt)                                             AS tip_amt,
    avg(CASE WHEN n_item_lines = 0 THEN 1 ELSE 0 END)        AS zero_item_check_rate,
    avg(CASE WHEN duration_min < 3 THEN 1 ELSE 0 END)        AS fast_close_rate,
    avg(CASE WHEN paid_cash THEN 1 ELSE 0 END)               AS cash_check_rate,
    avg(CASE WHEN gross_sales > 0 AND total_discount_amt >= 0.5 * gross_sales THEN 1 ELSE 0 END) AS heavy_discount_rate,
    avg(CASE WHEN gross_sales > 0 AND total_discount_amt >= 0.5 * gross_sales AND tip_amt > 0 THEN 1 ELSE 0 END)
                                                             AS heavy_discount_tipped_rate
  FROM st_checks_cleaned
  WHERE server_employee_id IS NOT NULL
  GROUP BY server_employee_id
),
emp_pay AS (
  SELECT employee_id,
         try_divide(sum(CASE WHEN payment_group IN ('CARD', 'ONLINE_CARD') THEN tip_amt END),
                    sum(CASE WHEN payment_group IN ('CARD', 'ONLINE_CARD') THEN amount_ex_tip END)) AS card_tip_rate,
         try_divide(sum(CASE WHEN payment_group = 'CASH' THEN amount END), sum(amount))            AS cash_share
  FROM st_payments GROUP BY employee_id
),
emp_mgr AS (
  SELECT employee_id, max(n) / sum(n) AS top_manager_share
  FROM (SELECT employee_id, manager_id, count(*) AS n FROM st_discounts WHERE NOT no_manager AND has_value GROUP BY ALL)
  GROUP BY employee_id
),
emp_disc AS (
  SELECT
    employee_id,
    count(*)                                                                          AS n_discounts,
    sum(discount_amt)                                                                 AS discount_amt,
    sum(CASE WHEN discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL')
             THEN discount_amt ELSE 0 END)                                            AS risky_discount_amt,
    sum(CASE WHEN discount_category = 'MANAGER_COMP' THEN discount_amt ELSE 0 END)    AS manager_comp_amt,
    sum(CASE WHEN discount_category = 'SERVICE_RECOVERY' THEN discount_amt ELSE 0 END) AS service_recovery_amt,
    sum(CASE WHEN discount_category = 'EMPLOYEE_MEAL' THEN discount_amt ELSE 0 END)   AS employee_meal_amt,
    sum(CASE WHEN discount_category = 'PROMO_LOYALTY' THEN discount_amt ELSE 0 END)   AS promo_amt,
    sum(CASE WHEN upper(discount_name) = 'WALKOUT' THEN 1 ELSE 0 END)                 AS n_walkouts,
    sum(CASE WHEN is_self_approved THEN 1 ELSE 0 END)                                 AS n_self_approved,
    avg(CASE WHEN is_self_approved THEN 1 ELSE 0 END)                                 AS self_approved_rate,
    avg(CASE WHEN no_manager THEN 1 ELSE 0 END)                                       AS no_manager_rate,
    count(DISTINCT CASE WHEN NOT no_manager THEN manager_id END)                      AS n_distinct_managers,
    avg(CASE WHEN is_round_amount THEN 1 ELSE 0 END)                                  AS round_amount_rate,
    avg(CASE WHEN open_hour >= 22 OR open_hour < 4 THEN 1 ELSE 0 END)                 AS late_night_discount_rate
  FROM st_discounts WHERE has_value GROUP BY employee_id
),
emp_voids AS (
  SELECT employee_id, count(*) AS n_voids, sum(void_amt) AS void_amt,
         avg(CASE WHEN is_self_approved THEN 1 ELSE 0 END) AS void_self_approved_rate
  FROM st_voids GROUP BY employee_id
)
SELECT
  e.brand,
  e.employee_id,
  e.primary_location_id,
  l.location_name                                              AS primary_location_name,
  de.primary_job_id,
  de.is_deleted,
  e.first_date, e.last_date,
  e.n_checks, e.n_days_active, e.n_locations, e.gross_sales, e.net_sales, e.avg_check, e.tip_amt,
  coalesce(d.n_discounts, 0)                                   AS n_discounts,
  coalesce(d.discount_amt, 0)                                  AS discount_amt,
  coalesce(d.risky_discount_amt, 0)                            AS risky_discount_amt,
  coalesce(d.manager_comp_amt, 0)                              AS manager_comp_amt,
  coalesce(d.service_recovery_amt, 0)                          AS service_recovery_amt,
  coalesce(d.employee_meal_amt, 0)                             AS employee_meal_amt,
  coalesce(d.promo_amt, 0)                                     AS promo_amt,
  coalesce(d.n_walkouts, 0)                                    AS n_walkouts,
  coalesce(d.n_self_approved, 0)                               AS n_self_approved,
  coalesce(v.n_voids, 0)                                       AS n_voids,
  coalesce(v.void_amt, 0)                                      AS void_amt,
  coalesce(try_divide(d.discount_amt, e.gross_sales), 0)       AS discount_rate,
  coalesce(try_divide(d.risky_discount_amt, e.gross_sales), 0) AS risky_discount_rate,
  100 * coalesce(d.n_discounts, 0) / e.n_checks                AS discounts_per_100_checks,
  coalesce(d.self_approved_rate, 0)                            AS self_approved_rate,
  coalesce(d.no_manager_rate, 0)                               AS no_manager_rate,
  coalesce(m.top_manager_share, 0)                             AS top_manager_share,
  coalesce(d.n_distinct_managers, 0)                           AS n_distinct_managers,
  coalesce(d.round_amount_rate, 0)                             AS round_amount_rate,
  coalesce(d.late_night_discount_rate, 0)                      AS late_night_discount_rate,
  coalesce(try_divide(v.void_amt, e.gross_sales), 0)           AS void_rate,
  100 * coalesce(v.n_voids, 0) / e.n_checks                    AS voids_per_100_checks,
  coalesce(v.void_self_approved_rate, 0)                       AS void_self_approved_rate,
  p.card_tip_rate,
  coalesce(p.cash_share, 0)                                    AS cash_share,
  e.zero_item_check_rate, e.fast_close_rate, e.cash_check_rate, e.heavy_discount_rate, e.heavy_discount_tipped_rate,
  coalesce(ctx.risky_discount_oe, 1)                           AS risky_discount_oe,
  coalesce(ctx.void_oe, 1)                                     AS void_oe,
  coalesce(ctx.discount_count_oe, 1)                           AS discount_count_oe,
  coalesce(ctx.void_count_oe, 1)                               AS void_count_oe,
  ctx.exp_risky_discount_amt, ctx.obs_risky_discount_amt,
  ctx.weekend_share, ctx.dinner_share, ctx.late_share
FROM emp_checks e
LEFT JOIN emp_disc d             ON e.employee_id = d.employee_id
LEFT JOIN emp_voids v            ON e.employee_id = v.employee_id
LEFT JOIN emp_pay p              ON e.employee_id = p.employee_id
LEFT JOIN emp_mgr m              ON e.employee_id = m.employee_id
LEFT JOIN mv_dim_employee de     ON e.employee_id = de.employee_id
LEFT JOIN mv_dim_location l      ON e.primary_location_id = l.location_id
LEFT JOIN mv_employee_context ctx ON e.employee_id = ctx.employee_id;
