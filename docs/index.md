---
doc_id: docs.index
title: "Neura \u2014 Documentation Index"
section: docs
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
human_summary: "Di\xE1taxis landing page \u2014 human-facing entry router for the Neura docs tree."
machine_summary: "Di\xE1taxis landing page \u2014 human-facing entry router for the Neura docs tree."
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
  md: docs/index.md
  html: docs/index.html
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

# Neura — Documentation Index

> **Companion HTML:** [index.html](index.html)
>
> Diátaxis landing page for human and agent readers. The agent-facing entry
> point for navigating this tree is [CLAUDE.md](CLAUDE.md).

## Quadrants

| Quadrant | Where | What |
|---|---|---|
| **Reference** | [`api/`](api/), [`encyclopedia/`](encyclopedia/), [`reference/`](reference/) | Look up a fact — route shapes, schema tables, flow definitions, MCP tools |
| **How-to** | [`runbooks/`](runbooks/) | Accomplish a task — deploy, rollback, rotate secrets, run E2E |
| **Explanation** | [`architecture/`](architecture/) | Understand the system — request lifecycle, agent backends, MCP transport |
| **Decisions** | [`decisions/`](decisions/) | Why the system is the way it is — ADRs in MADR format |

## Other surfaces

- [`projects/`](projects/) — per-initiative specs and changelogs (postgres cutover, agent workbench, design system, mobile-first, observability, orchestrator, streaming, compliance)
- [`integrations/`](integrations/) — drop-in snippets for consumed MCP servers
- [`pr/`](pr/) — pull request retrospectives

## Project 012 — Documentation Overhaul

This entire tree was reshaped under [project 012](projects/012-documentation-overhaul/spec.md). PR1 (the present commit history) scaffolded the structure; PR2-PR6 fill bodies; PR7 polishes and rebuilds the agent index.

## For agents

Read [CLAUDE.md](CLAUDE.md) for filing rules and navigation. Use the docs CLI to retrieve docs by id:

```bash
uv run neura docs plan "<task>" --format json
uv run neura docs explain <doc_id> --format json
uv run neura docs read <doc_id> --format json
```

