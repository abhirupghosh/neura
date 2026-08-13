# /mcp/pr-evidence — MCP client setup

> **Unmounted.** Production no longer serves `/mcp/pr-evidence`. Point
> clients at [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup).
> This page is kept for the `register_pr_evidence_mcp` helper and tests.

The pr-evidence MCP server lets coding agents link Pull Requests to
Linear tickets and upload artifacts (screenshots, videos, logs, JSON
dumps, HTML snapshots) against a `(repo, pr_number)` pair. Artifacts
are stored in Cloudflare R2; metadata lives in the Neura
`agent_workbench.pr_evidence` Postgres table.

## Endpoint

```
POST https://api.neura.abhirupghosh.com/mcp/pr-evidence
```

This is a **Streamable HTTP** MCP transport. The route is bearer-auth
gated:

- **Reads** (`get_pr_context`, `list_evidence`, `get_evidence`) accept
  either the shared service token (`API_AUTH_TOKEN`) or any active
  per-user token minted at `/settings/api-keys`.
- **Writes** (`link_pr_ticket`, `unlink_pr_ticket`, `upload_evidence`,
  `delete_evidence`) require a **per-user** token — the shared service
  token is rejected with `error.code=write_requires_user_token`.

## Add it to Claude Code

Add this entry under `mcpServers` in `~/.claude.json`:

```json
{
  "mcpServers": {
    "pr-evidence": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://api.neura.abhirupghosh.com/mcp/pr-evidence",
        "--header",
        "Authorization: Bearer ${NEURA_API_KEY}"
      ],
      "env": {
        "NEURA_API_KEY": "neura_..."
      }
    }
  }
}
```

For Codex CLI use `~/.codex/config.toml`:

```toml
[mcp_servers.pr-evidence]
command = "npx"
args = [
  "-y", "mcp-remote",
  "https://api.neura.abhirupghosh.com/mcp/pr-evidence",
  "--header", "Authorization: Bearer ${NEURA_API_KEY}"
]
```

## Tools

| Tool | Auth | What it does |
| --- | --- | --- |
| `link_pr_ticket` | write | UPSERT a `(repo, pr_number) → Linear ticket` link. |
| `unlink_pr_ticket` | write | Remove the link. Evidence and learnings are preserved. |
| `get_pr_context` | read | Bundle of `pr_link + counts + 5 most-recent evidence + 5 most-recent learnings`. Ideal SessionStart hook. |
| `upload_evidence` | write | Base64 PUT to R2, INSERT metadata row. |
| `list_evidence` | read | Filtered + paginated browse (`kind`, `agent_id`, `tags_any`). |
| `get_evidence` | read | One row plus a short-lived presigned GET URL when the object is private. |
| `delete_evidence` | write | Hard-delete the row + best-effort R2 object delete. |

## Upload size cap

Decoded base64 payloads are capped at **25 MB** (configurable via
`AGENT_WORKBENCH_MAX_UPLOAD_BYTES`). Over-cap requests return
`error.code=payload_too_large`.

For videos, compress before uploading:

```bash
ffmpeg -i input.webm -c:v libx264 -crf 28 -preset veryfast -an output.mp4
```

`-crf 28` typically yields ~10× compression for screen recordings.
Increase to 32 for further savings at acceptable quality.

## Tool quick-reference

### `link_pr_ticket`

```json
{
  "repo": "abhirupghosh/neura",
  "pr_number": 142,
  "linear_ticket_id": "NEURA-535",
  "title": "feat(agent-workbench): pr-evidence + agent-memory MCP servers",
  "branch": "feat/agent-workbench",
  "base_branch": "main",
  "pr_url": "https://github.com/abhirupghosh/neura/pull/142",
  "pr_state": "open",
  "metadata": {"qa_status": "pending"}
}
```

### `upload_evidence`

```json
{
  "repo": "abhirupghosh/neura",
  "pr_number": 142,
  "agent_id": "claude-code:feature-implementer",
  "kind": "screenshot",
  "filename": "before-after.png",
  "content_type": "image/png",
  "content_base64": "iVBORw0KGgo...",
  "title": "Before/After comparison",
  "tags": ["visual-qa", "homepage"],
  "public": false
}
```

`public=false` keeps the object in the private R2 bucket; `get_evidence`
will return a short-lived signed GET URL on demand.

### `search_evidence` — use `list_evidence`

There is no full-text search on evidence (search lives on the
agent-memory server). Filter by `kind` + `tags_any` instead, or pull
the row and grep its `description`.

## Error codes

| `error.code` | When | Action |
| --- | --- | --- |
| `unauthorized` | No / wrong bearer | Mint a token at `/settings/api-keys`. |
| `write_requires_user_token` | Shared token tried to write | Use per-user token. |
| `payload_too_large` | Upload > 25 MB | Compress (ffmpeg `-crf 28`). |
| `invalid_base64` | content_base64 didn't decode | Re-encode the bytes. |
| `not_found` | Unknown evidence_id | Verify the id; check `list_evidence`. |
| `db_unavailable` | Postgres pool down | Retry after `retry_after_s`. |
| `storage_unavailable` | R2 PUT failed | Retry after `retry_after_s`. |

## Setup URL

This guide is also served at:

```
https://api.neura.abhirupghosh.com/mcp/pr-evidence/setup
https://api.neura.abhirupghosh.com/.well-known/mcp/pr-evidence
```

both unauthenticated — agents that don't have a token yet can fetch
this URL to learn how to mint one.

## See also

- `src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md` — unified setup
  guide covering both `/mcp/pr-evidence` and `/mcp/agent-memory` with
  task-oriented playbooks, error reference, and project-scope install.
- The same per-user token works for `/mcp/agent-memory` (sibling MCP for
  cross-PR learnings) and `/mcp/design-system` (canonical UI primitives).
