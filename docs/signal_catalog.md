# Signal catalog: red flags on every check

**Why it exists.** At the Phase 3 review, Sun Holdings said our solution "looks like one parameter". The checks hold
much more than one number, so the catalog turns them into **13 visible red flags in 4 families**, each a plain rule
on one check. An auditor sees exactly which rule a check broke. The Random Forest adds a 14th signal (D6, a discount
far above what is normal for that store, weekday and shift).

**A flag is a lead for review, never proof of fraud.** The data has no confirmed fraud cases, so the catalog is
validated with evidence (below) and with a stratified audit sample the BI team can review.

- Rules and thresholds: [`src/common/signal_rules.py`](../src/common/signal_rules.py) (one definition shared by the
  pipeline, the evidence queries and the unit tests; thresholds are brand settings, not code)
- Tables: `mv_check_flags` (one row per check) · `mv_server_flags` · `mv_store_flags` · `mv_flag_weekly` ·
  `mv_signal_catalog` (this catalog as a table)
- Tests: [`tests/test_signal_rules.py`](../tests/test_signal_rules.py) runs every rule on handmade checks

## The 13 red flags (brand `rmh`)

| Id | Red flag | Rule | Severe level | Severity | % of checks* |
|---|---|---|---|---|---|
| **Discounts** | | | | | |
| D1 | Heavy manager comp | Manager comp or service recovery ≥ 50% of the check and ≥ $25 | ≥ $40 | Medium | 0.44% |
| D2 | Self-approved discount | The server approved their own discount | | High | 0.02% |
| D3 | Round-dollar comp | Guest comp of an exact round amount, ≥ $10 | | Low | 0.14% |
| D4 | Late-night comp | Guest comp on a check opened 10 pm – 4 am | | Low | 0.34% |
| D5 | Walkout | The check was written off as a walkout | | High | 0.11% |
| D6 | Above-expected discount | *Random Forest: discount far above the model's expectation for the context* | | | |
| **Voids** | | | | | |
| V1 | Self-approved void | The server approved their own void | | High | 0.09% |
| V2 | Big void | Voids ≥ 50% of the check and ≥ $30 | ≥ $50 | Medium | 0.17% |
| **Payments and tips** | | | | | |
| P1 | Comp and tip | Guest comp ≥ 50% of the check, yet the guest tipped (promotions and employee meals excluded) | | High | 0.08% |
| P2 | Oversized card tip | Card tip ≥ 50% of the card amount and ≥ $20 | ≥ $30 | Medium | 0.43% |
| P3 | Cash + heavy comp | Paid in cash with a guest comp ≥ 50% of the check and ≥ $25 | ≥ $40 | Medium | 0.36% |
| **Check handling** | | | | | |
| H1 | Quick close with adjustment | Dine-in check closed in under 3 minutes with a guest comp or a void worth ≥ $5 | | Medium | 0.29% |
| H2 | Open over 6 hours | The check stayed open more than 6 hours (a staff member's own meal check excluded) | > 8 hours | Low | 0.33% |
| H3 | Paid with no items | Money taken on a check with no items | | High | 0.01% |

\* All 115 days in production (Apr 28 – Aug 20, 2026; 2,142,846 checks), after the Dec 5 base review below.
**Guest comp** = manager comp or service recovery: a staff-decided discount on a guest's check. Employee meals
are staff-decided too, but they are the staff member's own food.

**Score.** Each flag adds points by severity (High 3 · Medium 2 · Low 1), and a severe level adds 1 more. Servers
are compared with the other servers of **their own store** (points per 100 checks vs the store's median): RED ≥ 3×,
AMBER ≥ 2×, with at least 5 flagged checks; servers with fewer than 50 checks are not ranked. Stores are compared
with the chain median (RED ≥ 1.5×, AMBER ≥ 1.2×).

## Dec 5 base review: does each rule measure what its name says?

Before building more on the flags, we audited them with three label-free tests (the data has no confirmed fraud):
what each flag actually fires on, whether a server's rate is stable from the first half of the data to the second
(a habit, not chance), and whether the result agrees with the independent Random Forest.

**What we found and fixed:**

| Finding | Evidence | Fix |
|---|---|---|
| **Employee meals set off the "giveaway" flags.** A staff member eating at the end of a shift and tipping a coworker looked like a sweetheart deal | Share of each flag's checks whose only discount is an employee meal: **P1 52%**, D3 44%, D4 43%, H2 31%, H1 30% | D3, D4, P1, P3, H1 count **guest comps only**; H2 skips a staff member's own meal check |
| **To-go orders close fast normally** | H1 fired on 2.35% of to-go checks vs 0.38% of dine-in (6×) | H1 applies to **dine-in** checks only |
| **The store scorecard counted app promotions as a control gap.** "Discounts without manager approval" counted online-loyalty and gift-card-bonus promotions, which never need a manager | All 11,467 no-manager discount lines are 2 system promotions (`PUNCHHOLO`, `GC BONUS`); no staff discount ever lacks a manager | Counts **staff discounts** only (now 0 for this brand; it still works for a brand where it happens) |
| **The scorecard had its own looser copies of two flags.** Its "comp and tip" counted any discount ≥ 50% with a 20% tip (promotions included), and its "open over 6 hours" counted staff meals | — | The scorecard now counts the **same rules** as the flags (P1, H2), so a store's count and its checks always agree |
| D2 self-approved discounts are mostly promotions in 2-3 stores ("Pride", "Marketing") | 562 of 652 self-approved lines | Kept (a control was skipped), with the reason text pointing to a POS setting |

**Checked and kept as they are:**
- V2 big voids: their reasons follow the overall mix (customer changed their mind 31%, not received 17%, wrong item
  15%).
- D4 late night: with guest comps only, heavy comps are 25–45% more common after 10 pm. The signal is modest but
  real, so D4 stays at low severity.
- P2 card tips: no tip-edit history to refine it.

**Before → after (all 115 days):**

| | Before | After |
|---|---|---|
| Flagged checks | 63,076 | 46,087 (−27%) |
| RED servers | 98 | 97: 71 stay, 27 leave, 26 enter |
| Stores RED on the control scorecard (FIX CONTROL) | 16 | 18 |
| Stores AMBER on the control scorecard | 75 | 61 (14 were amber on app promotions alone) |
| Top 10 stores by red flags | — | 8 of 10 unchanged |

- **Scorecard RED changes:** Store 84, store 47 and store 187 leave (their red issues were the looser
  comp-and-tip or the app promotions). Store 156, store 19, store 167 (comp and tip 4.0× the chain),
  Store 95 and store 174 enter. Store 174, the #2 store by red flags, was missed by the old scorecard.
- **Honest reading:**
  - Agreement with the Random Forest's top servers is unchanged (32% → 33% of RED servers in its top 98). So the
    fix is justified by correct definitions, not by a statistical gain.
  - Servers who swap in or out are borderline in both versions: discounts 1.4–1.6× normal by the forest, vs 1.87×
    for the 71 who stay.
- **Stability is not validity:** P1's first-half → second-half stability fell (0.32 → 0.13) once employee meals left,
  because a staff member's meal-and-tip habit is stable but innocent.

**Same night, two more fixes (deployed Dec 5, then the numbers were frozen):**

| Fix | Evidence | After |
|---|---|---|
| **A walkout counts once, as D5.** The write-off of an unpaid bill (WALKOUT discount, $0 cash) also fired "heavy manager comp" and "cash + heavy comp" | 68% / 66% of walkout checks also fired D1 / P3; walkout checks averaged 6.8 points vs 2.6 | D1 10,947 → 9,374 · P3 9,185 → 7,665 · 2,155 of 2,345 walkouts now fire only D5 (the rest have real extra flags, e.g. a big void) |
| **A manager's own self-approvals are a store control gap, not their personal tier.** One person approved 1,826 discount lines for 34 staff and was RED at 30.5× only for approving their own promotions ($10 Pride / Marketing promos, 34% of all self-approved discount lines in the chain) | 125 manager-servers (≥ 20 approvals for others); 87% of the chain's 5,855 self-approved lines come from people who never approve for others | For manager-servers only, D2 / V1 leave the tier (the checks keep the flags and the store counts them). 2 servers change (RED → GREEN, AMBER → GREEN), 1 moves up (GREEN → AMBER, its store median fell). The money moves to that store's FIX CONTROL, now #1 in the 20-hour plan |

RED servers 97 → **88** (in 58 stores). The REVIEW list loses 1 (P1 stays 8).

**Still open (roadmap):**
- Employee-meal policy: 14K employee-meal checks include other guests. Allowed or abuse? It needs Sun Holdings'
  meal policy before it can become a rule.
- Server × manager approval pairs (collusion).
- The audit sample's outcomes, which give each flag a measured hit rate.

## Results (all 115 days)

| | |
|---|---|
| Checks with at least one flag | **46,087 (2.15%)** |
| Checks with 2 or more flags | 10,768 |
| Checks at a severe level | 8,650 |
| Discounts + voids on flagged checks | **$977K of $3.75M (26%)**: 2% of checks hold a quarter of all discount and void dollars |
| Servers | 88 RED · 243 AMBER · 2,456 GREEN · 400 not ranked (< 50 checks) |
| Stores | 12 RED · 30 AMBER · 85 GREEN |

## How we know the percentages can be trusted

Every number above comes from 100% of the checks (no sampling), so the question is not sampling error but whether
the **rules** are sound. Four tests:

**1. Stability: the rates are not a one-week accident.** Each flag's rate was measured for each of the 17 weeks.
All 13 stay in a narrow band (for example D1 0.45–0.62% per week; any flag 2.06–2.32% after the Dec 5 review, with
no upward trend: the earlier "creep" from 2.6% to 3.2% came from employee meals and to-go orders). The test also caught a
problem: in the week of July 6, "comp and tip" doubled **across the whole chain at once** (from ~50 to ~115 checks a
day, Jul 7–13), then dropped back. A chain-wide jump measures a promotion, not people: the first version counted all
discounts, and guests on a promotion tip normally. **P1 now counts staff-decided discounts only** (and since Dec 5,
guest comps only), and the spike is gone (0.08% that week, in line with its neighbors). `mv_flag_weekly` keeps this counter for every rule.

**2. Concentration: flags point to specific people, not everyone.** If flags were random, the top 5% of servers would
hold about as many flags as checks. Instead, the 5% of servers with the most flags hold **30–55% of each flag while
handling only 8–14% of the checks** (2.5–4× more than their share). Self-approved discounts and voids are held 100%
by a few servers and ~100% by the top 5% of stores: that is a **store setting** problem (the POS lets servers approve
themselves), matching the Phase 2 finding that 99.4% of self-approved voids happen in 3 stores. Most other flags are
concentrated by **server** much more than by store (top 5% of stores: 12–22% of flags for ~6% of checks), so they
are about people, which is what an audit queue is for.

**3. Sensitivity: the thresholds are not arbitrary.** Each money or time threshold was re-run at other settings
(measured before the Dec 5 review; the thresholds did not change, the rates of D4, P3, H1 and H2 are now lower):

| Flag | Lower | **Chosen** | Higher |
|---|---|---|---|
| D1 dollar minimum | $15: 1.21% | **$25: 0.51%** | $40: 0.21% |
| D1 share of check | 40%: 0.56% | **50%: 0.51%** | 75%: 0.43% |
| D4 starts at | 9 pm: 1.11% | **10 pm: 0.61%** | 11 pm: 0.25% |
| V2 dollar minimum | $20: 0.28% | **$30: 0.17%** | $50: 0.04% |
| P2 dollar minimum | $10: 1.14% | **$20: 0.43%** | $30: 0.13% |
| P3 dollar minimum | $15: 1.33% | **$25: 0.47%** | $40: 0.18% |
| H1 minutes (before the $5 minimum) | 1: 0.31% | **3: 0.66%** → with ≥ $5: **0.57%** | 5: 0.76% |
| H2 hours | 4: 1.54% | **6: 0.49%** | 8: 0.11% |

What it shows: the **share of the check** barely changes the result (40% vs 75%), the **dollar minimum** drives it;
H1 has a natural cut-off at about 3 minutes (5 minutes adds little), and 14% of its checks carried less than $5 of adjustments, so it got a $5 minimum; the dollar flags fall smoothly with no natural
cut-off, so they got a second, **severe** level instead of one arbitrary line. One candidate was removed: "many
voids" (3+ voids, ≥ $30) repeated "big void" on 87% of its checks, and the number of voids did not change its rate
at all (2, 3 or 4 voids: 0.20% / 0.20% / 0.19%). Another was never built: "discount without a manager" fires on 0%
of checks because the POS always asks for an approver.

**4. Agreement between methods.** The Random Forest (notebook 40) never sees the red-flag rules: it only learns the
normal discount for each check's situation. Of its 50 top servers in August (given ÷ expected, on unseen data),
**24 are also RED or AMBER on the red flags**, and **30 are also in the top 50 of today's method** (the store ×
weekday × shift average). Across all three methods (red flags, the Phase 2 audit queue, the forest's top 50 over all days),
**8 servers are flagged by all three and 44 by two**; 29 of the audit queue's 50 are RED or AMBER on the red flags.
Different methods pointing at the same people is the strongest evidence available without fraud labels, so the
review list (`gold_review_priority`) orders servers by how many methods agree. Two caveats, stated plainly: the red flags
and the audit queue share some behaviors (self-approvals, comp and tip, late night), so part of their agreement is
expected; and P1/P2 include the forest's own top 50, so "P1 servers are far above the forest's normal" is partly by
construction. **The check that is not circular:** the 283 servers flagged **only** by the red flags (not by the forest,
not by the queue) gave **1.43x** the forest's normal discount for their checks, while the 2,816 unflagged servers gave
**0.98x**. Net, the 371 servers on the review list gave **$129K** more staff discount than the forest expects for their
checks in 115 days; the other 2,816 gave $32K *less*. (Net figures: servers below normal offset those above, so random
variation cancels out instead of adding up.)

The forest's all-days scores are partly in-sample: about a fifth of the training-period checks were in its 400K training
sample. Its minimum leaf size (40 checks) limits memorization, and the challenger result above uses August only.

### The Random Forest (signal D6), tested on August

| On every August check (unseen) | Random Forest | Today's method (store × weekday × shift average) |
|---|---|---|
| Average error per check | **$1.56** | $1.68 (forest 7.6% lower) |
| Average error on checks with a discount | **$13.36** | $14.11 (5.3% lower) |
| RMSE (punishes big misses) | **$4.90** | $5.01 (2.1% lower) |
| Server ranking July → August (rank correlation) | 0.39 | **0.45** |

- **Winner by the challenger rule: the forest** (lower error on both measures). D6 flags **13,706 checks (0.65%)**
  whose staff discount is at least $25 and 3× above what the forest expects.
- **What drives the normal discount** (mean SHAP, $ per check): the size of the bill, the channel (dine-in, to-go…),
  the store's usual discount level, party size and the hour; weekday, shift and holidays matter little.
- **Honest limits.** (1) Today's method ranks servers more steadily from July to August; part of that steadiness can
  be a stable bias, but it means the forest's server scores should be read next to the red flags, not alone.
  (2) The Phase 3 hope of "fewer busy-shift false alarms" did not show: today's method was already context-adjusted,
  and the busiest shifts make up ~25% of the checks of each method's top 50 servers, the same as for all servers
  (forest 25.1%, today 22.8%, all servers 25.2%). Neither method penalizes busy shifts.
  **Against raw totals the claim holds:** ranked by total discount given (all days), the top 50 servers are simply the
  busiest (2,173 checks each vs 759 for the typical server); only **2 of those 50** remain in the forest's top 50, and
  22 are RED or AMBER on the red flags. A raw ranking mostly finds hard workers; a fair one finds unusual behavior.

### The watch list: who is more likely than others to BECOME high-risk in the next 4 weeks (tested on Jul 20)

Hometown Pulse's *anticipate* step (`src/common/watch_list.py`, notebook 60, job task `watch_list`). One row per
server × weekly cut-off. Features use only the 8 weeks before the cut-off; the label uses only the 4 weeks after it.
A model scored at a cut-off learns only from cut-offs whose label window had already ended (asserted in the notebook
and unit-tested): random or month-mixed splits would leak the future. Source: `mv_check_flags` only (per-check
rules); tables computed over the whole period (`mv_server_flags`, the forest's scores) are never used.

- **Label A · red flags rising:** flag points per 100 checks ≥ 3× the store's median and ≥ 5 flagged checks.
- **Label B · discount above peers:** staff discount ≥ 2× normal for the same store × weekday × shift, ≥ $50 above.
- Both are *new*: servers already high-risk in the last 4 weeks are on the review list, not the watch list.
- **The rule (challenger to beat):** rank by the *smoothed* ratio over 8 weeks (shrunk toward the store median with
  150 checks of prior weight, so 2 flags in 40 checks is not "5× the store").
- **The decision rule was fixed before the test:** a model replaces the rule only if it beats it on BOTH top-50
  precision and PR-AUC on Jul 20.

| Test, Jul 20 (never seen) | Became high-risk (base rate) | Rule: right in its top 50 | Logistic | Gradient-boosted trees (HGB) | Persistence (raw 4-week ratio) |
|---|---|---|---|---|---|
| A · red flags rising (1,792 servers) | 65 (3.6%) | 14% (3.9×), range 6–26%, PR-AUC 0.103 | **16% (4.4×), range 6–26%, PR-AUC 0.110** | 12% | 14% |
| B · discount above peers (1,822 servers) | 56 (3.1%) | **26% (8.5×), range 14–38%, PR-AUC 0.199** | 20%, PR-AUC 0.167 | 18% | 16% |

*Frozen numbers (Dec 5, after the base review and the walkout fix). Label A's winner has changed with each cleanup of
the flags (the rule before the review, the trees after it, logistic regression after the walkout fix): on this label
no method is clearly better.*

- **Label A is a statistical tie; the pre-agreed rule picks the runner.** Logistic regression beat the rule on both
  measures on Jul 20 (1 more right in 50), so it runs label A. The ranges are identical (6–26%). Walk-forward on 4
  cut-offs: logistic had the higher PR-AUC on 3, the rule the higher top-50 hit rate on 2. Logistic's real edge: it
  caught **2 of 31 "jumpers"** (servers who start low, then jump) on Jul 20, the rule 0. Every watch reason is a
  plain fact, never a model score.
- **Label B: the rule won clearly** (26% vs 20%, higher PR-AUC), so the rule runs it.
- This is the champion-challenger design working: the models re-run every day, and a model takes over a label only
  when it beats the rule on both measures. A Poisson model (label A) did worse (10%).
- **Not just "red flags predict red flags":** with every red-flag input removed, logistic still put 14% of its top 50
  on servers who became high-risk (3.9× chance), as good as the rule.
- **Honest limits.**
  1. One summer of data and ~30–80 new high-risk servers per cut-off, so the 95% range is wide (6–38%).
  2. Label B is less stable: the rule found only 4% on Jul 6.
  3. Jumpers are still mostly missed (2 of 31 at best).
  4. Eligibility uses the future (still working 30+ checks in the next 4 weeks): we predict "if they keep working".
  5. The flag thresholds were tuned on the dev week (Jul 2–8), inside the data.
  6. The Dec 5 cleanups re-ran the same comparison on the same test date. They changed the label's definition, not a
     model's settings.
- **Production (cut-off Aug 21):** 2,193 active servers scored; **89 on the watch list** (11 on both labels);
  shown as High (rank 1–25) / Medium (26–50), never as a probability.

### Prescriptive: with N hours this week, what do we do first? (the action plan)

`gold_action_queue` turns the three outputs into one plan.

**Money per 4 weeks** uses the same measure for every action: discounts + voids on flagged checks.
- REVIEW: the server's flagged checks.
- FIX CONTROL: **only the checks behind the gaps its reason names** (`GAP_FLAGS`: self-approved discounts → D2,
  self-approved voids → V1, open over 6 h → H2, comp-and-tip → P1, manager comps → D1, voided value → V2,
  discretionary discounts → D1/D3/D4). Gaps with no check-level flag (no manager approval, approvals concentrated in
  one manager) are listed but not priced.
- WATCH: the server's flagged checks in the last 4 weeks.
- Rows add up: servers under REVIEW are excluded from their store's fix.

**The chance the pattern continues if nothing is done** is measured out of sample in time (the 4 weeks before Jul 20
→ the 4 weeks after), with a 95% range, re-measured every run (`gold_watch_evaluation`, split = `action_evidence`):

| Who | High-risk before Jul 20 | Still high-risk after | 95% range | Base rate |
|---|---|---|---|---|
| **Stores** (red-flag rate ≥ 1.5× the median store) | 15 | **12 (80%)** | 55–93% | 5.4% |
| Servers, red flags (REVIEW) | 109 | 28 (26%) | 18–35% | 3.6% |
| Watch list top 50 (WATCH): label A (logistic) / label B (rule) | 50 / 50 | 8 (16%) / 13 (26%) | 8–29% / 16–40% | 3.6% / 3.1% |

**Store problems persist; a server's spike usually fades.** The two ranges do not overlap, so the difference is not
luck from small numbers.

**At stake in the next 4 weeks** (money per 4 weeks × that chance): $32.8K in all: FIX CONTROL $26.9K (18 stores),
WATCH $3.0K (80 servers), REVIEW $2.9K (52 servers). The **top 5 stores hold 51%** of the fix money.

**Value per hour** = at-stake money ÷ hours of work. The hours are **dashboard parameters** the BI team sets (defaults:
fix 2 h, review 1 h, watch 0.25 h, 20 h a week). With the defaults, the plan is 11 actions (9 store fixes, 2 watches,
18.5 h, $20.0K at stake), starting with store 87, store 54, store 1, store 80 and store 174.

**Sensitivity check (done before publishing, measured before the walkout fix):**
- The order **within** each action type never depends on the hours: the same stores and servers come first.
- The **share of money covered does depend on them**: 85% if a fix takes 1 h, 60% at 2 h, 35% at 4 h, 21% at 8 h.
  The watch hours barely matter (60–65%).
- So we never headline a "% covered". Control fixes stay first unless a fix takes more than about 3½ hours.
- On future dollars, individual reviews rarely enter a 20-hour plan. Reviews are for evidence and accountability, so
  the review list keeps its own page.

**What a FIX CONTROL asks the store to do (the control playbook, checked for feasibility Dec 5).** Before
recommending a POS change we checked that restaurants can make it:
- **Already in place:** every staff comp (service recovery, employee meal, manager comp) has a manager on it: 0 of
  ~170K lines without one. So "require a manager for comps" would add nothing.
- **Often not possible:** many POS systems cannot stop a manager from approving their own discount; a second
  manager's PIN exists only in some.
- **Standard and cheap:** a reason code on every comp and void, and a daily manager review of comp and void reports.

So each store's `next_step` lists the steps for **its own gaps** (`CONTROL_STEPS` in `action_queue.py`): turn on what
the POS can do, review what it cannot stop, then compare the next 2 weeks with the median store of the chain and
escalate to the district manager if it has not come down. Store 32 gets comps + voids + open checks; store 87 gets
self-approvals + open checks. Before, all 18 stores read the same generic "fix the POS approval setting".

**The cost of the reviews is measured** (last 4 full weeks, Jul 20 – Aug 16): **22 flagged checks per store per week in
all, about 3 a day** (a check counts once). By risk: heavy or odd comps 9.0 · quick close / long-open 6.3 · comp with
tip, oversized tips 4.8 · big voids 1.8 · self-approvals 1.1 · walkouts 1.0.

**Comp review threshold (simulated on the same 4 weeks;** comp = manager comp + service recovery; per store that gave comps):

| GM reviews comps ≥ | Checks per store per week | Share of comp dollars reviewed | With 2+ red flags |
|---|---|---|---|
| 30% of the check and $25 | 6.0 | 37% | 77% |
| **50% and $25 (= red flag D1)** | **5.0** | **32%** | **91%** |
| 50% and $40 | 1.9 | 18% | 90% |
| 75% and $25 | 4.1 | 26% | 94% |
| 100% and $25 | 3.5 | 22% | 95% |

The D1 rule keeps the review under one check a day per store while reaching a third of comp dollars.

**Honest limits.**
1. "Continues" means the pattern repeats, not that fraud is confirmed.
2. The store rate is measured on the red-flag tier, while FIX CONTROL stores come from the control scorecard: a
   close proxy.
3. "At stake" is money if nothing is done, never money saved: we have no evidence yet of what a fix achieves.

**The next steps that make it stronger:**
- **A 4-week pilot with comparison stores:** apply the control steps in the top fix stores first, keep similar stores
  that are not fixed yet as the comparison, and measure both after 4 weeks (the standard retail test-vs-control
  design). This gives the effect of a fix, the only honest way to turn "at stake" into "saved".
- **Audit outcomes:** the BI team marks audited checks as confirmed or explained. This replaces repeat rates with
  confirmed hit rates ("learn").

**Capacity note (Free Edition):** a schema holds 100 tables (the quota API reports 82 / 100 in prod, counting the
pipeline's hidden helper tables); a paid workspace holds 10,000. The evidence rows reuse an existing table for that
reason.

## Challengers tested (Dec 6)
Every stage was re-tested against alternatives from the research, with the rules written down first. Production was
kept. The findings: store tiers are 0.95 reliable; 85 of 88 RED servers sit outside a 95% funnel limit (AMBER is
softer); chain-wide staff discounting rose 17% from May–June to August; and the money at stake is $32.8K (about
$22K–$40K). Details in [model_challengers.md](model_challengers.md).

## Overlaps worth knowing

- P3 (cash + heavy comp) overlaps D1 on 91% of its checks by design: it marks the subset of heavy comps paid in
  cash, the classic skim pattern, so a cash heavy comp scores higher than a card one.
- P1 (comp and tip) overlaps D1 on 14% of its checks: mostly a different pattern.

## Validation with the BI team: a stratified audit sample

Nobody can review 46,087 checks, and the data has no confirmed fraud. A **stratified sample** gives the BI team a
small set to review that still covers every kind of flag: checks are grouped by flag family × store tier, plus a
control group of unflagged checks, and a fixed number is drawn from each group. After review, the share of real
problems per family (**precision**, with a confidence interval) tells us which rules to keep, tighten or drop. See
`mv_audit_sample` *(Sunday)*.
