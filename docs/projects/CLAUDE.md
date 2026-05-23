---
doc_id: projects.router
title: "Projects \u2014 Per-Initiative Specs"
section: projects
type: index
doc_kind: encyclopedia_index
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/projects/. Indexes per-initiative specs and lifecycle rules.
machine_summary: Agent router for docs/projects/. Indexes per-initiative specs and lifecycle rules.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/projects/CLAUDE.md
  html: docs/projects/CLAUDE.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---

# Projects — Per-Initiative Specs

> **Read when:** an agent or engineer needs to navigate or file work under `docs/projects/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [000-template/spec.md](000-template/spec.md) | Project spec template — copy when starting a new project. | draft |
| [001-postgres-cutover/changelog.md](001-postgres-cutover/changelog.md) | Postgres cutover landing changelog — phase-by-phase notes. | current |
| [001-postgres-cutover/spec.md](001-postgres-cutover/spec.md) | Postgres cutover initiative (from MySQL) — see also changelog.md. | draft |
| [002-agent-workbench/spec.md](002-agent-workbench/spec.md) | Agent workbench (PR evidence + agent memory) hosted MCP. | draft |
| [003-design-system/spec.md](003-design-system/spec.md) | Design system schema, MCP surface, and shotgun pipeline. | draft |
| [004-mobile-first/spec.md](004-mobile-first/spec.md) | Mobile-first frontend — five-device Playwright matrix. | draft |
| [005-observability/spec.md](005-observability/spec.md) | Observability rollout — Langfuse, structured logs. | draft |
| [006-orchestrator/spec.md](006-orchestrator/spec.md) | PRD-to-PR orchestrator — worktree subprocess pipeline. | draft |
| [007-streaming/spec.md](007-streaming/spec.md) | Claude Code and Codex streaming plan. | draft |
| [008-compliance-audit/spec.md](008-compliance-audit/spec.md) | Compliance audit findings and remediation plan. | draft |
| [009-langfuse-integration/spec.md](009-langfuse-integration/spec.md) | Langfuse integration spec. | draft |
| [010-design-system-nested-sections/spec.md](010-design-system-nested-sections/spec.md) | Design-system schema v2 — nested sections. | draft |
| [011-prd-orchestration/spec.md](011-prd-orchestration/spec.md) | PRD-to-PR orchestration follow-up project. | draft |
| [012-documentation-overhaul/spec.md](012-documentation-overhaul/spec.md) | Documentation overhaul — the project that produced this scaffold. | in-progress |

## Filing rules

- Numbered NNN-<slug>/. Sequential, never renumbered.
- Each directory has `spec.md` (required) + optional `phase-N-<slug>.md` + optional `changelog.md`.
- Specs are scaffolded via `/plan`. Updates happen here.
- Lifecycle: draft → in-progress → shipped → archived (move archived to `docs/projects/archive/`).

## Related

- [Architecture root](../architecture/CLAUDE.md)
- [Decisions root](../decisions/CLAUDE.md)
- [Project 012 spec](012-documentation-overhaul/spec.md)

