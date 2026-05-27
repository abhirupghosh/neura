---
doc_id: projects.router
title: "Projects — Per-Initiative Specs"
section: projects
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Router for docs/projects/. Indexes every per-initiative spec, captures the lifecycle contract (draft → exploring → in-progress → shipped → archived), and tells agents how to file new project specs and when to update existing ones.
machine_summary: "Projects router. Indexes 11 active project specs plus 000-template and 012 (overhaul). Lifecycle: draft → exploring → in-progress → shipped → archived. Naming: NNN-<slug>/, sequential, never renumbered. Specs scaffolded via /plan; updates happen in-place. Status counts (2026-05-23): shipped 6 (001, 002, 003, 005, 008, 009, 010), in-progress 5 (004, 006, 007, 011, 012), template 1 (000)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
- projects
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0006-paired-md-html-docs
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.router
  - decisions.router
disclosure_group: reference
source_paths:
  md: docs/projects/CLAUDE.md
  html: docs/projects/CLAUDE.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-project-author
  change_type: updated
  summary: Rewrote as the master projects router. Added portfolio dashboard table per pepper's exemplar, lifecycle contract, and pre-work / update rules.
  content_changed: true
  reviewers: []
  related_pr: null
order: 999
summary: Router for docs/projects/. Master portfolio dashboard, lifecycle contract, pre-work rules, update rules.
---

# Projects — Per-Initiative Specs

> **Read when:** an agent or engineer needs to navigate or file work under `docs/projects/`.

Serialized project specifications. Each numbered directory holds one initiative's `spec.md` (required) plus optional `phase-N-<slug>.md` and `changelog.md` artifacts.

## Naming convention

`NNN-<slug>/` where NNN is a zero-padded three-digit sequence number and `<slug>` matches the initiative's Linear epic (or, if no epic, a kebab-cased name).

Numbers are **sequential** and **never renumbered** once assigned. If a project is archived, the directory moves to `docs/projects/archive/`; the next new project still takes the next free number.

## Lifecycle

```
draft → exploring → in-progress → shipped → archived
```

| State | Meaning |
|---|---|
| `draft` | Spec scaffolded but not yet sufficient for implementation start. |
| `exploring` | Open-ended discovery or office-hours style. Spec captures the design space, not a commitment. |
| `in-progress` | Implementation is underway. Spec must be kept current. |
| `shipped` | Work landed in `main`. Spec is the historical record; only metadata + open-question resolution updates apply. |
| `archived` | Deprecated, never-shipped, or fully superseded. Move directory to `docs/projects/archive/`. |

## Current projects

| # | Name | Status | Summary |
|---|---|---|---|
| 001 | [Postgres Cutover (from MySQL)](001-postgres-cutover/spec.md) | shipped | Application is Postgres-only (asyncpg + pgvector + pg_trgm + forced RLS on org-brain tables). Shipped via PRs #66-#69. Companion artifact: [changelog.md](001-postgres-cutover/changelog.md). |
| 002 | [Agent Workbench](002-agent-workbench/spec.md) | shipped | Two hosted MCP servers (`/mcp/pr-evidence` + `/mcp/agent-memory`) for PR-scoped agent state. R2 evidence storage; Postgres `tsvector` full-text on learnings. NEURA-535. |
| 003 | [Design System](003-design-system/spec.md) | shipped | Three-pronged: T-D1 frontend gate (Tailwind / shadcn / Radix codified visual language), canonical Postgres schema, `/mcp/design-system` FastMCP server (62 tools). |
| 004 | [Mobile-First Frontend](004-mobile-first/spec.md) | in-progress | Five-device Playwright matrix (iPhone SE / 14, Pixel 7, iPad Mini / Pro 11) + CI `mobile-e2e` job + per-device WebM evidence flow. NEURA-501. |
| 005 | [Observability](005-observability/spec.md) | shipped | Langfuse tracing + chat feedback (thumbs up/down → boolean score) + secret-redaction masking + Neura tag metadata. Sentry kept opt-in. Commits c0300fe, c3acd75. |
| 006 | [Agent-Swarm Orchestrator](006-orchestrator/spec.md) | in-progress | Coordination layer for the 19-issue CLI Agent Orchestrator buildout (NEURA-348 to NEURA-366). 6-agent swarm, 5 waves, isolated worktrees, lead-merged integration branch. |
| 007 | [Streaming (Claude Code & Codex CLI)](007-streaming/spec.md) | in-progress | Per-issue technical spec for the CLI Agent Orchestrator. ProcessManager, CLI builders, AgentOrchestrator, MCP config, schema, API, Slack, flow, frontend, tests, deploy. Pairs with 006. |
| 008 | [Compliance Audit](008-compliance-audit/spec.md) | shipped | 2026-02-27 tri-repo audit (neura / platform / neura-web). 18-requirement checklist, `.neura/agent.yaml` proposals, 5-phase remediation order. Phase 1 items have shipped. |
| 009 | [Langfuse Integration](009-langfuse-integration/spec.md) | shipped | Langfuse Python SDK wiring deep-dive. Observation lifecycle, cost/usage adapter, chat feedback pipeline, secret redaction, six-tag metadata. Companion to 005. |
| 010 | [Design-System Nested Sections (Schema v2)](010-design-system-nested-sections/spec.md) | shipped | `parent_section_id` + `position` + `slot_name` + `config_override` on `sections`. `set_children` duplicate-slug correctness fix. Commit 42d173c, PR #164. |
| 011 | [PRD-to-PR Orchestrator](011-prd-orchestration/spec.md) | in-progress | Autonomous PRD-to-PR pipeline. `scripts/run-prd.sh` + `prd_runner.py` + `/run-prd` slash command. Generalizes 006's swarm into a reusable PRD-driven pipeline. |
| 012 | [Documentation Overhaul](012-documentation-overhaul/spec.md) | in-progress | The documentation overhaul that produced this scaffold. Diátaxis layout, paired MD/HTML, agent index, ADR backfill, project-spec authoring across PRs 1-7. |
| 014 | [Automations Primitive](014-automations/spec.md) | draft | Scheduled agent-driven workflow harness. Hybrid AutomationKind (code) + instance (DB) per [ADR-0020](../decisions/0020-hybrid-automation-recipe-storage.md); each AutomationRun is a Chat row per [ADR-0019](../decisions/0019-automation-run-is-a-chat.md); Railway-cron tick → Redis worker; extensible per-kind brief blocks; DeepSeek default model. Canary is the daily GitHub ship brief. |

| Template | — | template | [000-template/spec.md](000-template/spec.md) — copy when starting a new project. |

### Status counts (2026-05-23)

| Status | Count | Projects |
|---|---|---|
| shipped | 6 | 001, 002, 003, 005, 008, 009, 010 |
| in-progress | 5 | 004, 006, 007, 011, 012 |
| template | 1 | 000 |

## Before starting work on any project

1. **Read the spec cover-to-cover.** Specs are the source of truth for the initiative's bounds.
2. **Check the CONSTITUTION-equivalent checklist.** That section spells out which invariants the work must honor (tenant scope, reversibility, ADR cites, …).
3. **Check the Non-goals section.** "Out of scope" means out of scope. If your work crosses the boundary, update the spec first and add a changelog entry.
4. **Check Open Questions.** If your work touches one, resolve it and move it from Open Questions to the relevant resolved section (Scope, Decisions, or Exit criteria).
5. **Check the governing ADRs.** Every spec cites `related_docs.governed_by`. Read those ADRs before touching the implementation.

## When to update a project spec

- A new decision lands (architecture, ADR, eng review): add to the relevant section.
- An open question gets resolved: move it out of Open Questions.
- Scope changes: update Scope + Non-goals; add a changelog entry.
- Exit criteria item completes: tick the box.
- Status changes (`in-progress` → `shipped`): update frontmatter `status`, set `last_updated`, add a changelog entry.

## Filing rules

- Each directory must contain `spec.md` (required); `spec.html` is required for pair parity.
- Optional artifacts: `phase-N-<slug>.md`, `changelog.md`, design notes.
- Specs are scaffolded via `/plan` (or by hand from `000-template/`); body updates happen in-place.
- When a project ships, set `status: shipped`, bump `last_updated`, and tick the last Exit-criteria box.
- When a project is archived, move the directory to `docs/projects/archive/`; do not delete.

## Related

- [Architecture root](../architecture/CLAUDE.md)
- [Decisions root](../decisions/CLAUDE.md)
- [Project 012 spec](012-documentation-overhaul/spec.md) — the docs overhaul that produced this router.
- [Project template](000-template/spec.md)
