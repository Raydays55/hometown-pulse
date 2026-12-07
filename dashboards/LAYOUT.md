# Dashboard layout: "Applebee's Loss Prevention: Red Flags"

Built in the AI/BI dashboard editor from the 21 datasets in [`datasets.sql`](datasets.sql), then exported here as
`applebees_red_flags.lvdash.json`. One question per page, the way the BI team works: **where** (stores) → **who**
(servers) → **which checks** (evidence) → **can we trust it** (rules and validation).

Style: one accent color for RED, amber for AMBER, grey for the rest; no 3D, no pie charts; every number labeled in
plain words; money in $ with no decimals.

## Theme: Applebee's-inspired, color-blind checked

Set it once: **dashboard Settings → Theme → Customize** (if your editor names it differently, look for *Theme* or
*Appearance* in the dashboard settings). Colors inspired by the brand, not its logo: the dashboard is our product for
the BI team, not an official Applebee's page, so no logo.

| Where | Color | Why |
|---|---|---|
| Canvas (page background) | `#FAF6F0` warm cream | Restaurant-warm, softer than white |
| Widget background | `#FFFFFF` | Charts read best on white |
| Widget border | `#E8E0D5` | Hairline, barely visible |
| Titles and text | `#2B2B2B` charcoal | Strong contrast; never colored text |
| Selection / highlight | `#C8102E` Applebee's red | The brand color, used for one job |

**Tier colors (status), the same on every page.** Set them per widget: *Color → by `flag_tier` → assign a color
to each value*.

| Tier | Color |
|---|---|
| RED | `#C8102E` Applebee's red |
| AMBER | `#F2B705` gold |
| GREEN | `#2E7D32` deep green |
| NOT_RANKED | `#BDBDBD` gray |

**Red-flag families (categories)**, in charts that split by family (flag mix, weekly lines):
`DISCOUNTS` `#1F4E9C` navy · `VOIDS` `#00897B` teal · `PAYMENTS_TIPS` `#9887EF` lavender · `CHECK_HANDLING` `#EE7FAC` pink.

Rules that keep it readable (checked with a color-blind validator):
1. **Red stays for RED.** Applebee's red means "review this" and nothing else: no red bars for ordinary measures.
   Single-measure bars use navy `#1F4E9C`.
2. **A tier is never shown by color alone.** Keep the `flag_tier` text in tables and labels: red and green look
   alike to about 1 in 12 men. The family colors pass the color-blind test as a set.
3. **Families and tiers never share a chart** (teal and green sit close together).
4. Lavender, pink and gold are light: turn on data labels or keep a table next to those charts.

Beyond bars and tables, four less common charts, each chosen because it answers its page's question better than a bar
would: a **funnel** (page 1), a **heatmap** of each store's fingerprint (page 2), a **Sankey** of methods to priorities
(page 3) and a weekday × hour **heatmap** (page 4). Heatmaps use one hue, light to dark (navy), never red.

## Page 1 · What to do this week (Hometown Pulse: the demo's first screen)
Decided Dec 5: page 1 is **actions, not metrics**. Three cards answer "what do we do?", one table says who does what.
The three findings move to a second page, **1b · What we found** (same widgets as before). Page 6 (the watch list) is listed here because it is new; place it after page 5 in the dashboard.

```
┌─────────────────────────────────────────────────────────────────────────┐
│ Hometown Pulse · detect → prioritize → anticipate → act  (title text)   │
├──────────────────┬──────────────────┬──────────────────┬────────────────┤
│ 18 stores        │ 52 servers       │ 80 servers       │ Hours: week 20 │
│ FIX A CONTROL    │ to REVIEW (red)  │ to WATCH         │ fix 2 · rev 1  │
│ $26.9K at stake  │ $2.9K at stake   │ $3.0K at stake   │ watch 0.25     │
├──────────────────┴──────────────────┴──────────────────┴────────────────┤
│ This week's plan: 11 actions · 18.5 h · $20.0K at stake       (counters)│
│ Table: order · action · owner · store · why · next step · $ · $ per hour│
├─────────────────────────────────────────────────────────────────────────┤
│ "Store problems persist (80% still high-risk a month later); a server's │
│  spike usually fades (26%). That is why control fixes come first."      │
└─────────────────────────────────────────────────────────────────────────┘
```

| Widget | Dataset | Settings |
|---|---|---|
| Text box (full width, top) | — | `# Hometown Pulse` and below: "detect → prioritize → anticipate → act · 127 stores · 115 days (Apr 28 – Aug 20, 2026) · Leads for people to act on, never proof." |
| Counter: **Fix a control** | action_summary | Value `fix_actions` → **18**, navy. Title "stores with a control gap: one fix covers every server". Description "Owner: store GM + POS admin · $30.1K at stake in the next 4 weeks (`fix_expected_4w`)" |
| Counter: **Review** | action_summary | Value `review_actions` → **52**, value color `#C8102E` (the only red on the page). Title "servers to review: two or more different methods agree". Description "Owner: loss prevention · their flagged checks are the evidence" |
| Counter: **Watch** | action_summary | Value `watch_actions` → **80**, navy. Title "servers more likely than others to become high-risk in the next 4 weeks". Description "Owner: store manager · coach, never accuse · 16–26% of the last test's top 50 did" |
| Filters: **Hours** (4 parameter widgets) | action_plan + plan_summary | `capacity_hours` "Hours this week" (20) · `fix_hours` "Hours per control fix" (2) · `review_hours` "Hours per review" (1) · `watch_hours` "Hours per watch" (0.25). Each widget drives the same parameter in both datasets |
| Counters: **This week's plan** | plan_summary | `actions_in_plan` (11), `hours_in_plan` (18.5), `expected_covered_4w` ($20.0K) · no "% covered" (it depends on the hours: see the sensitivity check in `docs/signal_catalog.md`) |
| Table: **This week's plan** | action_plan | `plan_order`, `action_type`, `owner`, `location_name`, `subject_id`, `why`, `next_step`, `expected_next_4_weeks`, `chance_it_continues` (Percent), `hours`, `dollars_per_hour`; conditional text color on `action_type` (REVIEW red, FIX CONTROL navy, WATCH gray). Tooltip/expand: `repeat_basis` |
| Text box (bottom) | — | "Store problems persist: 12 of 15 high-risk stores were still high-risk a month later (80%, range 55–93%). A server's spike usually fades (26%, range 18–35%). That is why control fixes come first. 'At stake' = money if nothing is done, never 'money saved'. Set your own hours above: the plan re-orders." |
| **Demo move** | — | Change "Hours per control fix" from 2 to 8 live: the plan shifts toward watches. It shows the tool adapts to the team's reality |

## Page 1b · What we found (moved from page 1)
| Widget | Dataset | Settings |
|---|---|---|
| Counter: **Finding 1, it is concentrated** | findings | Value `money_share_flagged`, format Percent, 0 decimals → **26%**. Title "of the money in discounts and voids sits on 2% of checks". Description "$977K of $3.75M · 46,087 of 2.1M checks" |
| Counter: **Finding 2, it is a setting, not a crowd** | findings | Value `self_approval_share_top3`, Percent, 1 decimal → **98.8%**. Title "of self-approved voids and discounts happen in just 3 stores". Description "store 87, store 1, store 141: likely a POS setting, one fix" |
| Counter: **Finding 3, start with 8** | findings | Value `servers_p1` → **8**, value color `#C8102E` (the only red on the page). Title "servers flagged by all 3 different methods". Description "where review starts: the rules, the Phase 2 queue and the forest all point at them" |
| Area: **Red flags are steady: 2.1–2.3% of checks every week** | weekly_trend | x = `week_start` (weekly), y = `flagged_share` (Percent), navy `#1F4E9C`, y-axis from 0. Description "15 full weeks, May 4 – Aug 16. One summer of data: a trend to watch, not a conclusion." |
| Funnel: **From 3,187 servers to the 8 to review first** | review_funnel | x = `stage` (sorted by `step`), y = `servers`; navy. 3,187 → 371 → 52 → 8 |

## Page 6 · Anticipate: the watch list and its honest test
| Widget | Dataset | Settings |
|---|---|---|
| Table: **Watch list (coach, never accuse)** | watch_list | `server_employee_id`, `location_name`, `watch_reason`, `red_flags_band`, `discount_band`, `why_watch`, `above_normal_last_4_weeks` |
| Table: **On Jul 20, never seen: the methods compete; the winner runs each label** | watch_scorecard | `label_name`, `model`, `precision_top50`, `times_better_than_chance`, `pr_auc`, `ci_low`, `ci_high`. Text box above: "Each method put 50 servers on its watch list on Jul 20; this is the share who really became high-risk in the next 4 weeks. Red flags rising: the trees edged out the rule (22% vs 20%), so they took over; discount above peers: the rule won (26%). The losers re-run every day as challengers." |
| Line: **It holds week after week** | watch_walk_forward | x = `cutoff`, y = `precision_top50`, color = `model`, one chart per `label_name` (or a filter); y-axis from 0 |

## Page 2 · Where to look: stores
| Widget | Dataset | Settings |
|---|---|---|
| Filter: **Tier** | stores | `flag_tier` (default RED, AMBER) |
| Table: **Stores ranked** | stores | `flag_rank`, `location_name`, `flag_tier`, `times_chain_median`, `n_flagged_checks`, `money_on_flagged_checks`, `top_flags`, `self_approvals`; conditional color on `flag_tier` |
| Bar: **Self-approvals by store** | stores | x = `location_name`, y = `self_approvals`, top 10 — the 3-store void-approval finding |
| Bar (horizontal): **3 stores, 98.8% of all self-approvals** | self_approval_stores | y = `store` (sorted by `sort_order`), x = `self_approvals`, data labels on; navy, "All other 124 stores" gray |
| Pivot with color scale: **Each store's fingerprint (top 15 stores)** | store_flag_heatmap | rows = `store`, columns = `red_flag`, values = `per_1000_checks` with display type *Color scale* (navy, background). Numbers stay readable, unlike a plain heatmap; tooltip `checks_flagged`. Each store fails in its own way: one column lights up for the self-approval stores, another for the comp-heavy ones |

## Page 3 · Who to review first: servers
| Widget | Dataset | Settings |
|---|---|---|
| Custom visualization (Vega-Lite): **The 8 to review first: normal vs given** | p1_servers | *Advanced → Custom Viz*; add fields `server_label`, `expected`, `given`, `above_normal`, `times_label`; paste [`custom_viz/p1_dumbbell.vl.json`](custom_viz/p1_dumbbell.vl.json). Grey dot = what is normal for their checks, red dot = what they gave, label = how many times normal. Fallback if Custom Viz is not available: grouped bar, `expected` vs `given` by `server_label` |
| Table (top of the page): **Review first: three different methods** | review_priority | `priority`, `server_employee_id`, `location_name`, `flagged_by`, `flag_tier`, `times_store_peers`, `discount_given`, `discount_expected_by_forest`, `discount_above_expected`, `top_flags`, `queue_reasons`; already sorted (P1 first). Text box above: "Red flags, the Phase 2 audit queue and the Random Forest never see each other's results. P1 = all three flag the same server." |
| Sankey: **Which method sends servers to which priority** | method_flow | stages: `method` → `priority`, value = `servers`. Text box: "Each band is servers flagged by one method. The red flags find the most; the forest and the audit queue confirm them: the 8 P1 servers are flagged by all three." |
| Filters: **Store**, **Tier** | servers | `location_name`, `flag_tier` |
| Table: **Servers to review** | servers | `server_employee_id`, `location_name`, `flag_tier`, `times_store_peers`, `points_per_100_checks`, `store_peer_median`, `n_flagged_checks`, `money_on_flagged_checks`, `top_flags`; sorted by `times_store_peers` desc |
| Scatter: **Volume vs risk** | servers | x = `n_checks`, y = `times_store_peers`, color = `flag_tier` — shows RED is not just "busy servers" |

## Page 4 · The evidence: flagged checks
| Widget | Dataset | Settings |
|---|---|---|
| Filters: **Store**, **Server**, **Family**, **Date range** | flagged_checks | `location_name`, `server_employee_id`, `families`, `business_date` |
| Heatmap: **When red flags happen** | when_heatmap | x = `hour`, y = `weekday` (1 Mon … 7 Sun), color = `pct_flagged` (navy); tooltip `checks`, `flagged_checks`. Late nights light up (partly by design: D4 is the late-night rule), and the BI team can see which shifts need a manager on the floor |
| Table: **Flagged checks** | flagged_checks | `business_date`, `location_name`, `server_employee_id`, `check_id`, `flags`, `money_questioned`, `discounts`, `voids`, `tip`, `paid_cash`, `minutes_open`; sorted by `flag_points` desc |

Demo path: Overview → Stores (click the top RED store) → Servers filtered to that store → Evidence filtered to the
top server.

## Page 5 · Can we trust it?
| Widget | Dataset | Settings |
|---|---|---|
| Bar: **The more methods agree, the further above normal** | above_normal_by_priority | x = `priority` (P1 … none), y = `given_vs_expected` (format `0.00x`), data labels: 3.37x · 2.00x · 1.44x · 0.98x. Description: "Given ÷ what the forest expects for the same checks. P1 and P2 include the forest's own top 50, so the two bars that are not circular carry the evidence: servers caught only by the red flags give 41% more than normal; unflagged servers give 2% less." |
| Table: **Random Forest vs today's method (August, unseen data)** | forest_scorecard | `measure`, `forest`, `todays_method`, `forest_wins`. Text box: "The forest predicts the normal discount 7.6% more accurately; today's method ranks servers more steadily, so we use both." |
| Bar (horizontal): **What makes a discount normal** | forest_drivers | y = `driver`, x = `usd_per_check` (mean SHAP, $ per check), navy, sorted descending |
| Scatter: **Discount given vs what the forest expects** | forest_servers | x = `discount_expected_by_forest`, y = `discount_given`, color = `priority` (P1 `#0F4A96`, P2 `#338CED`, P3 `#84B9F3`, none `#BDBDBD`); tooltip `server_employee_id`, `location_name`. Text box: "On the diagonal = normal for their checks; far above it = more discount than the situation explains." |
| Bar (horizontal): **What the red flags catch** | flag_mix | y = `red_flag`, x = `checks_flagged`, color = `family`, sorted descending |
| Line: **Each rule, week by week** | flag_weekly | x = `week_start`, y = `share_of_checks`, color = `red_flag` — stability; the "what changed" view |
| Table: **Signal catalog** | catalog | all columns — the legend |
| Table: **Audit sample for the BI team (60 checks)** | audit_sample | all columns; text box above: "Review each check and mark CONFIRMED_ISSUE / EXPLAINED / UNCLEAR. Each row represents `represents_checks` similar checks." |

## Beyond the basics: what makes this dashboard different
| Feature | Where | Why it matters in the demo |
|---|---|---|
| **Action titles** (each title states the finding) | every widget | The stakeholder reads the story, not the metrics |
| **Drill-through** (right-click → *Drill to*) | Stores table → page 3 filtered to that store; servers table → page 4 filtered to that server | The live demo is three clicks: store → server → the exact checks |
| **Cross-filtering** (click a bar or row) | widgets that share a dataset | Click a red flag in a chart and its table follows |
| **Custom visualization** (Vega-Lite, Public Preview) | page 3 dumbbell | A chart that no default dashboard has, built for one question |
| **Pivot with color scale** | page 2 fingerprint | A heatmap you can still read the numbers of |
| **Ask Genie** on the published dashboard (GA) | top-right of the published view | A stakeholder types a question and gets an answer from the same tables |
| **Subscription** (Schedule → subscribe) | published dashboard | Every Monday the BI team receives the latest pages by e-mail: an operational tool, not a one-off project |
| **Unity Catalog lineage** | Catalog → `gold_review_priority` → Lineage | Shows any number's path back to the raw POS files (pipeline questions in Q&A) |
