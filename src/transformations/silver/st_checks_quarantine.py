"""SILVER · st_checks_quarantine — raw checks that fail a CRITICAL rule (no usable key or business date).

st_checks_cleaned drops these rows; this table keeps them, with the reason, so nothing is silently lost and the
data owner can investigate. Expected to stay empty: a non-empty quarantine is a data-quality incident.
"""
import sys

from pyspark import pipelines as dp
from pyspark.sql import functions as F

sys.path.append(spark.conf.get("applebees.src_path"))
from common.silver_keys import BUSINESS_DATE_SQL  # noqa: E402


@dp.table(
    name="st_checks_quarantine",
    comment="SILVER (quarantine). Raw checks rejected by critical data-quality rules, with the rejection reason.",
    table_properties={"quality": "quarantine"},
)
def st_checks_quarantine():
    business_date = F.expr(BUSINESS_DATE_SQL)
    bad_key = F.col("Id").isNull() | F.col("LocationId").isNull()
    bad_date = business_date.isNull()
    return (
        spark.readStream.table("st_bronze_checks")
        .where(bad_key | bad_date)
        .select(
            "brand", "Id", "LocationId", "BusinessDate", "OpenTime", "CloseTime", "_source_file", "_ingested_at",
            F.when(bad_key, F.lit("missing check Id or LocationId"))
             .otherwise(F.lit("unparseable business date")).alias("quarantine_reason"),
        )
    )
