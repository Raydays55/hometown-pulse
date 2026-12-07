"""GOLD · mv_store_flags — red flags rolled up per store: flag points per 100 checks against the chain median
(RED >= 1.5x, AMBER >= 1.2x), rank and top 3 flags. Feeds the dashboard's store view and the SQL alert.
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.signal_rules import store_flags_sql  # noqa: E402


@dp.materialized_view(
    name="mv_store_flags",
    comment="GOLD. One row per store: checks, flagged / multi-flag / severe checks, flag points per 100 checks, "
            "ratio_vs_chain, flag_tier, flag_rank, top_flags, n_<flag> counts and money_questioned_flagged.",
    table_properties={"quality": "gold"},
)
def mv_store_flags():
    return spark.sql(store_flags_sql())
