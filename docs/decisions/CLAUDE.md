---
doc_id: decisions.router
title: Decisions — ADRs
section: decisions
type: index
doc_kind: encyclopedia_index
status: active
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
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
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Indexed ADR-0029; ADR-0002 marked superseded.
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
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: updated
  summary: Replaced auto-generated router table with full 16-ADR index covering 0001
    (existing) + 0002–0016 (backfilled in Phase 2 PR4). All ADRs now show status accepted.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Decisions — ADRs (MADR format)

> **Read when:** an agent or engineer needs to navigate or file work under `docs/decisions/`.

## Files in this directory

All 18 ADRs follow MADR format with numbered §Decision sub-sections, source-path reference links, and typed `related_docs` cross-refs.

| ADR | Title | Read when… | Status |
|---|---|---|---|
| [0001](0001-agent-workbench-mcp.md) | Agent Workbench MCP | Two separate FastMCP endpoints expose PR evidence + agent memory backed by Postgres + R2 | accepted |
| [0002](0002-agent-backend-choice.md) | Agent Backend Choice | Historical: four backends incl. an OpenRouter proxy. Superseded by ADR-0029 | superseded |
| [0003](0003-mcp-transport-streamable-http.md) | MCP Transport — Streamable HTTP via FastMCP | Why all hosted MCP servers use stateless Streamable HTTP, not SSE | accepted |
| [0004](0004-better-auth-and-per-user-tokens.md) | Better Auth + Per-User Tokens | Browser sessions on auth-server; programmatic + MCP traffic on per-user API tokens | accepted |
| [0005](0005-postgres-with-rls-for-multitenancy.md) | Postgres + RLS for Multi-Tenancy | Tenant isolation enforced at the DB via RLS keyed on `app.current_tenant_id` GUC | accepted |
| [0006](0006-paired-md-html-docs.md) | Paired MD/HTML Docs + `.docs-pairs.yaml` | Historical: every doc was two files. Superseded by the org docs standard (markdown only, no pair registry) | superseded |
| [0007](0007-langfuse-observability-and-chat-feedback.md) | Langfuse Observability + Chat Feedback | Trace IDs persist on chat messages; Slack thumbs reactions score the trace | accepted |
| [0008](0008-cloudflare-r2-for-agent-evidence.md) | Cloudflare R2 Evidence Storage | R2 for binaries; Postgres for metadata; base64-through-MCP upload with 25 MB cap | accepted |
| [0009](0009-fastmcp-mounted-inside-fastapi.md) | FastMCP Mounts Inside FastAPI | Hosted MCP servers run as ASGI sub-apps in the main FastAPI process | accepted |
| [0010](0010-design-system-nested-sections.md) | Design-System Schema v2 — Nested Sections | `section.parent_id` self-FK so dss + Next render the same nested layout from DB | accepted |
| [0011](0011-prd-to-pr-orchestrator-subprocess.md) | PRD-to-PR Orchestrator — Subprocess Pipeline | Claude Code spawned in a per-PRD worktree with `--output-format=stream-json` | accepted |
| [0012](0012-three-layer-docs-schema-rule.md) | Three-Layer Docs Schema Rule | Every schema change ships column comments + generated reference + encyclopedia index | accepted |
| [0013](0013-postgres-cutover-from-mysql.md) | Postgres Cutover (from MySQL) | Why Neura moved off MySQL — RLS, pgvector, JSONB | accepted |
| [0014](0014-infisical-secrets-management.md) | Infisical Secrets Management | Infisical is the canonical secret store; `prod` is canonical, `dev`/`staging` import | accepted |
| [0015](0015-slack-socket-mode-opt-in.md) | Slack Socket Mode (opt-in via `SLACK_APP_TOKEN`) | HTTP-webhook by default; Socket Mode opens additionally when the app token is set | accepted |
| [0016](0016-github-app-auth-model.md) | GitHub App Auth Model (vs PAT) | JWT-mint-then-exchange for per-installation tokens; PAT auth deprecated | accepted |
| [0017](0017-ticket-claim-ownership.md) | Ticket Claim Ownership Lives in Neura DB | Postgres single-active partial index owns claim state; Linear comment mirror; heartbeat + reaper | accepted |
| [0018](0018-long-running-mcp-tools.md) | Long-Running MCP Tools via Streamable HTTP Chunked Keep-Alives | Periodic MCP progress notifications keep `ask_user_question` open across Cloudflare/Railway idle timeouts | accepted |
| [0029](0029-vercel-ai-gateway-gpt6.md) | Vercel AI Gateway + GPT-6 Model Catalog | Every LLM call goes through the Vercel AI Gateway; only GPT-6.1 Sol (interactive) and GPT-6 Luna (background) | accepted |
| [0030](0030-agent-cost-in-compute-units.md) | Coding-Agent Cost in Compute Units | List-price CU, each event at its own model, priced at read time per lineage root; unpriced models reported, never zero | accepted |

## Filing rules

- Numbered NNNN-<slug>.md. Sequential, never reused.
- MADR sections required: Context, Decision, Consequences. Add Alternatives if ≥ 2 considered.
- Body immutable once `status: accepted`. Supersede via new ADR with `supersedes:` set; original gets `superseded_by:`.
- Every accepted ADR must be cited from at least one architecture/encyclopedia doc via `related_docs.governed_by`.

## Related

- [Architecture root](../architecture/CLAUDE.md)
- [Encyclopedia root](../encyclopedia/CLAUDE.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)

