---
doc_id: adr.0001.agent-workbench-mcp
title: 0001 - Agent Workbench MCP
section: decisions
type: adr
doc_kind: adr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-18'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Architecture decision to add separate MCP endpoints for PR evidence
  artifacts and agent memory backed by Postgres and Cloudflare R2.
machine_summary: Accepted ADR for /mcp/pr-evidence and /mcp/agent-memory, including
  storage, auth, upload protocol, and search decisions.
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
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: decisions
source_paths:
  md: docs/decisions/0001-agent-workbench-mcp.md
  html: docs/decisions/0001-agent-workbench-mcp.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - created_at
  - machine_summary
changelog:
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 10
summary: Architecture decision to add separate MCP endpoints for PR evidence artifacts
  and agent memory backed by Postgres and Cloudflare R2.
---

# 0001 — Agent Workbench MCP (PR evidence + agent memory)

- Status: Accepted
- Date: 2026-05-18
- Deciders: @abhirup
- Linear: [NEURA-535](https://linear.app/platform/issue/NEURA-535)
- Tags: mcp, agents, postgres, r2, storage

## Context and problem statement

Coding agents in this repo (Claude Code, Codex, Devin, etc.) accumulate two kinds of state that have no canonical home today:

1. **Evidence artifacts** — screenshots, e2e MP4 videos, log dumps, JSON payloads — generated during a PR's lifecycle. They're either pasted into PR comments by hand or lost between sessions. Linear MCP comments can hold prose but not arbitrary binaries; the local `.claude/bugs/JOURNAL.md` is text-only and per-machine.
2. **Learnings** — root causes, surprises, gotchas — that an agent uncovers while solving a problem. Today they go into `.claude/bugs/JOURNAL.md` (local-only, per-machine) or as Linear comments (no structured search across PRs). Cross-PR pattern detection is impossible.

We already host one bespoke MCP server in Neura — `/mcp/design-system` — that gives external Claude Code / Codex agents structured read+write access to canonical design data. The pattern works: external agents compose UI from primitives without re-implementing SQL. We want the same pattern for **PR workflow artifacts**.

## Decision drivers

- Agent-first: optimised for what Claude Code, Codex and future agents need to call mid-session, not for a human browsing a dashboard.
- Storage tied to **(repo, pr_number)** as the primary index key. Cross-PR search by tags + content.
- Binaries belong in object storage, not Postgres. We already pay for Cloudflare R2.
- Reuse battle-tested patterns from `/mcp/design-system`: FastMCP server, bearer-auth ASGI middleware, shared API token for reads + per-user tokens for writes, structured `MCPToolError`, session-manager lifespan hooks.
- The MySQL deprecation is a known parallel epic — new tables should land on Postgres so we don't extend the deprecated stack.

## Considered options

### A. Extend `/mcp/design-system` with PR-evidence + learning tools
- + One bearer token, one mount, one ops surface to monitor.
- − Domain conflation: design-system stays focused on design primitives. Stuffing PR-workflow tools into it muddies the boundary and would push the tool count past 50 in a single server.
- − Coupling: a deploy issue in the design-system MCP would take PR-workflow tools down with it.

### B. One new combined `/mcp/agent-workbench`
- + Single new endpoint, agents wire it once.
- − Same conflation as A inside the new server: evidence (file uploads, Linear linking, R2) and learnings (text-only, full-text search) have different operational profiles. Coarse failure domain.

### C. Two new endpoints — `/mcp/pr-evidence` + `/mcp/agent-memory` (chosen)
- + Clean separation: evidence has 25 MB uploads + R2 + presigned reads; memory is text-only + tsvector. Different failure modes, different scaling profiles.
- + Each can be deployed/rolled back independently.
- − Two mount points to document to agents; two bearer-token guards.

### D. New REST endpoints (no MCP)
- − Coding agents are MCP-native today. A REST surface adds an integration step (curl-based skills) that the MCP transport handles for us.

## Decision

**Choose Option C.** Two new FastMCP servers mounted alongside `/mcp/design-system`:

- **`/mcp/pr-evidence`** — `link_pr_ticket`, `unlink_pr_ticket`, `get_pr_context`, `upload_evidence`, `list_evidence`, `get_evidence`, `delete_evidence`.
- **`/mcp/agent-memory`** — `record_learning`, `search_learnings`, `list_learnings_for_pr`, `get_learning`, `delete_learning`, `tag_learning`.

Both reuse a promoted-shared `src/neura/server/mcp_auth.py` (BearerAuthASGIMiddleware, `authorize_write_or_raise`, `MCPToolError`, `_instrumented`) extracted from the existing `design_system/mcp_server.py`. Tables live in a new `agent_workbench` Postgres schema in the same instance as design-system, accessed via an isolated asyncpg pool that falls back to `DESIGN_SYSTEM_DATABASE_URL`. Binaries land in Cloudflare R2 via the S3-compatible helper already prototyped under `.worktrees/design-fixes/src/neura/storage/s3.py` (ported verbatim).

### Upload protocol: base64 through MCP tool, not presigned PUT

- + Agent only needs the MCP transport — no separate HTTP client.
- + Server enforces size cap, content-type validation, sha256, and DB row insertion in one transaction with the R2 PutObject.
- − Base64 inflates payloads by ~33% on the wire; large MP4s are uncomfortable.
- **Mitigation:** hard 25 MB decoded cap. The tool's docstring warns agents to compress (`ffmpeg -crf 28`) for e2e videos.

### Search: tsvector + GIN, no embeddings in v1

- + Postgres-native, no extra service to run, ts_rank_cd gives natural ranking.
- + Tag filtering via `TEXT[]` + GIN handles the "find learnings tagged `auth` AND `webhook`" case.
- − No semantic similarity ("find learnings about auth even if they don't use the word 'auth'").
- **Mitigation:** revisit when we have ≥ 500 learnings and a measured recall problem.

## Consequences

### Positive
- External coding agents get a stable, bearer-authenticated MCP surface for PR-scoped state that survives across sessions and across agents.
- Cross-PR pattern search becomes a single SQL query.
- R2 keys are URL-stable (`agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`); any future UI can list-by-prefix without DB access.
- `pr_link` table lets us answer "which PRs touched ticket NEURA-XXX" without scraping GitHub.
- The promoted `mcp_auth.py` benefits the design-system server too — one battle-tested gate, not two drifting copies.

### Negative
- Two new MCP endpoints to monitor + document.
- Postgres in two schemas (`design_system` + `agent_workbench`) in one DB instance — slightly more cognitive overhead.
- The 25 MB ceiling is a real product limit for video evidence. We'll know if it's wrong within a quarter.

### Neutral
- `pr_link` is not a hard FK target from `pr_evidence` / `agent_learning`. Evidence and learnings can be recorded before `link_pr_ticket` is called. This is intentional — agents shouldn't be blocked on a side-channel call to insert a row.

## Implementation references

- Plan: `.worktrees/agent-workbench/.planning/agent-workbench-plan.md`
- Branch: `feat/agent-workbench`
- Existing precedent to copy:
  - `src/neura/design_system/mcp_server.py` (FastMCP build + bearer middleware)
  - `src/neura/design_system/pool.py` (asyncpg pool pattern)
  - `.worktrees/design-fixes/src/neura/storage/s3.py` (R2/S3 helper)

## Follow-ups (not in this PR)

- MySQL → Postgres deprecation (separate epic; this PR keeps both alive).
- `/pr-learn` and `/pr-evidence` slash commands in `agent-skills` to make calling these tools idiomatic for Claude Code sessions.
- Frontend UI for browsing evidence by PR / by Linear ticket.
- Embeddings index on `agent_learning.content` if recall becomes a measured problem.
