# Neura Agent Workbench MCP — Setup

Single MCP server at `/mcp/agent-workbench` that consolidates the legacy
`/mcp/agent-orchestrator`, `/mcp/pr-evidence`, and `/mcp/agent-memory`
surfaces into one 17-tool API.

## Quick start

Add this to your `.mcp.json` (Claude Code / Codex):

```json
{
  "mcpServers": {
    "neura-agent-workbench": {
      "type": "http",
      "url": "https://api.neura.abhirupghosh.com/mcp/agent-workbench/",
      "headers": {
        "Authorization": "Bearer ${NEURA_BEARER}"
      }
    }
  }
}
```

Mint a bearer:

- **Reads only:** `API_AUTH_TOKEN` (the shared service token).
- **Writes:** a per-user Better-Auth token. The token's `user.id`
  becomes the `claimed_by_user_id` / `agent_id` / `created_by` stamp.

## Tools (17)

### Claim lifecycle

- `claim_ticket(linear_issue_id, ttl_seconds=1800)` — atomically claim a
  Linear ticket. Returns `{claim_token, claimed_at, expires_in_seconds,
  linear_issue_id}`. Conflicts surface as `error.code=claim:conflict`
  with the active claim's metadata.
- `heartbeat(claim_token)` — touch `last_heartbeat_at`. Call at least
  every `ttl_seconds / 3`. Released claims return `claim:released`.
- `release_ticket(claim_token, reason="manual_release")` — soft-release.
  Idempotent. Other users' claims return `claim:not_owner`.
- `record_progress(linear_issue_id, summary, claim_token?, details?,
  evidence_refs?)` — append a structured progress event. Fans out to a
  Linear comment + Slack DM via the same coroutine the legacy
  `post_progress` used.

### Context + linkage

- `get_context(linear_issue_id?, repo?, pr_number?, ...)` — one-shot
  bundle for a ticket OR PR. Exactly one of `linear_issue_id` OR
  `(repo, pr_number)` required. PR-only call resolves the linked ticket
  via `agent_workbench.link`. Returns `{linear_issue_id, repo,
  pr_number, claim, links, recent_progress, recent_learnings,
  recent_evidence, open_questions_count}`.
- `link_ticket(linear_issue_id, repo, pr_number?, title?, branch?,
  base_branch="main", pr_url?, pr_state?, metadata?)` — idempotent
  upsert. Omit `pr_number` for ticket↔repo; set it for ticket↔PR.

### Memory

- `record_learning(body, kind, linear_issue_id?, repo?, pr_number?,
  title?, severity="info", tags?, related_evidence_ids?)` — persist a
  learning. At least one scope is required.
- `search_learnings(query?, linear_issue_id?, repo?, pr_number?, kind?,
  agent_id?, tags_any?, tags_all?, limit=25, offset=0)` — full-text or
  recency search. Response carries `ranked_by` and `next_offset`.

### Evidence

- `upload_evidence(kind, filename, content_base64, content_type,
  agent_id?, repo?, pr_number?, …)` — base64 upload, 25 MB decoded cap.
  `agent_id` defaults to the bearer identity. `repo` + `pr_number`
  together attach a PR; omit both for unscoped evidence. WebM/MP4/PNG/
  JPEG/WebP preview as-is.
- `list_evidence(repo?, pr_number?, issue_number?, branch?, kind?,
  agent_id?, limit=50, offset=0)` — paginated list. Unscoped lists
  require `agent_id`.
- `get_evidence(evidence_id, presign_seconds=600)` — fetch with
  `player_url`, `attachments`, `transcode`, and a short-lived
  presigned GET URL when private.

Large-file presign (`create_evidence_upload` / `complete_evidence_upload`)
and attach/detach stay as module helpers, not MCP tools.

### Ask the user

- `ask_user(linear_issue_id, prompt, claim_token?, options?,
  slack_user_email?)` — posts a Slack question and returns
  `{question_id, wait_with: "wait_for_answer"}`. Pass `slack_user_email`
  for Linear tickets (`NEURA-*`). GitHub-shaped ids (`owner/repo#n`)
  resolve via identity links.
- `wait_for_answer(question_id, max_wait_seconds=1800)` — polls the
  question row until answered or the deadline. Idempotent. Timeout is
  `{status: "timeout"}`.

### Organizational knowledge (reads)

- `ask_neura_agent(question, session_id?)` — synthesis or judgment.
  Prefer `query_neura_context` for retrieval. The knowledge agent
  itself must not call this tool (`error.code=loop_blocked`). Send
  `X-Neura-Knowledge-Hop: 1` so that hop is blocked even when the
  loop-token hash is unset.
- `search_company_knowledge(query, limit=10)` — keyword search. Returns
  `{results: [{title, slug, snippet, score}], ranked_by}`.
- `query_neura_context(question)` — hybrid question answering with
  `{answer, citations}`.
- `get_neura_page(slug)` — fetch one page by slug from search/query.

## Protocol notes (MCP 2025-11-25 / 2026-07-28)

This server already speaks Streamable HTTP with `stateless_http=True`
and `json_response=True`. Every request is self-contained (no MCP
session). Tools advertise spec `title` plus `readOnlyHint` /
`destructiveHint` / `idempotentHint` / `openWorldHint`.

`ask_user` returns a `question_id` handle instead of holding the HTTP
request open — that matches the 2026-07-28 guidance to mint an
explicit handle rather than hide state in the transport.

Not in this SDK yet (Python `mcp` 1.26 speaks `2025-11-25`):
`server/discover`, `Mcp-Method` / `Mcp-Name` headers, list `ttlMs` /
`cacheScope`, Tasks extension, and MRTR `input_required`. Those land
when the Python SDK ships `2026-07-28`.

## Migrating from the legacy servers

The three legacy MCP mounts (`/mcp/agent-orchestrator`,
`/mcp/pr-evidence`, `/mcp/agent-memory`) are **unmounted**. Point
clients at `/mcp/agent-workbench`. The Python `register_*` helpers
remain for tests until a later dead-code cleanup.

Mapping:

| Legacy tool                    | New tool          | Notes |
|--------------------------------|-------------------|-------|
| `agent-orchestrator.claim_ticket`         | `claim_ticket`    | Unchanged. |
| `agent-orchestrator.heartbeat`            | `heartbeat`       | Unchanged. |
| `agent-orchestrator.release_ticket`       | `release_ticket`  | Unchanged. |
| `agent-orchestrator.post_progress`        | `record_progress` | Renamed. |
| `agent-orchestrator.get_ticket_context`   | `get_context`     | Merged with `get_pr_context`. |
| `agent-orchestrator.link_repo`            | `link_ticket`     | Merged with `link_pr_ticket`. |
| `agent-orchestrator.record_ticket_learning` | `record_learning` | Merged. |
| `agent-orchestrator.search_ticket_learnings` | `search_learnings` | Merged. |
| `agent-orchestrator.ask_user_question`    | `ask_user`        | Returns a `question_id` handle; poll with `wait_for_answer`. |
| `agent-orchestrator.wait_for_answer`      | `wait_for_answer` | Unchanged. |
| `agent-orchestrator.list_repos`           | (moved to CLI) | Use `uv run neura workbench list-repos`. |
| `pr-evidence.link_pr_ticket`              | `link_ticket`     | Merged. |
| `pr-evidence.unlink_pr_ticket`            | (moved to CLI) | Use `uv run neura workbench unlink`. |
| `pr-evidence.get_pr_context`              | `get_context`     | Merged. |
| `pr-evidence.upload_evidence`             | `upload_evidence` | `repo`/`pr_number` optional; writes `evidence`. |
| `pr-evidence.list_evidence`               | `list_evidence`   | Also issue/branch/unscoped (`agent_id`). |
| `pr-evidence.get_evidence`                | `get_evidence`    | Adds `player_url`, `attachments`, `transcode`. |
| `pr-evidence.delete_evidence`             | (moved to CLI) | Use `uv run neura workbench delete-evidence`. |
| `agent-memory.record_learning`            | `record_learning` | Merged. |
| `agent-memory.search_learnings`           | `search_learnings`| Merged. |
| `agent-memory.list_learnings_for_pr`      | `search_learnings`| Use `(repo, pr_number)` filter. |
| `agent-memory.get_learning`               | (moved to CLI) | Use `uv run neura workbench get-learning`. |
| `agent-memory.tag_learning`               | (moved to CLI) | Use `uv run neura workbench tag-learning`. |
| `agent-memory.delete_learning`            | (moved to CLI) | Use `uv run neura workbench delete-learning`. |
| `ask_company_brain`                       | `ask_neura_agent` | Renamed. |
| `query_company_knowledge`                 | `query_neura_context` | Renamed. |
| `get_company_page`                        | `get_neura_page`  | Renamed. |
| `link`                                    | `link_ticket`     | Renamed. |
| `create_evidence_upload` / `complete_evidence_upload` / `attach_evidence` / `detach_evidence` | (not on MCP) | Large-file + attach stay as module helpers. |

The unified Postgres tables backing the new surface are
`agent_workbench.learning`, `agent_workbench.link`, and
`agent_workbench.evidence`. Existing learning/link data was migrated
forward via Alembic revision `044_workbench_consolidation`; evidence
rows were backfilled from `pr_evidence` in `070_generic_evidence`.
`pr_evidence` stays in the schema for the register helpers and a
later cleanup. New writes go to `evidence`.
