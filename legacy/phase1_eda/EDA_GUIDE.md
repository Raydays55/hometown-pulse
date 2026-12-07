# EDA Guide — Applebee's AI-Powered Fraud Detection (Databricks Free Edition)

Team guide for the **Week 4 EDA presentation**. It explains *what* we build, *why*, and *exactly how* to run it.

---

## 0. The big picture

```
 Your Mac                               Databricks (Unity Catalog: workspace.applebees)
 ─────────                              ─────────────────────────────────────────────────────────────────────────
 facts/  (115 × checks.json, 10 GB) ─┐
 dimensions/ (4 JSON files)  ────────┴─► Volume  /Volumes/workspace/applebees/raw      (files, as-is)
           Databricks CLI upload                │
                                                ▼  01_bronze_ingest   (Auto Loader, explicit schema)
                                        BRONZE  bronze_checks (1 row/check, nested arrays kept) + bronze_<dims>
                                                ▼  02_silver_transform (explode + higher-order functions)
                                        SILVER  silver_checks · silver_item_sales · silver_discounts
                                                silver_payments · silver_voids · silver_taxes · dim_*
                                                ▼  03_data_quality → dq_results
                                                ▼  04_gold_features
                                        GOLD    gold_location_daily · gold_discount_catalog
                                                gold_manager_approvals · gold_employee_features
                                                ▼  05_eda_charts → PNGs for slides
                                                ▼  06_outliers_clustering → gold_employee_risk_scores
                                        CONSUME AI/BI Dashboard · Genie space · Slides
                                        ORCHESTRATE  Lakeflow Job running 01 → 06
```

**Medallion architecture** = bronze (raw), silver (clean), gold (business-ready). Each layer is a set of Delta tables.
Judges look for this structure because it is traceable: any number on a slide can be followed back to a raw file.

### Repository contents

| Path | What it is |
|---|---|
| `notebooks/00_setup.py` … `06_outliers_clustering.py` | Databricks notebooks (import them, run in order) |
| `sql/dashboard_queries.sql` | Datasets + widget instructions for the AI/BI dashboard |
| `genie/genie_space_setup.md` | Tables, instructions, example SQL and sample questions for Genie |
| `pipeline/applebees_pipeline.sql` | Optional Lakeflow Declarative Pipeline (Phase 2 material) |
| `preview_charts_6day_sample/` | What the charts look like (6-day local sample — not final numbers) |

---

## 1. What we already know about the data

Profiled locally from one full day (2026-07-08), a 5-day sample for discount names, and a 6-day sample for the
chart previews. The full numbers come from the Databricks run.

### Shape
- **115 daily files** `facts/brand=rmh/dt=YYYY-MM-DD/checks.json` (2026-04-28 → 2026-08-20), ~85 MB each.
- Each file is **one JSON array on a single line** → Spark needs `multiLine = true`.
- ~17k checks/day, ~218k item lines/day → **~2M checks, ~25M item lines** in total. **127** active locations.
- Dimensions: 185 locations (some closed), 16,697 items, 23 revenue centers, 156,975 employees (95% flagged deleted).

### One check = a small tree
```
Check (Id, LocationId, BusinessDate, OpenTime, CloseTime, TableName, TrafficCount, RevenueCenterId, ServiceCharge, LoyaltyId)
 ├─ ItemsSold[]  ItemId, Quantity, GrossPrice, SoldPrice, EmployeeId, categories, OrderTime, Seat, Sequence…
 │    └─ Discounts[]   item-level discount: DiscountName, Amount, EmployeeId, ManagerId
 ├─ Discounts[]  check-level discounts (same fields)
 ├─ Payments[]   Amount, Gratuity, PayCatName (VISA, CASH, DOORDASH…), IsCreditCard, IsGiftCard…
 ├─ Tax[]        TaxCategoryName, Amount
 └─ Voids[]      ItemName, Amount, VoidCategoryName (reason), EmployeeId, ManagerId   ← not in the official docs
```

### Money logic (verified to the cent on 2026-07-08)
- `GrossPrice` is the **line total** (already × quantity). `SoldPrice = GrossPrice − item-level discounts`.
- **`Gratuity` is stored as a negative number** and **`Payments.Amount` already includes the tip** → `tip = −Gratuity`.
- So: **payments − tips = item sales − check-level discounts + tax + service charge.**
  That day: payments $710,514 = $644,097 (sales − check discounts + tax) + $66,425 tips (±$8 rounding).

### Findings that matter for fraud
- **Every discount and void records who applied it (`EmployeeId`) and who approved it (`ManagerId`)** → we can detect
  self-approval (employee = manager), missing approval (`ManagerId = 0`), and managers who approve mostly for one person.
- 70 distinct discount names, grouped into categories (rules in `00_setup.py`, assumption to confirm):

  | Category | Examples | Fraud relevance |
  |---|---|---|
  | `MANAGER_COMP` | MANAGER, HQ DISC, RMH-CC | High — discretionary, biggest single $ name |
  | `SERVICE_RECOVERY` | TASTE, GST CORECT, SERVERERR, KITCHNERR, WALKOUT, TEMP, NOSHOW, WAIT | High — "something went wrong" comps are the classic place to hide theft |
  | `EMPLOYEE_MEAL` | EMP 50, EMP 25%, TRAINER, MIT MEAL | Medium — abuse of employee benefits |
  | `PROMO_LOYALTY` | PUNCHH…, LRM10%, MILTARY 10, KIDS FREE, FREEAPP, BOGO, 10OFF40 | Lower — tied to a customer-facing offer |

- Void reasons: CUST CHANG, WRONG ITEM, NOT RECVD, TOO MANY, OTHER, 86'D ITEM, SERVER ERR, WRONG CHK.

### Data-quality issues (slide material)
| Issue | How we handle it |
|---|---|
| Check `Id` is not unique: reused across locations **and across days** in the same store | Key = `LocationId-BusinessDate-Id` (`check_key`); verified unique on all 2,142,846 checks |
| Numbers mix integer and decimal (`6` vs `6.5`, `TrafficCount`) | Explicit schema: all money/quantities `DOUBLE` |
| `LoyaltyId` is 100% null | Excluded from analysis; flagged |
| Checks with no items (89 on 2026-07-08) and a few negative prices | Kept, flagged in `dq_results` |
| Void reasons spelled two ways (`SERV ERR`/`SERVER ERR`, `NOT RECVD`/`NOT RECEVD`) | Normalized in `silver_voids` |
| ~6% of discounts have `ManagerId = 0` (no approval recorded); every non-zero manager exists in the employee table | Measured; "no manager" is a risk feature |
| Employees file contains **names and dates of birth (PII)** | Dropped before writing any table; analysis by ID only |
| Locations with a `ClosedDate` | Checked for activity after closing |

---

## 2. Databricks concepts in 2 minutes

| Concept | Plain explanation |
|---|---|
| **Workspace** | Your Databricks website (notebooks, data, jobs, dashboards). |
| **Unity Catalog** | The data catalog. Names are `catalog.schema.table` → ours: `workspace.applebees.<table>`. Also tracks lineage and permissions. |
| **Volume** | A folder for *files* inside Unity Catalog (`/Volumes/workspace/applebees/raw`). We upload the JSON here. |
| **Delta table** | A table stored as Parquet files + a transaction log: fast, reliable, versioned ("time travel"). |
| **Serverless compute** | Databricks starts the machines for you. Free Edition only has serverless — just pick "Serverless". |
| **Auto Loader** (`cloudFiles`) | Reads files incrementally: remembers what it already loaded, so new days are picked up automatically. |
| **Semi-structured JSON in Spark** | Objects → `STRUCT`, lists → `ARRAY<STRUCT>`. Query with `a.b`, flatten with `explode()`, or compute over arrays without flattening using `aggregate()`, `filter()`, `exists()`. |
| **Lakeflow Jobs** | Orchestration: run notebooks in order on a schedule, with retries and a visual DAG. |
| **AI/BI Dashboard** | Built-in BI dashboards on SQL datasets, with filters. |
| **Genie** | Natural-language Q&A over your tables (writes the SQL for you). |
| **Databricks Assistant** | The AI helper inside notebooks (`Cmd + I`): explains code, fixes errors. Use it! |

---

## 3. Step by step

### Step 1 — Workspace (Ray, 10 min)
1. Log in to your **Databricks Free Edition** workspace. Copy its URL (e.g. `https://dbc-xxxxxxxx-xxxx.cloud.databricks.com`).
2. Team access (confirmed available): **Settings → Identity and access → Users → Add user** with your teammates'
   emails. Everyone then works in the same workspace on the same tables — only Ray needs to upload the data.

### Step 2 — Databricks CLI on the Mac (Ray, 10 min)
```bash
brew tap databricks/tap && brew install databricks
databricks auth login --host https://<your-workspace-url>      # opens the browser to log in (OAuth)
databricks current-user me                                     # should print your user → CLI works
```

### Step 3 — Import the notebooks and create the schema/volume (5 min)
```bash
cd "<your-project-folder>"
databricks workspace import-dir ./notebooks "/Workspace/Users/<your-email>/applebees" --overwrite
```
(Or in the UI: Workspace → your folder → ⋮ → Import → pick each `.py` file.)

Open **`00_setup`** in Databricks → top-right compute selector → **Serverless** → **Run all**.
It creates the schema `workspace.applebees` and the volume `raw`.

### Step 4 — Upload the data (Ray, starts now, runs in the background)
The browser upload is not practical here: 115 files all named `checks.json`, 10 GB. Use the CLI.

```bash
cd "<your-project-folder>"

# 4a. Dimensions (68 MB) + a TEST WEEK of facts — lets us build and debug everything quickly
databricks fs cp -r ./dimensions dbfs:/Volumes/workspace/applebees/raw/dimensions --overwrite
for d in 2026-07-02 2026-07-03 2026-07-04 2026-07-05 2026-07-06 2026-07-07 2026-07-08; do
  databricks fs cp -r "facts/brand=rmh/dt=$d" "dbfs:/Volumes/workspace/applebees/raw/facts/brand=rmh/dt=$d" --overwrite
done

# 4b. ALL days, in the background (leave the Mac awake and connected). Progress goes to upload.log
nohup bash -c 'for d in facts/brand=rmh/dt=*; do
  databricks fs cp -r "$d" "dbfs:/Volumes/workspace/applebees/raw/$d" --overwrite && echo "done $d"
done' > upload.log 2>&1 &

tail -f upload.log                                                       # watch progress (Ctrl+C to stop watching)
databricks fs ls "dbfs:/Volumes/workspace/applebees/raw/facts/brand=rmh" | wc -l   # should reach 115
```
Upload time depends on your internet upload speed (10 GB at 50 Mbps ≈ 30 min; at 10 Mbps ≈ 2.5 h).
Stray `.DS_Store` files are harmless: the ingestion only reads files named `checks.json`.

### Step 5 — Run the notebooks (test week first, then all days)
Open each notebook → **Serverless** → **Run all**, in order. Notebooks start with `%run ./00_setup`, so they share
the same configuration.

| # | Notebook | What it does | Check that… |
|---|---|---|---|
| 01 | `01_bronze_ingest` | Auto Loader reads new `checks.json` files with an explicit schema → `bronze_checks`; dims → `bronze_*` (PII dropped) | The per-day table shows ~15–20k checks/day and `rows_with_rescued_data = 0` |
| 02 | `02_silver_transform` | Flattens arrays into clean tables; computes money totals, tips, durations; groups discounts into categories | Row counts printed; the discount-category table appears |
| 03 | `03_data_quality` | 29 rules (completeness, consistency, validity, integrity) → `dq_results` | Review every `WARN`/`FAIL` (expected ones are listed in section 1) |
| 04 | `04_gold_features` | Daily KPIs, discount catalog, manager approvals, **context-bias tables (observed vs expected)**, per-server behavior features | Discount rate by daypart × day table; summary where `median_risky_discount_oe` ≈ 1.0 |
| 05 | `05_eda_charts` | 16 slide-ready charts (PNG, 200 dpi), incl. 3 on context bias | Charts render inline and are saved to the `charts` folder |
| 06 | `06_outliers_clustering` | Peer z-scores, Isolation Forest, K-Means on **context-adjusted** features → `gold_employee_risk_scores` + 4 charts | Top-25 risk table displayed |

With the test week: `days_loaded` will be `FAIL` (7 ≠ 115) — that's expected.
**When the full upload finishes: re-run 01 → 06** (Auto Loader only reads the new files; silver/gold are rebuilt).
Rough timings on Free Edition for all 115 days: 01 ≈ 10–25 min, 02 ≈ 5–10 min, the rest a few minutes each.

**Get the charts:** Catalog (left sidebar) → `workspace` → `applebees` → Volumes → `raw` → `charts` → download each PNG.

### Step 6 — Orchestrate with a Job (10 min, great screenshot)
1. Left sidebar → **Jobs & Pipelines** → **Create** → **Job**. Name: `applebees_eda_pipeline`.
2. Task `bronze` → type *Notebook* → path `.../applebees/01_bronze_ingest` → compute *Serverless*.
3. **+ Add task** `silver` → `02_silver_transform`, *Depends on* `bronze`. Repeat: `data_quality` (03, depends on
   silver), `gold` (04, depends on data_quality), `charts` (05, depends on gold), `risk_models` (06, depends on gold).
4. **Run now** → screenshot the DAG and the green run. Optional: *Schedule* daily (shows "automated/incremental").

### Step 7 — AI/BI Dashboard (teammate, 45 min)
1. **Dashboards → Create dashboard** → **Data** tab → *Create from SQL* → paste each dataset from
   `sql/dashboard_queries.sql` (named `ds_location_daily`, `ds_discounts`, `ds_risk_servers`, `ds_suspicious_checks`,
   `ds_data_quality`).
2. **Canvas** tab: filters on top (date range, location, channel), a KPI row (Net sales, Discount rate, Void rate,
   Tip rate, Checks), then the charts and tables described under each query.
3. Page 2 = "Data quality" with the `ds_data_quality` table. **Publish** and take screenshots.

### Step 8 — Genie space (teammate, 20 min)
Follow `genie/genie_space_setup.md`. Ask the sample questions and screenshot 2–3 good answers.

### Step 9 — Unity Catalog lineage (2 min, screenshot)
Catalog → `workspace.applebees.gold_employee_features` → **Lineage** tab → *See lineage graph*. It shows
bronze → silver → gold automatically — strong evidence of traceability.

---

## 3b. Key findings — full data (115 days, from the Databricks run)

Use these numbers on the slides (chart number in brackets; PNGs in `charts_final/`).

**Data & trust**
- 2,142,846 checks · 28.6M item lines · 127 stores · $87.3M gross / $84.3M net sales · 3,187 servers.
- 29 data-quality rules, **0 FAIL**. Payments reconcile to the cent on **100%** of checks. Only 0.14% of store-days missing [01].
- Our own key bug was caught by the quality layer: check Ids repeat across days → key = store + date + Id.

**Baseline**
- Avg **$733K/day**; peak **Sun May 10 ($1.4M) — Mother's Day** [02]. Busiest hour: Fri 18:00 [03].
- 78% dine-in, 12% delivery apps, 7% online. Payments: 69% card, 16% cash [04].

**Discounts**
- **$3.0M** discounted (3.5% of gross). **60% is discretionary** (manager comps, service recovery, employee meals) [05].
- #1 discount: generic **"MANAGER" comp — $367K** (21,730 uses), then EMP 50 ($252K), TASTE ($247K) [05].
- 2 outlier stores on discretionary discount rate: **Store 84 and store 174** (>4.1% vs 2.04% median) [06].
- Late night is the riskiest hour: **23:00 → $3.61 discounted per $100 of sales** vs $2.08 overall [07].

**Context bias (Sun Holdings' point)**
- Late shifts give **2.59** per $100 of sales vs **1.87** at lunch; worst cell Wed late 2.81 vs Sat lunch 1.72 (1.6×) [14].
- **Quieter stores discount more**: 2.47% (quietest quartile) vs 1.85% (busiest) [15].
- Of the **145** servers in the raw top 5%, **91 (63%) drop out** after adjusting for store/day/daypart, and 91 hidden ones appear [16].

**Tips, voids, approvals**
- 27% of card checks have no tip; **9.1% tip ≥30%** [08]. **2,756 checks** were ≥50% discounted yet tipped ≥20% of the bill [09].
- **$726K voided** (178K items); top reasons: customer changed mind, wrong item, not received [10].
- **661 self-approved discounts — 71% at one store (store 87: 472, 7.3% of its discounts)**, then store 141 (122) → a store-level control issue, not just individuals [12].
- Discretionary amounts don't follow Benford's Law (MAD 0.045), partly because comps are bounded by menu prices [13].

**Models**
- 2,900 servers with ≥30 checks modeled; 4 behavior segments [17–18].
- Top-ranked audit leads are driven by self-approval (store 87), voids far above expected, and "comp & keep tip" patterns [19–20].
  These are **leads for Check Audit, not proof**.

## 4. Slide outline (≈14 slides)

| # | Slide | Content / chart |
|---|---|---|
| 1 | Title | Team, challenge: *Applebee's AI-Powered Fraud Detection* |
| 2 | Business question | Detect suspicious discount & tip patterns across 127 locations; EDA goal = find signals + data readiness |
| 3 | Data & architecture | Dataset facts (115 days, ~2M checks, nested JSON) + medallion diagram + Job DAG screenshot |
| 4 | Data quality | `dq_results` summary table + top issues & how we handled them (section 1 table) |
| 5 | Business baseline | `02_daily_sales`, `03_dow_hour_heatmap`, `04_sales_mix` |
| 6 | Where discount $ go | `05_discount_pareto` — discretionary share |
| 7 | Location outliers | `06_location_discount_rate`, `07_discount_by_hour` |
| 8 | Tips | `08_tip_distribution`, `09_comp_and_keep_tip` |
| 9 | Voids & approvals | `10_void_reasons`, `12_self_approvals` |
| 10 | Employee behavior | `11_employee_discount_vs_void`, `13_benford_discounts` (with the caveat) |
| 11 | **Context bias** (Sun Holdings' point) | `14_bias_dow_daypart`, `15_bias_store_busyness` → identify the bias; `16_raw_vs_context_adjusted` → how the ranking changes after adjusting |
| 12 | Segments & risk ranking | `17_cluster_profiles`, `20_top_risk_servers` (IDs only) |
| 13 | Databricks AI tools | Dashboard + Genie screenshots |
| 14 | Hypotheses → next steps | Proposed risk KPIs, alerts (Job + SQL alerts), AI agent idea, questions for Sun Holdings |

**Storytelling rule:** every chart slide = *one sentence insight* (the chart subtitle) + *what it means for fraud* +
*what we'll do next*. Judges score "insights supported by evidence, not just descriptive charts".

### Proposed risk KPIs (for slide 13)
- **Context-adjusted** discretionary discount ratio (observed ÷ expected for the store/day/daypart worked)
- Void rate and voids per 100 checks
- % self-approved and % no-manager discounts/voids
- "Comp & tip" checks: ≥50% discounted and tip ≥20% of gross
- Manager concentration: share of a manager's approvals going to one employee
- Composite server risk score (peer z-score + Isolation Forest) → weekly audit list

### Questions for Sun Holdings (shows business maturity)
1. Is our discount-category mapping right (e.g., ROLLOUT, TRAINER, ENTRE CARD, RMH-CC)?
2. Is `Payments.Amount` always tip-inclusive, with `Gratuity` negative?
3. The challenge mentions **Check Audit** data — will it be shared? Any **confirmed fraud cases** to validate models?
4. Mapping of `PrimaryJobID` to role names (server, bartender, manager)?
5. Why do ~6% of discounts have no approving manager (`ManagerId = 0`) — which discounts don't require approval?
6. Are `OpenTime`/`CloseTime` in each location's local time zone?

---

## 5. Team plan for tonight

| When | Ray | Teammate 2 | Teammate 3 |
|---|---|---|---|
| Now | Steps 1–4 (CLI, import, upload test week, start full upload) | Read sections 0–2; build slide template + slides 1–4 text | Read sections 0–2; draft questions & KPIs slides |
| +1 h | Run 01–06 on test week, fix anything | Insert preview charts as placeholders | Build dashboard (Step 7) on test-week tables |
| Upload done | Re-run 01–06 (or the Job) on 115 days; download PNGs | Swap in final charts; write insight sentences | Genie (Step 8), lineage + Job screenshots |
| Final hour | Rehearse together; check every number on slides matches Databricks output |  |  |

---

## 6. Troubleshooting

| Problem | Fix |
|---|---|
| `PATH_NOT_FOUND` on the volume | Run `00_setup` first; check the upload path is `/Volumes/workspace/applebees/raw/facts/brand=rmh/dt=…/checks.json` |
| Want to reload bronze from scratch | `DROP TABLE workspace.applebees.bronze_checks;` and delete the folder `raw/_checkpoints/bronze_checks` in Catalog Explorer, then re-run 01 |
| `ModuleNotFoundError: sklearn` | Add a first cell in 06: `%pip install scikit-learn` and run again |
| Compute stops / "usage limit" message | Free Edition has a daily compute quota. Avoid re-running 01 unnecessarily; resume the next day. |
| `[DIVIDE_BY_ZERO]` or `[CAST_INVALID_INPUT]` | Serverless uses strict ANSI SQL; use `try_divide`, `try_cast` (already used in the notebooks) |
| A chart looks odd | Ask the Databricks Assistant (`Cmd + I`) to explain the cell or the error |

---

## 7. Assumptions (traceability)
1. Discount categories are rule-based from names (see `00_setup.py`); `OTHER` share is measured in `dq_results`.
2. A check is identified by store + business date + check Id (Ids repeat daily).
   The **server** of a check = employee on the first payment (fallback: employee on the first item).
3. Times are the restaurant's local wall-clock time (no time zone in the data).
4. Employees with fewer than 30 checks are excluded from modeling (too noisy).
5. "Discretionary" (risky) discounts = MANAGER_COMP + SERVICE_RECOVERY + EMPLOYEE_MEAL.
6. Model outputs are **audit leads, not accusations**; validation needs Check Audit data or confirmed cases.
7. **Context bias:** each check's expected discount/void comes from its cell = location × day of week × daypart
   (LUNCH 5–14h, AFTERNOON 15–16h, DINNER 17–20h, LATE 21–4h). Server O/E = observed ÷ expected, shrunk toward 1.0
   for small samples. Models use O/E, so busy-shift servers aren't penalized for their schedule.
