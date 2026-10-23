# Neura Agent-Workbench MCP — Client Setup

> **Unmounted.** `/mcp/pr-evidence` and `/mcp/agent-memory` are no
> longer mounted. Use [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup)
> (`src/neura/workbench/docs/agent_workbench_setup.md`). This guide is
> kept for the `register_*` helpers and tests.

> **Read sections 1–3 (~4 KB) and you can ship a 90%-case task.** The
> full tool reference at the bottom is reference, not required reading.

## 1. 30-second orientation

Neura hosts two complementary Model Context Protocol (MCP) servers that
give coding agents a canonical write-surface for PR-scoped state:

| Server | Endpoint | Purpose | Tools |
|---|---|---|---|
| **pr-evidence** | `https://api.neura.abhirupghosh.com/mcp/pr-evidence/` | Link a `(repo, PR#)` to a Linear ticket and upload artifacts (screenshots, MP4s, logs, JSON) to Cloudflare R2 | 7 |
| **agent-memory** | `https://api.neura.abhirupghosh.com/mcp/agent-memory/` | Record + search structured learnings (root_cause, pattern, surprise, gotcha, decision, reference) with `TEXT[]` tags and full-text search | 6 |

- **Transport:** Streamable HTTP (POST JSON-RPC). Trailing slash on the URL is required.
- **Auth:** Bearer token, two tiers — shared `API_AUTH_TOKEN` for reads,
  per-user token (from `users.api_token`) for writes and destructive operations.
- **Storage:** Postgres (`agent_workbench` schema) for metadata; Cloudflare R2
  for evidence binaries. R2 keys follow
  `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`.
- **Same token works for `/mcp/design-system/` too** — the bearer middleware is shared.

To mint a per-user token, visit
[`https://neura.abhirupghosh.com/settings/api-keys`](https://neura.abhirupghosh.com/settings/api-keys),
generate a token, and paste it into your environment as `NEURA_API_TOKEN`.

## 2. Quick start (60 seconds)

### Claude Code

```bash
export NEURA_API_TOKEN=<paste-token-here>
claude mcp add --scope user --transport http pr-evidence \
  https://api.neura.abhirupghosh.com/mcp/pr-evidence/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"
claude mcp add --scope user --transport http agent-memory \
  https://api.neura.abhirupghosh.com/mcp/agent-memory/ \
  --header "Authorization: Bearer $NEURA_API_TOKEN"
claude mcp list   # both should report ✓ Connected
```

Project-scoped install via `.mcp.json` (shared with the team) is also
supported — see section 7. Recommend user-scope for tokens, since the
bearer is per-user.

> **Heads-up:** `claude mcp list` caches "Failed to connect" by server
> *name*. If you previously added one of these names and it 401'd or
> 404'd, the failed status sticks even after the underlying issue is
> fixed. Re-add under a different name (e.g. `pr-evidence-v2`) or restart
> Claude Code to clear the cache.

### Codex CLI

```toml
# ~/.codex/config.toml
[mcp_servers.pr-evidence]
type = "http"
url = "https://api.neura.abhirupghosh.com/mcp/pr-evidence/"
headers = { Authorization = "Bearer ${NEURA_API_TOKEN}" }

[mcp_servers.agent-memory]
type = "http"
url = "https://api.neura.abhirupghosh.com/mcp/agent-memory/"
headers = { Authorization = "Bearer ${NEURA_API_TOKEN}" }
```

### Verify

Ask the agent: *"Get the PR context for repo `abhirupghosh/neura` PR 139."*
It should call `get_pr_context({ repo, pr_number: 139 })` and return the
linked Linear ticket + recent evidence/learnings.

Common failure modes:

- `401 unauthorized` — token wrong or env var unset.
- `421 misdirected request` — request reached an unconfigured `Host`. Should
  never happen against `api.neura.abhirupghosh.com`; check you're hitting the right URL.
- `external/storage_unavailable` from `upload_evidence` — Neura backend is
  rebooting or R2 creds are missing. Retry ~30s; if persistent, ping ops.
- No tools visible to the agent — bearer header isn't being forwarded; check
  client logs and verify the trailing slash on the URL.

Health probe:

```bash
curl -H "Authorization: Bearer $NEURA_API_TOKEN" \
  https://api.neura.abhirupghosh.com/mcp/pr-evidence/health
```

## 3. Scenarios — task-oriented playbooks

### 3.1 SessionStart hook — load PR context

**Goal:** at the start of a Claude Code session on a feature branch,
load all prior state for the PR so the agent doesn't repeat work.

```
1. Detect repo + pr_number from `gh pr view --json number`
2. get_pr_context({ repo, pr_number })
   → { pr_link, evidence_count, learning_count,
       recent_evidence: [...up to 5], recent_learnings: [...up to 5] }
```

If `pr_link` is null, the PR isn't yet wired to a Linear ticket — call
`link_pr_ticket` next.

### 3.2 Link a PR to a Linear ticket

```
link_pr_ticket({
  repo: "abhirupghosh/neura",
  pr_number: 142,
  linear_ticket_id: "NEURA-535",
  title: "...",
  branch: "feat/agent-workbench",
  base_branch: "main",
  pr_url: "https://github.com/abhirupghosh/neura/pull/142",
  pr_state: "open",
})
```

Idempotent — re-running on the same `(repo, pr_number)` updates the link,
preserving `created_by` + `created_at`.

### 3.3 Attach evidence (screenshot / video / log)

**Goal:** capture a recording or screenshot and attach it. Renderable
previews are **WebM, MP4, PNG, JPEG, WebP**. Upload the browser's
native WebM as-is — you do **not** need to convert to MP4 for preview.

```
1. Base64-encode the file locally (`base64 -w 0 < file.webm`)
2. upload_evidence({
     agent_id: "claude-code:my-feature",
     kind: "video"|"screenshot"|"log"|"json"|"html"|"other",
     filename: "before-after.webm",
     content_type: "video/webm",
     content_base64: "<base64>",
     repo, pr_number,               // optional together; omit both if unscoped
     title: "Auth flow before/after",
     tags: ["visual-qa", "auth"],
     public: false,
   })
   → { id, r2_key, public_url|null, size_bytes, checksum_sha256, ... }
```

**Gotcha:** base64 payloads overflow MCP context long before the 25 MB
cap. For anything you cannot paste as `content_base64`, call
`create_evidence_upload` with the exact positive integer `size_bytes`
(for example, `wc -c < "$EVIDENCE_FILE"`), run the returned `curl_command` with
`EVIDENCE_FILE` set (presigned PUT via `--upload-file` — no API token), then
`complete_evidence_upload`. Persist the write token at
`~/.config/neura/api-token` (mode 0600). One-shot HTTP:
`POST /api/evidence` with `Authorization: Bearer $(tr -d '\n' < ~/.config/neura/api-token)`
(25 MB). Presign path is 100 MB. `get_evidence` returns `player_url`
plus a short-lived presigned GET for the raw bytes.

The presign response includes `upload_method: PUT`, `upload_url`, and
`upload_headers`. Send the exact signed `Content-Length` and `Content-Type`
headers and the unchanged file bytes; there are no multipart POST fields.

### 3.4 Record a learning before opening a PR

**Goal:** capture a root-cause / gotcha / decision so future agents on
*any* PR can search it.

```
record_learning({
  repo, pr_number, agent_id: "claude-code:my-feature",
  kind: "gotcha",                   // root_cause|pattern|surprise|gotcha|decision|reference
  title: "FastMCP DNS-rebinding default blocks prod hosts",
  content: "FastMCP enables DNS-rebinding protection by default — only "
           "127.0.0.1/localhost/[::1] pass as Host. Production traffic "
           "from api.neura.abhirupghosh.com gets HTTP 421. Fix: pass "
           "TransportSecuritySettings(allowed_hosts=[...]) to FastMCP().",
  tags: ["fastmcp", "mcp", "ops"],
  severity: "warn",                 // info|warn|blocker
  related_evidence_ids: [],         // optional UUIDs
})
```

`pr_number` is optional — pass `null` for cross-PR learnings (an
architectural decision, a general pattern, etc.).

### 3.5 Search learnings across all PRs

**Goal:** before implementing X, find prior learnings tagged `X` or that
mention X in their content.

```
1. search_learnings({
     query: "fastmcp dns",          // optional; uses tsvector ranking when set
     tags_any: ["fastmcp"],         // matches if ANY tag is in list (TEXT[] && operator)
     tags_all: ["ops","mcp"],       // matches only if ALL tags are present (@>)
     repo, pr_number,               // optional filters
     agent_id, kind, severity,      // optional filters
     since: "2026-01-01T00:00Z",    // optional, ISO 8601
     limit: 25, offset: 0,
   })
   → { items: [AgentLearning, ...], total, next_offset, ranked_by: "ts_rank"|"recency" }
```

When `query` is set, results are ranked by `ts_rank_cd` against a STORED
tsvector (title weighted A, content weighted B). When `query` is null,
results return in `created_at DESC` order — useful for "give me the
5 most-recent gotchas across all PRs".

### 3.6 Tag a learning idempotently

```
tag_learning({ learning_id, add_tags: ["security"], remove_tags: ["wip"] })
```

`add_tags` is deduped via `array_agg(DISTINCT)` — adding the same tag
twice results in one entry.

### 3.7 Browse evidence for a PR

```
list_evidence({
  repo, pr_number,
  kind: "video",                    // optional filter
  agent_id: "claude-code:opus-4.7", // optional filter
  tags_any: ["smoke-test"],         // optional filter
  limit: 50, offset: 0,
})
→ { items, total, next_offset }
```

### 3.8 Delete an evidence row (and its R2 object)

```
delete_evidence({ evidence_id, delete_r2_object: true })
→ { deleted: true, r2_deleted: true }
```

R2 delete is best-effort — DB row removal succeeds even if the R2
object is already gone.

## 4. Auth tiers

| Token type | Read tools | Write tools | Where to get it |
|---|---|---|---|
| **Shared `API_AUTH_TOKEN`** | ✅ all reads | ❌ rejected with `client/write_requires_user_token` | Infisical prod, set on the service |
| **Per-user (`users.api_token`)** | ✅ all reads | ✅ all writes | `https://neura.abhirupghosh.com/settings/api-keys` |

For Claude Code installs, always use the per-user token — writes are the
common case.

## 5. Tool reference

### /mcp/pr-evidence (7 tools)

| Tool | Auth | Description |
|---|---|---|
| `link_pr_ticket` | write | UPSERT `(repo, pr_number) → Linear ticket` link |
| `unlink_pr_ticket` | write | Remove the link (evidence + learnings preserved) |
| `get_pr_context` | read | `pr_link + counts + 5 most-recent evidence + 5 most-recent learnings`. Ideal SessionStart hook. |
| `upload_evidence` | write | Base64 PUT to R2 + INSERT metadata row. 25 MB decoded cap. Renderable: WebM/MP4/PNG/JPEG/WebP. |
| `list_evidence` | read | Filter by `kind`/`agent_id`/`tags_any`, paginate. |
| `get_evidence` | read | Full row + `player_url` + short-lived presigned GET URL for private objects. |
| `delete_evidence` | write | Hard-delete row + best-effort R2 object delete. |

### /mcp/agent-memory (6 tools)

| Tool | Auth | Description |
|---|---|---|
| `record_learning` | write | Insert a structured learning. `kind` ∈ `{root_cause, pattern, surprise, gotcha, decision, reference}`. `severity` ∈ `{info, warn, blocker}`. |
| `search_learnings` | read | tsvector + tag-array search. `query` → `ts_rank_cd`; no query → `created_at DESC`. |
| `list_learnings_for_pr` | read | Convenience filter for a single PR. |
| `get_learning` | read | Fetch one row; 404 → `client/not_found`. |
| `delete_learning` | write | Hard delete. |
| `tag_learning` | write | Atomic `add_tags` / `remove_tags` via `array_append` + `array_remove`, deduped. |

## 6. Error contract

Every tool returns either a typed row (success) or an `{error: {...}}`
envelope (failure). Always check for an `error` key on every response:

```json
{
  "error": {
    "category": "client" | "external" | "internal",
    "code": "payload_too_large" | "not_found" | "validation_error" | ...,
    "message": "...",
    "retry_after_s": 5,
    "correlation_id": "abc123"
  }
}
```

| Code | Meaning | What to do |
|---|---|---|
| `client/validation_error` | Bad input (wrong type, out of range, malformed enum) | Fix the call |
| `client/not_found` | Row doesn't exist | Don't retry |
| `client/payload_too_large` | Decoded base64 > 25 MB | Compress or split |
| `client/write_requires_user_token` | Shared token used for a write | Mint a per-user token |
| `external/storage_unavailable` | R2 PUT failed | Retry after `retry_after_s` |
| `external/db_unavailable` | Postgres pool exhausted or down | Retry after `retry_after_s` |

`correlation_id` propagates into server logs for grep-based debugging.

## 7. Project-scoped install (team-shared)

For shared repo defaults, drop both servers into `.mcp.json` at the repo
root:

```json
{
  "mcpServers": {
    "pr-evidence": {
      "type": "http",
      "url": "https://api.neura.abhirupghosh.com/mcp/pr-evidence/",
      "headers": { "Authorization": "Bearer ${NEURA_API_TOKEN}" }
    },
    "agent-memory": {
      "type": "http",
      "url": "https://api.neura.abhirupghosh.com/mcp/agent-memory/",
      "headers": { "Authorization": "Bearer ${NEURA_API_TOKEN}" }
    }
  }
}
```

Each developer sets `NEURA_API_TOKEN` in their shell from their per-user
token — the literal string isn't committed.

> Claude Code env-substitution in `.mcp.json`: `${VAR}` is expanded at
> session start. Nested fallbacks like `${A:-${B}}` only resolve one
> level — keep it to a single variable name.

## 8. Public setup pages

Each server self-publishes a concise setup guide that any HTTP client
can curl:

- `GET https://api.neura.abhirupghosh.com/mcp/pr-evidence/setup`
- `GET https://api.neura.abhirupghosh.com/mcp/agent-memory/setup`

Both are no-auth and cached for 5 minutes. They are the canonical
copy of the install instructions for outside-org agents.

## 9. Storage layout reference

- **Postgres schema** `agent_workbench` in the same DB instance as
  `design_system` (env `DESIGN_SYSTEM_DATABASE_URL` for prod). Three
  tables: `pr_link`, `pr_evidence`, `agent_learning`. Migration runner
  at `src/neura/agent_workbench/migrations/runner.py`.
- **R2 bucket** `neura-agent-workbench`. Private by default; reads
  use short-lived presigned GETs. Keys:
  `agents/{repo}/{pr_number}/{agent_id}/{kind}/{uuid}-{filename}`.
- **Auth module** `src/neura/server/mcp_auth.py` is shared with
  `/mcp/design-system` — promoting the bearer middleware out of
  design-system is what landed in NEURA-535.

## 10. See also

- ADR: `docs/decisions/0001-agent-workbench-mcp.md`
- Ops runbook: `docs/ops/agent-workbench-r2-setup.md`
- Historical epic: NEURA-535
- Follow-up slash commands: NEURA-536
