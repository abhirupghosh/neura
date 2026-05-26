---
doc_id: reference.router
title: Reference Root
section: reference
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/reference/. Indexes flows, MCP, agents, tools,
  skills, memory, webhooks reference.
machine_summary: Agent router for docs/reference/. Indexes flows, MCP, agents, tools,
  skills, memory, webhooks reference.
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
  md: docs/reference/CLAUDE.md
  html: docs/reference/CLAUDE.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: metadata_backfill
  summary: Flipped CLAUDE.md router to human_reviewed during Phase 2 of docs overhaul.
  content_changed: false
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
# Reference — Flows, MCP, Agents, Tools, Skills, Memory, Webhooks

> **Read when:** an agent or engineer needs to navigate or file work under `docs/reference/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [agents/CLAUDE.md](agents/CLAUDE.md) | Index of agent backends and registry. | draft |
| [config.md](config.md) | Pydantic Settings + Infisical keys. | draft |
| [db/CLAUDE.md](db/CLAUDE.md) | Per-schema database references (one file per Postgres schema). | current |
| [flows/CLAUDE.md](flows/CLAUDE.md) | Index of flow definitions (coding task, PR comment, Slack, …). | draft |
| [mcp/CLAUDE.md](mcp/CLAUDE.md) | Index of hosted and consumed MCP servers. | draft |
| [memory.md](memory.md) | Memory stores (chat, repo, user). | draft |
| [scripts.md](scripts.md) | scripts/ directory reference. | draft |
| [skills.md](skills.md) | Skill discovery and execution. | draft |
| [tools.md](tools.md) | Tool registry, executor, budget tracking. | draft |
| [webhooks.md](webhooks.md) | Webhook adapters (GitHub, Linear, Slack). | draft |

## Filing rules

- Reference docs document how the code is structured today — not how it should be.
- Each `.md` cites source paths in reference-link form.
- MCP servers split into `hosted-*` (this repo serves them) and `consumed-*` (external MCP we call).

## Related

- [API root](../api/CLAUDE.md)
- [Architecture root](../architecture/CLAUDE.md)
- [Encyclopedia root](../encyclopedia/CLAUDE.md)

