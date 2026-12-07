"""GOLD · mv_flag_weekly — each rule's weekly counter: how many checks every red flag fired on, per week (and at the
severe level). Shows that the rules are stable, and what changed from one week to the next. It is how the July
promotion week was caught: a rule that jumps across the whole chain at once is measuring a promotion, not people.
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.signal_rules import flag_weekly_sql  # noqa: E402


@dp.materialized_view(
    name="mv_flag_weekly",
    comment="GOLD. One row per week x red flag: n_checks, n_days in the week, n_flagged, n_severe, pct_checks_flagged.",
    table_properties={"quality": "gold"},
)
def mv_flag_weekly():
    return spark.sql(flag_weekly_sql())
