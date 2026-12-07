# Architecture

## Data flow

| Stage | What happens | Tables | Why this design |
|---|---|---|---|
| **Source** | 115 daily `checks.json` files (one JSON array per file, ~85 MB each) + 4 dimension files | `/Volumes/workspace/applebees/raw` | A Unity Catalog volume governs the raw files like tables |
| **Bronze** | Auto Loader ingests new files with an **explicit schema**; values that don't fit go to `_rescued_data` | `st_bronze_checks` | Streaming table = exactly-once, incremental. The explicit schema avoids scanning 10 GB to infer types and freezes the data contract |
| **Silver** | One clean table per entity: checks (money logic), items, discounts (check + item level unified), payments, voids, taxes; dimensions without PII | `st_checks_cleaned`, `st_checks_quarantine`, `st_item_sales`, `st_discounts`, `st_payments`, `st_voids`, `st_taxes`, `mv_dim_*` | Row-level, stateless transformations stream well. Small reference files are cheap to recompute as MVs |
| **Gold: fair comparison** | Business-ready aggregates, the fair-comparison engine (observed vs expected), server features, store control scorecard, DQ scorecard | `mv_location_daily`, `mv_discount_catalog`, `mv_manager_approvals`, `mv_check_context`, `mv_location_profile`, `mv_employee_context`, `mv_employee_features`, `mv_store_control_weekly`, `mv_store_control_scorecard`, `mv_dq_scorecard` | Aggregations/joins as materialized views: always consistent with silver, refreshed incrementally when possible |
| **Gold: red flags** | 13 red flags in 4 families scored on every check, then each server compared with the other servers of the same store and each store with the chain (RED / AMBER / GREEN) | `mv_check_flags`, `mv_server_flags`, `mv_store_flags`, `mv_flag_weekly`, `mv_signal_catalog`, `mv_audit_sample` | One rule definition (`src/common/signal_rules.py`) generates the pipeline SQL, the docs table and the tests. Peer comparison inside the store removes the store's own habits (busy store, its POS settings) |
| **Decision layer** | Job notebooks after the quality gate: Phase 2 audit queue (robust z-score + Isolation Forest), Random Forest expected discount (D6, SHAP, MLflow), the review list, charts | `dq_results`, `dq_expectation_results`, `gold_audit_queue`, `gold_audit_evidence`, `gold_audit_queue_history`, `gold_rf_check_scores`, `gold_rf_server_scores`, `gold_rf_evaluation`, `gold_rf_explanations`, `gold_rf_feature_importance`, view `gold_review_priority` | scikit-learn models run outside the declarative pipeline and only on data that passed the gate. The review list is a view, so it always reads the latest scores |
| **Consumers** | AI/BI dashboard (5 pages), SQL alert on new RED stores, Genie Agent with 2 read-only functions | `dashboards/`, `alerts/`, `genie/` (`why_flagged`, `audit_brief`) | Every number on a page, in an alert or in a Genie answer comes from the gold tables above, with employee IDs only |

## Daily job (DAG)

```
refresh_pipeline ─► dq_gate ─┬─► audit_queue ───────┬─► publish_views (gold_review_priority)
                             ├─► expected_discount ─┘
                             └─► eda_charts
```
The gate stops every task after it when a CRITICAL quality rule fails. At most 3 tasks run at once (Free Edition allows 5).

## Three different methods, one review list
| Method | Looks at | A server counts when |
|---|---|---|
| Red flags | Rules broken on single checks, vs the other servers of the same store | Tier RED or AMBER |
| Audit queue (Phase 2) | Fair rates per store × weekday × shift, robust z-score + Isolation Forest | In the queue (top 50) |
| Random Forest | Staff discount given ÷ what is normal for the same checks | Top 50 over all days |

`gold_review_priority`: P1 = all three agree (8 servers), P2 = two (45), P3 = one (331). None of the methods sees the
others' results, but the red flags and the audit queue look at overlapping behaviors (self-approvals, comp and tip, late
night), so part of their agreement is expected. The evidence that is not circular: servers flagged **only** by the red
flags (not by the forest) still give **1.41x** the forest's normal discount for their checks; unflagged servers give
0.98x. Leads, never proof.

## Key transformations and why they are needed

| Transformation | Why |
|---|---|
| `check_key = brand-LocationId-BusinessDate-Id` | Check Ids repeat every day in the same store (935 store/Id pairs), and two brands can reuse store or check numbers |
| Category lookup tables (`mv_dim_*_category`, `mv_dim_discount`) | Each name is stored once and joined by id (star schema); the discretionary rule has one home |
| Money via `aggregate()` over nested arrays | Totals per check without exploding 28.6M item lines |
| `tip = -Gratuity` | The POS stores tips as negative numbers inside the payment amount; reconciliation then matches to the cent |
| Unified discounts (check + item level) | One table answers "who gave which discount, approved by whom" |
| Discount categories (`src/common/discount_rules.py`) | 70 free-text names grouped by *who decides* the discount (staff vs customer offer) |
| Void reason normalization | `SERV ERR`/`SERVER ERR` and `NOT RECVD`/`NOT RECEVD` were counted twice |
| PII removal at the dimension | Names and birth dates are never selected, so no table stores them |
| Context cell (store × weekday × daypart) | Fair comparison: busy Sunday-dinner servers are not penalized for their schedule |
| Red flags as points per 100 checks, vs the store's median server | A rate, not a count, so servers with more shifts are not flagged for working more; peers in the same store share its POS settings |
| Expected discount from the check's situation only (store, weekday, hour, channel, party size, bill) | The forest never sees the server, so "given ÷ expected" isolates the server's own behaviour. It had to beat today's averages on unseen August data to be used |

## Technical best practices used

| Practice | Where | Benefit |
|---|---|---|
| **Streaming tables** | bronze + silver | Incremental, exactly-once processing of new days; no reprocessing of 10 GB |
| **Materialized views** | dimensions + gold | Declarative aggregates that stay consistent with their sources |
| **Liquid clustering** | `st_bronze_checks (dt)`; every silver fact `(brand, business_date, location_id)` | Data skipping for brand/date/store filters without fixed partitions |
| **Expectations** | every table + `mv_dq_scorecard` | Data quality enforced and measured in the pipeline itself |
| **Serverless** | pipeline + job | No cluster management; Free Edition compatible |
| **Bundles (IaC)** | `databricks.yml`, `resources/` | Everything deployable from Git, dev/prod separation, reviewable changes |
| **Least privilege** | schema grants in `databricks.yml` | Teammates read data without admin rights |
| **Single source of truth** | `src/common` (`discount_rules`, `signal_rules`, `risk`, `expected_discount`, `review_priority`, `silver_keys`) used by pipeline, notebooks and tests | Business rules cannot drift between code paths; the same SQL text runs in Databricks and in DuckDB unit tests |
| **Model tracking** | MLflow in `40_expected_discount.py` | Parameters, metrics and the model of every forest run are kept and comparable |
| **CI** | GitHub Actions on every push | 113 unit tests on every push; `bundle validate` also runs there once the workspace secrets are set (`docs/github_setup.md`) |

## Free Edition constraints respected
- Serverless only.
- At most 5 concurrent job tasks (this DAG runs at most 3 at once).
- One active pipeline per type (dev and prod updates run one after the other).
- A daily compute quota, so dev runs on one week of data.

## Scale: from one brand to about 4M records a day
Today: ~19K checks a day for one brand (115 days ≈ 10 GB of JSON). The BI team expects about **4M records a day**
across brands, roughly 200 times more. What already holds at that size, and what changes:

| Concern | Design today | At 4M records a day |
|---|---|---|
| New data | Streaming tables read only new files (Auto Loader, exactly-once) | Same; a day's cost grows with that day's files only |
| File batching | `max_files_per_trigger` = 1 (Free Edition memory) | Raise the setting on a larger paid serverless budget; no code change |
| Reading by brand, date, store | Liquid clustering `(brand, business_date, location_id)` on every silver fact | Queries filtered by brand and date skip the other files |
| Gold | Materialized views (incremental refresh when possible) | Same; the fair-comparison cells grow with stores, not with checks |
| Brands | One deployment per brand (see `docs/brand_contract.md`) | Brands run in parallel on separate schemas |

Free Edition limits that a paid workspace removes: one daily compute quota shared by all users, serverless only,
5 concurrent job tasks, one active pipeline update per type.
