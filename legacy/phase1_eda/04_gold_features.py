# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Gold — business aggregates and fraud features
# MAGIC
# MAGIC **Gold = tables shaped for a question.** These feed the charts (05), the models (06), the AI/BI dashboard and Genie.
# MAGIC
# MAGIC | Table | Grain | Used for |
# MAGIC |---|---|---|
# MAGIC | `gold_location_daily` | location × day × channel | Sales/discount/void/tip trends, dashboard |
# MAGIC | `gold_discount_catalog` | discount name × level | Pareto of discounts, reviewing the category mapping |
# MAGIC | `gold_manager_approvals` | manager | Who approves discounts/voids, and for whom |
# MAGIC | `gold_check_context` | check | Context cell (store × day × daypart) + expected discount/void → bias control |
# MAGIC | `gold_location_profile` | location | Store busyness quartile and baseline rates |
# MAGIC | `gold_employee_context` | employee (server) | Observed vs expected (O/E) discounts and voids |
# MAGIC | `gold_employee_features` | employee (server) | Behavior profile → outliers & clustering |
# MAGIC
# MAGIC **Ratios:** always aggregate the numerator and denominator first, then divide (`sum(discount)/sum(gross)`) —
# MAGIC never average per-row percentages. `try_divide` returns NULL instead of failing when the denominator is 0.

# COMMAND ----------

# MAGIC %run ./00_setup

# COMMAND ----------

risky_list = ", ".join(f"'{c}'" for c in RISKY_DISCOUNT_CATEGORIES)

# COMMAND ----------

# MAGIC %md
# MAGIC ## gold_location_daily

# COMMAND ----------

spark.sql("""
CREATE OR REPLACE TABLE gold_location_daily
COMMENT 'Daily KPIs per location and sales channel. Compute rates as sum(numerator)/sum(denominator) when rolling up.'
AS
SELECT
  c.location_id, l.location_name, c.business_date, c.day_name,
  coalesce(r.channel, 'UNKNOWN')            AS channel,
  count(*)                                  AS n_checks,
  sum(c.guest_count)                        AS guests,
  sum(c.gross_sales)                        AS gross_sales,
  sum(c.net_sales)                          AS net_sales,
  sum(c.total_discount_amt)                 AS discount_amt,
  sum(c.n_discounts)                        AS n_discounts,
  sum(c.void_amt)                           AS void_amt,
  sum(c.n_voids)                            AS n_voids,
  sum(c.tip_amt)                            AS tip_amt,
  sum(c.tax_amt)                            AS tax_amt,
  try_divide(sum(c.total_discount_amt), sum(c.gross_sales)) AS discount_rate,
  try_divide(sum(c.void_amt), sum(c.gross_sales))           AS void_rate,
  try_divide(sum(c.tip_amt), sum(c.net_sales))              AS tip_rate
FROM silver_checks c
LEFT JOIN dim_location l       ON c.location_id = l.location_id
LEFT JOIN dim_revenue_center r ON c.revenue_center_id = r.revenue_center_id
GROUP BY ALL
""")

# COMMAND ----------

# MAGIC %md
# MAGIC ## gold_discount_catalog

# COMMAND ----------

spark.sql("""
CREATE OR REPLACE TABLE gold_discount_catalog
COMMENT 'Every discount name with its rule-based category and usage stats. Review OTHER rows to refine the mapping.'
AS
SELECT
  discount_name, discount_category, discount_level,
  count(*)                                       AS n_discounts,
  sum(discount_amt)                              AS discount_amt,
  avg(discount_amt)                              AS avg_discount_amt,
  count(DISTINCT employee_id)                    AS n_employees,
  count(DISTINCT location_id)                    AS n_locations,
  avg(CASE WHEN is_self_approved THEN 1 ELSE 0 END) AS self_approved_rate,
  avg(CASE WHEN no_manager THEN 1 ELSE 0 END)       AS no_manager_rate
FROM silver_discounts
GROUP BY ALL
""")
display(spark.sql("SELECT * FROM gold_discount_catalog ORDER BY discount_amt DESC LIMIT 30"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## gold_manager_approvals
# MAGIC A manager who approves a lot of discretionary discounts — concentrated on a few employees — is a classic
# MAGIC collusion signal.

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE gold_manager_approvals
COMMENT 'Discount approvals per manager (manager_id = 0 excluded).'
AS
WITH per_pair AS (
  SELECT manager_id, employee_id, count(*) AS n
  FROM silver_discounts WHERE NOT no_manager GROUP BY ALL
),
top_pair AS (
  SELECT manager_id, max(n) AS top_employee_n FROM per_pair GROUP BY manager_id
)
SELECT
  d.manager_id,
  mode(d.location_id)                                         AS primary_location_id,
  count(*)                                                    AS n_approvals,
  sum(d.discount_amt)                                         AS approved_amt,
  sum(CASE WHEN d.discount_category IN ({risky_list}) THEN d.discount_amt ELSE 0 END) AS approved_risky_amt,
  count(DISTINCT d.employee_id)                               AS n_employees,
  avg(CASE WHEN d.is_self_approved THEN 1 ELSE 0 END)         AS self_approved_rate,
  try_divide(max(t.top_employee_n), count(*))                 AS top_employee_share
FROM silver_discounts d
JOIN top_pair t ON d.manager_id = t.manager_id
WHERE NOT d.no_manager
GROUP BY d.manager_id
""")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Context bias: day of week × daypart × store
# MAGIC
# MAGIC **Problem (raised by Sun Holdings):** a server who mostly works busy Sunday dinners at a crowded store will give
# MAGIC more discounts than a server on quiet Tuesday lunches — *without* doing anything wrong. Comparing raw rates
# MAGIC would wrongly flag the first one.
# MAGIC
# MAGIC **Method — observed vs expected (O/E), a.k.a. indirect standardization:**
# MAGIC 1. Split every check into a **context cell** = location × day of week × daypart.
# MAGIC 2. Each cell has its normal rates (e.g., discretionary discount $ per $ of gross sales).
# MAGIC 3. A check's **expected** discount = its gross sales × its cell's rate. Sum over a server's checks.
# MAGIC 4. **O/E = observed ÷ expected.** 1.0 = normal for the exact shifts and store they worked; 2.0 = double.
# MAGIC 5. Small samples are pulled toward 1.0 (shrinkage: add the median server's expected value to both sides), so a
# MAGIC    server with very few checks can't get an extreme O/E by luck.
# MAGIC
# MAGIC Dayparts (by the hour the check was opened): LUNCH 5–14 · AFTERNOON 15–16 · DINNER 17–20 · LATE 21–4.

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE gold_check_context
COMMENT 'One row per check with its context cell (location x day_of_week x daypart) and EXPECTED discount/void values from that cell. Basis for O/E (observed vs expected) metrics.'
AS
WITH chk_disc AS (
  SELECT check_key,
         sum(CASE WHEN discount_category IN ({risky_list}) THEN discount_amt ELSE 0 END) AS risky_discount_amt,
         count(*)                                                                       AS n_discounts
  FROM silver_discounts GROUP BY check_key
),
chk AS (
  SELECT c.check_key, c.location_id, c.business_date, c.day_of_week, c.day_name, c.open_hour,
         CASE WHEN c.open_hour BETWEEN 5 AND 14  THEN 'LUNCH'
              WHEN c.open_hour BETWEEN 15 AND 16 THEN 'AFTERNOON'
              WHEN c.open_hour BETWEEN 17 AND 20 THEN 'DINNER'
              ELSE 'LATE' END                                       AS daypart,
         c.server_employee_id, c.gross_sales, c.void_amt, c.n_voids,
         coalesce(d.risky_discount_amt, 0)                          AS risky_discount_amt,
         coalesce(d.n_discounts, 0)                                 AS n_discounts
  FROM silver_checks c LEFT JOIN chk_disc d ON c.check_key = d.check_key
  WHERE c.open_hour IS NOT NULL
),
cell AS (
  SELECT location_id, day_of_week, daypart,
         count(*)                                                   AS cell_checks,
         try_divide(sum(risky_discount_amt), sum(gross_sales))      AS cell_risky_rate,
         try_divide(sum(void_amt), sum(gross_sales))                AS cell_void_rate,
         avg(n_discounts)                                           AS cell_discounts_per_check,
         avg(n_voids)                                               AS cell_voids_per_check
  FROM chk GROUP BY ALL
)
SELECT chk.*, cell.cell_checks,
       chk.gross_sales * coalesce(cell.cell_risky_rate, 0)          AS exp_risky_discount_amt,
       chk.gross_sales * coalesce(cell.cell_void_rate, 0)           AS exp_void_amt,
       cell.cell_discounts_per_check                                AS exp_n_discounts,
       cell.cell_voids_per_check                                    AS exp_n_voids
FROM chk JOIN cell USING (location_id, day_of_week, daypart)
""")

spark.sql("""
CREATE OR REPLACE TABLE gold_location_profile
COMMENT 'Store busyness (avg checks per day, quartile 1 = quietest, 4 = busiest) and baseline rates per location.'
AS
WITH l AS (
  SELECT location_id, count(*) / count(DISTINCT business_date) AS avg_checks_per_day,
         try_divide(sum(risky_discount_amt), sum(gross_sales)) AS risky_discount_rate,
         try_divide(sum(void_amt), sum(gross_sales))           AS void_rate
  FROM gold_check_context GROUP BY location_id
)
SELECT l.*, d.location_name, ntile(4) OVER (ORDER BY avg_checks_per_day) AS busyness_quartile
FROM l LEFT JOIN dim_location d USING (location_id)
""")

spark.sql(f"""
CREATE OR REPLACE TABLE gold_employee_context
COMMENT 'Per-server observed vs expected (O/E) discounts and voids given the exact location/day/daypart mix they worked. 1.0 = normal for their shifts. Shrunk toward 1.0 for small samples.'
AS
WITH s AS (
  SELECT server_employee_id                                       AS employee_id,
         count(*)                                                 AS n_checks,
         sum(risky_discount_amt) AS obs_risky_discount_amt, sum(exp_risky_discount_amt) AS exp_risky_discount_amt,
         sum(void_amt)           AS obs_void_amt,           sum(exp_void_amt)           AS exp_void_amt,
         sum(n_discounts)        AS obs_n_discounts,        sum(exp_n_discounts)        AS exp_n_discounts,
         sum(n_voids)            AS obs_n_voids,            sum(exp_n_voids)            AS exp_n_voids,
         avg(CASE WHEN day_of_week IN (1, 7) THEN 1 ELSE 0 END)   AS weekend_share,
         avg(CASE WHEN daypart = 'LATE' THEN 1 ELSE 0 END)        AS late_share,
         avg(CASE WHEN daypart = 'DINNER' THEN 1 ELSE 0 END)      AS dinner_share
  FROM gold_check_context
  WHERE server_employee_id IS NOT NULL
  GROUP BY server_employee_id
),
prior AS (   -- shrinkage strength = the median server's expected value (servers with enough checks)
  SELECT percentile(exp_risky_discount_amt, 0.5) AS p_risky, percentile(exp_void_amt, 0.5) AS p_void,
         percentile(exp_n_discounts, 0.5)        AS p_nd,    percentile(exp_n_voids, 0.5)  AS p_nv
  FROM s WHERE n_checks >= {MIN_CHECKS_FOR_MODEL}
)
SELECT s.*,
       try_divide(obs_risky_discount_amt + p_risky, exp_risky_discount_amt + p_risky) AS risky_discount_oe,
       try_divide(obs_void_amt + p_void,            exp_void_amt + p_void)            AS void_oe,
       try_divide(obs_n_discounts + p_nd,           exp_n_discounts + p_nd)           AS discount_count_oe,
       try_divide(obs_n_voids + p_nv,              exp_n_voids + p_nv)               AS void_count_oe
FROM s CROSS JOIN prior
""")

display(spark.sql("""
  SELECT daypart, day_name, round(100 * try_divide(sum(risky_discount_amt), sum(gross_sales)), 2) AS risky_discount_per_100,
         count(*) AS checks
  FROM gold_check_context GROUP BY ALL ORDER BY risky_discount_per_100 DESC
"""))

# COMMAND ----------

# MAGIC %md
# MAGIC ## gold_employee_features — one behavioral profile per server
# MAGIC
# MAGIC | Feature | Why it can signal fraud |
# MAGIC |---|---|
# MAGIC | `discount_rate`, `risky_discount_rate` | Giving away more value than peers (manager comps, service recovery, employee meals) |
# MAGIC | `discounts_per_100_checks`, `voids_per_100_checks`, `void_rate` | Frequency of value-removing actions |
# MAGIC | `self_approved_rate`, `no_manager_rate`, `top_manager_share` | Weak or concentrated approval controls |
# MAGIC | `card_tip_rate`, `heavy_discount_tipped_rate` | "Comp the food, keep the tip"; inflated tips |
# MAGIC | `cash_share` | Cash is easier to pocket after a void/discount |
# MAGIC | `fast_close_rate`, `zero_item_check_rate` | Checks opened and closed quickly / empty checks |
# MAGIC | `late_night_discount_rate`, `round_amount_rate` | Discounts at closing time; round (made-up) amounts |
# MAGIC | `risky_discount_oe`, `void_oe`, `discount_count_oe`, `void_count_oe` | **Context-adjusted**: observed ÷ expected for the exact store/day/daypart mix worked (1.0 = normal) |
# MAGIC | `weekend_share`, `dinner_share`, `late_share` | Shift mix — explains part of the raw differences |

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE gold_employee_features
COMMENT 'Per-server behavioral features for fraud screening. Employees are identified by ID only (no PII).'
AS
WITH emp_checks AS (
  SELECT
    server_employee_id                                       AS employee_id,
    mode(location_id)                                        AS primary_location_id,
    count(*)                                                 AS n_checks,
    count(DISTINCT business_date)                            AS n_days_active,
    count(DISTINCT location_id)                              AS n_locations,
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
  FROM silver_checks
  WHERE server_employee_id IS NOT NULL
  GROUP BY server_employee_id
),
emp_pay AS (
  SELECT
    employee_id,
    try_divide(sum(CASE WHEN payment_group IN ('CARD', 'ONLINE_CARD') THEN tip_amt END),
               sum(CASE WHEN payment_group IN ('CARD', 'ONLINE_CARD') THEN amount_ex_tip END)) AS card_tip_rate,
    try_divide(sum(CASE WHEN payment_group = 'CASH' THEN amount END), sum(amount))            AS cash_share
  FROM silver_payments GROUP BY employee_id
),
emp_mgr AS (
  SELECT employee_id, max(n) / sum(n) AS top_manager_share
  FROM (SELECT employee_id, manager_id, count(*) AS n FROM silver_discounts WHERE NOT no_manager GROUP BY ALL)
  GROUP BY employee_id
),
emp_disc AS (
  SELECT
    employee_id,
    count(*)                                                                         AS n_discounts,
    sum(discount_amt)                                                                AS discount_amt,
    sum(CASE WHEN discount_category IN ({risky_list}) THEN discount_amt ELSE 0 END)  AS risky_discount_amt,
    sum(CASE WHEN discount_category = 'MANAGER_COMP' THEN discount_amt ELSE 0 END)   AS manager_comp_amt,
    sum(CASE WHEN discount_category = 'SERVICE_RECOVERY' THEN discount_amt ELSE 0 END) AS service_recovery_amt,
    sum(CASE WHEN discount_category = 'EMPLOYEE_MEAL' THEN discount_amt ELSE 0 END)  AS employee_meal_amt,
    sum(CASE WHEN discount_category = 'PROMO_LOYALTY' THEN discount_amt ELSE 0 END)  AS promo_amt,
    sum(CASE WHEN upper(discount_name) = 'WALKOUT' THEN 1 ELSE 0 END)                AS n_walkouts,
    avg(CASE WHEN is_self_approved THEN 1 ELSE 0 END)                                AS self_approved_rate,
    avg(CASE WHEN no_manager THEN 1 ELSE 0 END)                                      AS no_manager_rate,
    count(DISTINCT CASE WHEN NOT no_manager THEN manager_id END)                     AS n_distinct_managers,
    avg(CASE WHEN is_round_amount THEN 1 ELSE 0 END)                                 AS round_amount_rate,
    avg(CASE WHEN open_hour >= 22 OR open_hour < 4 THEN 1 ELSE 0 END)                AS late_night_discount_rate
  FROM silver_discounts GROUP BY employee_id
),
emp_voids AS (
  SELECT employee_id, count(*) AS n_voids, sum(void_amt) AS void_amt,
         avg(CASE WHEN is_self_approved THEN 1 ELSE 0 END) AS void_self_approved_rate
  FROM silver_voids GROUP BY employee_id
)
SELECT
  e.employee_id,
  e.primary_location_id,
  l.location_name                                              AS primary_location_name,
  de.primary_job_id,
  de.is_deleted,
  e.n_checks, e.n_days_active, e.n_locations, e.gross_sales, e.net_sales, e.avg_check, e.tip_amt,
  coalesce(d.n_discounts, 0)                                   AS n_discounts,
  coalesce(d.discount_amt, 0)                                  AS discount_amt,
  coalesce(d.risky_discount_amt, 0)                            AS risky_discount_amt,
  coalesce(d.manager_comp_amt, 0)                              AS manager_comp_amt,
  coalesce(d.service_recovery_amt, 0)                          AS service_recovery_amt,
  coalesce(d.employee_meal_amt, 0)                             AS employee_meal_amt,
  coalesce(d.promo_amt, 0)                                     AS promo_amt,
  coalesce(d.n_walkouts, 0)                                    AS n_walkouts,
  coalesce(v.n_voids, 0)                                       AS n_voids,
  coalesce(v.void_amt, 0)                                      AS void_amt,
  -- rates (features)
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
  -- context-adjusted (observed / expected for the shifts actually worked)
  coalesce(ctx.risky_discount_oe, 1)                           AS risky_discount_oe,
  coalesce(ctx.void_oe, 1)                                     AS void_oe,
  coalesce(ctx.discount_count_oe, 1)                           AS discount_count_oe,
  coalesce(ctx.void_count_oe, 1)                               AS void_count_oe,
  ctx.exp_risky_discount_amt, ctx.obs_risky_discount_amt,
  ctx.weekend_share, ctx.dinner_share, ctx.late_share
FROM emp_checks e
LEFT JOIN emp_disc d      ON e.employee_id = d.employee_id
LEFT JOIN emp_voids v     ON e.employee_id = v.employee_id
LEFT JOIN emp_pay p       ON e.employee_id = p.employee_id
LEFT JOIN emp_mgr m       ON e.employee_id = m.employee_id
LEFT JOIN dim_employee de ON e.employee_id = de.employee_id
LEFT JOIN dim_location l  ON e.primary_location_id = l.location_id
LEFT JOIN gold_employee_context ctx ON e.employee_id = ctx.employee_id
""")

display(spark.sql(f"""
  SELECT count(*) AS employees,
         sum(CASE WHEN n_checks >= {MIN_CHECKS_FOR_MODEL} THEN 1 ELSE 0 END) AS employees_with_enough_checks,
         percentile(discount_rate, 0.5) AS median_discount_rate,
         percentile(void_rate, 0.5)     AS median_void_rate,
         percentile(card_tip_rate, 0.5) AS median_card_tip_rate,
         percentile(risky_discount_oe, 0.5) AS median_risky_discount_oe   -- should be close to 1.0
  FROM gold_employee_features
"""))
