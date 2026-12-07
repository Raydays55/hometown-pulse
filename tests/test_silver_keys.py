"""The check key is shared by every silver table: these tests pin down its parts and their order."""
from common.silver_keys import BUSINESS_DATE_SQL, CHECK_KEY_COLUMNS, CHECK_KEY_SQL, parse_ts


def test_key_starts_with_brand_and_has_four_parts():
    # Two brands can reuse the same store and check numbers, so the brand must be part of the key.
    assert CHECK_KEY_COLUMNS == ["brand", "LocationId", "BusinessDate", "Id"]


def test_key_sql_uses_the_columns_in_order():
    assert CHECK_KEY_SQL == "concat_ws('-', brand, LocationId, BusinessDate, Id)"


def test_business_date_falls_back_to_the_file_date():
    assert "BusinessDate" in BUSINESS_DATE_SQL and BUSINESS_DATE_SQL.rstrip(")").endswith("dt")


def test_parse_ts_uses_the_pos_format_then_a_plain_cast():
    sql = parse_ts("OpenTime")
    assert "yyyy-MM-dd'T'HH:mm" in sql
    assert "try_cast(OpenTime AS TIMESTAMP)" in sql
