"""SILVER · st_item_sales — one row per item line (ItemsSold exploded). The largest table (~28.6M rows),
so it is liquid-clustered by brand, business_date and location_id: most queries filter by date range and/or store.
The category ids join mv_dim_item_category (one row per subcategory); the names stay here so gold keeps working.
"""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_SQL, parse_ts  # noqa: E402


@dp.table(
    name="st_item_sales",
    comment="SILVER. One row per item line on a check. gross_price is the line total; "
            "item_discount_amt = gross_price - sold_price. Modifiers (add-ons) have parent_sequence > 0.",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "silver"},
)
@dp.expect_or_drop("item_id_present", "item_id IS NOT NULL")
@dp.expect_all({
    "sold_price_not_negative": "sold_price >= 0",
    "sold_not_above_gross": "sold_price <= gross_price + 0.01",
    "quantity_positive": "quantity > 0",
})
def st_item_sales():
    return (
        spark.readStream.table("st_bronze_checks")
        .select(
            "brand",
            F.expr(CHECK_KEY_SQL).alias("check_key"),
            F.col("LocationId").alias("location_id"),
            F.expr(BUSINESS_DATE_SQL).alias("business_date"),
            F.posexplode("ItemsSold").alias("pos", "it"),
        )
        .selectExpr(
            "brand", "check_key", "location_id", "business_date",
            "pos + 1 AS line_number",
            "it.ItemId AS item_id", "it.ItemName AS item_name", "it.ItemPLU AS item_plu",
            "it.ItemMajorCatId AS major_category_id", "it.ItemMajorCatName AS major_category",
            "it.ItemSubCatId AS sub_category_id", "it.ItemSubCatName AS sub_category",
            "it.Quantity AS quantity", "it.GrossPrice AS gross_price", "it.SoldPrice AS sold_price",
            "it.GrossPrice - it.SoldPrice AS item_discount_amt",
            "size(it.Discounts) AS n_discounts",
            "it.EmployeeId AS employee_id", "it.RevenueCenterId AS revenue_center_id",
            f"{parse_ts('it.OrderTime')} AS order_ts",
            "it.Seat AS seat", "it.Sequence AS sequence", "it.ParentSequence AS parent_sequence",
            "it.ParentSequence > 0 AS is_modifier",
        )
    )
