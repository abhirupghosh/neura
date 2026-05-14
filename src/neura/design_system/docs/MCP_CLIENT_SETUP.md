# Neura Design-System MCP Server — Client Setup

Neura hosts a Model Context Protocol (MCP) server that exposes the
design-system database to remote AI agents. The server is read-only,
bearer-auth-gated, and rides on the **Streamable HTTP** transport — the
current MCP spec (SSE is legacy and is not used here).

## Endpoint

| Field           | Value                                                          |
|-----------------|----------------------------------------------------------------|
| URL             | `https://neura-api.up.railway.app/mcp/design-system`           |
| Transport       | `streamable_http`                                              |
| Auth            | `Authorization: Bearer ${NEURA_API_TOKEN}`                     |
| Health (status) | `GET /mcp/design-system/health` — always 200, body shows state |
| Readiness       | `GET /mcp/design-system/ready` — 200 if healthy, 503 otherwise |

The `${NEURA_API_TOKEN}` value matches `API_AUTH_TOKEN` on the Neura
deployment — the same shared service token that gates
`/api/design-system/*`.

### Network

In production the server sits behind Railway's TLS-terminated ingress;
the URL is HTTPS, and the bearer token is sent over an encrypted
channel. Internal services on the same Railway project can use the
private `*.railway.internal` hostname for lower latency.

### Capability model

Every tool exposed today carries the `read:design_system` capability
tag (visible in the tool metadata). A bearer token validated against
`API_AUTH_TOKEN` grants that capability. The structure is intentional —
a future per-token authz layer can attach finer-grained capabilities
(`read:tokens`, `write:components`, etc.) without changing the tool
surface.

### Environment variables consumed by the MCP server

| Var                            | Required | Purpose                                              |
|--------------------------------|----------|------------------------------------------------------|
| `API_AUTH_TOKEN`               | yes      | Shared bearer token gating both the mount and `/health`. |
| `DESIGN_SYSTEM_DATABASE_URL`   | yes      | asyncpg DSN for the design-system Postgres (role: `design_system_reader`). |

If either is unset, the server still starts (so liveness probes pass)
but every DB-touching tool returns the structured `external` /
`db_not_configured` error.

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

## Operational contracts

### Structured error envelope

Every tool returns either a successful result (model-shaped JSON) or a
structured error of this shape:

```json
{
  "error": {
    "category": "client" | "server" | "external",
    "code": "not_found" | "invalid_input" | "internal_error" | "db_unavailable" | "db_not_configured" | "unauthorized",
    "message": "human-readable explanation",
    "retry_after_s": 5,
    "correlation_id": "0123456789abcdef"
  }
}
```

- `category=client` — caller-side problem (unknown slug, malformed
  args). Don't retry without changing inputs.
- `category=server` — unexpected error inside the tool. Full traceback
  is logged server-side under the same `correlation_id`; quote that ID
  in support requests. Generic message; raw SQL / asyncpg errors are
  never surfaced.
- `category=external` — a dependency is unavailable (DB pool closing or
  unconfigured, query timeout). Always carries `retry_after_s`.

### Pagination envelope

Every `list_*` tool returns:

```json
{
  "items": [...],
  "total": 76,
  "next_offset": 50,
  "limit": 50,
  "offset": 0
}
```

`next_offset` is the value to pass on the next call; it is `null` when
the page returned the last rows. `total` is included when cheap to
compute (always today, since the underlying repos materialize the full
filtered list).

### Input limits

Pydantic enforces these caps before any tool body runs:

| Field   | Min | Max | Default |
|---------|-----|-----|---------|
| `limit` | 1   | 200 | 20 / 50 |
| `offset`| 0   | —   | 0       |
| `query` | 1   | 500 | —       |

A request exceeding any cap is rejected at the MCP transport layer
before the tool runs (no DB roundtrip).

### Readiness vs liveness

- `GET /health` always returns HTTP 200. The body's `status` field is
  `healthy` (DB ping under 2s and schema docs loaded), `degraded` (DB
  unreachable or docs failed to load), or `unhealthy` (unused today).
  Use this for status-page rendering.
- `GET /ready` is the binary gate: HTTP 200 when `healthy`, HTTP 503
  otherwise. Use this for orchestrator readiness probes.

Body shape:

```json
{
  "status": "healthy",
  "checks": {
    "db_pool": { "status": "healthy", "latency_ms": 4, "pool_status": "connected" },
    "schema_docs": { "status": "healthy", "field_count": 131 }
  },
  "transport": "streamable_http",
  "tool_count": 19,
  "checked_at": "2026-05-14T04:30:00Z"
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
