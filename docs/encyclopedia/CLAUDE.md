---
doc_id: encyclopedia.router
title: "Encyclopedia \u2014 Domain Glossary"
section: encyclopedia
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
human_summary: Agent router for docs/encyclopedia/. Indexes domain glossary files and per-table db references.
machine_summary: Agent router for docs/encyclopedia/. Indexes domain glossary files and per-table db references.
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
  md: docs/encyclopedia/CLAUDE.md
  html: docs/encyclopedia/CLAUDE.html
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

# Encyclopedia — Domain Glossary

> **Read when:** an agent or engineer needs to navigate or file work under `docs/encyclopedia/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [agents.md](agents.md) | Glossary for the agent surface — Claude SDK backend, Claude CLI backend, Codex b | draft |
| [auth.md](auth.md) | Glossary for the auth surface — Better Auth, per-user tokens, session cookies, O | draft |
| [flows.md](flows.md) | Glossary for event-driven workflows — coding task, CLI coding task, PR comment r | draft |
| [mcp.md](mcp.md) | Glossary for the MCP surface — hosted servers (design-system, pr-evidence, agent | draft |
| [memory.md](memory.md) | Glossary for memory stores — chat memory, repo memory, user memory, summarizatio | draft |
| [observability.md](observability.md) | Glossary for observability — Langfuse tracing, chat feedback, structured logs, S | draft |
| [org-brain.md](org-brain.md) | Glossary for the org-brain subsystem — autolink, brainstorm, entities, identity, | draft |
| [tools-and-skills.md](tools-and-skills.md) | Glossary for the tool registry, executor, budget tracking, and skill discovery/l | draft |
| [webhooks.md](webhooks.md) | Glossary for webhook adapters — GitHub HMAC, Linear HMAC, Slack signing, dispatc | draft |

## Filing rules

- One `.md` per major subsystem (auth, agents, flows, mcp, observability, memory, …).
- Per-table reference lives in `db/<table>.md` — see `db/CLAUDE.md`.
- Definition-list style: one H2 per concept.

## Related

- [Architecture overview](../architecture/overview.md)
- [DB index](db/index.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)

