---
doc_id: architecture.tool-budget
title: "Tool Budget Architecture"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of the per-session tool budget — accounting, LRU eviction, executor model."
machine_summary: "ContextBudgetManager tracks per-session ToolDefinition load, evicts LRU when sum(token_cost) > budget. Per-session state in OrderedDict + Redis (tool_lru_key) with 2-hour TTL. ToolExecutor + ToolRegistry + TokenTracker round out the subsystem (NEURA-293)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- tools
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  - architecture.agent-backends
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.tools-and-skills
  - architecture.mcp-transport
recommended_next_docs:
- encyclopedia.tools-and-skills
- architecture.agent-backends
disclosure_group: reference
source_paths:
  md: docs/architecture/tool-budget.md
  html: docs/architecture/tool-budget.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content during Phase 2 PR3 of the docs overhaul (project 012).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
order: 8
summary: "Architecture of the per-session/per-flow tool budget — accounting, enforcement, observability."
---

# Tool Budget Architecture

> **Companion HTML:** [tool-budget.html](tool-budget.html)

Per NEURA-293, agent context windows are finite — naïvely attaching every
MCP tool to every chat turn pushes the system prompt past the model's
limit. `ContextBudgetManager` tracks the tool-definitions loaded into
each session and evicts least-recently-used tools when adding a new one
would push past the per-session budget (default 8192 tokens).

## Components

| Component | Source | Purpose |
|---|---|---|
| `ContextBudgetManager` | [`tools/budget.py`][budget] | Per-session LRU manager; `acquire(session_id, tool, cost) -> evicted` returns the tools evicted to fit. |
| `_SessionBudget` | [`tools/budget.py`][budget] | Per-session struct: `tools: OrderedDict[name, ToolDefinition]`, `budget: int`. |
| `TokenTracker` | [`tools/token_tracker.py`][tracker] | Estimates tokens for a `ToolDefinition` (name + description + JSON schema). |
| `ToolDefinition` | [`agents/schema.py`][schema] | The shared dataclass: `name`, `description`, `input_schema`, `output_schema`, `source` (MCP or built-in). |
| `ToolRegistry` | [`tools/registry.py`][registry] | Process-wide registry of built-in + MCP-discovered tool definitions. |
| `ToolExecutor` | [`tools/executor.py`][executor] | Runs a tool call — dispatches to MCP transport or built-in handler; surfaces structured errors. |
| `ToolOrchestrator` | [`tools/orchestrator.py`][orchestrator] | Higher-level: feeds tool results back to the agent, handles multi-step plans. |
| `ToolGate` | [`tools/gate.py`][gate] | Permission gate — refuses tools the current agent is not authorized for (e.g. shared-token MCP write tools). |
| `meta_tools` | [`tools/meta_tools.py`][meta] | The `load_tool` / `unload_tool` meta-tools agents call to manage their own budget. |
| `redis_keys.tool_lru_key` | [`redis_keys.py`][rk] | Redis namespace for per-session LRU persistence: `neura:tools:lru:{session_id}`. |

## Data flow

```
ChatAgent.run (session_id from conversation_id)
  │
  ▼
ContextBudgetManager.warm(session_id)
  │  reads tool_lru_key from Redis (or empty)
  │  rehydrates _SessionBudget OrderedDict
  ▼
PromptAssembler.compose_tools(needed_tools)
  │
  ▼  for each tool to attach:
ContextBudgetManager.acquire(session_id, tool, cost=TokenTracker.estimate(tool))
  │   if budget remaining < cost:
  │     while remaining < cost and tools non-empty:
  │        evict oldest (popitem(last=False))
  │        emit "tool.evicted" log
  │   add tool to OrderedDict (move_to_end on hit)
  │   write to Redis with 2-hour TTL
  ▼
Agent call with attached tools
  │
  ▼  on tool-call result:
ContextBudgetManager.touch(session_id, tool_name)
  │  move_to_end → most-recent
  │
  ▼
(end of turn)
  │
  ▼
Persist OrderedDict to Redis (TTL refresh)
```

## Lifecycle

1. **Session warm** — `ContextBudgetManager.warm(session_id)` loads the
   prior LRU state from Redis. Fresh sessions start empty.
2. **Attach** — Each tool the agent needs goes through `acquire`. If
   over-budget, oldest tools are evicted (LIFO from the front).
3. **Use** — When a tool returns a result, `touch(session_id, name)`
   updates recency.
4. **Persist** — At turn end (and periodically), the OrderedDict is
   serialized to Redis with a 2-hour TTL. A new turn within the TTL
   warms straight back into the previous state.
5. **Expire** — After 2h of inactivity the Redis key falls out; next
   warm finds an empty state. Persisted assistant + user messages still
   exist; only the *attached-tool* memory is short-lived.

## Failure modes

- **No Redis available.** `ContextBudgetManager(redis=None)` works
  in-memory only. Multi-process deployments lose LRU continuity across
  workers; mitigated in production by sticky sessions or simply by
  having one worker handle a conversation.
- **Token estimation wrong → over-budget.** `TokenTracker.estimate`
  uses character-based heuristics; small drift accumulates. The model
  still rejects oversized prompts. Mitigation: 10% headroom in the
  default 8192 budget.
- **Eviction of an in-progress tool.** Two concurrent tool calls share
  the OrderedDict; evicting one mid-call leaves a stale name reference.
  The executor catches `unknown_tool` and re-attaches via `meta_tools`.
- **Per-session contention.** Two parallel chat turns in the same
  conversation could race on the OrderedDict. Single-turn-at-a-time is
  enforced upstream by `ChatAgent`; concurrent turns share a session id
  only in test code.
- **Cost lookup race.** `TokenTracker.estimate` is pure-function; safe.
  But MCP tool descriptions can change at registry refresh — the cost
  recorded at `acquire` may not match the live cost. Drift is bounded.

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `DEFAULT_BUDGET` | [`tools/budget.py`][budget] | `8192` | Per-session token ceiling. |
| `_LRU_TTL` | [`tools/budget.py`][budget] | `7200` | Redis TTL for the per-session OrderedDict. |
| `REDIS_URL` | env | `redis://localhost:6379` | Connection. |

## Governing decisions

No tool-budget-specific ADR — implementation tracked under NEURA-293. The
MCP transport ADRs ([0003][adr3], [0009][adr9]) govern the broader
tool subsystem.

## References

- Encyclopedia: [`../encyclopedia/tools-and-skills.md`](../encyclopedia/tools-and-skills.md)
- Agent backends: [`agent-backends.md`](agent-backends.md)
- MCP transport: [`mcp-transport.md`](mcp-transport.md)

[budget]: ../../src/neura/tools/budget.py
[tracker]: ../../src/neura/tools/token_tracker.py
[schema]: ../../src/neura/agents/schema.py
[registry]: ../../src/neura/tools/registry.py
[executor]: ../../src/neura/tools/executor.py
[orchestrator]: ../../src/neura/tools/orchestrator.py
[gate]: ../../src/neura/tools/gate.py
[meta]: ../../src/neura/tools/meta_tools.py
[rk]: ../../src/neura/redis_keys.py
[adr3]: ../decisions/0003-mcp-transport.md
[adr9]: ../decisions/0009-fastmcp-mounts.md
