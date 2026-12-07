"""GOLD · mv_server_flags — red flags rolled up per server and compared FAIRLY: flag points per 100 checks against
the other servers of the same store (same managers, same guests). Tier RED >= 3x the store's median, AMBER >= 2x,
with at least 5 flagged checks; servers with < 50 checks are listed but not ranked. Employees by ID only.
"""
import sys

from pyspark import pipelines as dp

sys.path.append(spark.conf.get("applebees.src_path"))
from common.signal_rules import server_flags_sql  # noqa: E402


@dp.materialized_view(
    name="mv_server_flags",
    comment="GOLD. One row per server: checks, flagged / multi-flag / severe checks, flag points per 100 checks, "
            "store peer median, ratio_vs_peers, flag_tier (RED / AMBER / GREEN / NOT_RANKED), top_flags, n_<flag> "
            "counts and money_questioned_flagged.",
    table_properties={"quality": "gold"},
)
@dp.expect("tier_known", "flag_tier IN ('RED', 'AMBER', 'GREEN', 'NOT_RANKED')")
def mv_server_flags():
    return spark.sql(server_flags_sql())
