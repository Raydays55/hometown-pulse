# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Silver — flatten, clean and conform
# MAGIC
# MAGIC **Silver = one clean table per business entity, at its natural grain, with clear names and types.**
# MAGIC
# MAGIC | Table | Grain (1 row = …) | Built with |
# MAGIC |---|---|---|
# MAGIC | `silver_checks` | one check | higher-order functions (`aggregate`, `exists`) over the nested arrays — no explode needed |
# MAGIC | `silver_item_sales` | one item line on a check | `posexplode(ItemsSold)` |
# MAGIC | `silver_discounts` | one discount (check-level **and** item-level, unified) | `explode(Discounts)` + `explode(ItemsSold) → explode(Discounts)` |
# MAGIC | `silver_payments` | one payment | `explode(Payments)` |
# MAGIC | `silver_voids` | one voided item | `explode(Voids)` |
# MAGIC | `silver_taxes` | one tax line | `explode(Tax)` |
# MAGIC | `dim_location`, `dim_item`, `dim_revenue_center`, `dim_employee` | one entity | cleaned dimensions (no PII) |
# MAGIC
# MAGIC **Money logic, verified on 2026-07-08 (see EDA_GUIDE.md):**
# MAGIC - `GrossPrice` is the **line total** (already × quantity); `SoldPrice = GrossPrice − item-level discounts`.
# MAGIC - `Payments.Gratuity` is stored **as a negative number** and `Payments.Amount` **includes** the tip → `tip = −Gratuity`.
# MAGIC - Therefore: `payments − tip = item_net_sales − check-level discounts + tax + service charge`.
# MAGIC
# MAGIC **Time:** `OpenTime`/`CloseTime` have no timezone; they are treated as the restaurant's local wall-clock time.
# MAGIC Tables are fully rebuilt (`CREATE OR REPLACE`) — cheap at this size and always consistent with bronze.

# COMMAND ----------

# MAGIC %run ./00_setup

# COMMAND ----------

# Reusable SQL snippets
# A check Id is only unique within one store on one business day (Ids are reused every day) → key = store + date + Id
CHECK_KEY = "concat_ws('-', b.LocationId, b.BusinessDate, b.Id)"
BUSINESS_DATE = "coalesce(try_cast(b.BusinessDate AS DATE), b.dt)"

def parse_ts(col: str) -> str:
    """'2026-07-08T11:02' → TIMESTAMP (tries minute precision, then any ISO format)."""
    return f"coalesce(try_to_timestamp({col}, \"yyyy-MM-dd'T'HH:mm\"), try_cast({col} AS TIMESTAMP))"

# COMMAND ----------

# MAGIC %md
# MAGIC ## silver_checks — one row per check with all money totals

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE silver_checks
COMMENT 'One row per POS check. Money totals computed from nested arrays. tip_amt = -sum(Payments.Gratuity). Key: check_key = LocationId-BusinessDate-Id (check Ids repeat across days).'
AS
WITH base AS (
  SELECT
    {CHECK_KEY}                                                     AS check_key,
    b.LocationId                                                    AS location_id,
    b.Id                                                            AS check_id,
    {BUSINESS_DATE}                                                 AS business_date,
    b.dt                                                            AS source_dt,
    {parse_ts('b.OpenTime')}                                        AS open_ts,
    {parse_ts('b.CloseTime')}                                       AS close_ts,
    b.TableName                                                     AS table_name,
    b.RevenueCenterId                                               AS revenue_center_id,
    b.TrafficCount                                                  AS guest_count,
    coalesce(b.ServiceCharge, 0D)                                   AS service_charge,
    b.LoyaltyId                                                     AS loyalty_id,
    size(b.ItemsSold)                                               AS n_item_lines,
    aggregate(b.ItemsSold, 0D, (acc, x) -> acc + coalesce(x.Quantity, 0D))   AS n_items_qty,
    aggregate(b.ItemsSold, 0D, (acc, x) -> acc + coalesce(x.GrossPrice, 0D)) AS gross_sales,
    aggregate(b.ItemsSold, 0D, (acc, x) -> acc + coalesce(x.SoldPrice, 0D))  AS item_net_sales,
    aggregate(b.ItemsSold, 0D,
              (acc, x) -> acc + aggregate(x.Discounts, 0D, (a2, d) -> a2 + coalesce(d.Amount, 0D))) AS item_discount_amt,
    aggregate(b.Discounts, 0D, (acc, d) -> acc + coalesce(d.Amount, 0D))     AS check_discount_amt,
    size(b.Discounts) + aggregate(b.ItemsSold, 0, (acc, x) -> acc + size(x.Discounts)) AS n_discounts,
    aggregate(b.Tax, 0D, (acc, t) -> acc + coalesce(t.Amount, 0D))           AS tax_amt,
    aggregate(b.Payments, 0D, (acc, p) -> acc + coalesce(p.Amount, 0D))      AS payment_amt,
    aggregate(b.Payments, 0D, (acc, p) -> acc - coalesce(p.Gratuity, 0D))    AS tip_amt,
    size(b.Payments)                                                AS n_payments,
    exists(b.Payments, p -> upper(p.PayCatName) = 'CASH')           AS paid_cash,
    size(b.Voids)                                                   AS n_voids,
    aggregate(b.Voids, 0D, (acc, v) -> acc + coalesce(v.Amount, 0D))         AS void_amt,
    -- Server = employee on the first payment; fallback = employee who rang the first item
    coalesce(try_element_at(b.Payments, 1).EmployeeId,
             try_element_at(b.ItemsSold, 1).EmployeeId)             AS server_employee_id
  FROM bronze_checks b
)
SELECT
  *,
  item_net_sales - check_discount_amt                                       AS net_sales,
  item_discount_amt + check_discount_amt                                    AS total_discount_amt,
  item_net_sales - check_discount_amt + tax_amt + service_charge            AS check_total,
  round(payment_amt - tip_amt - (item_net_sales - check_discount_amt + tax_amt + service_charge), 2) AS reconciliation_diff,
  try_divide(item_discount_amt + check_discount_amt, gross_sales)           AS discount_rate,
  try_divide(tip_amt, item_net_sales - check_discount_amt)                  AS tip_rate,
  (unix_timestamp(close_ts) - unix_timestamp(open_ts)) / 60.0               AS duration_min,
  hour(open_ts)                                                             AS open_hour,
  date_format(business_date, 'EEE')                                         AS day_name,
  dayofweek(business_date)                                                  AS day_of_week   -- 1 = Sunday
FROM base
""")
print(f"silver_checks: {spark.table('silver_checks').count():,} rows")

# COMMAND ----------

# MAGIC %md
# MAGIC ## silver_item_sales — one row per item line

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE silver_item_sales
COMMENT 'One row per item line on a check (ItemsSold exploded). gross_price is the line total; item_discount_amt = gross - sold.'
AS
SELECT
  {CHECK_KEY}                        AS check_key,
  b.LocationId                       AS location_id,
  {BUSINESS_DATE}                    AS business_date,
  pos + 1                          AS line_number,
  it.ItemId                        AS item_id,
  it.ItemName                      AS item_name,
  it.ItemPLU                       AS item_plu,
  it.ItemMajorCatName              AS major_category,
  it.ItemSubCatName                AS sub_category,
  it.Quantity                      AS quantity,
  it.GrossPrice                    AS gross_price,
  it.SoldPrice                     AS sold_price,
  it.GrossPrice - it.SoldPrice   AS item_discount_amt,
  size(it.Discounts)               AS n_discounts,
  it.EmployeeId                    AS employee_id,
  it.RevenueCenterId               AS revenue_center_id,
  {parse_ts('it.OrderTime')}       AS order_ts,
  it.Seat                          AS seat,
  it.Sequence                      AS sequence,
  it.ParentSequence                AS parent_sequence,
  it.ParentSequence > 0            AS is_modifier
FROM bronze_checks b
LATERAL VIEW posexplode(b.ItemsSold) t AS pos, it
""")
print(f"silver_item_sales: {spark.table('silver_item_sales').count():,} rows")

# COMMAND ----------

# MAGIC %md
# MAGIC ## silver_discounts — check-level + item-level discounts in one table
# MAGIC Discounts live in two places in the JSON. We explode both and `UNION ALL` them with a `discount_level` column.
# MAGIC Each discount carries **who applied it** (`employee_id`) and **who approved it** (`manager_id`) — the core of
# MAGIC the fraud analysis (self-approval, missing approval, manager concentration).

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE silver_discounts
COMMENT 'One row per discount, check-level and item-level unified. discount_category is a rule-based grouping (see 00_setup).'
AS
WITH chk AS (
  SELECT {CHECK_KEY} AS check_key, b.LocationId AS location_id, {BUSINESS_DATE} AS business_date,
         {parse_ts('b.OpenTime')} AS open_ts, b.RevenueCenterId AS revenue_center_id,
         aggregate(b.ItemsSold, 0D, (acc, x) -> acc + coalesce(x.GrossPrice, 0D)) AS check_gross_sales,
         b.Discounts, b.ItemsSold
  FROM bronze_checks b
),
check_level AS (
  SELECT check_key, location_id, business_date, open_ts, revenue_center_id, check_gross_sales,
         'CHECK' AS discount_level, d.DiscountId AS discount_id, d.DiscountName AS discount_name,
         d.Amount AS discount_amt, d.EmployeeId AS employee_id, d.ManagerId AS manager_id,
         CAST(NULL AS BIGINT) AS item_id, CAST(NULL AS STRING) AS item_name, CAST(NULL AS DOUBLE) AS item_gross_price
  FROM chk LATERAL VIEW explode(Discounts) e AS d
),
item_level AS (
  SELECT check_key, location_id, business_date, open_ts, revenue_center_id, check_gross_sales,
         'ITEM' AS discount_level, d.DiscountId, d.DiscountName, d.Amount, d.EmployeeId, d.ManagerId,
         it.ItemId, it.ItemName, it.GrossPrice
  FROM chk
  LATERAL VIEW explode(ItemsSold) e1 AS it
  LATERAL VIEW explode(it.Discounts) e2 AS d
),
unioned AS (
  SELECT * FROM check_level
  UNION ALL
  SELECT * FROM item_level
)
SELECT
  *,
  {discount_category('discount_name')}                      AS discount_category,
  coalesce(manager_id, 0) <> 0 AND employee_id = manager_id  AS is_self_approved,
  coalesce(manager_id, 0) = 0                               AS no_manager,
  hour(open_ts)                                             AS open_hour,
  discount_amt = round(discount_amt, 0)                     AS is_round_amount
FROM unioned
""")
display(spark.sql("SELECT discount_category, count(*) n, round(sum(discount_amt)) amt FROM silver_discounts GROUP BY 1 ORDER BY amt DESC"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## silver_payments, silver_voids, silver_taxes

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE TABLE silver_payments
COMMENT 'One row per payment. amount INCLUDES the tip; tip_amt = -Gratuity; amount_ex_tip = amount - tip_amt.'
AS
SELECT
  {CHECK_KEY}                AS check_key,
  b.LocationId               AS location_id,
  {BUSINESS_DATE}            AS business_date,
  {parse_ts('b.CloseTime')}  AS close_ts,
  b.RevenueCenterId          AS revenue_center_id,
  p.PaymentCategoryId        AS payment_category_id,
  p.PayCatName               AS pay_category,
  CASE
    WHEN upper(p.PayCatName) = 'CASH'                         THEN 'CASH'
    WHEN p.IsCreditCard                                       THEN 'CARD'
    WHEN upper(p.PayCatName) LIKE 'OLO%'                      THEN 'ONLINE_CARD'
    WHEN p.IsGiftCard OR p.IsGiftCert                         THEN 'GIFT_CARD'
    WHEN upper(p.PayCatName) IN ('DOORDASH', 'UBEREATS', 'GRUBHUB', 'POSTMATES', 'EZCATER', 'WOTW', 'BITESQUAD')
                                                              THEN 'THIRD_PARTY'
    ELSE 'OTHER'
  END                        AS payment_group,
  p.Amount                   AS amount,
  -p.Gratuity                AS tip_amt,
  p.Amount + p.Gratuity      AS amount_ex_tip,
  p.EmployeeId               AS employee_id,
  p.IsCreditCard             AS is_credit_card,
  p.IsGiftCard               AS is_gift_card,
  p.IsCashDebit              AS is_cash_debit
FROM bronze_checks b
LATERAL VIEW explode(b.Payments) e AS p
""")

spark.sql(f"""
CREATE OR REPLACE TABLE silver_voids
COMMENT 'One row per voided item. void_reason normalizes spelling variants (SERV ERR -> SERVER ERR, NOT RECEVD -> NOT RECVD).'
AS
SELECT
  {CHECK_KEY}                AS check_key,
  b.LocationId               AS location_id,
  {BUSINESS_DATE}            AS business_date,
  {parse_ts('b.OpenTime')}   AS open_ts,
  v.ItemId                   AS item_id,
  v.ItemName                 AS item_name,
  v.Quantity                 AS quantity,
  v.Amount                   AS void_amt,
  v.EmployeeId               AS employee_id,
  v.ManagerId                AS manager_id,
  coalesce(v.ManagerId, 0) <> 0 AND v.EmployeeId = v.ManagerId AS is_self_approved,
  v.VoidCategoryName         AS void_reason_raw,
  CASE upper(trim(v.VoidCategoryName))
    WHEN 'SERV ERR'   THEN 'SERVER ERR'
    WHEN 'NOT RECEVD' THEN 'NOT RECVD'
    ELSE upper(trim(v.VoidCategoryName))
  END                        AS void_reason
FROM bronze_checks b
LATERAL VIEW explode(b.Voids) e AS v
""")

spark.sql(f"""
CREATE OR REPLACE TABLE silver_taxes
COMMENT 'One row per tax line on a check.'
AS
SELECT {CHECK_KEY} AS check_key, b.LocationId AS location_id, {BUSINESS_DATE} AS business_date,
       t.TaxCategoryId AS tax_category_id, t.TaxCategoryName AS tax_category, t.Amount AS tax_amt
FROM bronze_checks b
LATERAL VIEW explode(b.Tax) e AS t
""")

for t in ("silver_payments", "silver_voids", "silver_taxes"):
    print(f"{t}: {spark.table(t).count():,} rows")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Dimensions (clean names/types, no PII)

# COMMAND ----------

spark.sql("""
CREATE OR REPLACE TABLE dim_location
COMMENT 'Restaurant locations. is_closed = has a ClosedDate.'
AS SELECT Id AS location_id, Name AS location_name, try_cast(OpenDate AS DATE) AS open_date,
          try_cast(ClosedDate AS DATE) AS closed_date, ClosedDate IS NOT NULL AS is_closed, TimeZoneName AS time_zone
FROM bronze_locations
""")

spark.sql("""
CREATE OR REPLACE TABLE dim_item
COMMENT 'Menu item catalog.'
AS SELECT Id AS item_id, Name AS item_name, Plu AS item_plu, SalesCategoryId AS sales_category_id
FROM bronze_items
""")

spark.sql("""
CREATE OR REPLACE TABLE dim_revenue_center
COMMENT 'Revenue centers (sales channels) grouped into a channel.'
AS SELECT Id AS revenue_center_id, Name AS revenue_center_name,
  CASE
    WHEN Name = 'In-Store'                                    THEN 'DINE_IN'
    WHEN Name = 'To Go'                                       THEN 'TO_GO'
    WHEN Name LIKE 'Online%' OR Name LIKE 'Olo%'              THEN 'ONLINE'
    WHEN Name = 'Catering'                                    THEN 'CATERING'
    ELSE 'THIRD_PARTY_DELIVERY'
  END AS channel
FROM bronze_revenue_centers
""")

spark.sql("""
CREATE OR REPLACE TABLE dim_employee
COMMENT 'Employees WITHOUT PII (name and date of birth were dropped at ingestion). Identified by employee_id only.'
AS SELECT Id AS employee_id, LocationId AS location_id, HomeLocationId AS home_location_id,
          PrimaryJobID AS primary_job_id, size(JobID) AS n_jobs, Deleted AS is_deleted, Borrowed AS is_borrowed,
          IsMinor AS is_minor, try_cast(HireDate AS DATE) AS hire_date
FROM bronze_employees
""")

display(spark.sql("SHOW TABLES"))
