# Data quality

Quality is checked at three levels before any lead is produced, and the signals and models have their own checks (level 4). Each check has a clear action.

## 1. Row level — expectations on every pipeline table
| Table | Rule | Action on violation |
|---|---|---|
| `st_bronze_checks` | `schema_contract_respected` (no `_rescued_data`), `file_date_parsed` | monitored |
| `st_checks_cleaned` | `valid_check_key`, `valid_business_date` | **row dropped** (kept in `st_checks_quarantine` with the reason) |
| `st_checks_cleaned` | `timestamps_parsed`, `closed_after_opened`, `open_less_than_6h`, `has_items`, `has_payment`, `payments_reconcile`, `tip_not_negative`, `business_date_matches_file` | monitored |
| `st_item_sales` | `item_id_present` | **row dropped** |
| `st_item_sales` | `sold_price_not_negative`, `sold_not_above_gross`, `quantity_positive` | monitored |
| `st_discounts` | `discount_amount_not_negative`, `item_discount_within_item_price`, `discount_category_recognized` | monitored |
| `st_discounts` | `manager_approval_recorded`, `not_self_approved` | monitored — **business-control monitors** (each failure is a control finding, not a data error) |
| `st_payments` | `tip_not_negative`, `payment_group_recognized` | monitored |
| `st_voids` | `void_amount_not_negative`, `void_reason_present`, `void_not_self_approved` | monitored |
| `mv_dim_*` | id present | **row dropped** |

## 2. Table level — `mv_dq_scorecard` (inside the pipeline)
| Rule | Action |
|---|---|
| `data_loaded` (checks > 0) | **pipeline update fails** |
| `no_duplicate_check_keys` | **pipeline update fails** (duplicates would double-count money) |
| `nothing_quarantined`, `payments_reconcile` (≤ 1% mismatches), `all_items_in_catalog`, `all_locations_known`, `servers_known` (≤ 1% unknown), `no_sales_after_store_closed`, `discount_categories_recognized` (≤ 2% of $ in OTHER) | monitored |

## 3. Job gate — `src/notebooks/10_dq_report.py`
- **Expectation results:** reads pass/fail counts for every expectation from the pipeline **event log** and stores them in `dq_expectation_results`.
- **Rules:** runs 29 rules covering completeness, uniqueness, consistency, validity and integrity, stored in `dq_results` with run history.
- **Gate:** if any **CRITICAL** rule fails (no data, missing days, duplicate keys, reconciliation > 5%, rescued rows, join coverage), the task fails and the audit queue is **not** rebuilt from bad data.

## 4. Signals and models — checks after the gate
| Where | Check | Action |
|---|---|---|
| `mv_check_flags` | `one_row_per_check` (check key present) | **pipeline update fails** |
| `mv_check_flags` | `n_flags_in_range` (0 to 13), `severe_implies_flag` | monitored |
| `mv_server_flags` | `tier_known` (RED, AMBER, GREEN or NOT_RANKED) | monitored |
| `mv_audit_sample` | `weight_at_least_one` (the sample can be weighted back to the chain) | monitored |
| `mv_server_flags` | Servers with fewer than 50 checks get no tier (`NOT_RANKED`, 400 servers) | a rate on a handful of checks is noise, so they are never flagged |
| `40_expected_discount.py` | Challenger rule: the forest must beat today's method on **unseen** August checks (it did: 7.6% lower error) | if it loses, the audit queue keeps today's method; the result is stored in `gold_rf_evaluation` |
| `40_expected_discount.py` | The forest never sees the server or the manager | so "given ÷ expected" cannot learn who is suspicious |
| `tests/` | 113 unit tests run the real SQL of the red flags, the risk score, the forest helpers and the review list on small DuckDB tables | on every push (GitHub Actions) |

## Known findings (documented, not errors in our pipeline)
| Finding | Size (full data) | Handling |
|---|---|---|
| Check Ids repeat across days | 935 store/Id pairs | key includes the business date |
| Checks open over 6 hours | 10,387 | monitored; also a control metric in the store scorecard |
| Self-approved discounts (with value) | 652, 72% in one store (store 87) | business-control monitor + store scorecard |
| **Self-approved voids** | **5,203: 100% of voids in store 1, store 87 and store 141 (99.4% of the chain's total)** | monitor + store scorecard; likely a POS void-approval setting in those stores |
| Discounts without manager approval | 3.3% of discounts with value | monitor + store scorecard |
| LoyaltyId always empty | 100% | field excluded from analysis |
| Non-integer guest counts | ~40% of checks | split parties; kept as DOUBLE |
| Void reason spelling variants | 2 | normalized in `st_voids` |
| Payments with a positive gratuity | 3 | monitored |
| **$0 discount lines** (free add-ons of a comped dish) | 166,383 of 516,690 lines (32.2%) | kept in silver for lineage (`has_value = false`); all discount counts and rates use only discounts with value. Phase 1 counted them and overstated discount counts by about 44% |
