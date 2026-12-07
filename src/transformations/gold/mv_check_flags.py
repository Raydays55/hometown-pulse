"""GOLD · mv_check_flags — the signal catalog applied to every check: one row per check with 13 red-flag columns
(D1…H3), the severe level of the money/time flags, the list of flags in plain words, their count and points.

Answers Sun Holdings' Phase 3 feedback ("it looks like one parameter"): every check now shows exactly which rules it
broke. The rules and thresholds live in src/common/signal_rules.py (brand settings, unit-tested); this file only
applies them. A flag is a lead for review, never proof of fraud.
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.signal_rules import SIGNALS, check_flags_sql  # noqa: E402

BRAND = spark.conf.get("applebees.brand")


@dp.materialized_view(
    name="mv_check_flags",
    comment="GOLD. One row per check with the 13 red flags of the signal catalog (flag_* columns, *_severe levels), "
            "flags (labels), flag_families, n_flags, n_severe, flag_points and money_questioned (discounts + voids). "
            "Rules: src/common/signal_rules.py · catalog: mv_signal_catalog.",
    cluster_by=["brand", "business_date", "location_id"],
    table_properties={"quality": "gold"},
)
@dp.expect_or_fail("one_row_per_check", "check_key IS NOT NULL")
@dp.expect("n_flags_in_range", f"n_flags BETWEEN 0 AND {len(SIGNALS)}")
@dp.expect("severe_implies_flag", "n_severe <= n_flags")
def mv_check_flags():
    return spark.sql(check_flags_sql(BRAND))
