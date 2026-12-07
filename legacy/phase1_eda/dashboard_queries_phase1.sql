-- =====================================================================================================================
-- AI/BI Dashboard — "Applebee's Fraud Risk — EDA"
-- Each block below = one DATASET in the dashboard (Dashboards → Create → Data tab → "Create from SQL").
-- Paste one query per dataset and give it the name shown. Widget suggestions follow each query.
-- Catalog/schema: workspace.applebees
-- =====================================================================================================================


-- ---------------------------------------------------------------------------------------------------------------------
-- Dataset: ds_location_daily        (drives KPIs, trends and the global filters)
-- ---------------------------------------------------------------------------------------------------------------------
SELECT business_date, location_name, channel, n_checks, guests, gross_sales, net_sales, discount_amt, n_discounts,
       void_amt, n_voids, tip_amt
FROM workspace.applebees.gold_location_daily;

-- Filters (top row of the page; apply to ALL datasets that have the field):
--   * Date range  → business_date
--   * Multi-select → location_name
--   * Multi-select → channel
-- Counters (use "custom calculation" measures so ratios are sum/sum, not an average of percentages):
--   * Net sales            = SUM(net_sales)
--   * Discount rate        = SUM(discount_amt) / SUM(gross_sales)          format: percent
--   * Void rate            = SUM(void_amt) / SUM(gross_sales)              format: percent
--   * Tip rate             = SUM(tip_amt) / SUM(net_sales)                 format: percent
--   * Checks               = SUM(n_checks)
-- Line chart: x = business_date (daily), y = SUM(discount_amt)/SUM(gross_sales)   → "Daily discount rate"
-- Bar chart:  x = location_name (sort desc, top 25), y = SUM(discount_amt)/SUM(gross_sales)


-- ---------------------------------------------------------------------------------------------------------------------
-- Dataset: ds_discounts
-- ---------------------------------------------------------------------------------------------------------------------
SELECT d.business_date, l.location_name, coalesce(r.channel, 'UNKNOWN') AS channel,
       d.discount_category, upper(trim(d.discount_name)) AS discount_name, d.discount_level,
       d.discount_amt, d.open_hour, d.is_self_approved, d.no_manager, d.employee_id, d.manager_id
FROM workspace.applebees.silver_discounts d
LEFT JOIN workspace.applebees.dim_location l USING (location_id)
LEFT JOIN workspace.applebees.dim_revenue_center r USING (revenue_center_id);

-- Bar (stacked off): y = discount_category, x = SUM(discount_amt)
-- Bar: y = discount_name (top 15 by SUM(discount_amt)), color = discount_category
-- Heatmap: x = open_hour, y = discount_category, color = SUM(discount_amt)
-- Counter: Self-approved discounts = COUNT_IF(is_self_approved)      Counter: No-manager discounts = COUNT_IF(no_manager)


-- ---------------------------------------------------------------------------------------------------------------------
-- Dataset: ds_risk_servers          (output of notebook 06)
-- ---------------------------------------------------------------------------------------------------------------------
SELECT risk_rank, employee_id, primary_location_name AS location_name, cluster_name, n_checks,
       round(gross_sales, 0) AS gross_sales, round(risky_discount_rate, 4) AS risky_discount_rate,
       round(void_rate, 4) AS void_rate, round(card_tip_rate, 4) AS card_tip_rate,
       round(peer_risk_score, 2) AS peer_risk_score, round(anomaly_score, 3) AS anomaly_score,
       round(risk_score, 3) AS risk_score, top_reasons
FROM workspace.applebees.gold_employee_risk_scores
WHERE risk_rank <= 200;

-- Table widget sorted by risk_rank (title: "Servers to audit first — leads, not proof")
-- Scatter: x = risky_discount_rate, y = void_rate, size = gross_sales, tooltip = employee_id, top_reasons
-- Bar: x = cluster_name, y = COUNT(*)


-- ---------------------------------------------------------------------------------------------------------------------
-- Dataset: ds_suspicious_checks     ("comp the food, keep the tip")
-- ---------------------------------------------------------------------------------------------------------------------
SELECT c.business_date, l.location_name, coalesce(r.channel, 'UNKNOWN') AS channel, c.check_key,
       c.server_employee_id, c.open_ts, round(c.duration_min, 1) AS duration_min,
       round(c.gross_sales, 2) AS gross_sales, round(c.total_discount_amt, 2) AS discount_amt,
       round(c.tip_amt, 2) AS tip_amt,
       round(c.total_discount_amt / c.gross_sales, 3) AS discount_share,
       round(c.tip_amt / c.gross_sales, 3)            AS tip_share_of_gross
FROM workspace.applebees.silver_checks c
LEFT JOIN workspace.applebees.dim_location l USING (location_id)
LEFT JOIN workspace.applebees.dim_revenue_center r USING (revenue_center_id)
WHERE c.gross_sales > 0
  AND c.total_discount_amt >= 0.5 * c.gross_sales
  AND c.tip_amt >= 0.2 * c.gross_sales;

-- Counter: COUNT(*)  ·  Bar: location_name by COUNT(*) (top 15)  ·  Table: all rows, sorted by tip_amt desc


-- ---------------------------------------------------------------------------------------------------------------------
-- Dataset: ds_data_quality          (latest run of notebook 03)
-- ---------------------------------------------------------------------------------------------------------------------
SELECT dimension, rule_id, description, round(value, 2) AS value, status
FROM workspace.applebees.dq_results
WHERE run_ts = (SELECT max(run_ts) FROM workspace.applebees.dq_results)
ORDER BY CASE status WHEN 'FAIL' THEN 1 WHEN 'WARN' THEN 2 WHEN 'INFO' THEN 3 ELSE 4 END, dimension, rule_id;

-- Put this on a second page "Data quality". Table widget; color the status column (FAIL red, WARN amber, PASS green).
