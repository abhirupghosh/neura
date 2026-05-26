---
doc_id: reference.db.router
title: "Reference — Database Schemas"
section: reference
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-26'
last_updated: '2026-05-26'
last_reviewed_at: '2026-05-26'
review_due_at: '2026-08-26'
review_cadence: 90d
human_summary: Agent router for docs/reference/db/. Indexes per-schema reference docs (one file per Postgres schema).
machine_summary: Agent router for docs/reference/db/. Indexes per-schema reference docs (one file per Postgres schema, e.g. agent_orchestrator). Per-table glossary lives under docs/encyclopedia/db/ instead.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
- database
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.router
disclosure_group: reference
source_paths:
  md: docs/reference/db/CLAUDE.md
  html: docs/reference/db/CLAUDE.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-26'
  author: database-agent
  change_type: created
  summary: Created when the first per-schema reference (agent_orchestrator) landed in NEU-2.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Reference — Database Schemas

> **Read when:** an agent or engineer needs a per-schema reference (every table, column, index, and constraint in a single namespace).

This directory holds one Markdown file per Postgres schema. Per-table glossary stubs (one file per table) live under [`docs/encyclopedia/db/`](../../encyclopedia/db/CLAUDE.md). Read this directory when you need the schema in one place; read the encyclopedia entries when you want to look up a single table.

## Files in this directory

| Schema | Read when… | Status |
|---|---|---|
| [agent_orchestrator.md](agent_orchestrator.md) | Implementing or reviewing the ticket-orchestration surface (project 013) — claim, progress, ask-user-question, ticket learning. | current |

## Filing rules

- One `.md` per Postgres schema (not per table). Tables-within-a-schema are listed as H2 sections inside the schema doc.
- Always link back to the owning Alembic migration via a reference-link footnote (`[mig]: ...`).
- Always document the **unique partial indexes** and **generated columns**; they're easy to miss in `\d` output.

## Related

- [Encyclopedia — DB tables](../../encyclopedia/db/CLAUDE.md)
- [Reference root](../CLAUDE.md)
