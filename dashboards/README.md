# Dashboards

AI/BI dashboard material. Phase 1 dataset queries: `legacy/phase1_eda/dashboard_queries_phase1.sql`.
Next step: a dashboard on the two decision tables (`gold_audit_queue`, `mv_store_control_scorecard`), exported here as
`.lvdash.json` so it is versioned and deployable with the bundle.

## Hometown Pulse (Dec 2026)

`hometown_pulse.lvdash.json` is the current AI/BI dashboard, 4 pages: **Diagnosis** (where the money goes beyond
fraud) → **This week** (the plan that fits the team's hours) → **Where and who** (stores and the servers to review)
→ **The proof** (the exact checks and how each method was tested). Import it in Databricks: Dashboards → Create →
Import dashboard from file, then pick your SQL warehouse. `LAYOUT.md` describes the earlier 6-page version.
