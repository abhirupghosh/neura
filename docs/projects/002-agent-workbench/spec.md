---
doc_id: projects.002-agent-workbench
title: 002. Agent Workbench (PR Evidence + Agent Memory MCPs)
section: projects
type: spec
doc_kind: project_spec
status: shipped
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Agent Workbench initiative (NEURA-535). Hosts two PR-scoped MCP servers — /mcp/pr-evidence (link a (repo, PR#) to Linear ticket + upload screenshots/MP4s/logs/JSON to Cloudflare R2) and /mcp/agent-memory (record + search structured learnings tied to (repo, pr_number, agent_id) with TEXT[] tags and Postgres full-text search). Powers cross-repo agent runs that need durable, queryable state.
machine_summary: "Agent workbench project spec. Two hosted FastMCP servers under POST /mcp/pr-evidence and POST /mcp/agent-memory (Streamable HTTP, bearer-auth — shared API_AUTH_TOKEN for reads, per-user tokens for writes). pr-evidence: 7 tools; R2 keys agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}; 25 MB decoded cap. agent-memory: 6 tools, Postgres tsvector full-text ranked via ts_rank_cd, TEXT[] tags. Tables in Postgres schema agent_workbench: pr_link, pr_evidence, agent_learning. Bearer-auth gate shared with /mcp/design-system."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- agent-workbench
- mcp
- evidence
- learnings
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0001-agent-workbench-mcp
  - decisions.0008-cloudflare-r2-for-agent-evidence
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.mcp-transport
  - projects.003-design-system
disclosure_group: overview
source_paths:
  md: docs/projects/002-agent-workbench/spec.md
  html: docs/projects/002-agent-workbench/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-project-author
  change_type: updated
  summary: Filled spec from src/neura/agent_workbench/, ADR-0001, and the MCP client setup guide.
  content_changed: true
  reviewers: []
  related_pr: null
order: 2
summary: Agent Workbench (NEURA-535) — two PR-scoped MCP servers (pr-evidence + agent-memory) for cross-repo agent state.
---

# 002. Agent Workbench (PR Evidence + Agent Memory MCPs)

> **Companion HTML:** [spec.html](spec.html)

## Problem

Coding agents working across multiple repositories produce two kinds of cross-PR state that today have no canonical home:

1. **Evidence artifacts** — screenshots, MP4 videos of E2E browser runs, agent logs, JSON traces, mobile-emulation captures. These currently live in `/tmp/neura-e2e/<run-id>/` on the host that ran them and are uploaded by hand into Linear ticket comments (a manual 3-step flow). When the host is reaped or the run-id is forgotten, the evidence is lost. Worse, an agent running in repo A cannot see evidence an agent posted from repo B; there is no shared bucket.
2. **Structured learnings** — every fix commit teaches the agent population something (a root cause, a pattern that recurs, a gotcha to avoid). Today these live in `.claude/bugs/JOURNAL.md` per-repo. An agent starting work in repo B has no way to query "what bugs has any agent in any repo encountered when touching `auth_routes.py`?" The journal is text-only, per-repo, and only searchable by grep.

Per the NEURA-535 epic, agents need a single bearer-authed HTTP surface where they can: (a) link the `(repo, pr_number)` they are working on to the corresponding Linear ticket once, then (b) upload evidence files and (c) record structured learnings keyed to `(repo, pr_number, agent_id)`, with every other agent able to query them.

This is **CONSTITUTION principle "Tools, not codebases"**: every cross-repo capability ships as an MCP tool surface, not as a Python module that each repo has to pip-install.

## Goal

Ship two hosted MCP servers — `POST /mcp/pr-evidence` and `POST /mcp/agent-memory` — both Streamable HTTP transports mounted inside FastAPI per [ADR-0009](../../decisions/0009-fastmcp-mounted-inside-fastapi.md), both bearer-auth gated, both backed by Postgres (`agent_workbench` schema) + Cloudflare R2 (evidence binaries only), such that any external Claude Code / Codex agent can call them with one `claude mcp add` line and a per-user token from `https://neura.abhirupghosh.com/settings/api-keys`.

## Non-goals

- **Cross-repo dependency-graph tooling.** Not a replacement for GitNexus. Agent Workbench answers "what evidence + learnings exist for this PR?", not "what does this function call?"
- **Long-term storage tier.** Evidence lives in R2; lifecycle policies (e.g., auto-delete after 90 days for non-merged PRs) are deferred to a follow-on.
- **A frontend UI.** The MCP surface is the product; rendering evidence in Linear or in the Neura frontend is a separate project.
- **Token mint UI for write-tier access.** Per-user tokens are minted at `https://neura.abhirupghosh.com/settings/api-keys` (existing settings page). This project does not build new auth UI.
- **Evidence file processing.** Uploaded MP4s / PNGs / JSONs are stored as-is. Thumbnail generation, frame extraction, OCR, video transcoding — all out of scope.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| pr-evidence server | FastMCP Streamable HTTP server with 7 tools (`link_pr_ticket`, `unlink_pr_ticket`, `get_pr_context`, `upload_evidence`, `list_evidence`, `get_evidence`, `delete_evidence`) | `src/neura/agent_workbench/evidence_mcp.py` |
| agent-memory server | FastMCP Streamable HTTP server with 6 tools (`record_learning`, `search_learnings`, `list_learnings_for_pr`, `get_learning`, `delete_learning`, `tag_learning`) | `src/neura/agent_workbench/memory_mcp.py` |
| Schema | Postgres schema `agent_workbench` with tables `pr_link`, `pr_evidence`, `agent_learning` | `src/neura/agent_workbench/models.py`, `src/neura/agent_workbench/migrations/` |
| Repositories | Async repository pattern for the three tables | `src/neura/agent_workbench/repositories.py` |
| R2 storage | Cloudflare R2 client (boto3-compatible S3 API) with 25 MB decoded upload cap (base64 over JSON-RPC) | `src/neura/agent_workbench/storage.py` |
| R2 key contract | `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}` | `src/neura/agent_workbench/storage.py` |
| Auth | Shared bearer middleware (promoted to `src/neura/server/mcp_auth.py`) — `API_AUTH_TOKEN` for reads, per-user tokens for writes and destructive ops | `src/neura/server/mcp_auth.py` |
| Config | Pydantic Settings for R2 bucket name + endpoint + per-tier auth tokens | `src/neura/agent_workbench/config.py` |
| Pool | asyncpg pool specific to the `agent_workbench` schema | `src/neura/agent_workbench/pool.py` |
| Docs | Client setup guide (Claude Code, Codex, Cursor scenarios) + drop-in CLAUDE.md snippet for any other repo | `src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md`, `docs/integrations/neura-mcp-claude-md-snippet.md` |
| Public setup URL | `https://api.neura.abhirupghosh.com/mcp/pr-evidence/setup` + `https://api.neura.abhirupghosh.com/mcp/agent-memory/setup` | server-rendered setup pages |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Tenant scope | Workbench is single-tenant (Neura-internal). No org_id on `pr_link` / `pr_evidence` / `agent_learning`. Tokens are per-user but capabilities are workspace-shared. Documented in [ADR-0001](../../decisions/0001-agent-workbench-mcp.md). |
| Trust boundary | Read tier (`API_AUTH_TOKEN`) is widely shared and grants `get_pr_context` / `list_evidence` / `get_evidence` / `search_learnings` / `list_learnings_for_pr` / `get_learning`. Write tier (per-user bearer from `users.api_token`) is required for `link_pr_ticket` / `upload_evidence` / `delete_evidence` / `record_learning` / `delete_learning` / `tag_learning`. Split lives in `src/neura/server/mcp_auth.py`. |
| Idempotency | `link_pr_ticket` is upsert-keyed on `(repo, pr_number)`. `tag_learning` uses `array_agg(DISTINCT)` for adds. `record_learning` is append-only (no upsert). |
| Reversibility | Soft `delete_evidence` keeps the R2 key but tombstones the row; hard delete drops the row and queues R2 object delete. `delete_learning` is hard delete only (learnings are append-only by design). |
| Observability | Every R2 PUT / DELETE is logged structurally with `(repo, pr_number, agent_id, kind, size, sha256)`. Per-user bearer subject is included in every write log. |
| Async-first | Both MCP servers are FastMCP async; every tool handler is `async def`; the R2 client uses `aioboto3`. |
| ADR cited | Per [ADR-0001](../../decisions/0001-agent-workbench-mcp.md), MCP-server-not-Python-module is load-bearing. Per [ADR-0008](../../decisions/0008-cloudflare-r2-for-agent-evidence.md), R2 (not S3) was chosen for egress-free bandwidth. Per [ADR-0009](../../decisions/0009-fastmcp-mounted-inside-fastapi.md), FastMCP is mounted inside FastAPI rather than running as a sidecar. |

## Tool surfaces

### pr-evidence (7 tools)

| Tool | Tier | Effect |
|---|---|---|
| `link_pr_ticket(repo, pr_number, linear_issue_id)` | write | Upserts `pr_link`. Returns the resolved row. |
| `unlink_pr_ticket(repo, pr_number)` | write | Soft-unlinks (`linear_issue_id = NULL`). |
| `get_pr_context(repo, pr_number)` | read | SessionStart bundle: linked ticket + counts + last 5 evidence + last 5 learnings. |
| `upload_evidence(repo, pr_number, kind, filename, content_base64, tags, agent_id)` | write | Decodes base64, enforces 25 MB cap, PUTs to R2 key `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`, writes `pr_evidence` row. |
| `list_evidence(repo, pr_number, kind=None, agent_id=None, tags_any=None, tags_all=None)` | read | Filters by kind / agent_id / tags. Returns rows without presigned URL. |
| `get_evidence(evidence_id)` | read | Returns row + short-lived (15 min) presigned GET URL when the R2 bucket is private. |
| `delete_evidence(evidence_id, hard=False)` | write | Soft = tombstone row. Hard = drop row + queue R2 delete. |

### agent-memory (6 tools)

| Tool | Tier | Effect |
|---|---|---|
| `record_learning(repo, pr_number, agent_id, kind, severity, summary, body, tags)` | write | Append-only insert into `agent_learning`. `kind ∈ {root_cause, pattern, surprise, gotcha, decision, reference}`, `severity ∈ {info, warn, blocker}`, `tags: TEXT[]`. |
| `search_learnings(query=None, repo=None, pr_number=None, agent_id=None, tags_any=None, tags_all=None, kind=None, severity=None, limit=20)` | read | Postgres `tsvector` full-text ranked via `ts_rank_cd` when `query` is set; `created_at DESC` otherwise. Tag filters compose via array intersection / containment. |
| `list_learnings_for_pr(repo, pr_number)` | read | All learnings for a PR, newest first. |
| `get_learning(learning_id)` | read | One row by ID. |
| `delete_learning(learning_id)` | write | Hard delete. |
| `tag_learning(learning_id, add=None, remove=None)` | write | Idempotent: `tags = array_agg(DISTINCT …)` on add; `array_remove` on remove. |

## Tests / verification

| Gate | How |
|---|---|
| Unit (storage) | `tests/test_agent_workbench_storage.py` — R2 key contract, 25 MB cap, base64 decode failure paths |
| Unit (repositories) | `tests/test_agent_workbench_repositories.py` — upsert, list filters, soft + hard delete, `tag_learning` idempotency |
| Unit (MCP tools) | `tests/test_evidence_mcp_*.py`, `tests/test_memory_mcp_*.py` — every tool covered |
| Auth | `tests/test_mcp_auth.py` — read tier vs write tier, missing bearer, expired token |
| Schema | Migration smoke-test: `agent_workbench` schema created, three tables present, indexes for `(repo, pr_number)` lookup + GIN index on `tags` |
| Public health | `GET /mcp/pr-evidence/setup` and `GET /mcp/agent-memory/setup` return 200 with the setup page. |

## Exit criteria

- [x] `agent_workbench` Postgres schema created with `pr_link`, `pr_evidence`, `agent_learning`.
- [x] `/mcp/pr-evidence` mounted in FastAPI with 7 tools.
- [x] `/mcp/agent-memory` mounted in FastAPI with 6 tools.
- [x] Cloudflare R2 bucket configured; `aioboto3` client wired; key contract enforced.
- [x] Bearer middleware promoted to `src/neura/server/mcp_auth.py` and shared with `/mcp/design-system`.
- [x] Per-user token mint UI exposed at `https://neura.abhirupghosh.com/settings/api-keys`.
- [x] Public setup URLs live (`/mcp/pr-evidence/setup`, `/mcp/agent-memory/setup`).
- [x] Client setup guide published (`src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md`).
- [x] Drop-in CLAUDE.md snippet published for other repos (`docs/integrations/neura-mcp-claude-md-snippet.md`).
- [x] Linear epic NEURA-535 closed.

## Open questions

1. **R2 lifecycle policy** — when do we auto-delete evidence for non-merged PRs? 90 days? 180 days? Tracked as a follow-on.
2. **Cross-PR learning rollup** — `search_learnings` ranks recall by `ts_rank_cd` per-row; a `rollup_learnings_for_pattern` tool that clusters by shared tags is deferred to v1.1.
3. **Evidence quotas per-user / per-PR** — current 25 MB cap is per-upload, no aggregate ceiling. If a runaway agent uploads 1 GB of MP4s, the bucket pays. Tracked.
4. **Search ranking tuning** — `ts_rank_cd` weights are default; once we have ~1k learnings we should measure whether `body` should be weighted higher than `tags`.

## References

- ADR: [decisions/0001-agent-workbench-mcp.md](../../decisions/0001-agent-workbench-mcp.md) — MCP-server-not-Python-module decision; tenant scope; tool surface.
- ADR: [decisions/0008-cloudflare-r2-for-agent-evidence.md](../../decisions/0008-cloudflare-r2-for-agent-evidence.md) — R2 over S3 for egress-free bandwidth.
- ADR: [decisions/0009-fastmcp-mounted-inside-fastapi.md](../../decisions/0009-fastmcp-mounted-inside-fastapi.md) — FastMCP transport posture.
- Architecture: [architecture/mcp-transport.md](../../architecture/mcp-transport.md) — Streamable HTTP transport.
- Client setup: `src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md` — Claude Code, Codex, Cursor wiring; scenarios; error reference.
- Cross-repo CLAUDE.md snippet: `docs/integrations/neura-mcp-claude-md-snippet.md`.
- Linear epic: NEURA-535.
- Source: `src/neura/agent_workbench/` (8 files).
