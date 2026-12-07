-- GOLD · mv_location_daily — daily KPIs per store and sales channel (sales, discounts, voids, tips).
-- Value: trends and dashboards. Roll up rates as sum(numerator) / sum(denominator), never by averaging percentages.
CREATE OR REFRESH MATERIALIZED VIEW mv_location_daily
COMMENT 'GOLD. Daily KPIs per location and sales channel. Grain: brand x location x business_date x channel.'
AS SELECT
  c.brand, c.location_id, l.location_name, c.business_date, c.day_name,
  coalesce(r.channel, 'UNKNOWN')                              AS channel,
  count(*)                                                    AS n_checks,
  sum(c.guest_count)                                          AS guests,
  sum(c.gross_sales)                                          AS gross_sales,
  sum(c.net_sales)                                            AS net_sales,
  sum(c.total_discount_amt)                                   AS discount_amt,
  sum(c.n_discounts)                                          AS n_discounts,
  sum(c.void_amt)                                             AS void_amt,
  sum(c.n_voids)                                              AS n_voids,
  sum(c.tip_amt)                                              AS tip_amt,
  sum(c.tax_amt)                                              AS tax_amt,
  try_divide(sum(c.total_discount_amt), sum(c.gross_sales))   AS discount_rate,
  try_divide(sum(c.void_amt), sum(c.gross_sales))             AS void_rate,
  try_divide(sum(c.tip_amt), sum(c.net_sales))                AS tip_rate
FROM st_checks_cleaned c
LEFT JOIN mv_dim_location l       ON c.location_id = l.location_id
LEFT JOIN mv_dim_revenue_center r ON c.revenue_center_id = r.revenue_center_id
GROUP BY ALL;
