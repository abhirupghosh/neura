---
doc_id: reference.tools
title: Tool Registry & Executor
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Tool registry, executor, budget tracking, and the gate that enforces
  per-project allowlists.
machine_summary: Tools subsystem in src/neura/tools/; ToolRegistry, ToolExecutor,
  ContextBudgetManager, ProjectToolGate, GatedToolExecutor; populated at startup and
  called by agents via the registered tool surface.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- agents
- tools
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.tool-definitions
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.agents.registry
disclosure_group: reference
source_paths:
  md: docs/reference/tools.md
  html: docs/reference/tools.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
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
---

# Tools

> **Companion HTML:** [tools.html](tools.html)

Tool catalog, execution, budget tracking, and per-project allowlist gating.
Tools are the side-effectful surface agents have on the world (file ops, shell,
MCP tools, meta-tools).

## Components

| Component | Source | Purpose |
|---|---|---|
| `ToolRegistry` | [`tools/registry.py`][reg] | Holds all registered tools by name. |
| `ToolExecutor` | [`tools/executor.py`][exec] | Invokes a tool with arguments; returns `ToolResult`. |
| `ContextBudgetManager` | [`tools/budget.py`][budget] | Tracks per-session token + call budgets. |
| `ProjectToolGate` | [`tools/gate.py`][gate] | Enforces per-project tool allowlist + deny rules. |
| `GatedToolExecutor` | [`tools/gate.py`][gate] | Wraps `ToolExecutor` with the gate + budget. |
| `MetaTools` | [`tools/meta_tools.py`][meta] | Tools-that-call-tools (e.g. search across registry). |
| `Orchestrator` | [`tools/orchestrator.py`][orch] | Higher-level tool dispatcher used by flows. |
| `Search` | [`tools/search.py`][search] | Tool-driven search across resources. |
| `TokenTracker` | [`tools/token_tracker.py`][tt] | Token usage counters keyed by session. |

## Registration

Tools register themselves at module-import time. The registry is consulted by
the SDK / CLI backends when constructing the system prompt that lists available
tools (and their JSON schemas).

## Budget gate

`ContextBudgetManager` tracks token cost + call count per session. The
`GatedToolExecutor` raises `BudgetExceeded` when a session crosses its budget;
flows catch this and decide whether to soft-stop or hard-fail.

## Persisted state

- `tool_definitions` — catalog table (see
  [`encyclopedia.db.tool-definitions`](../encyclopedia/db/tool-definitions.md)).

## Failure modes

- Tool not in registry — `ToolExecutor` raises `KeyError`.
- Tool denied by gate — `ProjectToolGate.evaluate` returns deny; executor raises `ToolDenied`.
- Budget exceeded — `BudgetExceeded` raised; session terminates gracefully.

[reg]: ../../src/neura/tools/registry.py
[exec]: ../../src/neura/tools/executor.py
[budget]: ../../src/neura/tools/budget.py
[gate]: ../../src/neura/tools/gate.py
[meta]: ../../src/neura/tools/meta_tools.py
[orch]: ../../src/neura/tools/orchestrator.py
[search]: ../../src/neura/tools/search.py
[tt]: ../../src/neura/tools/token_tracker.py

