-- GOLD · mv_employee_context — observed vs expected (O/E) per server, for the exact store/day/daypart mix they worked.
-- 1.0 = normal for their shifts, 2.0 = double. Small samples are shrunk toward 1.0 by adding the median server's
-- expected value to both sides, so a server with few checks can't look extreme by luck.
CREATE OR REFRESH MATERIALIZED VIEW mv_employee_context
COMMENT 'GOLD. Per-server observed vs expected (O/E) discounts and voids given the exact location/day/daypart mix worked. 1.0 = normal. Shrunk toward 1.0 for small samples (servers with >= 30 checks define the prior).'
AS WITH s AS (
  SELECT server_employee_id                                       AS employee_id,
         count(*)                                                 AS n_checks,
         sum(risky_discount_amt) AS obs_risky_discount_amt, sum(exp_risky_discount_amt) AS exp_risky_discount_amt,
         sum(void_amt)           AS obs_void_amt,           sum(exp_void_amt)           AS exp_void_amt,
         sum(n_discounts)        AS obs_n_discounts,        sum(exp_n_discounts)        AS exp_n_discounts,
         sum(n_voids)            AS obs_n_voids,            sum(exp_n_voids)            AS exp_n_voids,
         avg(CASE WHEN day_of_week IN (1, 7) THEN 1 ELSE 0 END)   AS weekend_share,
         avg(CASE WHEN daypart = 'LATE' THEN 1 ELSE 0 END)        AS late_share,
         avg(CASE WHEN daypart = 'DINNER' THEN 1 ELSE 0 END)      AS dinner_share
  FROM mv_check_context
  WHERE server_employee_id IS NOT NULL
  GROUP BY server_employee_id
),
prior AS (
  SELECT percentile(exp_risky_discount_amt, 0.5) AS p_risky, percentile(exp_void_amt, 0.5) AS p_void,
         percentile(exp_n_discounts, 0.5)        AS p_nd,    percentile(exp_n_voids, 0.5)  AS p_nv
  FROM s WHERE n_checks >= 30
)
SELECT s.*,
       try_divide(obs_risky_discount_amt + p_risky, exp_risky_discount_amt + p_risky) AS risky_discount_oe,
       try_divide(obs_void_amt + p_void,            exp_void_amt + p_void)            AS void_oe,
       try_divide(obs_n_discounts + p_nd,           exp_n_discounts + p_nd)           AS discount_count_oe,
       try_divide(obs_n_voids + p_nv,               exp_n_voids + p_nv)               AS void_count_oe
FROM s CROSS JOIN prior;
