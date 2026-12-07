"""SILVER · st_discounts — one row per discount, check-level and item-level unified.

Discounts live in two places in the JSON (on the check and on each item). Both are combined into one array with
higher-order functions and exploded once. Each discount records WHO applied it (employee_id) and WHO approved it
(manager_id): the core of the fraud analysis.

The discount category comes from src/common/discount_rules.py (the same rule table the unit tests check), so the
business rule has a single definition.

Some expectations here are BUSINESS-CONTROL monitors, not data errors: e.g. "not_self_approved" counts discounts
that the same person applied and approved. Their failure counts are reported every run.
"""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.discount_rules import to_sql_case  # noqa: E402
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_SQL, parse_ts  # noqa: E402

BRAND = spark.conf.get("applebees.brand")   # picks the brand's discount rule table (an unknown brand fails loudly)

UNIFIED_DISCOUNTS = """
concat(
  transform(Discounts, d -> named_struct(
    'discount_level', 'CHECK', 'd', d,
    'item_id', CAST(NULL AS BIGINT), 'item_name', CAST(NULL AS STRING), 'item_gross_price', CAST(NULL AS DOUBLE))),
  flatten(transform(ItemsSold, it -> transform(it.Discounts, d -> named_struct(
    'discount_level', 'ITEM', 'd', d,
    'item_id', it.ItemId, 'item_name', it.ItemName, 'item_gross_price', it.GrossPrice))))
)
"""


@dp.table(
    name="st_discounts",
    comment="SILVER. One row per discount (check-level + item-level). employee_id applied it, manager_id approved it "
            "(0 = no approval). has_value = false for $0 lines (free add-ons of a comped dish). discount_category groups names by who decides the discount. discount_id joins mv_dim_discount.",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "silver"},
)
@dp.expect_all({
    "discount_amount_not_negative": "discount_amt >= 0",
    "item_discount_within_item_price": "discount_level = 'CHECK' OR discount_amt <= item_gross_price + 0.01",
    "discount_category_recognized": "discount_category <> 'OTHER'",
    "manager_approval_recorded": "NOT (no_manager AND discount_amt > 0)",
    "not_self_approved": "NOT (is_self_approved AND discount_amt > 0)",
})
def st_discounts():
    return (
        spark.readStream.table("st_bronze_checks")
        .select(
            "brand",
            F.expr(CHECK_KEY_SQL).alias("check_key"),
            F.col("LocationId").alias("location_id"),
            F.expr(BUSINESS_DATE_SQL).alias("business_date"),
            F.expr(parse_ts("OpenTime")).alias("open_ts"),
            F.col("RevenueCenterId").alias("revenue_center_id"),
            F.expr("aggregate(ItemsSold, 0D, (acc, x) -> acc + coalesce(x.GrossPrice, 0D))").alias("check_gross_sales"),
            F.explode(F.expr(UNIFIED_DISCOUNTS)).alias("u"),
        )
        .selectExpr(
            "brand", "check_key", "location_id", "business_date", "open_ts", "revenue_center_id", "check_gross_sales",
            "u.discount_level", "u.d.DiscountId AS discount_id", "u.d.DiscountName AS discount_name",
            "u.d.Amount AS discount_amt", "u.d.EmployeeId AS employee_id", "u.d.ManagerId AS manager_id",
            "u.item_id", "u.item_name", "u.item_gross_price",
        )
        .selectExpr(
            "*",
            f"{to_sql_case('discount_name', BRAND)} AS discount_category",
            "coalesce(manager_id, 0) <> 0 AND employee_id = manager_id AS is_self_approved",
            "coalesce(manager_id, 0) = 0 AS no_manager",
            "hour(open_ts) AS open_hour",
            "discount_amt > 0 AND discount_amt = round(discount_amt, 0) AS is_round_amount",
            # $0 lines are written for the free add-ons of a comped dish; analytics count only discounts with value
            "discount_amt > 0 AS has_value",
        )
    )
