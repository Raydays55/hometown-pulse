# Phase 2 presentation plan — "From raw POS files to decisions"

Follows Sun Holdings' recommended structure:
objective → source & architecture → transformations → data quality → final analysis → conclusion.
Target: about 12 slides, 10–12 minutes, plus a 2-minute live demo if allowed.
**Rule: every slide title is the message.**

| # | Slide (title = message) | Show | Rubric criterion |
|---|---|---|---|
| 1 | **Turning 2.1M POS checks into two decisions the BI team can act on** | Team, challenge | — |
| 2 | **Objective: who to audit, and which stores need better controls** | The 2 decision tables + their users (BI team → audit / store managers) | Analysis & business value |
| 3 | **One bundle in GitHub deploys the whole pipeline** | Repo tree (template + our additions) and the dev/prod targets | GitHub repository & documentation |
| 4 | **Architecture: bronze → silver → gold, declarative and incremental** | Pipeline graph screenshot (Lakeflow UI) + the architecture diagram | Job & pipeline design |
| 5 | **The job: event-driven, guarded by a quality gate, safe to re-run** | Job DAG screenshot · trigger · retries · failure email · gate · Repair run (real example from tonight) | Job & pipeline design |
| 6 | **Key transformations, and why each is needed** | Table from `docs/architecture.md` (check key, tip sign, unified discounts, $0 lines, fair comparison) | Transformations & table value |
| 7 | **Streaming tables, materialized views, liquid clustering, expectations: where and why** | Table from `docs/architecture.md` "best practices" | Streaming / MV / clustering / expectations |
| 8 | **Quality is enforced at 3 levels, and it caught real issues** | Row expectations (counts) → table scorecard (FAIL UPDATE on duplicates) → job gate (CRITICAL stops the job); findings table | Data quality |
| 9 | **Fair comparison: context explains most "top discounters"** | Charts 14 + 16 (bias identified → ranking change) | Analysis |
| 10 | **Decision table #2: the store control scorecard** | Top 5 RED stores with plain-English issues | Business value |
| 11 | **Decision table #1: the audit queue with evidence** | Top 5 queue rows (IDs only) + one evidence example | Business value |
| 12 | **Value and next steps** | Value of each table, then: alerts on the scorecard → Random Forest expected-behavior model → AI copilot for the BI team | Conclusion |

## Live demo (optional, 2 min)
1. GitHub repo → `src/transformations/gold/mv_store_control_scorecard.sql` (logic is readable SQL).
2. Databricks → pipeline graph → click `st_discounts` → Data quality tab (expectation metrics).
3. Job → last run → the Repair run that fixed `eda_charts`.
4. SQL editor:
   ```sql
   SELECT priority_rank, location_name, top_issues
   FROM workspace.applebees_prod.mv_store_control_scorecard
   ORDER BY priority_rank
   LIMIT 5;
   ```

## Likely questions (prepare answers)
| Question | Answer |
|---|---|
| Why streaming tables for bronze/silver? | Daily files are append-only; each run reads only new files, exactly once |
| Why materialized views for gold? | Aggregates/joins must reflect all data; the pipeline keeps them consistent |
| Why these clustering keys? | Most queries filter by date range and store; liquid clustering skips irrelevant files without fixed partitions |
| What happens if bad data arrives? | Critical row rules drop rows into quarantine, duplicate keys fail the update, and the job gate stops before the audit queue |
| How do you re-run after a failure? | Repair run re-executes only failed tasks; all tasks are idempotent |
| Is the audit queue accusing people? | No: ranked leads with reasons and evidence, to confirm with a check audit; IDs only |
| How is it fair to busy shifts? | Each server and store is compared with what's expected for the same store/weekday/daypart |
| Can it work for Taco Bueno? | The brand and paths are configuration; the rules live in one module; another brand is a new target or variable set |
