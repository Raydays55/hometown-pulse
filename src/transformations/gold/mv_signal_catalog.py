"""GOLD · mv_signal_catalog — the signal catalog as a table: id, family, severity, plain-English label and reason,
and the exact rule with this brand's thresholds. Read by the dashboard legend and the Genie Agent, so the rules the
BI team sees are always the rules the pipeline applied.
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.signal_rules import catalog_rows  # noqa: E402

BRAND = spark.conf.get("applebees.brand")


@dp.materialized_view(
    name="mv_signal_catalog",
    comment="GOLD. One row per red flag (signal_id D1…H3): family, severity, points, label, why_it_matters, rule and "
            "severe_rule with the brand's thresholds, and the flag_column in mv_check_flags.",
    table_properties={"quality": "gold"},
)
def mv_signal_catalog():
    return spark.createDataFrame(
        catalog_rows(BRAND),
        "brand STRING, signal_id STRING, signal_name STRING, family STRING, severity STRING, points INT, "
        "label STRING, why_it_matters STRING, rule STRING, severe_rule STRING, flag_column STRING, source STRING")
