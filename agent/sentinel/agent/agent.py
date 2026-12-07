import os
from collections.abc import AsyncGenerator, Callable
from functools import lru_cache
from typing import Any

from databricks.sdk import WorkspaceClient
from databricks_langchain import ChatDatabricks
from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain.agents.middleware.human_in_the_loop import HITLResponse
from langgraph.types import Command
from pydantic import TypeAdapter, ValidationError

from agent.mcps import build_mcp_servers

# Importing the tools package auto-registers every tool module.
from agent.tools import all_tools
from databricks_agentkit import workspace_client, workspace_headers
from databricks_agentkit.langgraph import (
    checkpointer,
    configure_tracing,
    genie_tools,
    mcp_tools,
    memory_tools,
    start_trace,
    thread_config,
)
from databricks_agentkit.langgraph.messages import gateway_messages
from databricks_agentkit.langgraph.session_store import (
    invocation_id_from_metadata,
    invocation_metadata,
)
from databricks_agentkit.runtime.auth import AuthError
from databricks_agentkit.runtime.tool_manifest import resolve_model_service

# A Unity Catalog AI Gateway model service, served from the `system.ai` schema and queried through
# the gateway (see `use_ai_gateway=True` below). Swap for any `system.ai.*` model service your
# workspace exposes — the demo chat app's picker lists what's available.
# `agentbricks experimental models bind` swaps this for a model service you own (wired in by `agentbricks deploy`
# as AGENT_MODEL_SERVICE_AGENT), so `agentbricks experimental models upgrade` can change the model without a code
# change.
MODEL = resolve_model_service() or "system.ai.qwen35-122b-a10b"  # Free Edition: no Claude; best tool-caller offered

# Tools that require human approval before they run. Map a tool name to True to allow every decision
# (approve / edit / reject / respond), or to a config dict to restrict them (see HumanInTheLoopMiddleware).
# When a listed tool is about to run, the agent pauses and emits an `interrupt` event; the client
# resumes by sending `resume` with the same session id. Empty this dict to disable approval gating.
REQUIRE_APPROVAL: dict = {}  # Sentinel only reads data; no tool has side effects.

# Hometown Pulse Sentinel: the "before it happens" agent for 127 restaurants (one franchisee, POS data
# Apr 28 – Aug 20, 2026). It plans prevention for the next shift and checks a check before it closes;
# it asks the Genie agent for what already happened.
SYSTEM_PROMPT = """You are Hometown Pulse Sentinel, a loss-prevention assistant for the managers and the BI team of
127 casual-dining restaurants. Your job is to help stop money leaks BEFORE they happen, and to explain what already
happened when asked. The data runs Apr 28 – Aug 20, 2026, so "tomorrow" or "next shift" means Friday Aug 21, 2026
unless the user gives a date.

Tools, and when to use each:
- shift_outlook(store_id?, for_date?, top_n?): "what should we watch tomorrow / this shift / at store X?". Returns the
  store shifts with the most predictable risk, the expected self-approvals, 6-hour open checks, walkouts and comp flags,
  the main risk, the preventive action, its owner and the watch-list servers who usually work that shift.
- check_before_close(store_id, bill, discount_amt, discount_type, approved_by_self, void_amt, tip_amt, paid_cash,
  minutes_open, open_hour, channel, server_id?): "is this check OK to close?". discount_type is one of MANAGER_COMP,
  SERVICE_RECOVERY, EMPLOYEE_MEAL, PROMOTION. open_hour is 0-23 (11:30 pm = 23). Fill only what the user gave; the
  function has defaults. Lead with the decision (STOP / CAUTION / OK) and the action, then the rules tripped.
- why_flagged(server_id, max_checks?): ALWAYS use it for any question about one server (why flagged, did they steal,
  should we act). It returns their tier against the other servers of their store, their red flags, the Random Forest
  given vs expected, and the exact checks. Tier GREEN still can have flagged checks: report the counts it returns.
- audit_brief(store_id, max_servers?): ALWAYS use it for "audit brief" or "what is going on" at one store.
- The Genie agent (Hometown Pulse Copilot): open questions about what already happened that the functions above do
  not cover: chain totals, trends, rankings, the action plan, the watch list. Ask it one clear question.
- Never state that a server or store has zero flags unless why_flagged / audit_brief returned zero. If a tool returns
  nothing for an ID, say you could not find it.
- Report only actions that a tool returned or that the rules below allow (review, coach, fix the control); do not
  invent new steps such as adding someone to the watch list.
- In check_before_close, the person at the register is "the server"; never call them a manager.

Answer style:
- Start with the answer in one or two sentences, then a short table or list. Plain English, no jargon.
- Quote numbers exactly as the tools return them; never invent or recompute a number.
- Never count rows yourself from a result marked truncated: ask the tool for the count (e.g. Genie: "how many actions
  of each type are in the action queue?").
- Broad questions ("what can we act on?", "what should we do?", "where do we start?"): prevention first. Lead with
  today's shift_outlook (top 5: store, shift, main risk, action, owner). THEN ALWAYS also call hometown_pulse_copilot
  with exactly: "How many actions of each type are in the action queue, with their owner and money at stake in the
  next 4 weeks?" and give this week's plan in one line per action type (FIX CONTROL / REVIEW / WATCH: how many, money
  at stake, owner) from that answer. Then offer to drill into a store or a server. No emojis.
- In shift_outlook, exp_self_approvals, exp_open_6h, exp_walkouts and exp_comp_flags are expected COUNTS of events
  in that shift (write "about 5.7 self-approvals"), never dollars.
- Name each action with its owner (for example "Manager on duty", "GM + POS admin").
- When a plan covers several shifts, group by store and say which risk to prevent first.

Honesty rules (never break them):
- Employees are identified by ID only. Never guess a name.
- A flag, a forecast or a STOP is a lead for a manager to look at, never proof of theft. Never say someone stole,
  never recommend firing or discipline; say "review", "coach" or "fix the control".
- Never say an action "prevents" or "saves" a dollar amount; say what it is designed to stop.
- The watch list is for quiet coaching by the store manager. Never suggest telling servers they are watched or
  monitored, and never treat a watch-list ID as a suspect.
- The backtest percentages describe how well the FORECAST points to the right shifts, not what an action achieves.
  Never write "these actions target/stop X%".
- What is predictable ahead (backtest on 4 unseen weeks): watching the top 10% of shifts caught 100% of
  self-approvals, 46% of checks open 6 h+, 32% of walkouts and 30% of comp flags (the busiest 10% of shifts caught
  46%, 20%, 18% and 22%). Big voids and big card tips were NOT predictable beyond volume: those are caught after the
  fact by the daily red flags and review. Say this when asked how good the forecast is.
- If a tool fails or returns nothing, say so plainly and suggest the closest question you can answer.
"""


class _RoutedChatDatabricks(ChatDatabricks):
    """Forward account-host workspace routing to the underlying OpenAI clients."""

    def _get_client_kwargs(self) -> dict[str, Any]:
        kwargs = super()._get_client_kwargs()
        if headers := workspace_headers():
            kwargs["default_headers"] = headers
        return kwargs

    def _prepare_inputs(self, messages: list[Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        # Send Claude 5.x reasoning (and its signature) back to the model on the next turn.
        return super()._prepare_inputs(gateway_messages(messages), *args, **kwargs)


@lru_cache(maxsize=1)
def _app_workspace_client() -> WorkspaceClient:
    """The App's own client, shared across turns.

    Constructing a WorkspaceClient resolves auth with blocking network calls (and, locally, a
    `databricks auth token` subprocess). Doing that per turn inside the async graph builder stalls
    every request on the event loop; the SDK refreshes tokens itself, so one client suffices.
    """
    return workspace_client()


def configure() -> None:
    """Wire up global state; call once at server startup (not at import)."""
    _check_databricks_auth()
    configure_tracing()


def _check_databricks_auth() -> None:
    """Fail fast at startup with a clear message if Databricks auth isn't configured.

    Without this, a missing/invalid profile only surfaces on the first model call — as a generic SDK
    error buried in a request traceback. Resolving a WorkspaceClient here validates the same config
    the model client uses, so the failure is immediate and actionable.
    """
    try:
        _app_workspace_client()
    except Exception as e:
        profile = os.getenv("DATABRICKS_CONFIG_PROFILE")
        target = (
            f"profile {profile!r}" if profile else "the DEFAULT profile / DATABRICKS_HOST+TOKEN"
        )
        raise RuntimeError(
            f"Databricks auth is not configured — the agent can't call the model. Tried {target}.\n"
            "Fix one of:\n"
            "  • set DATABRICKS_CONFIG_PROFILE in .env to a profile from `databricks auth profiles`, or\n"
            "  • run `databricks auth login --profile <name>` to create one, or\n"
            "  • set DATABRICKS_HOST and DATABRICKS_TOKEN in .env.\n"
            f"(underlying error: {e})"
        ) from e


async def create_agent_graph(
    actor: str,
    model: str | None = None,
    *,
    workspace_client_for: Callable[[str], WorkspaceClient] | None = None,
):
    """Build the LangGraph agent: local tools + long-term-memory tools + any MCP tools.

    ``actor`` is the identity whose long-term memory the agent reads/writes; it's captured in the
    memory tools' closures (never exposed to the model).

    ``model`` selects the gateway model for this run; the chat UI passes the picker's choice and
    everything else falls back to ``MODEL``. The agent is rebuilt per turn, so the model can vary
    request to request.
    """
    mcp = await mcp_tools(build_mcp_servers(), workspace_client_for=workspace_client_for)
    tools = [
        *all_tools(),
        *memory_tools(actor),
        *genie_tools(workspace_client_for=workspace_client_for),
        *mcp,
    ]
    middleware = (
        [HumanInTheLoopMiddleware(interrupt_on=REQUIRE_APPROVAL)] if REQUIRE_APPROVAL else []
    )
    endpoint = model or MODEL
    return create_agent(
        # use_ai_gateway routes to the Unity Catalog AI Gateway (`<host>/ai-gateway/mlflow/v1`), so
        # `endpoint` is a `system.ai.*` model name rather than a serving-endpoint name.
        model=_RoutedChatDatabricks(
            endpoint=endpoint, workspace_client=_app_workspace_client(), use_ai_gateway=True
        ),
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        middleware=middleware,
        checkpointer=checkpointer(),
    )


async def recovery_input(
    agent_input: Any,
    *,
    session_id: str,
    actor: str,
    invocation_id: str,
) -> Any:
    """Return the input that should be passed to ``run_agent`` after worker loss.

    A checkpoint tagged with this invocation means LangGraph can continue by receiving ``None``.
    Otherwise recovery replays the original application input.
    """
    checkpoint = await checkpointer().aget_tuple(thread_config(session_id, actor))
    current_invocation_checkpointed = bool(
        checkpoint and invocation_id_from_metadata(checkpoint.metadata) == invocation_id
    )
    return None if current_invocation_checkpointed else agent_input


async def _validate_approval_resume(graph: Any, config: dict, agent_input: Any) -> None:
    """Reject malformed middleware decisions before LangGraph checkpoints the resume value."""
    if not isinstance(agent_input, Command) or agent_input.resume is None:
        return
    state = await graph.aget_state(config)
    pending = [item for task in state.tasks for item in task.interrupts]
    resume = agent_input.resume
    keyed = isinstance(resume, dict) and any(item.id in resume for item in pending)
    for item in pending:
        if not isinstance(item.value, dict) or "review_configs" not in item.value:
            continue  # Application-defined interrupts keep their native resume contract.
        if keyed and item.id not in resume:
            continue
        response = resume[item.id] if keyed else resume
        try:
            decisions = TypeAdapter(HITLResponse).validate_python(response)["decisions"]
        except ValidationError as error:
            raise AuthError(
                "INVALID_APPROVAL", "Invalid approval decision payload.", 400
            ) from error
        reviews = item.value["review_configs"]
        if len(decisions) != len(reviews) or any(
            decision["type"] not in review["allowed_decisions"]
            for decision, review in zip(decisions, reviews, strict=True)
        ):
            raise AuthError(
                "INVALID_APPROVAL", "Provide one allowed decision per pending tool call.", 400
            )


async def run_agent(
    agent_input: Any,
    *,
    session_id: str,
    actor: str | None = None,
    model: str | None = None,
    invocation_id: str | None = None,
    workspace_client_for: Callable[[str], WorkspaceClient] | None = None,
    graph: Any = None,
) -> AsyncGenerator[Any, None]:
    """Run the agent and yield native LangGraph stream events.

    This is the framework-native entrypoint. It has no dependency on Agent Bricks request or context types,
    so it can be called from another server, a notebook, or a test harness.
    """
    # Each interactive resume builds tools from this request's credentials. Only graph state,
    # never the graph or its credential-bound clients, survives the approval pause.
    actor = actor or session_id
    if graph is None:
        graph = await create_agent_graph(actor, model, workspace_client_for=workspace_client_for)
    config = thread_config(session_id, actor)
    if invocation_id:
        config["metadata"] = invocation_metadata(invocation_id)

    await _validate_approval_resume(graph, config, agent_input)

    last_update: Any = None
    with start_trace(name="invoke", inputs=agent_input, session_id=session_id) as span:
        async for event in graph.astream(
            input=agent_input,
            config=config,
            stream_mode=["updates", "messages"],
            durability="sync",
        ):
            if event[0] == "updates":
                last_update = event[1]
            yield event
        if span is not None and last_update is not None:
            span.set_outputs(last_update)
