# Neura Design-System MCP Server — Client Setup

Neura hosts a Model Context Protocol (MCP) server that exposes the
design-system database to remote AI agents. The server is read-only,
bearer-auth-gated, and rides on the **Streamable HTTP** transport — the
current MCP spec (SSE is legacy and is not used here).

## Endpoint

| Field         | Value                                                            |
|---------------|------------------------------------------------------------------|
| URL           | `https://neura-api.up.railway.app/mcp/design-system`             |
| Transport     | `streamable_http`                                                |
| Auth          | `Authorization: Bearer ${NEURA_API_TOKEN}`                       |
| Health probe  | `GET /mcp/design-system/health` (same bearer required)           |

The `${NEURA_API_TOKEN}` value matches `API_AUTH_TOKEN` on the Neura
deployment — the same shared service token that gates
`/api/design-system/*`.

## Wiring it into a remote agent

Add an entry to your client's `.mcp.json` (or equivalent):

```json
{
  "mcpServers": {
    "neura-design-system": {
      "type": "http",
      "url": "https://neura-api.up.railway.app/mcp/design-system",
      "headers": {
        "Authorization": "Bearer ${NEURA_API_TOKEN}"
      }
    }
  }
}
```

### Local development

If you're running Neura locally on `:8000` with `API_AUTH_TOKEN=dev-token`:

```json
{
  "mcpServers": {
    "neura-design-system": {
      "type": "http",
      "url": "http://localhost:8000/mcp/design-system",
      "headers": {
        "Authorization": "Bearer dev-token"
      }
    }
  }
}
```

## Tools exposed (19)

All read-only. Default `status` filter is `approved` (per
`AGENT_DB_GUIDE.md`'s "the status gate is sacred" rule). Pass
`status=null` or `status="draft"` to override.

### Blocks — component → section → screen → page → flow

| Tool                | Description                                                       |
|---------------------|-------------------------------------------------------------------|
| `search_components` | Lexical ILIKE search over a component's prose fields.             |
| `get_component`     | Full `component_full` row (denormalized view).                    |
| `list_components`   | Paginated list with `category` filter.                            |
| `get_section`       | `section_full` with nested components, slot, and position.        |
| `list_sections`     | Paginated list.                                                   |
| `get_screen`        | `screen_full` with sections in order.                             |
| `list_screens`      | Paginated list.                                                   |
| `get_page`          | `page_full` with screens (default first).                         |
| `list_pages`        | Paginated list.                                                   |
| `get_flow`          | `flow_full` with pages in journey order.                          |
| `list_flows`        | Paginated list.                                                   |

### Tokens (table currently empty; tools return `[]`)

| Tool                  | Description                                  |
|-----------------------|----------------------------------------------|
| `list_tokens`         | Tokens filtered by `family`.                 |
| `get_token`           | Single token by `(family, name)`.            |
| `list_token_families` | Distinct families with rows.                 |

### Sequences

| Tool             | Description                                                 |
|------------------|-------------------------------------------------------------|
| `list_sequences` | `action_sequences` rows.                                    |
| `get_sequence`   | Sequence plus its ordered `sequence_steps` tree.            |

### Prototypes

| Tool                  | Description                                                            |
|-----------------------|------------------------------------------------------------------------|
| `get_canonical_image` | Resolves the `is_live_rendition=TRUE` prototype for any `(kind, slug)`. |

### Schema docs (offline; no DB roundtrip)

| Tool                 | Description                                                |
|----------------------|------------------------------------------------------------|
| `search_schema_docs` | Substring search across committed `schema-docs.json`.      |
| `get_schema_field`   | Docs for a single `(table, field)` pair.                   |

## Resources (3)

| URI                          | MIME              | Content                                |
|------------------------------|-------------------|----------------------------------------|
| `design-system://schema-doc` | `text/markdown`   | Full `design_system_schema_v2.md`.     |
| `design-system://agent-guide`| `text/markdown`   | The agent navigation guide.            |
| `design-system://field-docs` | `application/json`| Full `schema-docs.json` re-export.     |

All three docs are committed into the Neura wheel
(`src/neura/design_system/docs/`) and ship with the deployment — there
is no developer-machine file read at request time.

## Sample query (Claude Code)

> Find a primary CTA component, then fetch its canonical screenshot.

```
1. search_components({ query: "primary CTA", limit: 3 })
   → [{ slug: "button", name: "Button", category: "action", … }]

2. get_canonical_image({ target_kind: "component", slug: "button" })
   → { image_url: "https://pub-…/prototypes/component/button.png", … }
```

## Why bearer-auth and not OAuth?

This server is intended for machine-to-machine use by trusted internal
agents (Claude Code, Codex, pepper, design-system-schema). A single
shared service token gives the right granularity. If per-user identity
becomes necessary later, the auth middleware can be extended to fall
through to per-user API tokens — the same way `api_auth_dependency`
in `neura.server.api_auth` does.
