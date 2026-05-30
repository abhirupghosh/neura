# Neura To-Do MCP — Client Setup

`POST /mcp/todo` is Neura's owner-scoped to-do write surface (project 016 —
Neura To-Do Layer). It speaks the **Streamable HTTP** MCP transport and is
bearer-authenticated.

Every tool acts only on the to-dos owned by the authenticated user. There is
**no shared-token path** — even `list_todos` requires a per-user token, because
a to-do has no meaning without an owner. Mint a per-user token at
`/settings/api-keys` and send it as the bearer.

## Endpoint

```
https://api.neura.abhirupghosh.com/mcp/todo
```

## Claude Code

```bash
claude mcp add --transport http neura-todo \
  https://api.neura.abhirupghosh.com/mcp/todo \
  --header "Authorization: Bearer ${NEURA_USER_TOKEN}"
```

## Codex CLI / generic `.mcp.json`

```json
{
  "mcpServers": {
    "neura-todo": {
      "transport": "http",
      "url": "https://api.neura.abhirupghosh.com/mcp/todo",
      "headers": { "Authorization": "Bearer ${NEURA_USER_TOKEN}" }
    }
  }
}
```

## Tools (5)

| Tool | Effect |
|------|--------|
| `create_todo(title, notes?, due_at?, source_type?, source_ref?, source_excerpt?)` | Create a to-do you own. Writes the `todos` projection row + a genesis `captured` event (and an optional `todo_sources` provenance row) in one transaction. |
| `complete_todo(todo_id)` | Mark a to-do you own done — appends a `completed` event, moves the projection to `done` with derived `completed_by` / `completed_at`. |
| `snooze_todo(todo_id, defer_until)` | Snooze until `defer_until` (ISO 8601). Reads back as `snoozed` until that instant, then surfaces as `active`. |
| `set_due(todo_id, due_at)` | Set/change the due date (ISO 8601). Appends an `edited` event; status is left untouched. |
| `list_todos(status?, include_terminal?)` | Your to-dos, newest first, with read-time `priority_score` and effective status. |

## Owner isolation

A `todo_id` that belongs to another user (or does not exist) surfaces uniformly
as `error.code=not_found` — the server never reveals whether a foreign id
exists. Owner scoping is enforced at the repository layer (`todos.owner_user_id`
gates every read and write).

## Errors

| `error.code` | `category` | Meaning |
|--------------|------------|---------|
| `unauthorized` | client | Missing/invalid bearer (401 at the transport). |
| `write_requires_user_token` | client | Shared service token used — mint a per-user token. |
| `not_found` | client | The to-do is not owned by you (or does not exist). |
| `invalid_input` | client | The request violated a DB constraint (e.g. a stale token whose user row is gone). |
| `db_unavailable` | external | The Neura app database is not reachable — retry. |
| `internal_error` | server | Unexpected error; quote the `correlation_id` to operators. |

## Reply-to-act

This same tool set is granted to the daily-brief chat agent, so a brief reply
like "done #1, snooze #2 to Friday" executes against exactly these tools on your
behalf (spec §Brief = Automation).
