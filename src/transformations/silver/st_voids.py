"""SILVER · st_voids — one row per voided (cancelled) item. void_reason normalizes POS spelling variants
(SERV ERR → SERVER ERR, NOT RECEVD → NOT RECVD) so the same reason is never counted twice.
"""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_SQL, parse_ts  # noqa: E402

NORMALIZED_REASON = """
CASE upper(trim(v.VoidCategoryName))
  WHEN 'SERV ERR'   THEN 'SERVER ERR'
  WHEN 'NOT RECEVD' THEN 'NOT RECVD'
  ELSE upper(trim(v.VoidCategoryName))
END
"""


@dp.table(
    name="st_voids",
    comment="SILVER. One row per voided item with who voided it, who approved it and the normalized reason. "
            "void_category_id joins mv_dim_void_category.",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "silver"},
)
@dp.expect_all({
    "void_amount_not_negative": "void_amt >= 0",
    "void_reason_present": "void_reason IS NOT NULL AND void_reason <> ''",
    "void_not_self_approved": "NOT is_self_approved",
})
def st_voids():
    return (
        spark.readStream.table("st_bronze_checks")
        .select(
            "brand",
            F.expr(CHECK_KEY_SQL).alias("check_key"),
            F.col("LocationId").alias("location_id"),
            F.expr(BUSINESS_DATE_SQL).alias("business_date"),
            F.expr(parse_ts("OpenTime")).alias("open_ts"),
            F.explode("Voids").alias("v"),
        )
        .selectExpr(
            "brand", "check_key", "location_id", "business_date", "open_ts",
            "v.ItemId AS item_id", "v.ItemName AS item_name", "v.Quantity AS quantity", "v.Amount AS void_amt",
            "v.EmployeeId AS employee_id", "v.ManagerId AS manager_id",
            "coalesce(v.ManagerId, 0) <> 0 AND v.EmployeeId = v.ManagerId AS is_self_approved",
            "v.VoidCategoryId AS void_category_id", "v.VoidCategoryName AS void_reason_raw",
            f"{NORMALIZED_REASON} AS void_reason",
        )
    )
