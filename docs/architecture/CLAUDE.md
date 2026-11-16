---
doc_id: architecture.router
title: "Architecture \u2014 System Design"
section: architecture
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-16'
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
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-16'
  author: cursor
  change_type: updated
  summary: agent-backends row notes that the interactive catalog is CHAT_MODELS, with Sol still the default.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: agent-backends row now describes the Vercel AI Gateway LLM path.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled router during Phase 2 PR3 — flipped status, added migrated docs (org-brain, postgres-cutover, tenant-context-propagation, connector-readiness), updated all children to current.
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

# Architecture — System Design

> **Read when:** an agent or engineer needs to navigate or file work under `docs/architecture/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [overview.md](overview.md) | Need the top-level system map — FastAPI, agents, flows, MCP, DB, observability. | current |
| [request-lifecycle.md](request-lifecycle.md) | Trace an HTTP request from edge to response. | current |
| [agent-backends.md](agent-backends.md) | Understand the LLM path: ChatAgent over the Vercel AI Gateway. Sol is the default; the interactive catalog is CHAT_MODELS. | current |
| [agent-orchestration.md](agent-orchestration.md) | Understand the agent-orchestrator MCP + kanban substrate (project 013). | current |
| [coding-harness.md](coding-harness.md) | Understand the background coding harness — Modal sandboxes, Codex CLI (ChatGPT auth), dispatch flow + arq job, orchestrator MCP client (project 015 / NEURA-636). | draft |
| [flow-runner.md](flow-runner.md) | Trace event-driven flow dispatch and execution. | current |
| [mcp-transport.md](mcp-transport.md) | Understand FastMCP mounts, bearer auth, hosted vs consumed servers. | current |
| [observability.md](observability.md) | Trace Langfuse + redaction + chat-feedback wiring. | current |
| [memory-architecture.md](memory-architecture.md) | Trace chat/user/repo memory + pgvector retrieval. | current |
| [tool-budget.md](tool-budget.md) | Understand per-session LRU tool-context budget. | current |
| [webhook-fanout.md](webhook-fanout.md) | Trace webhooks → HMAC → adapter → flow → agent fanout. | current |
| [deployment.md](deployment.md) | Understand Railway services, Infisical, migrations on boot. | current |
| [security.md](security.md) | Auth + RLS + HMAC + secrets posture. | current |
| [tenant-context-propagation.md](tenant-context-propagation.md) | Bind tenant + owner GUCs through request/queue/cron/admin paths. | current |
| [postgres-cutover.md](postgres-cutover.md) | Current state of the Postgres-only runtime (post-MySQL cutover). | current |
| [org-brain.md](org-brain.md) | Long-form org-brain product + architecture plan. | current |
| [connector-readiness.md](connector-readiness.md) | Live status of every source connector + scope gate. | current |

## Filing rules

- One `.md` per system or cross-cutting concern. Component-table + data-flow + lifecycle + failure modes is the canonical shape.
- Per-feature designs usually fit inside an existing concern doc — only add a new file if the topic is genuinely new.
- Every doc cites implementing source paths in reference-link form and governing ADR(s) via `related_docs.governed_by`.

## Related

- [Reference root](../reference/CLAUDE.md)
- [Encyclopedia root](../encyclopedia/CLAUDE.md)
- [Decisions root](../decisions/CLAUDE.md)

