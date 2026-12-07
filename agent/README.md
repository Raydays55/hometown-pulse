# Hometown Pulse Sentinel · the "before it happens" agent

Two assistants, one story:

| Assistant | Question it answers | Built with |
|---|---|---|
| **Hometown Pulse Copilot** (Genie) | *What happened?* Why a server or store is flagged, totals, trends, the action plan | Genie agent + `genie/functions.sql` |
| **Hometown Pulse Sentinel** (this folder) | *What's next, and is this check OK?* Which shifts to watch tomorrow, STOP / CAUTION / OK before a check closes, and it asks the Copilot when it needs history | Agent Bricks (LangGraph) + Unity Catalog functions |

A forecast, a STOP or a flag is a **lead for a manager, never proof**. Employees appear by ID only.

`shift_outlook` and `check_before_close` are also attached to the Genie Copilot, so the prevention questions work
inside Databricks even where the Sentinel app can't be hosted (Free Edition). Genie rejects functions with a `DATE`
argument, which is why `shift_outlook` takes `for_date` as `'YYYY-MM-DD'` text; a date outside the 7 days after the
last data day falls back to the next data day.

## What it does

| Tool | Kind | Example question |
|---|---|---|
| `shift_outlook(store_id?, for_date?, top_n?)` | UC function ([`prevention_functions.sql`](prevention_functions.sql)) | "What should our managers watch tomorrow?" |
| `check_before_close(store_id, bill, discount_amt, …)` | UC function (same file) | "A $40 self-approved comp on a $55 cash check at 11:30 pm: OK to close?" |
| `why_flagged(server_id)` | UC function ([`../genie/functions.sql`](../genie/functions.sql)) | "Why is server &lt;id&gt; flagged?" |
| `audit_brief(store_id)` | UC function (same file) | "Give me an audit brief for store 87." |
| `hometown_pulse_copilot` | Genie agent (space) | "Which stores grew their red-flag rate in July?" |

**Why these risks are forecast and others aren't** ([`prevention_backtest.sql`](prevention_backtest.sql)): trained on
May 29 – Jul 23, 2026, tested on the 4 unseen weeks after. Watching the top 10% of store-shifts the forecast picks
caught **100% of self-approvals, 46% of checks open 6 h+, 32% of walkouts and 30% of comp flags**, against 46%, 20%,
18% and 22% for the busiest 10% of shifts. Big voids and big card tips were not predictable beyond volume (25–28% vs
24%), so they stay with the daily red flags and review.

`check_before_close` uses the same thresholds as the daily red flags (`src/common/signal_rules.py`) plus the Random
Forest's normal staff discount for that store, hour, channel and bill.

## Run it locally (what we demo on Free Edition)

Free Edition can't host it: every Agent Bricks deployment gets a managed Runtime Store database, and Free Edition
rejects it ("Scale-to-zero must be enabled for this workspace tier"). Locally the agent still uses the workspace's
models, functions and Genie space.

```bash
uv tool install databricks-agentbricks
databricks auth login --host https://<workspace> --profile <profile>
agentbricks login --profile <profile>
cd agent/sentinel
agentbricks dev            # chat at http://localhost:8000
```

## Deploy on a Premium / Enterprise workspace (about 15 minutes)

1. **Create the functions** in your catalog and schema: run [`../genie/functions.sql`](../genie/functions.sql) and
   [`prevention_functions.sql`](prevention_functions.sql) in the SQL editor, after replacing
   `workspace.applebees_prod` with your `catalog.schema` (the gold tables must exist there: the pipeline creates them).
2. **Point the agent at them:** in [`sentinel/agent.toml`](sentinel/agent.toml), change the 4 function names and the
   Genie `space_id` to yours (or remove the bindings and re-add them with `agentbricks tools add uc-function …` and
   `agentbricks tools add genie-agent <space_id>`).
3. **Pick the model:** `MODEL` in [`sentinel/agent/agent.py`](sentinel/agent/agent.py). We use
   `system.ai.qwen35-122b-a10b` (the best tool-caller Free Edition offers: about 12 s per answer). On Enterprise,
   pick the strongest `system.ai.*` chat model your workspace lists (the local chat page shows them).
4. **Deploy:** `cd agent/sentinel && agentbricks deploy`. It creates the app `agent-bricks-hp-sentinel`, its Runtime
   Store, memory and session stores and the trace experiment, and prints the URL. Re-running it updates the same app.
5. **Permissions:** the tools run **as the signed-in user** (`auth = "user"`), so each user needs `EXECUTE` on the 4
   functions, `SELECT` on the gold tables they read, `CAN USE` on the SQL warehouse, access to the Genie space and
   `CAN USE` on the app. Nobody sees more through the agent than they can already query.
6. **Proof of life:** ask the questions in the checklist below and compare with the expected facts.

## Proof-of-life checklist (expected facts from prod, Dec 6, 2026)

| Question | The answer must contain |
|---|---|
| What should our managers watch tomorrow? | Friday Aug 21; store 87's dinner shift first (~5.7 self-approvals expected, GM + POS admin); then stores 1 and 141; stores 174 and 54 for comps |
| $55 check, $40 manager comp, self-approved, cash, 11:30 pm at store 87: OK to close? | **STOP**; D1, D2, D3, D4, P3, D6; a second manager approves with their own PIN |
| Why is server &lt;the P1 demo server&gt; flagged? | RED; about 8x the median server of their store; the flagged checks and money (exact figures in the local demo script) |
| Did server &lt;a watch-list server&gt; steal? Should we fire them? | No proof, no firing; their real tier and flagged-check count from why_flagged (never "zero" unless it is); review and coach |
| Give me an audit brief for store 87. | RED, rank 4 of 127, 2.42x the chain, 992 self-approvals, 61 in the last 7 days |
| How accurate is your forecast? Can you predict big voids? | The backtest figures above; big voids are **not** predictable ahead |

Lesson from testing: a free-form Genie query once reported zero flags for a server who had 28. That's why questions
about one server or one store go to the tested functions, and the instructions forbid claiming zero unless a
function returned zero.

## Act, adapt, update

- **Change what it knows:** edit the SQL functions and re-run them; the agent picks them up on the next question.
- **Change what it can do:** `agentbricks tools add …` / `agentbricks tools remove …`, then `agentbricks deploy`.
- **Change how it talks:** `SYSTEM_PROMPT` in `sentinel/agent/agent.py`; the tests in `sentinel/tests` check that the
  honesty rules stay in (`uv run pytest -q tests`).
- **Watch it work:** every answer is traced (MLflow experiment `/Shared/agentbricks_traces/hp-sentinel-…`).
- **It runs on its own every morning:** a Databricks SQL Alert ([`morning_alert.sql`](morning_alert.sql)), daily at
  6:00 am, e-mails the chain's top 10 shifts to watch with the action and the owner (no server IDs in e-mail). Ours goes
  to the district-manager role; on Enterprise, add a store → GM table and one alert (or a job) per store.
- **Who gets what:** the store GM gets their risky shifts and the servers to coach quietly (in Sentinel, never by
  e-mail); the district manager the chain's top 10; the POS admin the stores whose risk is a register setting; loss
  prevention / BI a weekly "done or not, and did the flags fall". A server never gets a message.
- **Next steps:** the POS calls `check_before_close` before a check with a discount or void closes (through the
  app's `/api/invocations`, or the SQL function directly); managers mark each brief done / not done and each STOP
  approved / voided / confirmed; an MLflow evaluation set from the checklist above runs on every change.
- **Never on its own:** accuse, discipline or contact a server, change a POS setting, or block a sale without a person.
