# /mcp/agent-memory — MCP client setup

> **Unmounted.** Production no longer serves `/mcp/agent-memory`. Point
> clients at [`/mcp/agent-workbench`](https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup).
> This page is kept for the `register_agent_memory_mcp` helper and tests.

The agent-memory MCP server lets coding agents record durable learnings
(root causes, gotchas, decisions, references) scoped to a repo and
optionally a specific PR, and search them by full-text query, tags, or
recency. Storage is the Neura `agent_workbench.agent_learning` Postgres
table — a STORED tsvector backed by a GIN index serves the full-text
search at sub-100ms.

## Endpoint

```
POST https://api.neura.abhirupghosh.com/mcp/agent-memory
```

Streamable HTTP MCP transport. Bearer-auth gated:

- **Reads** (`search_learnings`, `list_learnings_for_pr`, `get_learning`)
  accept either the shared service token (`API_AUTH_TOKEN`) or any
  active per-user token minted at `/settings/api-keys`.
- **Writes** (`record_learning`, `delete_learning`, `tag_learning`)
  require a **per-user** token.

## Add it to Claude Code

```json
{
  "mcpServers": {
    "agent-memory": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://api.neura.abhirupghosh.com/mcp/agent-memory",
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

For Codex CLI:

```toml
[mcp_servers.agent-memory]
command = "npx"
args = [
  "-y", "mcp-remote",
  "https://api.neura.abhirupghosh.com/mcp/agent-memory",
  "--header", "Authorization: Bearer ${NEURA_API_KEY}"
]
```

## Tools

| Tool | Auth | What it does |
| --- | --- | --- |
| `record_learning` | write | INSERT a learning row. `kind` is one of root_cause / pattern / surprise / gotcha / decision / reference. |
| `search_learnings` | read | Full-text via `ts_rank_cd` when `query` is set; recency scan otherwise. Returns `ranked_by` discriminator. |
| `list_learnings_for_pr` | read | Paginated recency scan scoped to one PR. |
| `get_learning` | read | One row by id. `not_found` on miss. |
| `delete_learning` | write | Hard delete. |
| `tag_learning` | write | Atomically add and/or remove tags. |

## Recording a learning

```json
{
  "repo": "abhirupghosh/neura",
  "pr_number": 142,
  "agent_id": "claude-code:feature-implementer",
  "kind": "gotcha",
  "title": "FastMCP session_manager must run before first POST",
  "content": "Mounting `streamable_http_app()` without entering `mcp.session_manager.run()` in the FastAPI lifespan returns 500 with `Task group is not initialized`. Use `@app.on_event('startup')` to enter the context and `shutdown` to exit.",
  "tags": ["mcp", "fastapi", "lifespan"],
  "severity": "warn"
}
```

## Searching

`query` matches title (weight A) and content (weight B) via Postgres
`plainto_tsquery('english', ...)`. Without a query, the response is a
recency scan.

```json
{
  "query": "task group is not initialized",
  "repo": "abhirupghosh/neura",
  "tags_any": ["mcp", "fastapi"],
  "limit": 10
}
```

Response carries `ranked_by="ts_rank"` or `"recency"` so callers know
how the page was ordered.

## Tag schema

Tags must match `^[a-zA-Z0-9_:-]{1,64}$`. Use `:` to namespace
(e.g. `mcp:transport`, `area:auth`).

## Error codes

| `error.code` | When | Action |
| --- | --- | --- |
| `unauthorized` | No / wrong bearer | Mint a token at `/settings/api-keys`. |
| `write_requires_user_token` | Shared token tried to write | Use per-user token. |
| `not_found` | Unknown learning_id | Verify the id. |
| `invalid_input` | `tag_learning` with both lists empty | Supply at least one of `add_tags` / `remove_tags`. |
| `db_unavailable` | Postgres pool down | Retry after `retry_after_s`. |

## Setup URL

This guide is also served at:

```
https://api.neura.abhirupghosh.com/mcp/agent-memory/setup
https://api.neura.abhirupghosh.com/.well-known/mcp/agent-memory
```

both unauthenticated.

## See also

- `src/neura/agent_workbench/docs/MCP_CLIENT_SETUP.md` — unified setup
  guide covering both `/mcp/agent-memory` and `/mcp/pr-evidence` with
  task-oriented playbooks, error reference, and project-scope install.
- The same per-user token works for `/mcp/pr-evidence` (sibling MCP for
  PR evidence + Linear linking) and `/mcp/design-system` (canonical UI
  primitives).
