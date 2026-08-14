# /mcp/agent-orchestrator — MCP client setup

> **Deleted.** Production no longer serves `/mcp/agent-orchestrator`.
> Point clients at [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup).
> The FastMCP server module is gone; Slack/GitHub fan-out lives in
> `neura.agent_orchestrator.fanout`. This page is historical.

The agent-orchestrator MCP server is the canonical owner of "who is
working on which Linear ticket" and "what progress has been made on a
ticket so far." Every coding agent picking up a Neura Kanban ticket
must claim it here before doing work, heartbeat while it's in flight,
and post progress as it lands.

## Endpoint

```
POST https://api.neura.abhirupghosh.com/mcp/agent-orchestrator
```

This is a **Streamable HTTP** MCP transport. The route is bearer-auth
gated:

- **Reads** (`get_ticket_context`, `list_repos`, `search_ticket_learnings`)
  accept either the shared service token (`API_AUTH_TOKEN`) or any
  active per-user token minted at `/settings/api-keys`.
- **Writes** (`claim_ticket`, `release_ticket`, `heartbeat`,
  `post_progress`, `record_ticket_learning`, `link_repo`) require a
  **per-user** token. The token's user.id is stamped onto every row
  the call creates.

## Add it to Claude Code

```bash
export NEURA_API_TOKEN=<paste-token-here>
claude mcp add --scope user --transport http agent-orchestrator \
  https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"
```

## Add it to Codex CLI

```toml
# ~/.codex/config.toml
[mcp_servers.agent-orchestrator]
type = "http"
url = "https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/"
headers = { Authorization = "Bearer ${NEURA_API_TOKEN}" }
```

## Tools

| Tool | Auth | What it does |
| --- | --- | --- |
| `claim_ticket` | write | Atomic `INSERT ... ON CONFLICT DO NOTHING` against `uq_ticket_claim_active`. Returns `{claim_token, claimed_at, expires_in_seconds}`. |
| `release_ticket` | write | Soft-release. Caller must own the claim. Idempotent. |
| `heartbeat` | write | Touch `last_heartbeat_at = now()` on the active claim. |
| `post_progress` | write | Append an audit row. NEU-3 is DB-only; NEU-4 fans out to Linear + Slack. |
| `record_ticket_learning` | write | Persist a ticket-scoped learning (root_cause/pattern/.../reference). |
| `search_ticket_learnings` | read | Full-text (ts_rank) when `query` is set, recency otherwise. |
| `link_repo` | write | Idempotent `(linear_issue_id, repo_full_name)` link insert. |
| `list_repos` | read | All linked repos for a ticket. |
| `get_ticket_context` | read | One-shot bundle for SessionStart. |

## Lifecycle

```
1. claim_ticket(linear_issue_id, ttl_seconds=1800)
     → claim_token
2. while work in progress:
     heartbeat(claim_token)              # every ~10 minutes
     post_progress(claim_token, ...)     # after each phase commit
3. record_ticket_learning(linear_issue_id, ...)  # cross-PR memory
4. release_ticket(claim_token, reason='workflow_terminal')
```

## ask_user_question contract (NEU-5 preview)

`ask_user_question` ships in NEU-5. The contract below — embedded
verbatim in the server's `instructions` field and pulled from ADR-0018
§Decision 4 — is REQUIRED reading for any agent that calls it:

> `ask_user_question` is a synchronous, indefinite-blocking call. It
> will NOT time out. Wait for the human response — do NOT poll, do NOT
> retry, do NOT loop. The MCP transport keeps the connection alive via
> periodic progress notifications; intermediate silence is normal and
> expected, not a signal of failure. Only invoke when you genuinely
> cannot proceed without clarification (ambiguous scope, missing
> credentials, design choices that affect direction). Treat the
> returned answer as authoritative human input.

## Error codes

| `error.code` | When | Action |
| --- | --- | --- |
| `unauthorized` | No / wrong bearer | Mint a token at `/settings/api-keys`. |
| `write_requires_user_token` | Shared token tried to write | Use per-user token. |
| `claim:conflict` | Another agent holds an active claim | Read `error.active_claim`; back off. |
| `claim:not_owner` | Caller is not the claim holder | Use your own claim or coordinate. |
| `claim:released` | Heartbeat/progress on a released claim | Re-claim before resuming. |
| `claim:not_found` | Unknown claim_token | Verify the UUID. |
| `claim:issue_mismatch` | claim_token belongs to a different issue | Pass the right token. |
| `invalid_input` | Validation failure (empty summary, bad repo) | Fix the payload. |
| `db_unavailable` | Postgres pool down | Retry after `retry_after_s`. |

## Setup URL

This guide is also served at:

```
https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/setup
https://api.neura.abhirupghosh.com/.well-known/mcp/agent-orchestrator
```

Both unauthenticated — agents that don't have a token yet can fetch
the URL to learn how to mint one.

## See also

- `src/neura/agent_orchestrator/docs/MCP_CLIENT_SETUP.md` — extended
  client-setup guide with scenarios, common pitfalls, and an error
  taxonomy.
- ADR-0017 — ticket claim ownership (atomic single-active enforcement).
- ADR-0018 — long-running MCP tools (`ask_user_question` keep-alive).
- Project 013 spec — end-to-end goals + non-goals.
- The same per-user token works for `/mcp/pr-evidence`,
  `/mcp/agent-memory`, and `/mcp/design-system` — the bearer
  middleware is shared.
