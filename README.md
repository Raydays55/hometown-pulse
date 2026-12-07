# Hometown Pulse: from 2.1 million checks to an automation that leads what needs to act, adapt and improve.

**Border Collies** (Raymundo Díaz · Vanessa Maza) · ITESM × Sun Holdings · Challenge 1: *AI-powered fraud detection
for a restaurant franchisee*.

**The problem.** RMH (a casual-dining franchisee) gave away **$3.02M in discounts in 115 days** across 127 stores, and
60% of it was decided by staff, not by a promotion. Voids add $0.73M. Loss prevention cannot read 2.14 million checks,
and the raw totals are misleading: a busy Friday-night server naturally gives more discounts than a quiet Tuesday
lunch. There are no confirmed fraud cases to learn from.

**What we built.** An automated Databricks pipeline that turns the raw POS files into a short list of **stores,
servers and checks to review, with the reason for each**:

| | What it does | Where |
|---|---|---|
| **13 red flags + 1 model signal** | Visible rules on every check, in 4 families (discounts, voids, payments and tips, check handling), each with a severe level where it matters | `mv_check_flags` · [signal catalog](docs/signal_catalog.md) |
| **Fair comparison** | Each server is compared with the **other servers of their own store**; each store with the chain | `mv_server_flags` · `mv_store_flags` |
| **Random Forest** | Learns the *normal* discount for each check's situation (store, weekday, hour, channel, party size, bill), never who served it; SHAP explains why | `gold_rf_*` · [notebook 40](src/notebooks/40_expected_discount.py) |
| **Dashboard + alert** | Diagnosis → this week → store, server, check → proof, in 4 pages; an email when a store has control failures or a red-flag spike | [dashboards/](dashboards/) · [alerts/](alerts/) |
| **Genie Agent** | Plain-English questions answered with the rows behind them; an audit brief in ~2 minutes | [genie/](genie/GENIE_AGENT.md) |
| **Review list** | One answer to "who first?": servers ordered by how many of 3 different methods flag them (red flags, Phase 2 audit queue, Random Forest). **8 servers: all three agree** | `gold_review_priority` |
| **Stratified audit sample** | 60 checks across 13 groups for the BI team to review, so the flags can be validated without fraud labels | `mv_audit_sample` |
| **Sentinel (before it happens)** | An Agent Bricks agent that forecasts tomorrow's riskiest shifts, each with one preventive action and its owner, and checks an open check before it closes (STOP / CAUTION / OK). Backtested on 4 unseen weeks: its top 10% of shifts held **100% of self-approvals** (vs 46% for the busiest shifts). A daily 6 am alert sends the shifts to watch | [agent/](agent/README.md) |

> Every result is a **lead for review, never proof of fraud**. Employees are identified by ID only.

## Results (all 115 days, Apr 28 – Aug 20, 2026)

| | |
|---|---|
| Checks with at least one red flag | **46,087 (2.2%)** |
| Discounts and voids on those checks | **$977K of $3.75M (26%)**: 2% of checks hold a quarter of all discount and void dollars |
| Three methods agree | **8 servers** flagged by red flags, the audit queue and the forest (44 by two): where review starts |
| Concentration | The 5% of servers with the most flags hold **30–55% of each flag** while handling 8–14% of the checks |
| Servers to review | **88 RED** (≥ 3× their store's median server) · 243 AMBER |
| Stores | **12 RED** · 30 AMBER · self-approved voids concentrated in **3 stores** (a POS setting, cheap to fix) |
| Random Forest vs today's method (August, unseen) | **7.6% lower error per check** ($1.56 vs $1.68); 13,706 checks far above their expected discount (D6); agrees with the red flags on half of its top 50 servers |
| Data quality | 2.14M checks, 40+ quality rules, 0 critical failures; the silver redesign reproduces every total exactly |

How we know the flags are sound (stability week by week, concentration, threshold sensitivity, and the promotion
week the stability test caught): [docs/signal_catalog.md](docs/signal_catalog.md).

---

## How it works

```
 Raw volume (Unity Catalog)         Lakeflow Spark Declarative Pipeline (serverless)                     Job tasks
 facts/brand=rmh/dt=*/checks.json ► BRONZE ──────────► SILVER (star schema) ─────────► GOLD ──────────► dq_gate ─┬► audit_queue
 dimensions/*.json                  st_bronze_checks   st_checks_cleaned (+quarantine)  mv_check_flags           ├► expected_discount (RF)
                                    (Auto Loader)      st_discounts · st_voids ·        mv_server_flags          └► eda_charts
                                                       st_payments · st_item_sales ·    mv_store_flags
                                                       st_taxes · 9 mv_dim_* tables     mv_flag_weekly · mv_audit_sample
                                                                                        mv_check_context · scorecards …
```

- **Bronze** keeps the raw JSON as it arrived. **Silver** has one clean table per list inside a check (items,
  discounts, voids, payments, taxes) plus lookup tables for every category, with `brand` in every key so other
  brands can be onboarded with settings, not code ([brand contract](docs/brand_contract.md)). **Gold** holds the
  metrics and decisions.
- **Streaming tables (`st_`)** read only new daily files (exactly once); **materialized views (`mv_`)** are refreshed
  by the pipeline.
- **Expectations** (data-quality rules) on every table: critical rules quarantine rows or stop the update; the
  `dq_gate` task stops everything downstream on bad data.
- **One Lakeflow Job** runs it all when a new file lands, with retries, failure emails and a duration alert.
- **Business rules live in `src/common/`** (discount categories, red flags, the forest), shared by the pipeline, the
  notebooks and the unit tests, so there is one definition of each rule.

Docs: [architecture](docs/architecture.md) · [signal catalog](docs/signal_catalog.md) ·
[data dictionary](docs/data_dictionary.md) · [data quality](docs/data_quality.md) · [runbook](docs/job_runbook.md) ·
[decisions](docs/decisions.md) · [model challengers](docs/model_challengers.md) · [brand contract](docs/brand_contract.md)

## Repository map

```
databricks.yml                               bundle: variables, dev/prod targets, schema + grants
resources/jobs/daily_orchestration_job.yml   the job: trigger, tasks, dependencies, retries, alerts
resources/pipelines/lakeflow_pipeline.yml    the pipeline: serverless, source files, configuration
src/transformations/bronze|silver|gold/      one file per table (st_* streaming tables, mv_* materialized views)
src/notebooks/                               job tasks: 10 quality gate · 20 audit queue · 40 Random Forest · 50 review list · 30 charts
src/common/                                  business rules: discount_rules · signal_rules · expected_discount · review_priority · risk
tests/                                       unit tests for every rule (113, run on every push)
dashboards/ · alerts/ · genie/               dashboard queries + layout · store alert · Genie Agent functions + guide
agent/                                       Sentinel: prevention functions, backtest, morning alert, Agent Bricks project + deploy guide
docs/                                        architecture, signal catalog, data dictionary, quality, runbook, decisions
legacy/phase1_eda/                           Phase 1 exploratory notebooks (traceability)
```

## How to run it

**You need:** the Databricks CLI (≥ 0.250), access to a Databricks workspace (Free Edition works), and the raw files
in the Unity Catalog volume `/Volumes/workspace/applebees/raw` (layout in the [brand contract](docs/brand_contract.md)).

```bash
databricks auth login --host <your-workspace-url>
databricks bundle validate                                # check the configuration
databricks bundle deploy -t dev                           # personal copy: 1 week of data
databricks bundle run daily_orchestration_job -t dev      # pipeline → quality gate → audit queue, forest, charts
databricks bundle deploy -t prod                          # production: all data, file-arrival trigger on
```

Then create the dashboard ([dashboards/LAYOUT.md](dashboards/LAYOUT.md)), the alert
([alerts/](alerts/store_red_flag_alert.sql)) and the Genie Agent ([genie/GENIE_AGENT.md](genie/GENIE_AGENT.md)).

Local tests: `pip install pytest pandas numpy scikit-learn duckdb && pytest -q`

| Target | Schema | Data | Trigger |
|---|---|---|---|
| `dev` | `dev_<user>_applebees` (personal) | 1 week (`dt=2026-07-02..08`) | paused |
| `prod` | `applebees_prod` | all 115 days | file arrival |

## Team
Raymundo Díaz · Vanessa Maza. ITESM × Sun Holdings Shared Services & BI, December 2026.
