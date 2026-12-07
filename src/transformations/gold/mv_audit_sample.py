"""GOLD · mv_audit_sample — a stratified random sample of checks for the BI team to review, so the signal catalog
can be validated even though the data has no confirmed fraud cases.

Strata = the check's main flag family (discounts, voids, payments and tips, check handling) x its store's tier
(RED / AMBER / GREEN), plus a CONTROL group of unflagged checks. A fixed number is drawn from each group
(reproducible pseudo-random order), from the last 4 weeks so receipts are still easy to find. sample_weight lets the
reviewed share of real problems (precision, per family) be scaled up to all flagged checks. Settings:
AUDIT_SAMPLE in src/common/signal_rules.py.
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.signal_rules import audit_sample_sql  # noqa: E402


@dp.materialized_view(
    name="mv_audit_sample",
    comment="GOLD. Stratified audit sample: stratum (family x store tier, or CONTROL), draw_rank, stratum_population, "
            "sample_weight, the check and its flags, and empty review_outcome / review_note columns for the BI team.",
    table_properties={"quality": "gold"},
)
@dp.expect("weight_at_least_one", "sample_weight >= 1")
def mv_audit_sample():
    return spark.sql(audit_sample_sql())
