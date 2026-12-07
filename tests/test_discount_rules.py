"""The discount-category rule table is a business decision: these tests pin it down with real POS names."""
import pytest

from common.discount_rules import CATEGORIES, RISKY_CATEGORIES, classify, risky_sql_list, to_sql_case

REAL_NAMES = {
    # staff decide → discretionary (fraud-relevant)
    "MANAGER": "MANAGER_COMP", "HQ DISC": "MANAGER_COMP", "RMH-CC": "MANAGER_COMP", "COMP balance: 0.00": "MANAGER_COMP",
    "TASTE": "SERVICE_RECOVERY", "GST CORECT": "SERVICE_RECOVERY", "SERVERERR": "SERVICE_RECOVERY",
    "KITCHNERR": "SERVICE_RECOVERY", "WALKOUT": "SERVICE_RECOVERY", "NOSHOW": "SERVICE_RECOVERY",
    "WRNG STORE": "SERVICE_RECOVERY", "2F20STKCMP": "SERVICE_RECOVERY",
    "EMP 50": "EMPLOYEE_MEAL", "EMP 25%": "EMPLOYEE_MEAL", "EMP 50%": "EMPLOYEE_MEAL", "TRAINER": "EMPLOYEE_MEAL",
    "MIT MEAL": "EMPLOYEE_MEAL",
    # customer-facing offers
    "MILTARY 10": "PROMO_LOYALTY", "Military": "PROMO_LOYALTY", "PUNCHHOLO": "PROMO_LOYALTY",
    "PUNCHH A1 2026GIFT1[$10 off $40]": "PROMO_LOYALTY", "LRM10%": "PROMO_LOYALTY", "KIDS FREE": "PROMO_LOYALTY",
    "FREEAPP": "PROMO_LOYALTY", "Free APP": "PROMO_LOYALTY", "10OFF40": "PROMO_LOYALTY", "5 OFF 25": "PROMO_LOYALTY",
    "BWBOGO": "PROMO_LOYALTY", "HOTEL %": "PROMO_LOYALTY", "MAIL%21": "PROMO_LOYALTY", "Marketing": "PROMO_LOYALTY",
    "Club Applebee's Free Appetizer  ": "PROMO_LOYALTY", "Loyalty Integration Check Discount": "PROMO_LOYALTY",
    "2/20 QUAL": "PROMO_LOYALTY", "ROLLOUT": "PROMO_LOYALTY",
}


@pytest.mark.parametrize("name,expected", REAL_NAMES.items())
def test_real_pos_names(name, expected):
    assert classify(name) == expected


def test_unknown_name_is_other():
    assert classify("SOMETHING NEW") == "OTHER"
    assert classify(None) == "OTHER"


def test_employee_rule_does_not_catch_words_starting_with_emp():
    assert classify("EMPANADA PROMO") == "OTHER"


def test_risky_categories_are_known_categories():
    assert set(RISKY_CATEGORIES) <= set(CATEGORIES)
    assert "PROMO_LOYALTY" not in RISKY_CATEGORIES


def test_sql_case_covers_every_category_and_escapes_quotes():
    sql = to_sql_case("discount_name")
    assert sql.startswith("CASE ") and sql.endswith("ELSE 'OTHER' END")
    for category in CATEGORIES:
        assert f"'{category}'" in sql
    assert "upper(trim(discount_name))" in sql
    assert risky_sql_list() == "'MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL'"


def test_rules_are_chosen_by_brand():
    # rmh is the default brand, so passing it explicitly gives exactly the same SQL and categories as before.
    assert to_sql_case("discount_name", "rmh") == to_sql_case("discount_name")
    assert classify("MANAGER", "rmh") == "MANAGER_COMP"


def test_unknown_brand_fails_loudly():
    # A brand without its own rule table must stop the pipeline, not silently classify everything as OTHER.
    with pytest.raises(ValueError, match="No discount rules for brand 'tacobueno'"):
        to_sql_case("discount_name", "tacobueno")
    with pytest.raises(ValueError):
        classify("MANAGER", "tacobueno")
