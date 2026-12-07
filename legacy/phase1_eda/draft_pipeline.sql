-- =====================================================================================================================
-- OPTIONAL — Lakeflow Declarative Pipeline (formerly Delta Live Tables) version of bronze → silver with expectations.
-- Phase 2 ("Pipeline presentation", Week 7) material. The notebooks 01–04 already produce the same tables for the EDA.
--
-- How to use: Jobs & Pipelines → Create → ETL pipeline → name "applebees_pipeline", default catalog = workspace,
-- schema = applebees, Serverless → add this file as the source → Start.
-- Tables are prefixed ldp_ so they don't collide with the notebook tables.
-- EXPECT ... = data-quality rules; violations are counted in the pipeline UI ("Data quality" tab):
--   (no action)            → keep the row, just record the violation
--   ON VIOLATION DROP ROW  → remove the row
--   ON VIOLATION FAIL UPDATE → stop the pipeline
-- =====================================================================================================================

-- Bronze: incremental file ingestion (Auto Loader under the hood)
CREATE OR REFRESH STREAMING TABLE ldp_bronze_checks
COMMENT 'Raw POS checks, incremental from the volume.'
AS SELECT *, _metadata.file_path AS _source_file, current_timestamp() AS _ingested_at
FROM STREAM read_files(
  '/Volumes/workspace/applebees/raw/facts',
  format => 'json',
  multiLine => true,
  pathGlobFilter => 'checks.json',
  rescuedDataColumn => '_rescued_data',
  schema => 'Id BIGINT, LocationId BIGINT, BusinessDate STRING, TableName STRING, OpenTime STRING, CloseTime STRING, TrafficCount DOUBLE, ServiceCharge DOUBLE, LoyaltyId STRING, RevenueCenterId BIGINT, Tax ARRAY<STRUCT<TaxCategoryId: BIGINT, Amount: DOUBLE, TaxCategoryName: STRING>>, Discounts ARRAY<STRUCT<DiscountId: BIGINT, Amount: DOUBLE, EmployeeId: BIGINT, ManagerId: BIGINT, DiscountName: STRING>>, Payments ARRAY<STRUCT<PaymentCategoryId: BIGINT, Amount: DOUBLE, Gratuity: DOUBLE, EmployeeId: BIGINT, PosSourceId: BIGINT, PayCatNo: BIGINT, PayCatName: STRING, IsCreditCard: BOOLEAN, IsGiftCard: BOOLEAN, IsGiftCert: BOOLEAN, IsPettyCash: BOOLEAN, IsNonPOS: BOOLEAN, IsCashDebit: BOOLEAN>>, ItemsSold ARRAY<STRUCT<ItemId: BIGINT, Quantity: DOUBLE, GrossPrice: DOUBLE, SoldPrice: DOUBLE, EmployeeId: BIGINT, RevenueCenterId: BIGINT, OrderTime: STRING, Seat: BIGINT, Sequence: BIGINT, ParentSequence: BIGINT, PosSourceId: BIGINT, ItemName: STRING, ItemPLU: BIGINT, ItemMajorCatId: BIGINT, ItemMajorCatName: STRING, ItemSubCatId: BIGINT, ItemSubCatName: STRING, Discounts: ARRAY<STRUCT<DiscountId: BIGINT, Amount: DOUBLE, EmployeeId: BIGINT, ManagerId: BIGINT, DiscountName: STRING>>>>, Voids ARRAY<STRUCT<ItemId: BIGINT, Quantity: DOUBLE, Amount: DOUBLE, EmployeeId: BIGINT, ManagerId: BIGINT, VoidCategoryId: BIGINT, VoidCategoryName: STRING, ItemName: STRING, ItemPLU: BIGINT>>'
);

-- Silver: one row per check, with expectations as the data-quality layer
CREATE OR REFRESH MATERIALIZED VIEW ldp_silver_checks (
  CONSTRAINT valid_key        EXPECT (check_key IS NOT NULL)                ON VIOLATION DROP ROW,
  CONSTRAINT valid_open_time  EXPECT (open_ts IS NOT NULL),
  CONSTRAINT close_after_open EXPECT (close_ts >= open_ts),
  CONSTRAINT has_items        EXPECT (n_item_lines > 0),
  CONSTRAINT payments_reconcile EXPECT (abs(payment_amt - tip_amt - (item_net_sales - check_discount_amt + tax_amt + service_charge)) <= 0.05),
  CONSTRAINT tip_not_negative EXPECT (tip_amt >= 0)
)
COMMENT 'One row per check with money totals, expectations track data quality.'
AS
SELECT
  concat_ws('-', LocationId, BusinessDate, Id)                                                   AS check_key,
  LocationId                                                                       AS location_id,
  try_cast(BusinessDate AS DATE)                                                   AS business_date,
  try_to_timestamp(OpenTime, "yyyy-MM-dd'T'HH:mm")                                 AS open_ts,
  try_to_timestamp(CloseTime, "yyyy-MM-dd'T'HH:mm")                                AS close_ts,
  RevenueCenterId                                                                  AS revenue_center_id,
  coalesce(ServiceCharge, 0D)                                                      AS service_charge,
  size(ItemsSold)                                                                  AS n_item_lines,
  aggregate(ItemsSold, 0D, (acc, x) -> acc + coalesce(x.GrossPrice, 0D))           AS gross_sales,
  aggregate(ItemsSold, 0D, (acc, x) -> acc + coalesce(x.SoldPrice, 0D))            AS item_net_sales,
  aggregate(Discounts, 0D, (acc, d) -> acc + coalesce(d.Amount, 0D))               AS check_discount_amt,
  aggregate(Tax, 0D, (acc, t) -> acc + coalesce(t.Amount, 0D))                     AS tax_amt,
  aggregate(Payments, 0D, (acc, p) -> acc + coalesce(p.Amount, 0D))                AS payment_amt,
  aggregate(Payments, 0D, (acc, p) -> acc - coalesce(p.Gratuity, 0D))              AS tip_amt,
  aggregate(Voids, 0D, (acc, v) -> acc + coalesce(v.Amount, 0D))                   AS void_amt,
  coalesce(try_element_at(Payments, 1).EmployeeId, try_element_at(ItemsSold, 1).EmployeeId) AS server_employee_id
FROM ldp_bronze_checks;

-- Silver: unified discounts (check-level + item-level)
CREATE OR REFRESH MATERIALIZED VIEW ldp_silver_discounts (
  CONSTRAINT positive_amount   EXPECT (discount_amt > 0),
  CONSTRAINT manager_recorded  EXPECT (manager_id <> 0),
  CONSTRAINT not_self_approved EXPECT (employee_id <> manager_id)
)
COMMENT 'One row per discount, expectations count missing/self approvals.'
AS
SELECT concat_ws('-', LocationId, BusinessDate, Id) AS check_key, LocationId AS location_id, try_cast(BusinessDate AS DATE) AS business_date,
       'CHECK' AS discount_level, d.DiscountName AS discount_name, d.Amount AS discount_amt,
       d.EmployeeId AS employee_id, d.ManagerId AS manager_id
FROM ldp_bronze_checks LATERAL VIEW explode(Discounts) e AS d
UNION ALL
SELECT concat_ws('-', LocationId, BusinessDate, Id), LocationId, try_cast(BusinessDate AS DATE),
       'ITEM', d.DiscountName, d.Amount, d.EmployeeId, d.ManagerId
FROM ldp_bronze_checks LATERAL VIEW explode(ItemsSold) e1 AS it LATERAL VIEW explode(it.Discounts) e2 AS d;
