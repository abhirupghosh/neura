---
doc_id: architecture.router
title: "Architecture \u2014 System Design"
section: architecture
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
human_summary: Agent router for docs/architecture/. Indexes system-design docs.
machine_summary: Agent router for docs/architecture/. Indexes system-design docs.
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
  md: docs/architecture/CLAUDE.md
  html: docs/architecture/CLAUDE.html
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

# Architecture — System Design

> **Read when:** an agent or engineer needs to navigate or file work under `docs/architecture/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [agent-backends.md](agent-backends.md) | Architecture of the agent-backend abstraction — Claude SDK, Claude CLI, Codex, O | draft |
| [deployment.md](deployment.md) | Architecture of the Railway deployment — services, env vars, preview envs, healt | draft |
| [flow-runner.md](flow-runner.md) | Architecture of the event-driven flow runner — dispatch, state, retries, observa | draft |
| [mcp-transport.md](mcp-transport.md) | Architecture of Streamable HTTP MCP — FastMCP mounted in FastAPI, auth gate, ses | draft |
| [memory-architecture.md](memory-architecture.md) | Architecture of chat/repo/user memory stores — read/write paths, summarization,  | draft |
| [observability.md](observability.md) | Architecture of tracing (Langfuse), structured logs, chat feedback, Sentry postu | draft |
| [overview.md](overview.md) | Top-level system overview — FastAPI app, agent backends, flows, MCP transport, d | draft |
| [request-lifecycle.md](request-lifecycle.md) | How an inbound request flows from FastAPI middleware through dependencies, route | draft |
| [security.md](security.md) | Architecture of auth and tenancy — Better Auth, per-user tokens, RLS, secret rot | draft |
| [tool-budget.md](tool-budget.md) | Architecture of the per-session/per-flow tool budget — accounting, enforcement,  | draft |
| [webhook-fanout.md](webhook-fanout.md) | Architecture of the webhook fan-out layer — HMAC, dispatch, idempotency, dead-le | draft |

## Filing rules

- One `.md` per system or cross-cutting concern. Component-table + data-flow + lifecycle + failure modes is the canonical shape.
- Per-feature designs usually fit inside an existing concern doc — only add a new file if the topic is genuinely new.
- Every doc cites implementing source paths in reference-link form and governing ADR(s) via `related_docs.governed_by`.

## Related

- [Reference root](../reference/CLAUDE.md)
- [Encyclopedia root](../encyclopedia/CLAUDE.md)
- [Decisions root](../decisions/CLAUDE.md)

