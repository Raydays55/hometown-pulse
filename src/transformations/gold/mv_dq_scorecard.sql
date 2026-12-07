-- GOLD · mv_dq_scorecard — table-level data-quality checks (uniqueness, completeness, integrity, consistency).
-- Row-level rules live on each table as expectations; these checks need the WHOLE table (e.g. duplicates), so they
-- are computed here and enforced with expectations. A duplicate check key FAILS the pipeline update on purpose:
-- downstream tables would double-count money.
CREATE OR REFRESH MATERIALIZED VIEW mv_dq_scorecard (
  CONSTRAINT data_loaded                    EXPECT (total_checks > 0)                ON VIOLATION FAIL UPDATE,
  CONSTRAINT no_duplicate_check_keys        EXPECT (duplicate_check_keys = 0)        ON VIOLATION FAIL UPDATE,
  CONSTRAINT nothing_quarantined            EXPECT (quarantined_checks = 0),
  CONSTRAINT payments_reconcile             EXPECT (reconciliation_mismatch_pct <= 1.0),
  CONSTRAINT all_items_in_catalog           EXPECT (orphan_item_lines = 0),
  CONSTRAINT all_locations_known            EXPECT (orphan_location_checks = 0),
  CONSTRAINT servers_known                  EXPECT (orphan_server_pct <= 1.0),
  CONSTRAINT no_sales_after_store_closed    EXPECT (checks_after_store_closed = 0),
  CONSTRAINT discount_categories_recognized EXPECT (other_category_discount_pct <= 2.0)
)
COMMENT 'GOLD. One-row data-quality scorecard per pipeline update: volumes, uniqueness, reconciliation and referential integrity, enforced by expectations.'
AS WITH chk AS (
  SELECT count(*)                                                          AS total_checks,
         count(*) - count(DISTINCT check_key)                              AS duplicate_check_keys,
         count(DISTINCT business_date)                                     AS days_loaded,
         min(business_date)                                                AS first_business_date,
         max(business_date)                                                AS last_business_date,
         count(DISTINCT location_id)                                       AS locations_with_sales,
         100 * avg(CASE WHEN n_payments > 0 AND abs(reconciliation_diff) > 0.05 THEN 1 ELSE 0 END)
                                                                           AS reconciliation_mismatch_pct
  FROM st_checks_cleaned
),
items AS (
  SELECT count(*) AS total_item_lines, sum(CASE WHEN d.item_id IS NULL THEN 1 ELSE 0 END) AS orphan_item_lines
  FROM st_item_sales s LEFT JOIN mv_dim_item d ON s.item_id = d.item_id
),
locs AS (
  SELECT sum(CASE WHEN l.location_id IS NULL THEN 1 ELSE 0 END)                                 AS orphan_location_checks,
         sum(CASE WHEN l.closed_date IS NOT NULL AND c.business_date > l.closed_date THEN 1 ELSE 0 END) AS checks_after_store_closed,
         100 * avg(CASE WHEN c.server_employee_id IS NOT NULL AND e.employee_id IS NULL THEN 1 ELSE 0 END) AS orphan_server_pct
  FROM st_checks_cleaned c
  LEFT JOIN mv_dim_location l ON c.location_id = l.location_id
  LEFT JOIN mv_dim_employee e ON c.server_employee_id = e.employee_id
),
disc AS (
  SELECT count(*) AS total_discount_lines, sum(CASE WHEN has_value THEN 1 ELSE 0 END) AS discounts_with_value,
         100 * try_divide(sum(CASE WHEN discount_category = 'OTHER' THEN discount_amt ELSE 0 END), sum(discount_amt))
           AS other_category_discount_pct
  FROM st_discounts
),
q AS (SELECT count(*) AS quarantined_checks FROM st_checks_quarantine)
SELECT current_timestamp() AS computed_at, chk.*, items.*, locs.*, disc.*, q.*
FROM chk CROSS JOIN items CROSS JOIN locs CROSS JOIN disc CROSS JOIN q;
