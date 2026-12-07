-- GOLD · mv_discount_catalog — every discount name with its category and usage.
-- Value: the Pareto of discount dollars, and a place for the business to review the category mapping (OTHER rows).
CREATE OR REFRESH MATERIALIZED VIEW mv_discount_catalog
COMMENT 'GOLD. Discount names with rule-based category and usage stats. Grain: brand x discount_name x category x level.'
AS SELECT
  brand,
  upper(trim(discount_name))                            AS discount_name,
  discount_category, discount_level,
  count(*)                                              AS n_discounts,
  sum(discount_amt)                                     AS discount_amt,
  avg(discount_amt)                                     AS avg_discount_amt,
  count(DISTINCT employee_id)                           AS n_employees,
  count(DISTINCT location_id)                           AS n_locations,
  avg(CASE WHEN is_self_approved THEN 1 ELSE 0 END)     AS self_approved_rate,
  avg(CASE WHEN no_manager THEN 1 ELSE 0 END)           AS no_manager_rate
FROM st_discounts
WHERE has_value
GROUP BY ALL;
