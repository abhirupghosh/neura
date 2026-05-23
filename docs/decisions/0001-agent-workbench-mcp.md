---
doc_id: decisions.0001-agent-workbench-mcp
title: 0001. Agent Workbench MCP
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-18'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Architecture decision to expose PR evidence artifacts and agent memory
  as separate FastMCP endpoints backed by Postgres and Cloudflare R2.
machine_summary: Accepted Agent Workbench ADR for /mcp/pr-evidence and /mcp/agent-memory,
  documenting shipped FastMCP tools, bearer-token auth, Postgres agent_workbench schema,
  R2 upload semantics, and tsvector learning search.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agent-workbench
- mcp
- postgres
- r2
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by:
  - runbooks.agent-workbench-r2-setup
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.agent-e2e-testing
disclosure_group: decisions
source_paths:
  md: docs/decisions/0001-agent-workbench-mcp.md
  html: docs/decisions/0001-agent-workbench-mcp.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-20'
  author: codex
  change_type: updated
  summary: Rewrote the ADR from planning language to shipped-code documentation for
    the agent_workbench package, MCP tools, auth rules, R2 storage path, and repository
    tests.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: corrected
  summary: Renormalized doc_id from decisions.0001-agent-workbench-mcp to decisions.0001-agent-workbench-mcp
    for consistency with the 0002–0016 ADRs scaffolded in PR1 of the docs overhaul.
    Also bumped doc_kind from adr → adr_madr to match the canonical type vocab.
  content_changed: false
  reviewers: []
  related_pr: null
order: 10
summary: Architecture decision to expose PR evidence artifacts and agent memory as
  separate FastMCP endpoints backed by Postgres and Cloudflare R2.
---
# 0001 - Agent Workbench MCP

- Status: Accepted
- Date: 2026-05-18
- Deciders: @abhirup
- Linear: [NEURA-535](https://linear.app/platform/issue/NEURA-535)
- Shipped surface: `src/neura/agent_workbench/`

## Decision

Neura exposes PR workflow state through two separate Streamable HTTP FastMCP servers:

- `/mcp/pr-evidence` stores PR-to-Linear links and binary evidence metadata.
- `/mcp/agent-memory` stores durable agent learnings, gotchas, root causes, decisions, and references.

Both endpoints are mounted in `src/neura/main.py` next to `/mcp/design-system`, use the shared bearer-auth middleware in `src/neura/server/mcp_auth.py`, store metadata in the `agent_workbench` Postgres schema, and use Cloudflare R2 for evidence bytes.

## Context

Coding agents produce two classes of PR state that need to survive beyond a local session:

1. Evidence artifacts such as screenshots, E2E videos, log extracts, JSON payloads, and HTML snapshots.
2. Learnings such as root causes, gotchas, repeated patterns, operational decisions, and references that should be searchable on future PRs.

GitHub comments and Linear comments are useful review surfaces, but neither is a structured agent memory store. Local journals are per-machine. The design-system MCP server already proved that remote agents can use a Neura-hosted FastMCP endpoint safely when the server owns auth, schema validation, persistence, and lifecycle wiring.

## Implementation Contract

| Area | Current code |
|---|---|
| Mounts | `register_pr_evidence_mcp(app)` and `register_agent_memory_mcp(app)` are called from `create_app()` in `src/neura/main.py`. |
| Transport | Both servers use FastMCP Streamable HTTP with `stateless_http=True` and `json_response=True`. |
| Lifecycle | Each server appends `mcp.session_manager.run` to `app.state.mcp_session_starters`; the app lifespan enters those contexts before first JSON-RPC request. |
| Auth | Reads accept the shared `API_AUTH_TOKEN` or a per-user token. Writes call `authorize_write_or_raise()` and reject shared-token writes with `write_requires_user_token`. |
| DB | `src/neura/agent_workbench/pool.py` creates an asyncpg pool from `AGENT_WORKBENCH_DATABASE_URL`, falling back to `DESIGN_SYSTEM_DATABASE_URL`. |
| Schema | `src/neura/agent_workbench/migrations/001_init.sql` creates `pr_link`, `pr_evidence`, and `agent_learning` under schema `agent_workbench`. |
| Storage | `src/neura/agent_workbench/storage.py` decodes base64, enforces the upload cap, builds R2 keys, and delegates to `src/neura/storage/s3.py`. |
| Setup docs | Public Markdown setup guides are served at `/mcp/pr-evidence/setup`, `/.well-known/mcp/pr-evidence`, `/mcp/agent-memory/setup`, and `/.well-known/mcp/agent-memory`. |

## Tool Surface

### `/mcp/pr-evidence`

| Tool | Auth | Behavior |
|---|---|---|
| `link_pr_ticket` | per-user write | Upserts a `(repo, pr_number)` row with optional Linear ticket metadata. `created_by` is stamped from the user token on first insert. |
| `unlink_pr_ticket` | per-user write | Deletes only the link row. Evidence and learnings remain browseable. |
| `get_pr_context` | read | Returns link, evidence count, learning count, five most recent evidence rows, and five most recent learning rows. |
| `upload_evidence` | per-user write | Validates input, decodes base64, writes to R2, then inserts a `pr_evidence` row. |
| `list_evidence` | read | Paginates evidence by PR with optional `kind`, `agent_id`, and `tags_any` filters. |
| `get_evidence` | read | Returns one evidence row and a presigned GET URL for private objects. |
| `delete_evidence` | per-user write | Hard-deletes the DB row and best-effort deletes the R2 object. |

### `/mcp/agent-memory`

| Tool | Auth | Behavior |
|---|---|---|
| `record_learning` | per-user write | Inserts a learning with kind, title, content, severity, tags, optional PR number, and optional related evidence IDs. |
| `search_learnings` | read | Uses Postgres `ts_rank_cd` when `query` is set and recency ordering otherwise. Supports repo, PR, tag, agent, kind, and since filters. |
| `list_learnings_for_pr` | read | Paginates learning rows for one PR, ordered by `created_at DESC`. |
| `get_learning` | read | Returns one learning or `client:not_found`. |
| `delete_learning` | per-user write | Hard-deletes one learning. |
| `tag_learning` | per-user write | Atomically adds and removes tags, rejecting an empty mutation with `client:invalid_input`. |

## Storage And Limits

Evidence upload is intentionally base64-through-MCP in v1. That keeps the agent integration single-transport and lets the server validate payload size, content type, checksum, R2 write, and DB insert as one operation.

The decoded upload cap is `AGENT_WORKBENCH_MAX_UPLOAD_BYTES`, defaulting to 25 MiB. `AgentWorkbenchStorage.upload_base64()` rejects over-cap payloads before calling S3/R2 and returns `client:payload_too_large` with `max_bytes` and `actual_bytes`. Invalid base64 returns `client:invalid_base64`.

R2 keys use this template:

```text
agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{sanitized_filename}
```

Private rows have `public_url = null`; `get_evidence` mints a presigned GET URL with a default 600 second TTL and a one-hour ceiling.

## Consequences

Positive:

- Agents have a durable, structured, cross-session store for PR evidence and learnings.
- PR context bootstrap is one MCP call via `get_pr_context`.
- Binary bytes stay out of Postgres; Postgres holds metadata, search indexes, and relationships.
- The design-system MCP auth and lifecycle lessons are centralized in shared helpers.

Tradeoffs:

- Two endpoints are more operational surface than one combined endpoint.
- Evidence video uploads are capped; large recordings still need local compression before upload.
- `agent_learning` search is lexical Postgres full-text only. Semantic search is deferred until there is a measured recall gap.

## Rejected Options

| Option | Reason rejected |
|---|---|
| Extend `/mcp/design-system` | Conflates design primitives with PR workflow state and creates a larger failure domain. |
| One combined `/mcp/agent-workbench` endpoint | Evidence and memory have different limits, storage paths, and failure modes. Separate endpoints make capability boundaries clearer. |
| REST-only API | Current coding agents are MCP-native. A REST-only surface would require more custom client glue. |
| Presigned PUT-first uploads | Simpler for large media, but forces agents to mix MCP and arbitrary HTTP upload flows before v1 has enough usage data. |

## Verification

Primary tests:

- `tests/agent_workbench/test_evidence_mcp.py`
- `tests/agent_workbench/test_memory_mcp.py`
- `tests/agent_workbench/test_auth.py`
- `tests/agent_workbench/test_repositories.py`
- `tests/agent_workbench/test_storage.py`
- `tests/agent_workbench/test_size_caps.py`
- `tests/agent_workbench/test_health_and_helpers.py`

The tests cover tool contracts, shared-vs-user write auth, repository behavior, strict base64 and size-cap handling, health/ready degradation, setup-doc routes, and R2 facade behavior with a fake storage backend.

## Follow-Ups

- Add first-class `/pr-evidence` and `/pr-learn` agent-skills that call these MCP tools.
- Add a browserable UI for PR evidence and learnings once there is enough stored data to justify it.
- Revisit embeddings for `agent_learning` after at least 500 real rows or a measured lexical-search recall failure.
