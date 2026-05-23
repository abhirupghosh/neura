---
doc_id: decisions.router
title: "Decisions \u2014 ADRs"
section: decisions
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
human_summary: Agent router for docs/decisions/. Indexes ADRs in MADR format.
machine_summary: Agent router for docs/decisions/. Indexes ADRs in MADR format.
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
  md: docs/decisions/CLAUDE.md
  html: docs/decisions/CLAUDE.html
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

# Decisions — ADRs (MADR format)

> **Read when:** an agent or engineer needs to navigate or file work under `docs/decisions/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [0002-agent-backend-choice.md](0002-agent-backend-choice.md) | Architecture decision record — Agent Backend Choice (Claude SDK / Claude CLI / C | draft |
| [0003-mcp-transport-streamable-http.md](0003-mcp-transport-streamable-http.md) | Architecture decision record — MCP Transport — Streamable HTTP via FastMCP. | draft |
| [0004-better-auth-and-per-user-tokens.md](0004-better-auth-and-per-user-tokens.md) | Architecture decision record — Better Auth + Per-User Tokens. | draft |
| [0005-postgres-with-rls-for-multitenancy.md](0005-postgres-with-rls-for-multitenancy.md) | Architecture decision record — Postgres + RLS for Multi-Tenancy. | draft |
| [0006-paired-md-html-docs.md](0006-paired-md-html-docs.md) | Architecture decision record — Paired MD/HTML Docs + .docs-pairs.yaml Manifest. | draft |
| [0007-langfuse-observability-and-chat-feedback.md](0007-langfuse-observability-and-chat-feedback.md) | Architecture decision record — Langfuse Observability + Chat Feedback. | draft |
| [0008-cloudflare-r2-for-agent-evidence.md](0008-cloudflare-r2-for-agent-evidence.md) | Architecture decision record — Cloudflare R2 Evidence Storage (agent_workbench). | draft |
| [0009-fastmcp-mounted-inside-fastapi.md](0009-fastmcp-mounted-inside-fastapi.md) | Architecture decision record — FastMCP Mounts Inside FastAPI. | draft |
| [0010-design-system-nested-sections.md](0010-design-system-nested-sections.md) | Architecture decision record — Design-System Schema v2 — Nested Sections. | draft |
| [0011-prd-to-pr-orchestrator-subprocess.md](0011-prd-to-pr-orchestrator-subprocess.md) | Architecture decision record — PRD-to-PR Orchestrator — Subprocess Pipeline. | draft |
| [0012-three-layer-docs-schema-rule.md](0012-three-layer-docs-schema-rule.md) | Architecture decision record — Three-Layer Docs Schema Rule. | draft |
| [0013-postgres-cutover-from-mysql.md](0013-postgres-cutover-from-mysql.md) | Architecture decision record — Postgres Cutover (from MySQL). | draft |
| [0014-infisical-secrets-management.md](0014-infisical-secrets-management.md) | Architecture decision record — Infisical Secrets Management. | draft |
| [0015-slack-socket-mode-opt-in.md](0015-slack-socket-mode-opt-in.md) | Architecture decision record — Slack Socket Mode (opt-in via SLACK_APP_TOKEN). | draft |
| [0016-github-app-auth-model.md](0016-github-app-auth-model.md) | Architecture decision record — GitHub App Auth Model (vs PAT). | draft |

## Filing rules

- Numbered NNNN-<slug>.md. Sequential, never reused.
- MADR sections required: Context, Decision, Consequences. Add Alternatives if ≥ 2 considered.
- Body immutable once `status: accepted`. Supersede via new ADR with `supersedes:` set; original gets `superseded_by:`.
- Every accepted ADR must be cited from at least one architecture/encyclopedia doc via `related_docs.governed_by`.

## Related

- [Architecture root](../architecture/CLAUDE.md)
- [Encyclopedia root](../encyclopedia/CLAUDE.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)

