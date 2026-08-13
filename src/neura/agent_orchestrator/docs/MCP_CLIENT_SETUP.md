---
doc_id: agent-orchestrator.mcp-client-setup
title: "/mcp/agent-orchestrator — MCP Client Setup"
section: agent-orchestrator
type: how-to
audiences:
  - agent
  - engineer
---

# Neura Agent-Orchestrator MCP — Client Setup

> **Unmounted.** `/mcp/agent-orchestrator` is no longer mounted. Use
> [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup)
> (`src/neura/workbench/docs/agent_workbench_setup.md`). This guide is
> kept for the `register_agent_orchestrator_mcp` helper and tests.

> **Read sections 1–3 (~3 KB) and you can ship the common case.** The
> tool quick-reference at the bottom is reference, not required reading.

## 1. 30-second orientation

The agent-orchestrator MCP server is the authoritative owner of "who
is working on which Linear ticket" and "what progress has been posted
on a ticket so far." It exposes 9 tools over Streamable HTTP at:

```
POST https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/
```

- **Transport:** Streamable HTTP (POST JSON-RPC). Trailing slash on the URL is required.
- **Auth:** Bearer token. Shared `API_AUTH_TOKEN` for reads, per-user
  token (from `users.api_token`) for every write.
- **Storage:** Postgres `agent_orchestrator` schema. Single
  `uq_ticket_claim_active` partial index gives atomic single-active
  claim per Linear issue.
- **Same token works for `/mcp/pr-evidence/`, `/mcp/agent-memory/`, and
  `/mcp/design-system/` too** — the bearer middleware is shared.

To mint a per-user token, visit
[`https://neura.abhirupghosh.com/settings/api-keys`](https://neura.abhirupghosh.com/settings/api-keys),
generate a token, and paste it into your environment as `NEURA_API_TOKEN`.

## 2. Quick start (60 seconds)

### Claude Code

```bash
export NEURA_API_TOKEN=<paste-token-here>
claude mcp add --scope user --transport http agent-orchestrator \
  https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"
claude mcp list   # should report ✓ Connected
```

> **Heads-up:** `claude mcp list` caches "Failed to connect" by server
> *name*. If you previously added one of these names and it 401'd, the
> failed status sticks. Re-add under a different name (e.g.
> `agent-orchestrator-v2`) or restart Claude Code to clear the cache.

### Codex CLI

```toml
# ~/.codex/config.toml
[mcp_servers.agent-orchestrator]
type = "http"
url = "https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/"
headers = { Authorization = "Bearer ${NEURA_API_TOKEN}" }
```

### Verify

Ask the agent: *"Get the ticket context for `NEU-3`."* It should call
`get_ticket_context({ linear_issue_id: "NEU-3" })` and return the
active claim (if any), linked repos, recent progress, and recent
learnings.

Health probe:

```bash
curl -H "Authorization: Bearer $NEURA_API_TOKEN" \
  https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/health
```

## 3. Scenarios — task-oriented playbooks

### 3.1 Claim → work → release

**Goal:** safely pick up a ticket so no other agent steps on it.

```
1. claim_ticket({ linear_issue_id: "NEU-7", ttl_seconds: 1800 })
   → { claim_token: "uuid-...", claimed_at, expires_in_seconds: 1800 }
2. Every ~10 minutes while working:
   heartbeat({ claim_token })
3. After each phase commit / PR open / test green:
   post_progress({ claim_token, linear_issue_id: "NEU-7",
                   summary: "Phase 2 implementation landed",
                   details: "9 MCP tools wired; tests pass.",
                   evidence_refs: [{ kind: "pr_evidence", id: "..." }] })
4. On terminal state:
   release_ticket({ claim_token, reason: "workflow_terminal" })
```

If `claim_ticket` returns `error.code=claim:conflict`, inspect
`error.active_claim.claimed_by_user_id` + `claimed_at` and decide
whether to back off or coordinate with the holder.

### 3.2 SessionStart hook — load ticket state

**Goal:** at the start of a Claude Code session on a feature branch,
load all prior orchestrator state so the agent doesn't repeat work.

```
1. Detect linear_issue_id from branch name (e.g. feat/NEU-3-foo → NEU-3)
2. get_ticket_context({ linear_issue_id: "NEU-3", include_progress_limit: 20 })
3. Render claim + recent_progress + recent_learnings in the
   SessionStart payload.
```

`include_learnings` defaults to true; flip to false on hot paths if you
don't need the search round-trip.

### 3.3 Cross-PR learning

**Goal:** carry a "we hit this bug before" insight across multiple PRs
on the same Linear ticket.

```
record_ticket_learning({
  linear_issue_id: "NEU-3",
  kind: "gotcha",
  title: "asyncpg pool returns UUIDs not strings",
  body: "_stringify_uuid is needed in every row→model helper.",
  severity: "info",
  tags: ["asyncpg", "uuid"]
})

# Later, on a sibling PR:
search_ticket_learnings({ query: "asyncpg uuid", linear_issue_id: "NEU-3" })
# → ranked_by="ts_rank", learnings: [{ ... }]
```

### 3.4 Link the right repos to a ticket

**Goal:** the kanban UI needs to know which repos this ticket touches.

```
link_repo({ linear_issue_id: "NEU-3", repo_full_name: "abhirupghosh/neura" })
link_repo({ linear_issue_id: "NEU-3", repo_full_name: "abhirupghosh/frontend" })
# Idempotent — repeat calls are no-ops.
list_repos({ linear_issue_id: "NEU-3" })
# → { repos: [{ repo_full_name: "...", added_at: "..." }, ...] }
```

## 4. ask_user_question contract

`ask_user_question` is **live** as of NEU-5. The server's `instructions`
field carries the contract block verbatim — re-read it inside your
agent's system prompt:

> `ask_user_question` is a synchronous, indefinite-blocking call. It
> will NOT time out. Wait for the human response — do NOT poll, do NOT
> retry, do NOT loop. The MCP transport keeps the connection alive via
> periodic progress notifications; intermediate silence is normal and
> expected, not a signal of failure. Only invoke when you genuinely
> cannot proceed without clarification (ambiguous scope, missing
> credentials, design choices that affect direction). Treat the
> returned answer as authoritative human input.

### Add the server to Claude Code

```bash
claude mcp add --transport http agent-orchestrator \
  https://api.neura.abhirupghosh.com/mcp/agent-orchestrator \
  --header "Authorization: Bearer ${NEURA_USER_TOKEN}"
```

(Per-user tokens are minted from the web UI at `/settings/api-token`. The
shared `API_AUTH_TOKEN` is read-only — writes including
`ask_user_question` require a per-user bearer.)

### Example call

```jsonc
// from inside a Claude Code session
{
  "name": "ask_user_question",
  "arguments": {
    "linear_issue_id": "NEU-42",
    "claim_token": "11111111-2222-3333-4444-555555555555",
    "prompt": "The Linear ticket says 'add the rate-limit endpoint' but doesn't specify which router. Should this land on `api_admin_orchestration` (admin-only) or `api_projects` (per-project)?",
    "options": ["api_admin_orchestration", "api_projects", "new router"],
    "slack_user_email": "abhirup.ghosh@abhirupghosh.com"
  }
}
```

The tool returns a single `{ "answer": "...", "answered_by_user_id": "...", "answered_at": "..." }` payload once the assignee submits the Slack Block Kit modal. The kanban detail drawer at `/tickets/NEU-42/board` shows the question in the "Awaiting Human" column the whole time.

### What to do if the answer never comes

- The reminder cron pings the assignee in Slack every 2h.
- The agent may call `release_claim(..., reason="manual_release")` to abandon and free the ticket.
- An operator can call admin `cancel_question(question_id)` to release a stuck row; the waiter then raises `QuestionReleasedError` and your agent should exit cleanly.

## 5. Error reference

| `error.code` | Category | Meaning | Recovery |
| --- | --- | --- | --- |
| `unauthorized` | client | No / malformed / wrong bearer | Mint a token; check `Authorization` header. |
| `write_requires_user_token` | client | Shared service token tried to write | Switch to per-user bearer. |
| `claim:conflict` | client | Another agent holds an active claim | Read `active_claim` from the error; back off. |
| `claim:not_owner` | client | Caller is not the claim holder | Use your own claim or coordinate. |
| `claim:released` | client | Heartbeat / progress on a released claim | Re-claim the ticket. |
| `claim:not_found` | client | Unknown `claim_token` | Verify the UUID. |
| `claim:issue_mismatch` | client | `claim_token` belongs to a different `linear_issue_id` | Pass the right token. |
| `invalid_input` | client | Pydantic / business validation failure | Fix the payload. |
| `db_not_configured` | external | DSN env vars unset on the deploy | Ops fix; honor `retry_after_s`. |
| `db_unavailable` | external | Pool closing / DB down | Retry after `retry_after_s`. |
| `internal_error` | server | Unexpected exception (logged with correlation_id) | Report `correlation_id` to ops. |

## 6. Tool quick-reference

### `claim_ticket`

```json
{ "linear_issue_id": "NEU-7", "ttl_seconds": 1800 }
```

Returns `{ claim_token, claimed_at, expires_in_seconds, linear_issue_id }`.
Conflicts return `error.active_claim`.

### `heartbeat`

```json
{ "claim_token": "uuid-..." }
```

Returns `{ claim_token, last_heartbeat_at }`. Call every
`ttl_seconds / 3` to avoid the reaper.

### `release_ticket`

```json
{ "claim_token": "uuid-...", "reason": "workflow_terminal" }
```

`reason` ∈ `{manual_release, heartbeat_timeout, workflow_terminal, client_disconnect}`.

### `post_progress`

```json
{
  "linear_issue_id": "NEU-7",
  "summary": "Implemented post_progress tool",
  "claim_token": "uuid-...",
  "details": "9 tools wired; tests green; ruff clean.",
  "evidence_refs": [{ "kind": "pr_evidence", "id": "evidence-uuid" }]
}
```

### `record_ticket_learning`

```json
{
  "linear_issue_id": "NEU-3",
  "kind": "gotcha",
  "body": "asyncpg returns UUIDs not strings; stringify in row helpers.",
  "title": "asyncpg UUID coercion",
  "severity": "info",
  "tags": ["asyncpg", "uuid"]
}
```

### `search_ticket_learnings`

```json
{ "query": "asyncpg uuid", "linear_issue_id": "NEU-3", "limit": 20 }
```

Returns `{ learnings: [...], ranked_by: "ts_rank" | "recency" }`.

### `link_repo` / `list_repos` / `get_ticket_context`

See section 3 above for usage patterns.

## 7. Setup URL

```
https://api.neura.abhirupghosh.com/mcp/agent-orchestrator/setup
https://api.neura.abhirupghosh.com/.well-known/mcp/agent-orchestrator
```

Both unauthenticated.

## See also

- `src/neura/agent_orchestrator/docs/agent_orchestrator_setup.md` —
  short setup guide served by `/mcp/agent-orchestrator/setup`.
- `docs/decisions/0017-ticket-claim-ownership.md` — atomic claim ADR.
- `docs/decisions/0018-long-running-mcp-tools.md` — keep-alive ADR.
- `docs/projects/013-mcp-ticket-orchestration/spec.md` — project spec.
- `src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md` — sibling MCP
  servers (pr-evidence + agent-memory) using the same auth + transport.
