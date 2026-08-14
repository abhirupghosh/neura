# Neura Agent Workbench MCP — Setup

Single MCP server at `/mcp/agent-workbench` that consolidates the legacy
`/mcp/agent-orchestrator`, `/mcp/pr-evidence`, and `/mcp/agent-memory`
surfaces into one 21-tool API.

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

## Tools (21)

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
- `link(linear_issue_id, repo, pr_number?, title?, branch?,
  base_branch="main", pr_url?, pr_state?, metadata?)` — UPSERT a link
  row. `pr_number=None` is the ticket↔repo case (legacy `link_repo`); a
  non-null `pr_number` is the PR link case (legacy `link_pr_ticket`).

### Memory

- `record_learning(body, kind, linear_issue_id?, repo?, pr_number?,
  title?, severity="info", tags?, related_evidence_ids?)` — persist a
  learning. At least one scope is required.
- `search_learnings(query?, linear_issue_id?, repo?, pr_number?, kind?,
  agent_id?, tags_any?, tags_all?, limit=25, offset=0)` — full-text or
  recency search. Response carries `ranked_by` and `next_offset`.

### Evidence

- `upload_evidence(agent_id, kind, filename, content_base64,
  content_type, repo?, pr_number?, title?, description?, tags?,
  metadata?, public=False)` — base64 upload, 25 MB decoded cap.
  Renderable previews: WebM, MP4, PNG, JPEG, WebP. `repo` +
  `pr_number` together attach a `github_pr` link; omit both for
  unscoped evidence. WebM is accepted as-is — you do **not** need to
  convert to MP4 for preview.
- `list_evidence(repo?, pr_number?, issue_number?, branch?, kind?,
  agent_id?, limit=50, offset=0)` — paginated list. Unscoped lists
  require `agent_id`.
- `get_evidence(evidence_id, presign_seconds=600)` — fetch with
  `player_url`, `attachments`, `transcode`, and a short-lived
  presigned GET URL when private.
- `create_evidence_upload(...)` — pending row + presigned POST with a 100 MB content-length cap.
- `complete_evidence_upload(evidence_id)` — HEAD + magic-bytes, then ready.
- `attach_evidence(evidence_id, kind, repo, pr_number?|issue_number?|branch?)`
- `detach_evidence(...)` — remove one GitHub attachment.

### Ask the user (long-running)

- `ask_user(linear_issue_id, prompt, claim_token?, options?,
  slack_user_email?)` — synchronous, indefinite-blocking. Posts a Slack
  prompt to the Linear assignee. Connection is kept alive by MCP
  progress notifications. When `MCP_LONG_POLL_DISABLED=true` returns
  `{question_id, wait_with: "wait_for_answer"}` immediately.
- `wait_for_answer(question_id, max_wait_seconds=1800)` — bounded-wait
  companion. Idempotent on already-answered questions.

### Organizational knowledge (reads)

- `ask_company_brain(question, session_id?)` — ask Neura
  organizational knowledge a question that needs synthesis or judgment.
  Prefer `query_company_knowledge` for retrieval. The knowledge agent
  itself must not call this tool (`error.code=loop_blocked`). The
  company-agent MCP client should send `X-Neura-Knowledge-Hop: 1` so
  that hop is blocked even when the loop-token hash is unset.
- `search_company_knowledge(query, limit=10)` — keyword search. Returns
  `{results: [{title, slug, snippet, score}], ranked_by}`.
- `query_company_knowledge(question)` — hybrid question answering with
  `{answer, citations}`.
- `get_company_page(slug)` — fetch one page by slug from search/query.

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
| `agent-orchestrator.link_repo`            | `link`            | Merged with `link_pr_ticket`. |
| `agent-orchestrator.record_ticket_learning` | `record_learning` | Merged. |
| `agent-orchestrator.search_ticket_learnings` | `search_learnings` | Merged. |
| `agent-orchestrator.ask_user_question`    | `ask_user`        | Renamed. |
| `agent-orchestrator.wait_for_answer`      | `wait_for_answer` | Unchanged. |
| `agent-orchestrator.list_repos`           | (moved to CLI) | Use `uv run neura workbench list-repos`. |
| `pr-evidence.link_pr_ticket`              | `link`            | Merged. |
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

The unified Postgres tables backing the new surface are
`agent_workbench.learning`, `agent_workbench.link`, and
`agent_workbench.evidence`. Existing learning/link data was migrated
forward via Alembic revision `044_workbench_consolidation`; evidence
rows were backfilled from `pr_evidence` in `070_generic_evidence`.
`pr_evidence` stays in the schema for the register helpers and a
later cleanup. New writes go to `evidence`.
