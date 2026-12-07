"""SILVER · st_checks_cleaned — one clean row per check with all money totals.

Transformations (why each is needed):
- check_key = brand + store + business date + check Id (src/common/silver_keys.py) → check Ids repeat every day,
  and two brands can reuse store or check numbers, so Id alone is NOT unique.
- money totals computed with higher-order functions over the nested arrays (no explode needed):
    GrossPrice is the line total · SoldPrice = Gross − item discounts · Gratuity is stored NEGATIVE and
    Payments.Amount INCLUDES the tip  → tip = −Gratuity and payments − tips = net sales + tax + service charge.
- timestamps parsed from 'yyyy-MM-ddTHH:mm' (restaurant local time), duration, hour, day of week.

Expectations: critical rules DROP the row (it goes to st_checks_quarantine instead); the rest are monitored
(kept, counted in the pipeline's data-quality metrics).
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_SQL, parse_ts  # noqa: E402


BASE = [
    "brand",
    f"{CHECK_KEY_SQL} AS check_key",
    "LocationId AS location_id",
    "Id AS check_id",
    f"{BUSINESS_DATE_SQL} AS business_date",
    "dt AS source_dt",
    f"{parse_ts('OpenTime')} AS open_ts",
    f"{parse_ts('CloseTime')} AS close_ts",
    "TableName AS table_name",
    "RevenueCenterId AS revenue_center_id",
    "TrafficCount AS guest_count",
    "coalesce(ServiceCharge, 0D) AS service_charge",
    "LoyaltyId AS loyalty_id",
    "size(ItemsSold) AS n_item_lines",
    "aggregate(ItemsSold, 0D, (acc, x) -> acc + coalesce(x.Quantity, 0D)) AS n_items_qty",
    "aggregate(ItemsSold, 0D, (acc, x) -> acc + coalesce(x.GrossPrice, 0D)) AS gross_sales",
    "aggregate(ItemsSold, 0D, (acc, x) -> acc + coalesce(x.SoldPrice, 0D)) AS item_net_sales",
    "aggregate(ItemsSold, 0D, (acc, x) -> acc + aggregate(x.Discounts, 0D, (a2, d) -> a2 + coalesce(d.Amount, 0D))) "
    "AS item_discount_amt",
    "aggregate(Discounts, 0D, (acc, d) -> acc + coalesce(d.Amount, 0D)) AS check_discount_amt",
    # Discount EVENTS with value: comping a dish also writes $0 lines for its free add-ons (not separate decisions)
    "size(filter(Discounts, d -> d.Amount > 0)) + aggregate(ItemsSold, 0, (acc, x) -> acc + size(filter(x.Discounts, d -> d.Amount > 0))) "
    "AS n_discounts",
    "aggregate(Tax, 0D, (acc, t) -> acc + coalesce(t.Amount, 0D)) AS tax_amt",
    "aggregate(Payments, 0D, (acc, p) -> acc + coalesce(p.Amount, 0D)) AS payment_amt",
    "aggregate(Payments, 0D, (acc, p) -> acc - coalesce(p.Gratuity, 0D)) AS tip_amt",
    "size(Payments) AS n_payments",
    "exists(Payments, p -> upper(p.PayCatName) = 'CASH') AS paid_cash",
    "size(Voids) AS n_voids",
    "aggregate(Voids, 0D, (acc, v) -> acc + coalesce(v.Amount, 0D)) AS void_amt",
    # Server = employee on the first payment; fallback = employee who rang the first item
    "coalesce(try_element_at(Payments, 1).EmployeeId, try_element_at(ItemsSold, 1).EmployeeId) AS server_employee_id",
    "_source_file",
]

DERIVED = [
    "*",
    "item_net_sales - check_discount_amt AS net_sales",
    "item_discount_amt + check_discount_amt AS total_discount_amt",
    "item_net_sales - check_discount_amt + tax_amt + service_charge AS check_total",
    "round(payment_amt - tip_amt - (item_net_sales - check_discount_amt + tax_amt + service_charge), 2) "
    "AS reconciliation_diff",
    "try_divide(item_discount_amt + check_discount_amt, gross_sales) AS discount_rate",
    "try_divide(tip_amt, item_net_sales - check_discount_amt) AS tip_rate",
    "(unix_timestamp(close_ts) - unix_timestamp(open_ts)) / 60.0 AS duration_min",
    "hour(open_ts) AS open_hour",
    "date_format(business_date, 'EEE') AS day_name",
    "dayofweek(business_date) AS day_of_week",   # 1 = Sunday
]

CRITICAL_RULES = {   # violating rows are dropped here and kept in st_checks_quarantine
    "valid_check_key": "check_id IS NOT NULL AND location_id IS NOT NULL",
    "valid_business_date": "business_date IS NOT NULL",
}
MONITORED_RULES = {  # violating rows are kept; counts appear in the pipeline data-quality metrics
    "timestamps_parsed": "open_ts IS NOT NULL AND close_ts IS NOT NULL",
    "closed_after_opened": "close_ts >= open_ts",
    "open_less_than_6h": "duration_min <= 360",
    "has_items": "n_item_lines > 0",
    "has_payment": "n_payments > 0",
    "payments_reconcile": "n_payments = 0 OR abs(reconciliation_diff) <= 0.05",
    "tip_not_negative": "tip_amt >= 0",
    "business_date_matches_file": "business_date = source_dt",
}


@dp.table(
    name="st_checks_cleaned",
    comment="SILVER. One row per POS check with money totals, parsed times and the server. "
            "Key: check_key = brand-LocationId-BusinessDate-Id. tip_amt = -sum(Payments.Gratuity).",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "silver"},
)
@dp.expect_all_or_drop(CRITICAL_RULES)
@dp.expect_all(MONITORED_RULES)
def st_checks_cleaned():
    return spark.readStream.table("st_bronze_checks").selectExpr(*BASE).selectExpr(*DERIVED)
