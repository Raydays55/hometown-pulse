"""SILVER · mv_dim_discount — lookup table: one row per discount (brand, discount_id) with its category and the
discretionary flag.

This is where the discretionary rule lives (silver/gold decision, Nov 26): is_discretionary = the discount is decided
by staff (manager comp, service recovery, employee meal), not by a customer-facing offer. The category comes from the
brand's rule table in src/common/discount_rules.py, the same one st_discounts and the unit tests use, so there is
one definition.

Built from st_discounts (the source has no discount file). The most frequent spelling of each id wins;
n_name_variants > 1 shows an id the POS spelled more than one way. For such an id, the category here follows the
most frequent name, while st_discounts classifies each line by its own name: check those ids before relying on it.
"""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.discount_rules import risky_sql_list, to_sql_case  # noqa: E402

BRAND = spark.conf.get("applebees.brand")


@dp.materialized_view(
    name="mv_dim_discount",
    comment="SILVER dimension (lookup). One row per (brand, discount_id): name, rule-based discount_category and "
            "is_discretionary (decided by staff). Joins st_discounts.discount_id.",
    table_properties={"quality": "silver"},
)
@dp.expect_or_drop("discount_id_present", "discount_id IS NOT NULL")
@dp.expect("discount_category_recognized", "discount_category <> 'OTHER'")
def mv_dim_discount():
    spellings = (
        spark.read.table("st_discounts")
        .groupBy("brand", "discount_id", F.expr("upper(trim(discount_name))").alias("discount_name"))
        .agg(F.count("*").alias("n"),
             F.sum(F.col("has_value").cast("int")).alias("n_with_value"),
             F.collect_set("discount_level").alias("levels"))
    )
    return (
        spellings.groupBy("brand", "discount_id")
        .agg(F.expr("max_by(discount_name, n)").alias("discount_name"),
             F.countDistinct("discount_name").alias("n_name_variants"),
             F.sum("n").alias("n_lines"),
             F.sum("n_with_value").alias("n_lines_with_value"),
             F.expr("array_sort(array_distinct(flatten(collect_list(levels))))").alias("discount_levels"))
        .selectExpr(
            "brand", "discount_id", "discount_name",
            f"{to_sql_case('discount_name', BRAND)} AS discount_category",
            "discount_levels", "n_name_variants", "n_lines", "n_lines_with_value",
        )
        .selectExpr("*", f"discount_category IN ({risky_sql_list()}) AS is_discretionary")
    )
