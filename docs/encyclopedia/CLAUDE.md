---
doc_id: encyclopedia.router
title: "Encyclopedia \u2014 Domain Glossary"
section: encyclopedia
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
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled router during Phase 2 PR3 — flipped status, normalized child statuses to current.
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

# Encyclopedia — Domain Glossary

> **Read when:** an agent or engineer needs to navigate or file work under `docs/encyclopedia/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [agent-orchestration.md](agent-orchestration.md) | Define ticket claim, claim_token, heartbeat, reaper, ticket progress, ask_user_question, ticket-scoped learning, the agent_orchestrator schema. | current |
| [agents.md](agents.md) | Define an agent backend, registry, slot, identity, prompt assembler. | current |
| [auth.md](auth.md) | Define user, session, API_AUTH_TOKEN, per-user bearer, Better Auth, RLS, tenant_id. | current |
| [flows.md](flows.md) | Define a flow, trigger, event, fanout, idempotency key, run record. | current |
| [mcp.md](mcp.md) | Define MCP server, transport, FastMCP mount, hosted vs consumed, tool, resource. | current |
| [memory.md](memory.md) | Define memory store, scope, key, TTL, cache layer, persistent layer, vector index. | current |
| [observability.md](observability.md) | Define trace, span, generation, score, feedback, Langfuse session, prompt. | current |
| [org-brain.md](org-brain.md) | Define entity, edge, ingest pipeline, retrieval, autolink, identity, brainstorm, tier, visibility scope. | current |
| [tools-and-skills.md](tools-and-skills.md) | Define tool, skill, tool registry, skill registry, executor, budget, gate. | current |
| [webhooks.md](webhooks.md) | Define webhook adapter, HMAC signature, fanout, idempotency, replay protection. | current |
| [db/](db/) | Per-table DB references — owned by the reference-author. | mixed |

## Filing rules

- One `.md` per major subsystem (auth, agents, flows, mcp, observability, memory, …).
- Per-table reference lives in `db/<table>.md` — see `db/CLAUDE.md`.
- Definition-list style: one H2 per concept.

## Related

- [Architecture overview](../architecture/overview.md)
- [DB index](db/index.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)

