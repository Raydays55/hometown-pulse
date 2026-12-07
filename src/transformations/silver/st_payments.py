"""SILVER · st_payments — one row per payment. Payments.Amount INCLUDES the tip and Gratuity is stored as a
NEGATIVE number, so tip_amt = -Gratuity and amount_ex_tip = amount - tip_amt.
"""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_SQL  # noqa: E402

PAYMENT_GROUP = """
CASE
  WHEN upper(p.PayCatName) = 'CASH'                 THEN 'CASH'
  WHEN p.IsCreditCard                               THEN 'CARD'
  WHEN upper(p.PayCatName) LIKE 'OLO%'              THEN 'ONLINE_CARD'
  WHEN p.IsGiftCard OR p.IsGiftCert                 THEN 'GIFT_CARD'
  WHEN upper(p.PayCatName) IN ('DOORDASH', 'UBEREATS', 'GRUBHUB', 'POSTMATES', 'EZCATER', 'WOTW', 'BITESQUAD')
                                                    THEN 'THIRD_PARTY'
  ELSE 'OTHER'
END
"""


@dp.table(
    name="st_payments",
    comment="SILVER. One row per payment. amount includes the tip; tip_amt = -Gratuity; amount_ex_tip = amount - tip_amt. "
            "payment_category_id joins mv_dim_payment_category.",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "silver"},
)
@dp.expect_all({
    "tip_not_negative": "tip_amt >= 0",
    "payment_group_recognized": "payment_group <> 'OTHER'",
})
def st_payments():
    return (
        spark.readStream.table("st_bronze_checks")
        .select(
            "brand",
            F.expr(CHECK_KEY_SQL).alias("check_key"),
            F.col("LocationId").alias("location_id"),
            F.expr(BUSINESS_DATE_SQL).alias("business_date"),
            F.col("RevenueCenterId").alias("revenue_center_id"),
            F.explode("Payments").alias("p"),
        )
        .selectExpr(
            "brand", "check_key", "location_id", "business_date", "revenue_center_id",
            "p.PaymentCategoryId AS payment_category_id", "p.PayCatName AS pay_category",
            f"{PAYMENT_GROUP} AS payment_group",
            "p.Amount AS amount", "-p.Gratuity AS tip_amt", "p.Amount + p.Gratuity AS amount_ex_tip",
            "p.EmployeeId AS employee_id", "p.IsCreditCard AS is_credit_card", "p.IsGiftCard AS is_gift_card",
        )
    )
