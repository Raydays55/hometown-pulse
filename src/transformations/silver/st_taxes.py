"""SILVER · st_taxes — one row per tax line (food tax, liquor tax...). Used to reconcile payments with sales."""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_SQL  # noqa: E402


@dp.table(
    name="st_taxes",
    comment="SILVER. One row per tax line on a check. tax_category_id joins mv_dim_tax_category.",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "silver"},
)
@dp.expect("tax_not_negative", "tax_amt >= 0")
def st_taxes():
    return (
        spark.readStream.table("st_bronze_checks")
        .select(
            "brand",
            F.expr(CHECK_KEY_SQL).alias("check_key"),
            F.col("LocationId").alias("location_id"),
            F.expr(BUSINESS_DATE_SQL).alias("business_date"),
            F.explode("Tax").alias("t"),
        )
        .selectExpr("brand", "check_key", "location_id", "business_date",
                    "t.TaxCategoryId AS tax_category_id", "t.TaxCategoryName AS tax_category", "t.Amount AS tax_amt")
    )
