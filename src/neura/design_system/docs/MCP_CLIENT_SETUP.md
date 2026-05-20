# Neura Design-System MCP Server — Client Setup

Neura hosts a Model Context Protocol (MCP) server that exposes the
design-system database to remote AI agents. The server is
bearer-auth-gated and rides on the **Streamable HTTP** transport — the
current MCP spec (SSE is legacy and is not used here). Read tools
accept either the shared service token (`API_AUTH_TOKEN`) or a
per-user bearer; **write tools require a per-user bearer token**.
58 tools total — 30 reads, 28 writes — covering blocks
(components → sections → screens → pages → flows), tokens, sequences,
actions, block code, and AI image generation (`trigger_shotgun`).

> **Reading this as an agent?** This page is the entry point for
> configuring the Neura design-system MCP server. You need one thing
> to proceed: a bearer token. Get one by asking your principal user
> to visit `https://neura.abhirupghosh.com/settings/api-keys` in their
> browser, generate a token, and paste it into your environment as
> `NEURA_API_TOKEN`. Then continue with the Quick start below.
> Skip to **[Agent quickstart](#agent-quickstart)** for the
> 30-second tool-inventory orientation.

## Agent quickstart

You're connecting to the canonical design-system database for
Neura — the single source of truth for **components**,
**sections**, **screens**, **pages**, **flows**, **sequences**,
**actions**, and **design tokens**. Every UI surface in the Neura
product is composed from these primitives. The MCP gives you read +
write access so you can list/inspect existing blocks, seed new
drafts, compose them into the hierarchy, attach generated code,
trigger AI image variants for review, and record approval feedback.

### Auth model in one paragraph

Two bearer flavours work simultaneously:

1. **Shared service token** (`API_AUTH_TOKEN`) — coarse, single
   rotation point. Grants reads only. Calling any write tool with it
   returns `client/write_requires_user_token`.
2. **Per-user token** (`users.api_token`) — minted via
   `POST /api/me/api-token` after Better Auth sign-in (UI:
   `https://neura.abhirupghosh.com/settings/api-keys`). Grants reads and
   writes. Logs as `client_id=user:<uuid>` for grep-able audit
   trails.

If you have only the shared token, you can still browse the entire
library. To create, mutate, delete, generate, or refresh, mint a
per-user token first.

### Tool inventory (58 total)

#### Reads (30) — shared or per-user token

**Blocks (11)** — the canonical hierarchy:

| Tool | What it does |
|------|--------------|
| `search_components` | Lexical ILIKE search over a component's prose fields. |
| `list_components` | Paginated list with `category` filter. |
| `get_component` | Full `component_full` row (denormalized view). |
| `list_sections` | Paginated list of sections. |
| `get_section` | `section_full` with nested components, slot, position. |
| `list_screens` | Paginated list of screens. |
| `get_screen` | `screen_full` with sections in order. |
| `list_pages` | Paginated list of pages. |
| `get_page` | `page_full` with screens (default first). |
| `list_flows` | Paginated list of flows. |
| `get_flow` | `flow_full` with pages in journey order. |

**Tokens (3)**: `list_tokens`, `get_token`, `list_token_families`.

**Sequences (2)**: `list_sequences`, `get_sequence` (returns the
ordered step tree).

**Actions (2)**: `list_actions` (filter by `(owner_kind,
owner_slug)`), `get_action` (by UUID).

**Block code (4)** — generated code attached to a block:
`get_block_code` (current version for a `(target_kind, slug,
language)`), `list_block_code` (every block that has code in a
language), `list_block_code_history` (all versions for one block),
`get_block_code_by_id` (single row by UUID).

**Shotgun runs (2)** — AI image generation runs: `get_shotgun_run`,
`list_shotgun_runs` (per-block, newest first).

**Prototype feedback (1)**: `list_prototype_feedback` — every
reviewer's verdict on one prototype variant.

**Canonical image (1)**: `get_canonical_image` resolves the
`is_live_rendition=TRUE` prototype for any `(kind, slug)`.

**Schema docs (3)** — offline, no DB roundtrip: `search_schema_docs`,
`get_schema_field` (single `(table, field)`), `fetch_docs` (full
markdown doc by slug).

**Introspection (1)**: `list_block_schemas` — returns the
Pydantic-generated JSON Schema (required fields + property types) so
you can assemble valid `create_*` payloads.

#### Writes (28) — per-user token required

**Block creates (8)** — every create stamps `status='draft'`:
`create_component`, `create_section`, `create_screen`,
`create_page`, `create_flow`, `create_sequence`, `create_token`,
`create_action`.

**Composition adds (5)** — auto-append at `position = max + 1`
unless `position` is passed explicitly: `add_section_component`,
`add_screen_section`, `add_flow_page`, `add_flow_flow` (v2.3+, nests
a child flow under a parent), `add_sequence_step` (tree-shaped via
`parent_step_id` self-ref).

**Block code write (1)**: `set_block_code(target_kind, slug,
language, source, status='draft')` — append-only with `is_current`
flip in one transaction. A partial unique index makes the flip
atomic.

**Image generation (2)**:

- `trigger_shotgun(target_kind, slug, count=5, focus_prompt?,
  parent_run_id?, image_size?)` — generates AI image variants for
  human review. Returns the run id + per-variant prototype ids.
- `submit_prototype_feedback(prototype_id, vote?, rank?, comment?)`
  — records a reviewer's verdict so the shotgun loop can converge.

**Block deletes (7)** — soft (`hard=false`, default) sets
`status='deprecated'`; hard issues `DELETE FROM` with structured FK
protection. Approved rows require `force=true`:
`delete_component`, `delete_section`, `delete_screen`,
`delete_page`, `delete_flow`, `delete_sequence`, `delete_token`
(tokens have no status column — soft collapses to hard).

**Link removes (4)** — re-densify sibling positions in the same
transaction so `1..N` invariant holds: `remove_section_component`,
`remove_screen_section`, `remove_flow_page`, `remove_sequence_step`
(takes the step's row UUID, not a slug).

**Admin (1)**: `refresh_views` — refreshes the five `*_full`
materialized views. Per-user gated, accessible to every authenticated
Neura user (no admin role required). Call it after seeding a batch
of rows so `list_*` / `search_*` see them immediately instead of
waiting for the cron tick.

### Things this MCP cannot do

- **DDL / SQL schema migrations.** Adding a column, table, or index
  is a raw `migrations/NNN_*.sql` file applied manually via `psql
  "$DESIGN_SYSTEM_DATABASE_URL" -f …`. See the repo's
  `migrations/README.md`. The MCP can only write rows into existing
  tables.
- **Change the Pydantic field set.** Which columns exist on a
  component vs section is fixed at the model layer in
  `src/neura/design_system/models.py`. `list_block_schemas` reports
  the live shape; if a field you need is missing, that's a code
  change, not an MCP call.
- **Promote a draft past `status='draft'`.** Every MCP write stamps
  `draft`. Approval (`draft → approved`) is a human UI action only —
  there is no `approve_component` tool. This is by design: the
  status gate is sacred, MCP cannot un-approve or auto-approve rows.

### Worked example: seed → render → review

A minimal session that goes from zero to a reviewer-ready variant:

```jsonc
// 1. See what already exists in the action category.
{ "name": "list_components",
  "arguments": { "category": "action", "include_drafts": true, "limit": 5 } }

// 2. Inspect one to confirm shape.
{ "name": "get_component", "arguments": { "slug": "button" } }

// 3. Attach code to it (per-user token required from here on).
{ "name": "set_block_code",
  "arguments": {
    "target_kind": "component",
    "slug": "button",
    "language": "tsx",
    "source": "export const Button = (props) => <button {...props} />;"
  } }

// 4. Fan out 5 AI image variants for human review.
{ "name": "trigger_shotgun",
  "arguments": { "target_kind": "component", "slug": "button", "count": 5 } }

// 5. Record a reviewer's verdict on one variant (prototype_id comes
//    from the trigger_shotgun response).
{ "name": "submit_prototype_feedback",
  "arguments": {
    "prototype_id": "00000000-0000-0000-0000-000000000000",
    "vote": "approve",
    "comment": "Hover state pops well."
  } }

// 6. Make the new draft block surface in the view-backed read tools
//    without waiting for the cron tick.
{ "name": "refresh_views", "arguments": { "kinds": ["component"] } }
```

### Deeper reference

Two MCP resources ship inline with the deployment — no extra HTTP
call, no live DB read:

- `design-system://agent-guide` (markdown) — opinionated navigation
  tips: which tool to reach for first, how the slug/kind contract
  works, the status gate rule, position invariants, common pitfalls.
- `design-system://schema-doc` (markdown) — every table and column,
  with descriptions and FK relationships. Pair with `fetch_docs` or
  `search_schema_docs` to drill into a specific field.

Fetch them via your MCP client's `resources/read` request. They're
the source of truth for field-level questions; the inventory above
is the index, the resources are the manual.

## Quick start (60 seconds)

You need two values:

1. **MCP URL** — `https://api.neura.abhirupghosh.com/mcp/design-system/` (note the trailing slash — required to avoid a redirect)
2. **Bearer token** — see [API keys](#api-keys) below to obtain one.

### Claude Code

Add the server to your project's `.mcp.json` (or the user-scope
`~/.claude/mcp.json`):

```json
{
  "mcpServers": {
    "neura-design-system": {
      "type": "http",
      "url": "https://api.neura.abhirupghosh.com/mcp/design-system/",
      "headers": { "Authorization": "Bearer ${NEURA_API_TOKEN}" }
    }
  }
}
```

Then export the token before launching:

```bash
export NEURA_API_TOKEN=<paste-token-here>
claude
```

### Codex CLI

```toml
# ~/.codex/config.toml
[mcp_servers.neura-design-system]
type = "http"
url = "https://api.neura.abhirupghosh.com/mcp/design-system/"
headers = { Authorization = "Bearer ${NEURA_API_TOKEN}" }
```

### Cursor / generic MCP client

Same `.mcp.json` shape as Claude Code above — most clients accept the
canonical Streamable-HTTP config.

### Verify it works

In a fresh agent session, ask:

> *"List the first 5 design-system components."*

The agent should call `list_components` and return real rows. If you
see:

- `401 unauthorized` → token is wrong or env var unset.
- structured error `external/db_unavailable` → Neura backend is
  rebooting; retry in ~30 s.
- no tools visible → check the client logs; the most common cause is
  the bearer header not being forwarded.

You can also probe the health endpoint directly:

```bash
curl -H "Authorization: Bearer $NEURA_API_TOKEN" \
  https://api.neura.abhirupghosh.com/mcp/design-system/health
```

A healthy response is HTTP 200 with `"status": "healthy"`.

## Endpoint

| Field           | Value                                                          |
|-----------------|----------------------------------------------------------------|
| URL             | `https://api.neura.abhirupghosh.com/mcp/design-system/`          |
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
      "url": "https://api.neura.abhirupghosh.com/mcp/design-system/",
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
      "url": "http://localhost:8000/mcp/design-system/",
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

### Refreshing materialized views

`list_<kind>` and `search_*` read from `*_full` materialized views, not
the base tables. The base tables (`components`, `sections`, etc.) see a
new row the moment `create_<kind>` returns success — so `get_<kind>(slug)`
is strongly consistent — but the `_full` views lag until the next
refresh.

To make a fresh write visible to the view-backed tools without waiting
for a cron tick, call `refresh_views`. Per-user token required (same
gate as the write tools), accessible to every authenticated Neura
user, no admin role needed.

```json
// Refresh all five
{ "name": "refresh_views", "arguments": {} }

// Refresh just the component view
{ "name": "refresh_views", "arguments": { "kinds": ["component"] } }
```

Response shape:

```json
{
  "refreshed": [
    {
      "kind": "component",
      "view": "component_full",
      "mode": "concurrent",
      "status": "ok",
      "duration_ms": 142
    },
    {
      "kind": "section",
      "view": "section_full",
      "mode": "non_concurrent",
      "status": "ok",
      "duration_ms": 73
    },
    {
      "kind": "screen",
      "view": "screen_full",
      "mode": "concurrent",
      "status": "error",
      "duration_ms": 12,
      "error": { "type": "PostgresError", "message": "..." }
    }
  ],
  "total_ms": 227,
  "refreshed_at": "2026-05-14T17:30:00Z"
}
```

- `mode: "concurrent"` — the view had a unique index, so the refresh
  used `REFRESH MATERIALIZED VIEW CONCURRENTLY` and readers were never
  blocked.
- `mode: "non_concurrent"` — the view lacked a covering unique index;
  the refresh fell back to the blocking form, which holds an
  `AccessExclusiveLock` for the refresh duration (typically tens of
  ms). Readers querying the same view during that window will wait.
- `status: "error"` — that specific view failed. The others were still
  attempted; per-view errors are non-fatal. `total_ms` is always
  populated.

The tool refuses calls that ask for more than five distinct kinds
(defensive against duplicate values or accidental list-of-lists), and
rejects shared-token callers with
`{"error": {"category": "client", "code": "write_requires_user_token", ...}}`.

Curl example (uses the same bearer-auth flow as any other tool):

```bash
curl -sS -X POST https://api.neura.abhirupghosh.com/mcp/design-system \
  -H "Authorization: Bearer $NEURA_USER_TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "refresh_views",
      "arguments": { "kinds": ["component", "section"] }
    }
  }'
```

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
  "tool_count": 58,
  "checked_at": "2026-05-14T04:30:00Z"
}
```

## Tools exposed (58 total — 30 reads + 28 writes)

Breakdown of the 28 writes: 8 block creates + 1 action create + 5
composition adds + 1 `set_block_code` + 2 image generation
(`trigger_shotgun`, `submit_prototype_feedback`) + 7 block deletes +
4 link removes + 1 `refresh_views` admin call. The 30 reads cover
blocks, tokens, sequences, actions, block code, shotgun runs,
prototype feedback, schema docs, the canonical-image resolver, and
introspection (`list_block_schemas`).

Read tools accept either the shared `API_AUTH_TOKEN` or a per-user
bearer. Write tools require a per-user bearer (see "Creating blocks"
below). Default `status` filter on read tools is `approved` (per
`AGENT_DB_GUIDE.md`'s "the status gate is sacred" rule). Pass
`status=null` or `status="draft"` to override.

**Production state (May 2026):** today every block carries
`status='draft'` because the human-approval workflow has not yet been
run on the AI-seeded library. The default `approved`-only filter
therefore returns 0 rows for `list_*` / `search_*` calls on most
families. To see the draft library, pass `include_drafts=true` on any
`list_*` or `search_*` tool:

```json
{ "name": "list_components", "arguments": { "include_drafts": true } }
```

`include_drafts=true` widens the gate to `status IN ('approved', 'draft')`
— deliberately NOT `proposed`, `rejected`, or `deprecated`, which carry
distinct workflow meaning. An explicit `status=...` always wins over the
flag, so power users can still narrow to a single status (or use
`status=null` to bypass the gate entirely).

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

### Actions

| Tool           | Description                                                       |
|----------------|-------------------------------------------------------------------|
| `list_actions` | Actions filtered by ``(owner_kind, owner_slug)`` (or full table). |
| `get_action`   | Single action row by UUID.                                        |

### Prototypes

| Tool                  | Description                                                            |
|-----------------------|------------------------------------------------------------------------|
| `get_canonical_image` | Resolves the `is_live_rendition=TRUE` prototype for any `(kind, slug)`. |

### Schema docs (offline; no DB roundtrip)

| Tool                 | Description                                                |
|----------------------|------------------------------------------------------------|
| `search_schema_docs` | Substring search across committed `schema-docs.json`.      |
| `get_schema_field`   | Docs for a single `(table, field)` pair.                   |

### Operations

| Tool             | Description                                                                  |
|------------------|------------------------------------------------------------------------------|
| `refresh_views`  | Refresh the five `*_full` materialized views (subset via `kinds`). Per-user. |

### Deleting blocks and links

11 destructive tools, all gated by **per-user token** (the shared
service token is rejected with `client/write_requires_user_token`,
same as creates).

#### Block deletes (7)

| Tool                | Mode               | Notes                                              |
|---------------------|--------------------|----------------------------------------------------|
| `delete_component`  | soft / hard        | Inbound FK from `section_components.component_id`. |
| `delete_section`    | soft / hard        | Inbound FK from `screen_sections.section_id`.      |
| `delete_screen`     | soft / hard        | No hard inbound FKs in current schema.             |
| `delete_page`       | soft / hard        | Inbound FK from `flow_pages.page_id`.              |
| `delete_flow`       | soft / hard        |                                                    |
| `delete_sequence`   | soft / hard        | Inbound FK from `sequence_steps.sequence_id`.      |
| `delete_token`      | soft collapses     | `design_tokens` has no `status` column.            |

**Soft vs hard.**

- **Soft delete (default, `hard=false`)** sets `status='deprecated'`.
  The row stays addressable and reversible via a future
  `update_block_status` tool. Read tools that gate on
  `status='approved'` (or the wider `include_drafts` set) stop
  returning the row.
- **Hard delete (`hard=true`)** issues `DELETE FROM` and is the only
  path that physically removes the row. When an inbound `ON DELETE
  RESTRICT` FK still points at the target, the response is:

  ```json
  {
    "error": {
      "category": "client",
      "code": "foreign_key_referenced",
      "message": "Cannot hard-delete component: …",
      "references": [
        { "table": "section_components", "column": "component_id", "count": 1 }
      ]
    }
  }
  ```

  Run the matching `remove_*` tool(s) listed in `references` first,
  then retry.

**Approval gate.** Approved rows (`status='approved'`) are protected
behind `force=true`. Without `force=true` you get:

```json
{ "error": { "category": "client", "code": "approved_row_requires_force", "message": "…" } }
```

This mirrors the create-side rule that MCP writes always force
`status='draft'` — humans approve, MCP never un-approves a row by
accident.

**Tokens (`delete_token`)** are different: the `design_tokens` table
has no `status` column, so soft and hard collapse into the same
`DELETE`. The response carries `soft_collapsed_to_hard=true` when the
caller passes `hard=false` so the override is visible. The `force`
argument is accepted for API symmetry but ignored — there's no
approval gate to override.

**Idempotency.** All deletes are no-op safe:

- Deleting a missing slug returns `{ deleted: false, was_present: false }`.
  Not an error.
- Soft-deleting an already-deprecated row returns
  `{ deleted: true, was_present: true, was_already_deprecated: true }`
  and does not write a fresh revision.

**Audit trail.** Every successful delete writes a `revisions` row in
the same transaction with `creation_strategy='deleted'` and a payload
of `{action, mode, force, prior_status}` so the journal records every
state change.

#### Link removes (4)

| Tool                       | Removes from        | Position re-densified within         |
|----------------------------|---------------------|--------------------------------------|
| `remove_section_component` | `section_components`| parent `section_id`                  |
| `remove_screen_section`    | `screen_sections`   | parent `screen_id`                   |
| `remove_flow_page`         | `flow_pages`        | parent `flow_id`                     |
| `remove_sequence_step`     | `sequence_steps`    | (sequence, parent_step_id) sibling   |

Hard delete by default — link tables don't carry a status workflow.

**Re-densification.** Per the AGENT_DB_GUIDE invariant, positions are
dense `1..N` within a parent. After removing a middle row, the remover
issues a single `UPDATE … SET position = position - 1` in the same
transaction so the remaining siblings stay 1..N-1. Future writers
that check density will not fail.

```text
Before:  [1: A, 2: B, 3: C]
remove_section_component(section, B)
After:   [1: A, 2: C]
```

**Step removes.** `remove_sequence_step` takes the step's row UUID
(steps don't carry unique slugs within a sequence — fetch the id via
`get_sequence` and pass it). Re-densification respects the tree shape:
positions are dense within a `(sequence_id, parent_step_id)` sibling
group, not across the whole sequence.

**Idempotency.** Removing a non-existent link returns
`{ removed: false, was_present: false }`. Not an error.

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

## API keys

Today the MCP server authenticates against a **single shared service
token** — the same `API_AUTH_TOKEN` env var that gates
`/api/design-system/*` on the Neura deployment. There is no
self-service portal yet.

### How to get a token

Pick the path that matches your situation:

- **Internal service on the Neura Railway project** — read the token
  directly from your service's env. If your service is linked to the
  same project as `neura-api`, Railway exposes shared service variables
  to you.
- **Developer machine (1Password user)** — the current value lives in
  *1Password → Neura → `API_AUTH_TOKEN`*. Paste it into your
  shell as `NEURA_API_TOKEN` and you're done.
- **New external consumer** — request a rotation (see below) so the
  outgoing value can be retired cleanly.

### Rotating the shared token

```bash
# 1. Generate a strong token (URL-safe, 64 chars)
openssl rand -base64 48 | tr -d '=+/' | cut -c1-64

# 2. Push it to Railway production
railway link neura
railway environment production
railway service neura-api
railway variables --set "API_AUTH_TOKEN=<new-value>"
railway redeploy -y --service neura-api

# 3. Update 1Password and every consumer's env / .mcp.json
```

After step 2, every existing client gets `401 unauthorized` until they
pick up the new value. Coordinate the cutover.

### Per-user tokens (recommended)

The MCP server accepts **two** kinds of bearer simultaneously:

1. The shared `API_AUTH_TOKEN` (above) — coarse, single rotation
   point.
2. A **per-user token** stored in `users.api_token`. Any active
   Neura user (created via Better Auth or seeded by
   `scripts/seed_users.py`) can hold one. Same column that already
   gates the REST routes via `api_auth_dependency` in
   `neura.server.api_auth`; the MCP middleware now performs the same
   DB fallback.

Auth resolution on every MCP request:

```
Bearer <token>
  ├─ matches API_AUTH_TOKEN?       → accept (logs as tok:<hash12>)
  └─ row in users.api_token AND
     is_active = TRUE?              → accept (logs as user:<uuid>)
  └─ otherwise                      → 401
```

Inactive users are rejected even if their token still matches —
revocation is a flip of `is_active` (or a `--revoke` below).

#### Get your token

- **Easiest** (recommended) — visit
  `https://neura.abhirupghosh.com/settings/api-keys` and click "Generate
  Token". Copy the value once; it's shown only at mint time.
- **Operator CLI** — `scripts/user-api-token.py` (existing flow,
  for admins managing tokens for other users).

```bash
# Print the current token for a user.
uv run python scripts/user-api-token.py --email you@abhirupghosh.com

# Rotate to a fresh 64-char hex token. The new value is printed
# exactly once — capture it before the script exits.
uv run python scripts/user-api-token.py --email you@abhirupghosh.com --rotate

# Revoke (sets api_token = NULL; client gets 401 immediately).
uv run python scripts/user-api-token.py --email you@abhirupghosh.com --revoke
```

Requires `DATABASE_URL` (or `MYSQL_*`) env vars in your shell — point
at the Neura production DB to issue production tokens. The script is
operator-only by design; there is no public mint endpoint.

Once you have a token, paste it into `$NEURA_API_TOKEN` in your
client's env — every `.mcp.json` example above works unchanged.

#### Why prefer per-user over shared?

- **Independent rotation** — rotate your own key without breaking
  every other consumer.
- **Grep-able logs** — accepted requests log `client_id=user:<uuid>`,
  so support traces map cleanly to a Better-Auth identity.
- **Cheap revocation** — flip `is_active` or run `--revoke`; effect is
  immediate (no in-process cache).

## Creating blocks

Six block-create tools (`create_component` / `create_section` /
`create_screen` / `create_page` / `create_flow` / `create_sequence`),
one token-create tool (`create_token`), and one action-create tool
(`create_action`) seed the design system. Five link-table tools
(`add_section_component` / `add_screen_section` / `add_flow_page` /
`add_flow_flow` / `add_sequence_step`) compose them into the hierarchy.

**Auth requirement.** Writes require a **per-user bearer token**. The
shared `API_AUTH_TOKEN` is read-only — calling a write tool with it
returns `{"error": {"category": "client", "code":
"write_requires_user_token", ...}}`. Mint a per-user token from
`/settings/api-keys`.

**Draft-only.** Every create stamps `status='draft'`. Approval is a
human UI action, not an MCP write. The input schemas advertised via
`list_block_schemas` do not include a `status` field; an `extra="forbid"`
guard rejects callers that try to slip it in.

**Materialized view lag.** The base tables (`components`, `sections`,
etc.) see new rows immediately, so `get_<kind>(slug)` returns the new
row right after a successful create. The `*_full` materialized views
queried by `list_<kind>` / `search_*` lag by however long the next
view refresh takes (cron-driven; see `_HEALTH_TODO.md`).

### Discover the schema first

Call `list_block_schemas` to learn which fields are required:

```json
{ "name": "list_block_schemas", "arguments": { "kind": "component" } }
```

The response is a Pydantic-generated JSON Schema with `required` /
`properties`. Use it to assemble the payload.

### One-line example per kind

```jsonc
// create_component
{
  "name": "create_component",
  "arguments": {
    "payload": {
      "slug": "primary-button",
      "name": "Primary Button",
      "when_used": "Highlights the primary action on a page or modal.",
      "how_behaves": "Solid fill, hover lifts elevation, focus shows ring.",
      "interactions": "Enter/Space activates; Tab focuses; 44px touch target.",
      "information": "Renders a label, optional leading icon.",
      "category": "action"
    }
  }
}

// create_section (slug FK to parent_section)
{ "name": "create_section", "arguments": { "payload": { "slug": "topbar", "name": "Topbar",
  "when_used": "...", "how_behaves": "...", "interactions": "...", "information": "...",
  "shell_area": "header" } } }

// create_screen (slug FK to page)
{ "name": "create_screen", "arguments": { "payload": { "slug": "inbox-default", "name": "Inbox",
  "when_used": "...", "how_behaves": "...", "interactions": "...", "information": "...",
  "page_slug": "inbox", "is_default_screen": true } } }

// create_page
{ "name": "create_page", "arguments": { "payload": { "slug": "inbox", "name": "Inbox",
  "when_used": "...", "how_behaves": "...", "interactions": "...", "information": "...",
  "route_path": "/inbox" } } }

// create_flow (no prose fields — flows use persona / surface / criteria instead)
{ "name": "create_flow", "arguments": { "payload": { "slug": "onboarding", "name": "Onboarding",
  "description": "First-run setup for a new account.", "surface": "extension" } } }

// create_sequence (endpoints are (kind, slug) pairs)
{ "name": "create_sequence", "arguments": { "payload": { "slug": "submit-reply", "name": "Submit reply",
  "description": "Agent reviews and submits an AI suggestion.",
  "user_goal": "Send the reply.", "when_used": "Auto-reply confidence ≥ 80%." } } }

// create_token (no slug — uniqueness on family + name)
{ "name": "create_token", "arguments": { "payload": { "family": "color",
  "name": "brand/500", "value": { "hex": "#4f46e5" } } } }

// add_section_component (positions are dense 1..N within parent)
{ "name": "add_section_component", "arguments": { "payload": { "section_slug": "topbar",
  "component_slug": "primary-button", "position": 1, "slot_name": "main" } } }

// add_screen_section
{ "name": "add_screen_section", "arguments": { "payload": { "screen_slug": "inbox-default",
  "section_slug": "topbar", "position": 1 } } }

// add_flow_page
{ "name": "add_flow_page", "arguments": { "payload": { "flow_slug": "onboarding",
  "page_slug": "inbox", "position": 1 } } }

// add_sequence_step (parent_step_id self-ref for tree shape; UUIDs not slugs)
{ "name": "add_sequence_step", "arguments": { "payload": { "sequence_slug": "submit-reply",
  "position": 1, "action_id": "00000000-...", "on_kind": "component",
  "on_id": "00000000-..." } } }

// add_flow_flow (nest a child flow under a parent; v2.3+)
{ "name": "add_flow_flow", "arguments": { "payload": { "parent_slug": "first-login",
  "child_slug": "create-workspace", "branch_label": "happy_path", "position": 1 } } }

// create_action (polymorphic owner; uniqueness on owner_kind+owner_id+name)
{ "name": "create_action", "arguments": { "payload": { "owner_kind": "component",
  "owner_slug": "primary-button", "name": "submit_reply", "kind": "click",
  "event_name": "reply.submitted" } } }
```

### Error codes specific to writes

| Code                        | Category | Meaning                                                |
| --------------------------- | -------- | ------------------------------------------------------ |
| `write_requires_user_token` | client   | Caller used the shared token; mint per-user.           |
| `slug_already_exists`       | client   | Slug collides with an existing row.                    |
| `foreign_key_not_found`     | client   | An FK slug (`page_slug`, etc.) doesn't resolve.        |
| `token_already_exists`      | client   | `(family, name)` collides.                             |
| `action_already_exists`     | client   | `(owner_kind, owner_id, name)` collides on actions.    |
| `invalid_endpoint`          | client   | Sequence start/end kind+slug must be set together.     |
| `position_taken`            | client   | Link-table position already occupied; use suggested.   |
| `position_not_dense`        | client   | Position would leave a gap; use suggested.             |
| `position_below_one`        | client   | Positions are 1-indexed.                               |

## Why bearer-auth and not OAuth?

This server is intended for machine-to-machine use by trusted internal
agents (Claude Code, Codex, pepper, design-system-schema). Bearer
tokens — either the shared service token or per-user tokens from
`users.api_token` — give the right granularity without standing up
an OAuth dance. See [Per-user tokens](#per-user-tokens-recommended)
above for the recommended issuance flow.
