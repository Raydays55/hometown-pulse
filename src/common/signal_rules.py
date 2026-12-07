"""Signal catalog: red flags on each check (one definition shared by the pipeline, the evidence queries and the tests).

Sun Holdings' Phase 3 feedback: "it looks like one parameter". The catalog answers it with 13 visible red flags in
4 families (discounts, voids, payments and tips, check handling), each a plain rule on ONE check, so an auditor can
see exactly why a check was flagged. The Random Forest adds a 14th signal (D6, above-expected discount).

Money and time flags have two levels: the flag itself and a SEVERE level (a second, higher threshold). The evidence
showed no natural cut-off for them (the rate falls smoothly as the dollar minimum rises), so instead of one arbitrary
line, the severe level marks the most extreme ~0.1-0.2% of checks and adds a point to the check's score.

Every flag has an id (D1, V2…), like the named rules of a data pipeline: any number on the dashboard can be traced
back to the rule that produced it, and mv_flag_weekly counts how many checks each rule flags every week.

Thresholds are brand settings (THRESHOLDS_BY_BRAND), not code: onboarding a brand = adding its settings here.
Thresholds were tuned on the dev week (Jul 2-8, 123,677 checks) so each flag fires on well under 1% of checks,
then tested for stability, concentration and sensitivity on all 115 days (see docs/signal_catalog.md).

Dec 5 review ("does each rule measure what its name says?", docs/signal_catalog.md):
- the giveaway flags (D3, D4, P1, P3, H1) count only comps given to GUESTS (manager comps, service recovery), not
  employee meals: a staff member eating and tipping a coworker is not a "sweetheart deal";
- H1 (quick close) applies to dine-in checks only: a to-go order closed in a minute is normal;
- H2 (open over 6 hours) skips a staff member's own meal check, often opened at the start of a shift;
- a walkout write-off (the POS closes the unpaid bill with a WALKOUT discount and a $0 cash payment) counts only as D5:
  before, the same event also set off D1 and P3 (68% / 66% of walkouts), so one walkout scored ~3 times.

A flag is a LEAD for review, never proof of fraud.
"""
from common.discount_rules import GUEST_COMP_CATEGORIES, RISKY_CATEGORIES

RMH_THRESHOLDS = {
    "heavy_comp_share": 0.5,       # D1: manager comp / service recovery >= 50% of the check...
    "heavy_comp_min_usd": 25,      # ...and at least $25
    "heavy_comp_severe_usd": 40,   # severe level: at least $40
    "round_comp_min_usd": 10,      # D3: a round-dollar staff discount of at least $10
    "late_night_from_hour": 22,    # D4: check opened from 10 pm...
    "late_night_to_hour": 4,       # ...to 4 am
    "walkout_names": ["WALKOUT"],  # D5: POS discount names that close a check as a walkout
    "big_void_share": 0.5,         # V2: voids >= 50% of the check...
    "big_void_min_usd": 30,        # ...and at least $30
    "big_void_severe_usd": 50,     # severe level: at least $50
    "comp_tip_share": 0.5,         # P1: >= 50% discounted, yet tipped
    "card_tip_share": 0.5,         # P2: card tip >= 50% of the card amount...
    "card_tip_min_usd": 20,        # ...and at least $20
    "card_tip_severe_usd": 30,     # severe level: at least $30
    "cash_comp_share": 0.5,        # P3: paid in cash with >= 50% staff discount...
    "cash_comp_min_usd": 25,       # ...of at least $25
    "cash_comp_severe_usd": 40,    # severe level: at least $40
    "quick_close_minutes": 3,      # H1: closed in under 3 minutes with a discount or void...
    "quick_close_min_usd": 5,      # ...of at least $5 (14% of quick closes were under $5: not worth an audit)
    "long_open_minutes": 360,      # H2: open more than 6 hours
    "long_open_severe_minutes": 480,  # severe level: more than 8 hours
}
THRESHOLDS_BY_BRAND = {"rmh": RMH_THRESHOLDS}

FAMILIES = ["DISCOUNTS", "VOIDS", "PAYMENTS_TIPS", "CHECK_HANDLING"]
SEVERITY_POINTS = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}

SEVERE_BONUS_POINTS = 1

# rule: a SQL boolean over the per-check features (see features_sql); {placeholders} are brand thresholds.
# severe: {threshold in the rule: brand setting that replaces it} for the severe level.
SIGNALS = [
    {"id": "D1", "name": "HEAVY_MANAGER_COMP", "family": "DISCOUNTS", "severity": "MEDIUM",
     "label": "Heavy manager comp",
     "why": "Manager comp or service recovery covering half the check or more: the largest staff-decided giveaways.",
     "severe": {"heavy_comp_min_usd": "heavy_comp_severe_usd"},
     "rule": "gross_sales > 0 AND manager_comp_amt >= {heavy_comp_share} * gross_sales "
             "AND manager_comp_amt >= {heavy_comp_min_usd}"},
    {"id": "D2", "name": "SELF_APPROVED_DISCOUNT", "family": "DISCOUNTS", "severity": "HIGH",
     "label": "Self-approved discount",
     "why": "The same person applied and approved the discount: the control that should stop abuse was skipped. "
            "Most are promotions in a few stores, which points to a POS setting to fix as well as a person.",
     "rule": "n_self_approved_discounts > 0"},
    {"id": "D3", "name": "ROUND_DOLLAR_COMP", "family": "DISCOUNTS", "severity": "LOW",
     "label": "Round-dollar comp",
     "why": "Guest comps of exact round amounts ($10, $20) are typed by hand rather than tied to a menu item.",
     "rule": "max_round_comp_amt >= {round_comp_min_usd}"},
    {"id": "D4", "name": "LATE_NIGHT_COMP", "family": "DISCOUNTS", "severity": "LOW",
     "label": "Late-night comp",
     "why": "Guest comps late at night, when fewer managers are on the floor (heavy comps are 25-45% more common "
            "after 10 pm than earlier in the day).",
     "rule": "guest_comp_amt > 0 AND (open_hour >= {late_night_from_hour} OR open_hour < {late_night_to_hour})"},
    {"id": "D5", "name": "WALKOUT", "family": "DISCOUNTS", "severity": "HIGH",
     "label": "Walkout",
     "why": "The check was written off because the guest left without paying: a known way to hide cash taken.",
     "rule": "n_walkouts > 0"},
    {"id": "V1", "name": "SELF_APPROVED_VOID", "family": "VOIDS", "severity": "HIGH",
     "label": "Self-approved void",
     "why": "The same person voided the item and approved the void.",
     "rule": "n_self_approved_voids > 0"},
    {"id": "V2", "name": "BIG_VOID", "family": "VOIDS", "severity": "MEDIUM",
     "label": "Big void",
     "why": "Voids worth half the check or more: items rung up and then taken off after the fact.",
     "severe": {"big_void_min_usd": "big_void_severe_usd"},
     "rule": "void_amt >= {big_void_share} * gross_sales AND void_amt >= {big_void_min_usd}"},
    {"id": "P1", "name": "COMP_AND_TIP", "family": "PAYMENTS_TIPS", "severity": "HIGH",
     "label": "Comp and tip",
     "why": "Staff comped half the guest's check or more, yet the guest tipped: the pattern of a 'sweetheart deal' "
            "for a friend. Promotions and employee meals do not count (guests on a promo tip normally; a staff member "
            "tips a coworker).",
     "rule": "gross_sales > 0 AND guest_comp_amt >= {comp_tip_share} * gross_sales AND tip_amt > 0"},
    {"id": "P2", "name": "OVERSIZED_CARD_TIP", "family": "PAYMENTS_TIPS", "severity": "MEDIUM",
     "label": "Oversized card tip",
     "why": "A card tip of half the bill or more: the pattern of a tip added or raised after the guest signed.",
     "severe": {"card_tip_min_usd": "card_tip_severe_usd"},
     "rule": "card_amt_ex_tip > 0 AND card_tip_amt >= {card_tip_share} * card_amt_ex_tip "
             "AND card_tip_amt >= {card_tip_min_usd}"},
    {"id": "P3", "name": "CASH_HEAVY_COMP", "family": "PAYMENTS_TIPS", "severity": "MEDIUM",
     "label": "Cash + heavy comp",
     "why": "A cash check with a large guest comp: the guest may have paid full price in cash.",
     "severe": {"cash_comp_min_usd": "cash_comp_severe_usd"},
     "rule": "paid_cash AND gross_sales > 0 AND guest_comp_amt >= {cash_comp_share} * gross_sales "
             "AND guest_comp_amt >= {cash_comp_min_usd}"},
    {"id": "H1", "name": "QUICK_CLOSE_ADJUSTED", "family": "CHECK_HANDLING", "severity": "MEDIUM",
     "label": "Quick close with adjustment",
     "why": "A dine-in check closed within minutes while carrying a guest comp or a void (to-go orders close fast "
            "normally, so they do not count).",
     "rule": "channel = 'DINE_IN' AND duration_min < {quick_close_minutes} "
             "AND guest_comp_amt + void_amt >= {quick_close_min_usd}"},
    {"id": "H2", "name": "OPEN_OVER_6H", "family": "CHECK_HANDLING", "severity": "LOW",
     "label": "Open over 6 hours",
     "why": "A check left open for hours can be reused for other guests' orders. A staff member's own meal check "
            "(often opened at the start of a shift) does not count.",
     "severe": {"long_open_minutes": "long_open_severe_minutes"},
     "rule": "duration_min > {long_open_minutes} AND NOT (employee_meal_amt > 0 AND guest_comp_amt = 0)"},
    {"id": "H3", "name": "PAID_NO_ITEMS", "family": "CHECK_HANDLING", "severity": "HIGH",
     "label": "Paid with no items",
     "why": "Money was taken on a check with no items.",
     "rule": "n_item_lines = 0 AND payment_amt > 0"},
]


def thresholds_for(brand):
    """The brand's thresholds; an unknown brand fails loudly instead of silently using another brand's."""
    try:
        return THRESHOLDS_BY_BRAND[brand]
    except KeyError:
        raise ValueError(f"No signal thresholds for brand {brand!r}. Known brands: {sorted(THRESHOLDS_BY_BRAND)}. "
                         "Add them to THRESHOLDS_BY_BRAND (see docs/brand_contract.md).") from None


def _sql_list(values):
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def column_name(signal):
    """flag_d1_heavy_manager_comp"""
    return f"flag_{signal['id'].lower()}_{signal['name'].lower()}"


def features_sql(brand, prefix=""):
    """One row per check with the inputs every rule needs. prefix = 'catalog.schema.' outside the pipeline."""
    t = thresholds_for(brand)
    risky = _sql_list(RISKY_CATEGORIES)
    guest = _sql_list(GUEST_COMP_CATEGORIES)
    walkout = f"upper(trim(discount_name)) IN ({_sql_list(t['walkout_names'])})"
    return f"""
WITH disc AS (
  SELECT check_key,
    sum(CASE WHEN discount_category IN ({risky}) THEN discount_amt ELSE 0 END) AS staff_discount_amt,
    sum(CASE WHEN discount_category IN ({guest}) AND NOT {walkout} THEN discount_amt ELSE 0 END) AS guest_comp_amt,
    sum(CASE WHEN discount_category = 'EMPLOYEE_MEAL' THEN discount_amt ELSE 0 END) AS employee_meal_amt,
    sum(CASE WHEN discount_category IN ('MANAGER_COMP', 'SERVICE_RECOVERY') AND NOT {walkout} THEN discount_amt ELSE 0 END)
                                                                            AS manager_comp_amt,
    sum(CASE WHEN is_self_approved THEN 1 ELSE 0 END)                      AS n_self_approved_discounts,
    max(CASE WHEN is_round_amount AND discount_category IN ({guest}) AND NOT {walkout} THEN discount_amt END)
                                                                            AS max_round_comp_amt,
    sum(CASE WHEN {walkout} THEN 1 ELSE 0 END) AS n_walkouts
  FROM {prefix}st_discounts WHERE has_value GROUP BY check_key
),
voids AS (
  SELECT check_key, count(*) AS n_voids, sum(void_amt) AS void_amt,
         sum(CASE WHEN is_self_approved THEN 1 ELSE 0 END) AS n_self_approved_voids
  FROM {prefix}st_voids GROUP BY check_key
),
rc AS (   -- one channel per revenue center (deduplicated, so a repeated id in the reference file cannot double checks)
  SELECT brand, revenue_center_id, max(channel) AS channel FROM {prefix}mv_dim_revenue_center GROUP BY brand, revenue_center_id
),
pay AS (
  SELECT check_key,
         sum(CASE WHEN payment_group IN ('CARD', 'ONLINE_CARD') THEN tip_amt ELSE 0 END)       AS card_tip_amt,
         sum(CASE WHEN payment_group IN ('CARD', 'ONLINE_CARD') THEN amount_ex_tip ELSE 0 END) AS card_amt_ex_tip
  FROM {prefix}st_payments GROUP BY check_key
)
SELECT c.brand, c.check_key, c.location_id, c.check_id, c.business_date,
       date_trunc('week', c.business_date) AS week_start,
       c.open_ts, c.open_hour, c.day_of_week, c.server_employee_id, c.revenue_center_id,
       c.gross_sales, c.net_sales, c.total_discount_amt, c.tip_amt, c.payment_amt, c.paid_cash,
       c.duration_min, c.n_item_lines, coalesce(rc.channel, 'UNKNOWN') AS channel,
       coalesce(d.staff_discount_amt, 0)        AS staff_discount_amt,
       coalesce(d.guest_comp_amt, 0)            AS guest_comp_amt,
       coalesce(d.employee_meal_amt, 0)         AS employee_meal_amt,
       coalesce(d.manager_comp_amt, 0)          AS manager_comp_amt,
       coalesce(d.n_self_approved_discounts, 0) AS n_self_approved_discounts,
       coalesce(d.max_round_comp_amt, 0)        AS max_round_comp_amt,
       coalesce(d.n_walkouts, 0)                AS n_walkouts,
       coalesce(v.n_voids, 0)                   AS n_voids,
       coalesce(v.void_amt, 0)                  AS void_amt,
       coalesce(v.n_self_approved_voids, 0)     AS n_self_approved_voids,
       coalesce(p.card_tip_amt, 0)              AS card_tip_amt,
       coalesce(p.card_amt_ex_tip, 0)           AS card_amt_ex_tip
FROM {prefix}st_checks_cleaned c
LEFT JOIN disc d ON c.check_key = d.check_key
LEFT JOIN voids v ON c.check_key = v.check_key
LEFT JOIN pay p ON c.check_key = p.check_key
LEFT JOIN rc ON c.brand = rc.brand AND c.revenue_center_id = rc.revenue_center_id
"""


def flag_expressions(brand, overrides=None):
    """[(column_name, SQL boolean)] — NULL inputs count as 'not flagged'. overrides: {threshold: value} for
    sensitivity tests."""
    t = {**thresholds_for(brand), **(overrides or {})}
    return [(column_name(s), f"coalesce(({s['rule'].format(**t)}), false)") for s in SIGNALS]


def severe_expressions(brand, overrides=None):
    """[(column_name + '_severe', SQL boolean)] for the flags with a severe level: the same rule, with the
    dollar / time minimum raised to the brand's severe setting."""
    t = {**thresholds_for(brand), **(overrides or {})}
    out = []
    for s in SIGNALS:
        if "severe" in s:
            ts = {**t, **{rule_key: t[severe_key] for rule_key, severe_key in s["severe"].items()}}
            out.append((column_name(s) + "_severe", f"coalesce(({s['rule'].format(**ts)}), false)"))
    return out


def flagged_sql(brand, prefix="", overrides=None):
    """Features + one boolean column per flag and per severe level (plain ANSI SQL: the unit tests run it in
    DuckDB)."""
    cols = flag_expressions(brand, overrides) + severe_expressions(brand, overrides)
    flag_cols = ",\n       ".join(f"{expr} AS {col}" for col, expr in cols)
    return f"""
WITH features AS ({features_sql(brand, prefix)})
SELECT *,
       {flag_cols}
FROM features
"""


def check_flags_sql(brand, prefix=""):
    """The full SELECT behind mv_check_flags: features + one boolean per flag + the list of flags (severe ones
    marked) + their count, families, severity points and the money on the check that a flag questions
    (discounts + voids)."""
    def label(s):
        base = f"'{s['id']} {s['label']}'"
        if "severe" not in s:
            return f"CASE WHEN {column_name(s)} THEN {base} END"
        return (f"CASE WHEN {column_name(s)}_severe THEN '{s['id']} {s['label']} (severe)' "
                f"WHEN {column_name(s)} THEN {base} END")
    names = ", ".join(label(s) for s in SIGNALS)
    count = " + ".join(f"CASE WHEN {column_name(s)} THEN 1 ELSE 0 END" for s in SIGNALS)
    points = " + ".join(f"CASE WHEN {column_name(s)} THEN {SEVERITY_POINTS[s['severity']]} ELSE 0 END"
                        for s in SIGNALS)
    severe = " + ".join(f"CASE WHEN {col} THEN 1 ELSE 0 END" for col, _ in severe_expressions(brand))
    fam = ", ".join(
        f"CASE WHEN {' OR '.join(column_name(s) for s in SIGNALS if s['family'] == f)} THEN '{f}' END"
        for f in FAMILIES)
    return f"""
WITH flagged AS ({flagged_sql(brand, prefix)})
SELECT *,
       filter(array({names}), x -> x IS NOT NULL)      AS flags,
       filter(array({fam}), x -> x IS NOT NULL)        AS flag_families,
       {count}                                          AS n_flags,
       {severe}                                         AS n_severe,
       {points} + {SEVERE_BONUS_POINTS} * ({severe})    AS flag_points,
       total_discount_amt + void_amt                    AS money_questioned
FROM flagged
"""


# Signals computed outside the pipeline (by a model in a job task), listed in the catalog so the BI team sees one list.
MODEL_SIGNALS = [
    {"id": "D6", "name": "ABOVE_EXPECTED_DISCOUNT", "family": "DISCOUNTS", "severity": "MEDIUM",
     "label": "Above-expected discount",
     "why": "The staff discount is far above what the Random Forest expects for that check's store, weekday, hour, "
            "channel, party size and bill: unusual for the situation, not just large.",
     "rule": "actual - expected >= $25 AND actual >= 3x expected (Random Forest; see gold_rf_check_scores)",
     "flag_column": "gold_rf_check_scores.flag_d6_above_expected"},
]


def catalog_rows(brand):
    """The catalog as rows (id, name, family, severity, label, why, rule and severe rule with thresholds) for the
    mv_signal_catalog table, the dashboard legend and the Genie instructions."""
    t = thresholds_for(brand)
    rows = []
    for s in SIGNALS:
        severe_rule = None
        if "severe" in s:
            ts = {**t, **{k: t[v] for k, v in s["severe"].items()}}
            severe_rule = s["rule"].format(**ts)
        rows.append({"brand": brand, "signal_id": s["id"], "signal_name": s["name"], "family": s["family"],
                     "severity": s["severity"], "points": SEVERITY_POINTS[s["severity"]], "label": s["label"],
                     "why_it_matters": s["why"], "rule": s["rule"].format(**t), "severe_rule": severe_rule,
                     "flag_column": column_name(s), "source": "rule"})
    for m in MODEL_SIGNALS:
        rows.append({"brand": brand, "signal_id": m["id"], "signal_name": m["name"], "family": m["family"],
                     "severity": m["severity"], "points": SEVERITY_POINTS[m["severity"]], "label": m["label"],
                     "why_it_matters": m["why"], "rule": m["rule"], "severe_rule": None,
                     "flag_column": m["flag_column"], "source": "model"})
    return sorted(rows, key=lambda r: r["signal_id"])


# ---- Roll-ups (gold): per server, per store, per week ------------------------------------------------------------
MIN_CHECKS_FOR_PEERS = 50   # servers with fewer checks are shown but not ranked against peers
TIER_RED_RATIO = 3.0        # flag points per 100 checks >= 3x the peer median → RED
TIER_AMBER_RATIO = 2.0      # >= 2x → AMBER
TIER_MIN_FLAGGED = 5        # and at least 5 flagged checks, so one bad night does not make a server RED
# A manager-server rings their own checks AND approves discounts / voids for other staff. Their self-approvals (D2,
# V1) are a segregation-of-duties gap that the store fixes (FIX CONTROL: GM + POS admin), so they are left out of the
# person's tier; the checks keep the flags and the store still counts them. Dec 5 (prod): one person approved 1,826
# lines for 34 staff and was RED at 30.5x only for approving their own promos. 87% of all self-approvals come from
# people who never approve for others, so for regular servers self-approval stays a personal flag.
MANAGER_SERVER_MIN_APPROVALS = 20   # discount + void lines approved for OTHER employees
SELF_APPROVAL_SIGNALS = ("D2", "V1")


def _flag_counts():
    return ",\n  ".join(f"sum(CASE WHEN {column_name(s)} THEN 1 ELSE 0 END) AS n_{s['id'].lower()}" for s in SIGNALS)


def _top_flags():
    """The 3 most frequent flags of a group, as labels: ['D1 Heavy manager comp', ...]"""
    items = ", ".join(f"named_struct('n', n_{s['id'].lower()}, 'label', '{s['id']} {s['label']}')" for s in SIGNALS)
    return f"transform(slice(reverse(array_sort(filter(array({items}), x -> x.n > 0))), 1, 3), x -> x.label)"


def _common_measures():
    return f"""count(*)                                                        AS n_checks,
  sum(CASE WHEN n_flags >= 1 THEN 1 ELSE 0 END)                   AS n_flagged_checks,
  sum(CASE WHEN n_flags >= 2 THEN 1 ELSE 0 END)                   AS n_multi_flag_checks,
  sum(CASE WHEN n_severe >= 1 THEN 1 ELSE 0 END)                  AS n_severe_checks,
  sum(flag_points)                                                AS flag_points,
  sum(CASE WHEN n_flags >= 1 THEN money_questioned ELSE 0 END)    AS money_questioned_flagged,
  sum(money_questioned)                                           AS money_questioned_all,
  sum(gross_sales)                                                AS gross_sales,
  {_flag_counts()}"""


def server_flags_sql(source="mv_check_flags", prefix=""):
    """One row per server: flags per 100 checks compared with the other servers of their main store (fair: same
    store, same managers, same guests), a RED / AMBER / GREEN tier and their top 3 flags.

    Manager-servers (MANAGER_SERVER_MIN_APPROVALS): their self-approval flags (SELF_APPROVAL_SIGNALS) are scored at
    the store as a control gap, not in their own points, counts or top flags. self_approval_checks keeps the raw count.
    prefix = 'catalog.schema.' for the silver tables outside the pipeline."""
    p = prefix
    self_sigs = [sig for sig in SIGNALS if sig["id"] in SELF_APPROVAL_SIGNALS]
    any_self = " OR ".join(column_name(sig) for sig in self_sigs)
    self_n = " + ".join(f"CASE WHEN {column_name(sig)} THEN 1 ELSE 0 END" for sig in self_sigs)
    self_pts = " + ".join(f"CASE WHEN {column_name(sig)} THEN {SEVERITY_POINTS[sig['severity']]} ELSE 0 END"
                          for sig in self_sigs)
    flag_cols = ",\n         ".join(
        f"{column_name(sig)} AND NOT a.is_manager_server AS {column_name(sig)}" if sig["id"] in SELF_APPROVAL_SIGNALS
        else column_name(sig) for sig in SIGNALS)
    return f"""
WITH approvals AS (   -- discount and void lines each employee approved for ANOTHER employee
  SELECT manager_id AS approver_id, count(*) AS approvals_for_others
  FROM (SELECT manager_id, employee_id FROM {p}st_discounts WHERE has_value
        UNION ALL
        SELECT manager_id, employee_id FROM {p}st_voids) x
  WHERE manager_id IS NOT NULL AND manager_id <> employee_id
  GROUP BY manager_id
),
roles AS (
  SELECT DISTINCT f.server_employee_id, coalesce(ap.approvals_for_others, 0) AS approvals_for_others,
         coalesce(ap.approvals_for_others, 0) >= {MANAGER_SERVER_MIN_APPROVALS} AS is_manager_server
  FROM {source} f LEFT JOIN approvals ap ON ap.approver_id = f.server_employee_id
  WHERE f.server_employee_id IS NOT NULL
),
scored AS (   -- the checks as the tier sees them: a manager-server's self-approvals go to the store, not the person
  SELECT f.brand, f.server_employee_id, f.location_id, f.business_date, f.n_severe, f.money_questioned,
         f.gross_sales, a.approvals_for_others, a.is_manager_server,
         CASE WHEN {any_self} THEN 1 ELSE 0 END AS is_self_approval_check,
         f.n_flags - CASE WHEN a.is_manager_server THEN {self_n} ELSE 0 END AS n_flags,
         f.flag_points - CASE WHEN a.is_manager_server THEN {self_pts} ELSE 0 END AS flag_points,
         {flag_cols}
  FROM {source} f JOIN roles a ON a.server_employee_id = f.server_employee_id
),
s AS (
  SELECT brand, server_employee_id, mode(location_id) AS primary_location_id,
         count(DISTINCT location_id) AS n_locations, min(business_date) AS first_date, max(business_date) AS last_date,
         max(approvals_for_others) AS approvals_for_others, bool_or(is_manager_server) AS is_manager_server,
         sum(is_self_approval_check) AS self_approval_checks,
  {_common_measures()}
  FROM scored
  GROUP BY brand, server_employee_id
),
r AS (
  SELECT *, 100.0 * n_flagged_checks / n_checks AS flagged_per_100, 100.0 * flag_points / n_checks AS points_per_100
  FROM s
),
peers AS (
  SELECT brand, primary_location_id, percentile_approx(points_per_100, 0.5) AS peer_median_points_per_100,
         count(*) AS n_peers
  FROM r WHERE n_checks >= {MIN_CHECKS_FOR_PEERS} GROUP BY brand, primary_location_id
)
SELECT r.*, p.peer_median_points_per_100, p.n_peers,
       try_divide(r.points_per_100, nullif(p.peer_median_points_per_100, 0)) AS ratio_vs_peers,
       CASE WHEN r.n_checks < {MIN_CHECKS_FOR_PEERS} THEN 'NOT_RANKED'
            WHEN r.n_flagged_checks >= {TIER_MIN_FLAGGED}
                 AND r.points_per_100 >= {TIER_RED_RATIO} * coalesce(nullif(p.peer_median_points_per_100, 0), 1e9) THEN 'RED'
            WHEN r.n_flagged_checks >= {TIER_MIN_FLAGGED}
                 AND r.points_per_100 >= {TIER_AMBER_RATIO} * coalesce(nullif(p.peer_median_points_per_100, 0), 1e9) THEN 'AMBER'
            ELSE 'GREEN' END AS flag_tier,
       {_top_flags().replace('n_', 'r.n_')} AS top_flags
FROM r LEFT JOIN peers p ON r.brand = p.brand AND r.primary_location_id = p.primary_location_id
"""


def store_flags_sql(source="mv_check_flags"):
    """One row per store: flags per 100 checks compared with the chain median, a tier and the top 3 flags."""
    return f"""
WITH s AS (
  SELECT brand, location_id, count(DISTINCT server_employee_id) AS n_servers,
  {_common_measures()}
  FROM {source} GROUP BY brand, location_id
),
r AS (
  SELECT *, 100.0 * n_flagged_checks / n_checks AS flagged_per_100, 100.0 * flag_points / n_checks AS points_per_100
  FROM s
),
chain AS (SELECT brand, percentile_approx(points_per_100, 0.5) AS chain_median_points_per_100 FROM r GROUP BY brand)
SELECT r.*, c.chain_median_points_per_100,
       r.points_per_100 / nullif(c.chain_median_points_per_100, 0) AS ratio_vs_chain,
       CASE WHEN r.points_per_100 >= 1.5 * c.chain_median_points_per_100 THEN 'RED'
            WHEN r.points_per_100 >= 1.2 * c.chain_median_points_per_100 THEN 'AMBER'
            ELSE 'GREEN' END AS flag_tier,
       rank() OVER (PARTITION BY r.brand ORDER BY r.points_per_100 DESC) AS flag_rank,
       {_top_flags().replace('n_', 'r.n_')} AS top_flags
FROM r JOIN chain c ON r.brand = c.brand
"""


def flag_weekly_sql(source="mv_check_flags"):
    """One row per week x flag: how many checks the rule flagged (and at the severe level) — the rule's counter,
    used for the stability evidence and the 'what changed' view."""
    sums = ",\n    ".join(
        f"sum(CASE WHEN {column_name(s)} THEN 1 ELSE 0 END) AS n_{s['id'].lower()}, "
        + (f"sum(CASE WHEN {column_name(s)}_severe THEN 1 ELSE 0 END)" if "severe" in s else "CAST(NULL AS BIGINT)")
        + f" AS sev_{s['id'].lower()}" for s in SIGNALS)
    stack = ", ".join(f"'{s['id']}', '{s['label']}', '{s['family']}', n_{s['id'].lower()}, sev_{s['id'].lower()}"
                      for s in SIGNALS)
    return f"""
WITH w AS (
  SELECT brand, week_start, count(*) AS n_checks, count(DISTINCT business_date) AS n_days,
    {sums}
  FROM {source} GROUP BY brand, week_start
)
SELECT brand, week_start, n_checks, n_days, signal_id, label, family, n_flagged, n_severe,
       100.0 * n_flagged / n_checks AS pct_checks_flagged
FROM w LATERAL VIEW stack({len(SIGNALS)}, {stack}) t AS signal_id, label, family, n_flagged, n_severe
"""


# ---- Stratified audit sample (gold): what the BI team reviews to measure precision ------------------------------
AUDIT_SAMPLE = {
    "per_stratum": 4,     # flagged checks drawn from each family x store tier group (4 x 3 x 4 = 48)
    "control": 12,        # unflagged checks, drawn the same way: the comparison group
    "recent_days": 28,    # the last 4 weeks of data, so receipts and camera footage are still easy to find
    "seed": "applebees-2026",
}


def _family_points(family):
    terms = [f"CASE WHEN {column_name(s)} THEN {SEVERITY_POINTS[s['severity']]} ELSE 0 END"
             for s in SIGNALS if s["family"] == family]
    return " + ".join(terms)


def _primary_family():
    """The family that contributes the most points to a check (ties: the first in FAMILIES, via a small bonus)."""
    items = []
    for i, family in enumerate(FAMILIES):
        tie_break = 0.1 * (len(FAMILIES) - i)
        items.append(f"named_struct('pts', {_family_points(family)} + {tie_break:.1f}, 'family', '{family}')")
    return f"array_max(array({', '.join(items)})).family"


def audit_sample_sql(checks="mv_check_flags", stores="mv_store_flags", settings=None):
    """A stratified random sample of checks for human review. Strata = the check's primary flag family x its store's
    tier, plus a CONTROL stratum of unflagged checks. Within each stratum checks are ordered by a hash of the key
    (reproducible pseudo-random order) and the first n are taken. sample_weight = stratum size / n drawn, so review
    results can be scaled up to the whole population."""
    a = {**AUDIT_SAMPLE, **(settings or {})}
    return f"""
WITH recent AS (
  SELECT c.*, s.flag_tier AS store_tier
  FROM {checks} c JOIN {stores} s ON c.brand = s.brand AND c.location_id = s.location_id
  WHERE c.business_date > (SELECT max(business_date) FROM {checks}) - INTERVAL {a['recent_days']} DAYS
),
strata AS (
  SELECT *,
         CASE WHEN n_flags = 0 THEN 'CONTROL' ELSE concat({_primary_family()}, ' x ', store_tier) END AS stratum,
         xxhash64(check_key, '{a['seed']}') AS draw_order
  FROM recent
),
ranked AS (
  SELECT *, row_number() OVER (PARTITION BY stratum ORDER BY draw_order) AS draw_rank,
         count(*) OVER (PARTITION BY stratum) AS stratum_population
  FROM strata
)
SELECT brand, stratum, CASE WHEN stratum = 'CONTROL' THEN 'UNFLAGGED' ELSE split(stratum, ' x ')[0] END AS family,
       store_tier, draw_rank, stratum_population,
       stratum_population / least(stratum_population,
                                  CASE WHEN stratum = 'CONTROL' THEN {a['control']} ELSE {a['per_stratum']} END)
                                                                           AS sample_weight,
       check_key, location_id, check_id, business_date, open_ts, server_employee_id, gross_sales, total_discount_amt,
       void_amt, tip_amt, money_questioned, n_flags, n_severe, flag_points, flags,
       CAST(NULL AS STRING) AS review_outcome,   -- filled by the BI team: CONFIRMED_ISSUE / EXPLAINED / UNCLEAR
       CAST(NULL AS STRING) AS review_note
FROM ranked
WHERE draw_rank <= CASE WHEN stratum = 'CONTROL' THEN {a['control']} ELSE {a['per_stratum']} END
"""
