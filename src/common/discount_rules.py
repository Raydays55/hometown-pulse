"""Discount categories: one rule table, used both in Python (tests, notebooks) and in SQL (the pipeline).

The POS has ~70 free-text discount names. We group them by *who decides the discount*, because that is what matters
for fraud: a promotion is tied to a customer offer, while a manager comp or a "service recovery" comp is decided by
staff and is where theft can hide. The grouping is an assumption reviewed with Sun Holdings; unmatched names fall into
OTHER and are monitored by a pipeline expectation.

Discount names are brand-specific, so each brand has its own rule table in RULES_BY_BRAND (the pipeline picks it with
the `brand` bundle setting). Onboarding a brand = adding its table here; the code that uses it does not change.
"""
import re

# RMH (Applebee's). Order matters: the first matching rule wins.
RULES = [
    {
        "category": "EMPLOYEE_MEAL",
        "exact": ["MIT MEAL", "TRAINER"],
        "prefixes": [],
        "contains": [],
        "regex": [r"^EMP[ 0-9]"],
    },
    {
        "category": "MANAGER_COMP",
        "exact": ["MANAGER", "HQ DISC", "RMH-CC"],
        "prefixes": ["COMP BALANCE"],
        "contains": [],
        "regex": [],
    },
    {
        "category": "SERVICE_RECOVERY",
        "exact": ["TASTE", "GST CORECT", "SERVERERR", "KITCHNERR", "WALKOUT", "TEMP", "SPEED", "WAIT", "NOSHOW",
                  "WRNG DRINK", "WRNG STORE", "2F20STKCMP"],
        "prefixes": [],
        "contains": [],
        "regex": [],
    },
    {
        "category": "PROMO_LOYALTY",
        "exact": ["KIDS FREE", "MARKETING", "2/20 QUAL", "PRIDE", "BIRTHDAY", "GC BONUS", "ENTRE CARD", "ROLLOUT"],
        "prefixes": ["PUNCHH", "LRM", "MIL", "CLUB APPLEBEE", "LOYALTY", "FREE", "HOTEL", "MAIL"],
        "contains": ["BOGO"],
        "regex": [r"^[0-9]+ ?OFF ?[0-9]+$"],
    },
]
RULES_BY_BRAND = {"rmh": RULES}
DEFAULT_BRAND = "rmh"
DEFAULT_CATEGORY = "OTHER"
CATEGORIES = [r["category"] for r in RULES] + [DEFAULT_CATEGORY]

# "Discretionary" discounts: decided by staff, not by a customer-facing offer → the fraud-relevant ones.
RISKY_CATEGORIES = ("MANAGER_COMP", "SERVICE_RECOVERY", "EMPLOYEE_MEAL")

# Comps given to GUESTS: staff-decided discounts on a guest's check. Employee meals are staff-decided too, but they are
# the staff member's own food, so the red flags about giveaways to guests (D3, D4, P1, P3, H1) leave them out.
# Dec 5 review: employee meals were 52% of P1 "comp and tip" checks (a staff member tipping a coworker) and 43% of D4.
GUEST_COMP_CATEGORIES = ("MANAGER_COMP", "SERVICE_RECOVERY")


def normalize(name):
    """POS names come with stray spaces and mixed case ("Club Applebee's Free Appetizer  ")."""
    return (name or "").strip().upper()


def rules_for(brand):
    """The brand's rule table; an unknown brand fails loudly instead of classifying every discount as OTHER."""
    try:
        return RULES_BY_BRAND[brand]
    except KeyError:
        raise ValueError(f"No discount rules for brand {brand!r}. Known brands: {sorted(RULES_BY_BRAND)}. "
                         "Add its rule table to RULES_BY_BRAND (see docs/brand_contract.md).") from None


def classify(name, brand=DEFAULT_BRAND):
    """Python version of the rule table (used in tests and notebooks)."""
    n = normalize(name)
    for rule in rules_for(brand):
        if (n in rule["exact"]
                or any(n.startswith(p) for p in rule["prefixes"])
                or any(c in n for c in rule["contains"])
                or any(re.search(rx, n) for rx in rule["regex"])):
            return rule["category"]
    return DEFAULT_CATEGORY


def _sql_str(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def to_sql_case(column, brand=DEFAULT_BRAND):
    """SQL version of the same rule table: returns a CASE expression over upper(trim(<column>))."""
    n = f"upper(trim({column}))"
    branches = []
    for rule in rules_for(brand):
        conds = []
        if rule["exact"]:
            conds.append(f"{n} IN ({', '.join(_sql_str(x) for x in rule['exact'])})")
        conds += [f"{n} LIKE {_sql_str(p + '%')}" for p in rule["prefixes"]]
        conds += [f"{n} LIKE {_sql_str('%' + c + '%')}" for c in rule["contains"]]
        conds += [f"{n} RLIKE {_sql_str(rx)}" for rx in rule["regex"]]
        branches.append(f"WHEN {' OR '.join(conds)} THEN {_sql_str(rule['category'])}")
    return "CASE " + " ".join(branches) + f" ELSE {_sql_str(DEFAULT_CATEGORY)} END"


def risky_sql_list():
    """For SQL filters: 'MANAGER_COMP', 'SERVICE_RECOVERY', 'EMPLOYEE_MEAL'"""
    return ", ".join(_sql_str(c) for c in RISKY_CATEGORIES)
