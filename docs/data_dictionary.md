# Data dictionary & BI contract

Schemas: `workspace.applebees_prod` (production) · `workspace.dev_<user>_applebees` (development).
The two **decision tables** below are the stable interface for the Sun Holdings BI team. Columns are only added, never
renamed or removed without notice.

## Decision table #1 — `gold_audit_queue` (one row per server with ≥ 30 checks)
| Column | Type | Meaning |
|---|---|---|
| `brand` | string | Brand code from the source folder (`rmh` = RMH restaurants) |
| `scored_at` · `period_start` · `period_end` | timestamp · date · date | When the queue was built and which business days it covers |
| `model_version` | string | Scoring method version |
| `audit_rank` | int | 1 = audit first |
| `in_audit_queue` | boolean | `true` for the top N servers (job parameter `top_n`, default 50) |
| `risk_level` | string | `HIGH` (top 2%), `MEDIUM` (next 8%), `LOW` |
| `risk_score` | double 0–1 | Average percentile of the peer score and the anomaly score |
| `employee_id` · `primary_location_id` · `primary_location_name` | | Who and where (IDs only, no personal data) |
| `behavior_profile` | string | K-Means profile, e.g. "High discount frequency + void frequency + void value" |
| `reasons` | string | **Plain-English reasons**, e.g. "Voided value at 4.1x the normal level for their shifts; …" |
| `reason_codes` | array<string> | Machine-readable reasons (feature names) for filtering |
| `n_checks` · `gross_sales` · `risky_discount_amt` · `void_amt` · `n_self_approved` | | Volume and money context |
| `risky_discount_oe` · `discount_count_oe` · `void_oe` · `void_count_oe` | double | **Observed ÷ expected for the shifts worked** (1.0 = normal) |
| `self_approved_rate` · `no_manager_rate` · `top_manager_share` · `card_tip_rate` · `cash_share` · `fast_close_rate` · `zero_item_check_rate` · `heavy_discount_tipped_rate` · `late_night_discount_rate` · `round_amount_rate` | double 0–1 | Behavior features (see `src/common/risk.py`) |
| `peer_risk_score` · `anomaly_score` · `behavior_cluster` | | Model internals for analysts |
| `n_evidence_checks` | int | Rows available in `gold_audit_evidence` for this server |

`gold_audit_queue_history` has the same columns, appended on every run.

## Decision table #1 (detail) — `gold_audit_evidence`
| Column | Meaning |
|---|---|
| `audit_rank`, `employee_id` | Link to the queue |
| `evidence_type` | `COMP_AND_TIP` · `SELF_APPROVED_DISCOUNT` · `UNAPPROVED_DISCRETIONARY_DISCOUNT` · `VOID` · `CHECK_OPEN_OVER_6H` |
| `check_key`, `location_id`, `location_name`, `business_date`, `open_ts` | The exact check to pull in the POS |
| `amount`, `detail` | Amount involved and a plain-English description |

Up to 10 checks per server and evidence type, largest amounts first.

## Decision table #2 — `mv_store_control_scorecard` (one row per store)
| Column | Meaning |
|---|---|
| `priority_rank` | 1 = act first: RED stores first, then by `control_risk_score` |
| `control_risk_score` | Severity: sum over flags of (ratio to chain − 1), capped at 10 per flag; red flags count double compared with amber |
| `overall_status` | `RED` = act now (2+ independent red flags, or one severe flag) · `AMBER` = watch (any other flag) · `GREEN` = in line with the chain |
| `n_red_flags`, `n_amber_flags` | Number of control metrics above the thresholds |
| `top_issues` | Plain English, e.g. "self-approved discounts at 39.2x the chain (red); …" |
| `self_approval_rate`, `void_self_approval_rate`, `no_manager_rate`, `open_over_6h_per_1k_checks`, `comp_and_tip_per_1k_checks`, `top_approver_share`, `discretionary_discount_vs_chain`, `void_rate`, `manager_comp_rate` | Metric values |
| `*_x_chain` | Same metrics as a ratio to the chain (1.0 = same as the chain) |
| `period_start`, `period_end`, `n_checks`, `gross_sales`, `n_discounts` | Coverage |

**Thresholds.** A flag must be both large and unlikely to be chance:
- **Rare control events** (self-approved discounts and voids, unapproved discounts, checks open > 6 h, comp & tip checks):
  - **RED:** ≥ 2.0× the count expected at chain rates **and** a Poisson excess z ≥ 3.
  - **AMBER:** ≥ 1.5× **and** z ≥ 2.
- **Money and share metrics** (discretionary discounts vs the chain on the same weekdays/dayparts, voided value, manager comps, single-approver share):
  - **RED:** ≥ 1.5× the chain **and** in the top 10% of stores.
  - **AMBER:** ≥ 1.25× **and** in the top 25%.
- **Severe flag** (makes the store RED on its own): rare event ≥ 5× expected with z ≥ 5, or a money metric ≥ 2.5× the chain in the top 10%.

`mv_store_control_weekly` holds the same counts per store and week (Monday start), for trends and alerts.

## Signal catalog tables (added Dec 4) — see [`signal_catalog.md`](signal_catalog.md)

| Table | Grain | Key columns | What it answers |
|---|---|---|---|
| `mv_check_flags` | one row per check | `check_key`; `guest_comp_amt` (manager comps + service recovery), `employee_meal_amt`, `channel` (dine-in, to-go…); `flag_d1_…` … `flag_h3_…` (booleans), `*_severe`, `flags` (labels), `flag_families`, `n_flags`, `n_severe`, `flag_points`, `money_questioned` | Which rules did this check break, and how serious is it? |
| `mv_server_flags` | one row per server | `server_employee_id`, `primary_location_id`, `points_per_100`, `peer_median_points_per_100`, `ratio_vs_peers`, `flag_tier`, `top_flags`, `n_<flag>`, `approvals_for_others`, `is_manager_server` (≥ 20 approvals for other staff: their own D2 / V1 are scored at the store, not here), `self_approval_checks` (raw count) | Which servers stand out against the other servers of their own store? |
| `mv_store_flags` | one row per store | `location_id`, `points_per_100`, `ratio_vs_chain`, `flag_tier`, `flag_rank`, `top_flags` | Which stores stand out against the chain? |
| `mv_flag_weekly` | week × flag | `week_start`, `signal_id`, `n_flagged`, `n_severe`, `pct_checks_flagged` | Is each rule stable? What changed this week? |
| `mv_signal_catalog` | one row per flag | `signal_id`, `family`, `severity`, `label`, `why_it_matters`, `rule`, `severe_rule` | What does each flag mean, with this brand's thresholds? |
| `mv_audit_sample` | one row per sampled check | `stratum`, `stratum_population`, `sample_weight`, `flags`, `review_outcome`, `review_note` | Which 60 checks should the BI team review to measure precision? |

## Random Forest tables (job task `expected_discount`, notebook 40) — see [`signal_catalog.md`](signal_catalog.md)

| Table | Grain | Key columns | What it answers |
|---|---|---|---|
| `gold_rf_check_scores` | one row per check | `check_key`, `actual_discount`, `expected_rf`, `expected_baseline`, `excess_over_expected`, `flag_d6_above_expected`, `split` (train_period / test_aug) | Is this check's staff discount far above what is normal for its situation? |
| `gold_rf_server_scores` | server × period | `server_employee_id`, `period` (test_aug / all_days), `given`, `expected_rf`, `oe_rf`, `oe_baseline`, `rank_rf`, `rank_baseline` | Who gives more discount than expected for the same checks? |
| `gold_rf_evaluation` | one row per metric | `metric`, `value`, `mlflow_run_id` | Did the forest beat today's method on August (MAE, RMSE, rank stability, winner)? |
| `gold_rf_explanations` | one row per explained check | `check_key`, `why_expected` (top 3 SHAP reasons in plain words) | Why is this check's expected discount what it is? |
| `gold_rf_feature_importance` | one row per input | `feature`, `label`, `mean_abs_shap_usd`, `forest_importance` | What drives the normal discount overall? |

**Review list** (view, job task `publish_views`): `gold_review_priority`, one row per server: `priority` (P1 all
three methods agree · P2 two · P3 one · none), `flagged_by`, `by_red_flags` / `by_audit_queue` / `by_forest`,
`flag_tier`, `ratio_vs_peers`, `audit_rank`, `queue_reasons`, `discount_given`, `discount_expected`,
`discount_above_expected`. Definition and tests: `src/common/review_priority.py`.

Genie tools (read-only SQL functions, [`genie/functions.sql`](../genie/functions.sql)): `why_flagged(server_id, max_checks)` ·
`audit_brief(store_id, max_servers)`.

## Watch list and action queue (job tasks `watch_list` and `publish_views`) — see [`signal_catalog.md`](signal_catalog.md)

| Table | Grain | Key columns | What it answers |
|---|---|---|---|
| `gold_watch_list` | one row per active server at the production cut-off | `ratio_smooth_8w`, `oe_smooth_8w`, `is_high_a_now` / `is_high_b_now`, `rank_a` / `band_a` / `why_a`, `rank_b` / `band_b` / `why_b`, `method_a` / `method_b`, `on_watch`, `n_labels`, `watch_reason`, `why_watch`, `discount_above_expected_4w` | Who is more likely than others to become high-risk in the next 4 weeks (16–26% of the test's top 50 did), and why? |
| `gold_watch_evaluation` | label × split × cut-off × model | `split` (validation / test / walk_forward / circularity), `precision_top50`, `lift`, `pr_auc`, `jumpers_in_top`, `ci_low` / `ci_high`, `selected_model`, `model_wins_test` | Did any model beat the simple rule on cut-offs it never saw? |
| `gold_watch_importance` | label × input | `feature`, `label_text`, `importance` (PR-AUC lost when shuffled, Jul 20) | What drives the challenger model? |
| `gold_action_queue` (view) | one row per action | `queue_rank` (by type), `plan_rank` (by value per hour), `action_type` (REVIEW / FIX CONTROL / WATCH), `owner`, `subject_id`, `location_name`, `why`, `next_step` (FIX CONTROL: the control steps for the store's own gaps, then a 2-week check and escalation), `dollars` (rows add up), `money_per_4w`, `repeat_rate` + `repeat_basis` (measured), `expected_next_4w`, `effort_hours` (setting), `value_per_hour`, `cumulative_hours` | What do we do this week, in what order, and what is at stake in the next 4 weeks if nothing is done? |
| `gold_watch_evaluation` rows with `split = 'action_evidence'` | one row per evidence key (REVIEW, FIX CONTROL, WATCH_A, WATCH_B) | `model` (the key), `repeat_rate`, `base_rate`, `rows`, `positives`, `periods_4w`, `basis` | How often does each kind of problem continue for another 4 weeks? (measured on Jul 20, every run) |

## Other tables (summary)
| Table | Grain | Purpose |
|---|---|---|
| `st_bronze_checks` | check (raw, nested) | Landing table, incremental |
| `st_checks_cleaned` | check | Money totals, times, server; key `brand-LocationId-BusinessDate-Id` |
| `st_checks_quarantine` | rejected check | Rows failing critical rules, with reason |
| `st_item_sales` · `st_discounts` · `st_payments` · `st_voids` · `st_taxes` | line | Exploded detail |
| `mv_dim_location` · `mv_dim_item` · `mv_dim_revenue_center` · `mv_dim_employee` | entity | Reference data (no PII) |
| `mv_dim_payment_category` · `mv_dim_void_category` · `mv_dim_tax_category` · `mv_dim_item_category` · `mv_dim_discount` | category | Lookup tables built from the checks (see "Silver model" below) |
| `mv_location_daily` | store × day × channel | Sales, discount, void and tip KPIs |
| `mv_discount_catalog` | discount name | Usage per name and category |
| `mv_manager_approvals` | manager | Approval volume and concentration |
| `mv_check_context` | check | Context cell and expected values (fair comparison) |
| `mv_location_profile` | store | Busyness quartile and baseline rates |
| `mv_employee_context` · `mv_employee_features` | server | O/E and behavior features |
| `mv_dq_scorecard` | pipeline update | Table-level quality checks |
| `dq_results` · `dq_expectation_results` | rule × run | Quality history from the job gate |

## Silver model: facts and dimensions
Silver is a star schema: **facts** (one row per event) in the middle, **dimensions** (one row per thing that
describes an event) around them, joined by id. Every table has a `brand` column, and every check key starts with it:
`check_key = brand-LocationId-BusinessDate-Id` (defined once in `src/common/silver_keys.py`).

| Table | Role | Grain (one row per…) | Key | Joins to |
|---|---|---|---|---|
| `st_checks_cleaned` | fact | check | `check_key` | location, revenue center, employee (server) |
| `st_item_sales` | fact | item line | `check_key` + `line_number` | item, item category (`sub_category_id`), employee |
| `st_discounts` | fact | discount line (check or item level) | `check_key` + discount | discount (`discount_id`), employee and manager |
| `st_payments` | fact | payment | `check_key` + payment | payment category (`payment_category_id`), employee |
| `st_voids` | fact | voided item | `check_key` + void | void category (`void_category_id`), item, employee and manager |
| `st_taxes` | fact | tax line | `check_key` + tax | tax category (`tax_category_id`) |
| `st_checks_quarantine` | quarantine | rejected check | raw ids | — |
| `mv_dim_location` | dimension | store | `brand`, `location_id` | |
| `mv_dim_employee` | dimension | employee (no PII) | `brand`, `employee_id` | |
| `mv_dim_item` | dimension | menu item | `brand`, `item_id` | |
| `mv_dim_revenue_center` | dimension | sales channel | `brand`, `revenue_center_id` | |
| `mv_dim_payment_category` | dimension (lookup) | payment category | `brand`, `payment_category_id` | adds `payment_group` |
| `mv_dim_void_category` | dimension (lookup) | void reason | `brand`, `void_category_id` | normalized `void_reason` |
| `mv_dim_tax_category` | dimension (lookup) | tax category | `brand`, `tax_category_id` | |
| `mv_dim_item_category` | dimension (lookup) | item subcategory | `brand`, `sub_category_id` | its major category |
| `mv_dim_discount` | dimension (lookup) | discount | `brand`, `discount_id` | `discount_category`, **`is_discretionary`** |

- The 5 lookup tables are built from the names on the checks, because the source has no category files. The most
  frequent spelling of each id wins; `n_name_variants` > 1 flags an id the POS spelled more than one way (a WARN rule
  in the data-quality gate).
- `is_discretionary` (decided by staff: manager comp, service recovery, employee meal) is defined in
  `mv_dim_discount` from the brand's rule table in `src/common/discount_rules.py`.
- The facts still carry the category names (`discount_category`, `payment_group`, `void_reason`, …) because gold
  reads them today; they will be dropped once gold joins the lookup tables.
