# Databricks notebook source
# MAGIC %md
# MAGIC # 50 · Publish views — the review list and the action queue
# MAGIC
# MAGIC Runs after the audit queue (Phase 2 method), the Random Forest and the watch list. Creates or refreshes the **views** the
# MAGIC dashboard and the Genie Agent read. A view always reads the latest tables, so this task only (re)defines it.
# MAGIC
# MAGIC - `gold_review_priority`: one row per server; which of the 3 different methods (red flags, audit queue,
# MAGIC   Random Forest) flag them; priority P1 = all three agree. Definition: `src/common/review_priority.py` (tested).
# MAGIC - `gold_action_queue`: one row per action: REVIEW a server (P1/P2), FIX CONTROL in a store (control scorecard
# MAGIC   RED), WATCH a server (watch list, not already in review), with owner, why and dollars.
# MAGIC   Definition: `src/common/action_queue.py` (tested).
# MAGIC
# MAGIC ⚠️ **Leads, not proof.** Agreement is a reason to review the checks first, never evidence of fraud.

# COMMAND ----------

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "applebees_prod")
dbutils.widgets.text("src_path", "")
CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
SRC_PATH = dbutils.widgets.get("src_path")

import os
import sys

sys.path.append(SRC_PATH or os.path.abspath(".."))   # src/ folder: makes `common` importable
from common.action_queue import VIEW_NAME as QUEUE_VIEW, action_queue_view_sql  # noqa: E402
from common.review_priority import VIEW_NAME, review_priority_view_sql  # noqa: E402

PREFIX = f"{CATALOG}.{SCHEMA}."

# COMMAND ----------

spark.sql(review_priority_view_sql(PREFIX))
summary = spark.sql(f"""SELECT priority, count(*) AS servers, round(sum(money_questioned_flagged)) AS money_flagged
                        FROM {PREFIX}{VIEW_NAME} GROUP BY priority ORDER BY priority""")
display(summary)

# COMMAND ----------

spark.sql(action_queue_view_sql(PREFIX))
display(spark.sql(f"""SELECT action_type, owner, count(*) AS actions, round(sum(dollars)) AS dollars
                     FROM {PREFIX}{QUEUE_VIEW} GROUP BY action_type, owner ORDER BY min(action_order)"""))
