---
doc_id: encyclopedia.tools-and-skills
title: "Tools & Skills — Glossary"
section: encyclopedia
type: concept
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Glossary for tools and skills — tool definition, registry, executor, budget, skill discovery, skill loader."
machine_summary: "Defines tool, skill, ToolDefinition, ToolRegistry, ToolExecutor, ContextBudgetManager, skill discovery, skill loader, executor, gate, meta-tools for the Neura tool + skill subsystem."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- tools
- skills
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.tool-budget
  - architecture.mcp-transport
  - encyclopedia.mcp
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/tools-and-skills.md
  html: docs/encyclopedia/tools-and-skills.html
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
---

# Tools & Skills — Glossary

> **Companion HTML:** [tools-and-skills.html](tools-and-skills.html)

Glossary for the tool + skill subsystem. Code lives in
[`src/neura/tools/`][tools] and [`src/neura/skills/`][skills].
Architecture: [`tool-budget.md`](../architecture/tool-budget.md).

## Tool

A callable an agent can invoke during a turn. Either a built-in
(handled in-process) or an MCP-discovered tool (dispatched over the MCP
transport). Shape: `ToolDefinition` in [`agents/schema.py`][schema].

## Skill

A pre-defined, reusable agent workflow loaded at the agent's discretion
via the `Skill` meta-tool. Skills live as MD/SH/PY files under
`.claude/skills/` and `.agents/skills/`. Differ from tools: a tool is
one call; a skill is a multi-step procedure with its own context.

## Tool registry

The process-wide [`ToolRegistry`][tool_registry] that catalogues every
known tool — built-in + MCP-discovered. Backs the budget manager's
acquire/touch operations.

## Skill registry

The discovery layer in [`skills/discovery.py`][skill_discovery] and
[`registry.py`][skill_registry] that walks `.claude/skills/` directories
and registers each skill as a callable.

## Tool executor

[`ToolExecutor`][executor] — dispatches a tool call to the right
backend (MCP transport for MCP tools, in-process handler for built-ins),
surfaces structured errors, records timing.

## Skill executor

[`SkillExecutor`][skill_executor] — runs a skill end-to-end. Skills can
in turn invoke tools; the executor manages working dir + env.

## Context budget

The `ContextBudgetManager` per [`tool-budget.md`](../architecture/tool-budget.md).
Enforces a per-session token ceiling on attached tools; evicts LRU.

## Budget LRU

The OrderedDict in `_SessionBudget` tracking attached tools by
recency. `touch(session_id, name)` moves a tool to MRU; eviction pops
from the front.

## Tool gate

[`ToolGate`][gate] — authorization layer over the executor. Refuses
tools the current agent is not authorized for (e.g. shared-token
attempts at MCP write tools).

## Meta-tools

Tools that manipulate the budget: `load_tool` / `unload_tool` exposed by
[`meta_tools.py`][meta]. Agents call these to self-manage their tool
context within a long-running task.

## Failure modes

- **Tool not in registry.** `ToolExecutor` returns
  `unknown_tool` error; agent re-attaches via meta-tools.
- **Skill discovery failure.** Skill missing required `SKILL.md`
  frontmatter is logged and skipped at registry load.
- **Eviction of in-flight tool.** Concurrent calls share the
  OrderedDict; an evicted tool re-attaches on next call.
- **Budget over-estimate.** TokenTracker drift accumulates; mitigated
  by 10% headroom in the 8192-default budget.

## References

- Architecture: [`../architecture/tool-budget.md`](../architecture/tool-budget.md)
- MCP: [`mcp.md`](mcp.md)

[tools]: ../../src/neura/tools/
[skills]: ../../src/neura/skills/
[schema]: ../../src/neura/agents/schema.py
[tool_registry]: ../../src/neura/tools/registry.py
[skill_discovery]: ../../src/neura/skills/discovery.py
[skill_registry]: ../../src/neura/skills/registry.py
[executor]: ../../src/neura/tools/executor.py
[skill_executor]: ../../src/neura/skills/executor.py
[gate]: ../../src/neura/tools/gate.py
[meta]: ../../src/neura/tools/meta_tools.py
