"""Silver keys and parsing: one definition shared by every silver table (and checked by the unit tests).

A check is identified by (brand, LocationId, BusinessDate, Id): check Ids repeat every day, and two brands can reuse
the same store or check numbers, so the brand is part of the key.
"""

# Order matters: it is the order of the parts inside check_key ("rmh-1234-2026-07-02-55").
CHECK_KEY_COLUMNS = ["brand", "LocationId", "BusinessDate", "Id"]

CHECK_KEY_SQL = f"concat_ws('-', {', '.join(CHECK_KEY_COLUMNS)})"

# The business date written by the POS; when it cannot be parsed, the date in the file path (dt) is used.
BUSINESS_DATE_SQL = "coalesce(try_cast(BusinessDate AS DATE), dt)"


def parse_ts(column):
    """POS times look like '2026-07-02T18:45' (restaurant local time); anything else falls back to a plain cast."""
    return f"coalesce(try_to_timestamp({column}, \"yyyy-MM-dd'T'HH:mm\"), try_cast({column} AS TIMESTAMP))"
