# Job runbook — `applebees_daily_orchestration`

```
refresh_pipeline ──► dq_gate ──┬──► audit_queue ───────┬──► publish_views
                               ├──► expected_discount ─┘
                               └──► eda_charts
```

| Task | Type | Depends on | Retries | Timeout | Fails when… |
|---|---|---|---|---|---|
| `refresh_pipeline` | pipeline task (incremental) | — | 1 (after 5 min) | 90 min | an expectation with `FAIL UPDATE` is violated (duplicate check keys, no data) or the code errors |
| `dq_gate` | notebook `10_dq_report` | refresh_pipeline | 2 (after 1 min) | 30 min | any **CRITICAL** table-level rule fails |
| `audit_queue` | notebook `20_audit_queue` | dq_gate | 2 | 30 min | scoring or writing the decision tables fails |
| `expected_discount` | notebook `40_expected_discount` (Random Forest, SHAP, MLflow) | dq_gate | 1 | 60 min | training, scoring or writing the `gold_rf_*` tables fails (SHAP or MLflow problems are logged, not fatal) |
| `publish_views` | notebook `50_publish_views` | audit_queue, expected_discount | 1 | 15 min | the `gold_review_priority` view cannot be created |
| `eda_charts` | notebook `30_eda_charts` | dq_gate | 1 | 30 min | a chart fails (non-critical; does not block the audit queue) |

## Triggering
- **Production:** a **file-arrival trigger** watches `/Volumes/workspace/applebees/raw/facts/`.
  - A new daily file starts a run. It waits 10 minutes after the last change, so a batch upload finishes first.
  - It runs at most once per hour.
  - If daily files stop arriving, switch to a cron schedule (e.g., `0 0 6 * * ?`, America/Chicago) in the job YAML.
- **Development:** triggers are paused automatically. Run manually with `databricks bundle run daily_orchestration_job -t dev`.
- **Queueing:** `max_concurrent_runs: 1` + queueing. A new trigger waits for the running job instead of overlapping it.

## When something fails
1. **Read the failure email** (sent to the job owner) or open Jobs & Pipelines → the run → the red task.
2. **Fix the cause:**
   - **`refresh_pipeline` failed:** open the pipeline → *Data quality* tab / event log.
     - A `FAIL UPDATE` expectation means the source data broke a critical rule. Do not force the run; investigate the files.
     - A code error: fix it in Git, open a PR, merge, then `bundle deploy`.
   - **`dq_gate` failed:** the error message lists the failed CRITICAL rules. Query `dq_results` for the run to see values.
   - **`audit_queue` or `eda_charts` failed:** usually a transient compute issue. The automatic retries normally recover it.
3. **Re-run only what failed:** use **Repair run** in the run page. Successful tasks are not executed again.

## Why re-runs are safe (idempotency)
- **Streaming tables:** the pipeline checkpoint records which files were already ingested. Re-running never ingests a file twice.
- **Materialized views:** they are recomputed from silver, so the result is the same on every run.
- **Notebook outputs:** `CREATE OR REPLACE` / overwrite, except the `*_history` and `dq_*` tables, which append one snapshot per run by design.

## Known incident (Oct 27): out of memory in bronze
- **Symptom:** `refresh_pipeline` failed twice; the event log showed `SparkOutOfMemoryError: Photon failed to reserve 768 MiB … SimdJsonReader`.
- **Cause:** each source file is one 60–170 MB JSON document, and the first full load parsed many files per micro-batch.
- **Fix:** set `cloudFiles.maxFilesPerTrigger` from the bundle variable `max_files_per_trigger` (default 1).
  It was tested first in dev on the 3 largest files, then the job was re-run.
- **Lesson learned:** the first re-run failed again. Structured Streaming writes each micro-batch's plan (its list of
  files) to the checkpoint **before** processing it, and replays exactly that batch after a failure. The new limit only
  applies to new batches, so the oversized batch kept being replayed.
- **Recovery:** a **full refresh** of the pipeline reset the checkpoint (only 1 day had been ingested), and ingestion
  then ran in 1-file batches.
- **Rule:** after changing how a streaming source plans its batches, run a full refresh (or start a new checkpoint).

## Backfill / reprocessing
- **New historical files:** copy them into the volume (same folder layout). The next run picks them up incrementally.
- **Logic change in bronze/silver that must apply to old data:** run a **full refresh** of the pipeline (pipeline page →
  *Full refresh all*, or `databricks bundle run applebees_pipeline -t prod --full-refresh-all`). It re-reads all files,
  so expect about 20–30 minutes and a large share of the Free Edition daily compute quota.

## Monitoring
- **Duration:** an alert fires if a run takes more than 60 minutes.
- **Expectation metrics:** stored per run in `dq_expectation_results`, and visible in the pipeline UI.
- **Table-level rule history:** stored in `dq_results`.
