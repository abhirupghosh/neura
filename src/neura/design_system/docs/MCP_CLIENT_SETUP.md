# Neura Design-System MCP Server — Client Setup

> **Read these first three sections (~3 KB) and you can ship a 90%-case
> task.** The full tool reference at the bottom is reference, not
> required reading.

## 1. 30-second orientation

Neura hosts a Model Context Protocol (MCP) server that exposes the
design-system Postgres to remote AI agents over Streamable HTTP.

- **Endpoint:** `https://api.neura.abhirupghosh.com/mcp/design-system/` (trailing slash required).
- **Auth:** Bearer token in two tiers — shared `API_AUTH_TOKEN` for reads,
  per-user token (from `users.api_token`) for writes and destructive operations.
- **Surface:** **58** tools (26 read + 17 write + 7 delete + 4 link-remove +
  2 introspection + 1 refresh-views) plus **3** documentation resources.
  Sized to compose UI from canonical primitives without writing SQL.

To mint a per-user token, visit
[`https://neura.abhirupghosh.com/settings/api-keys`](https://neura.abhirupghosh.com/settings/api-keys),
generate a token, and paste it into your environment as `NEURA_API_TOKEN`.

## 2. Quick start (60 seconds)

### Claude Code

`.mcp.json` (project-scope) or `~/.claude/mcp.json` (user-scope):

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

### Codex CLI

```toml
# ~/.codex/config.toml
[mcp_servers.neura-design-system]
type = "http"
url = "https://api.neura.abhirupghosh.com/mcp/design-system/"
headers = { Authorization = "Bearer ${NEURA_API_TOKEN}" }
```

Then launch with the token in your env:

```bash
export NEURA_API_TOKEN=<paste-token-here>
claude   # or codex
```

### Verify

Ask the agent: *"List the first 5 design-system components, include drafts."*
It should call `list_components({ include_drafts: true })` and return real rows.

Common failure modes:

- `401 unauthorized` → token wrong or env var unset.
- structured error `external/db_unavailable` → Neura backend rebooting; retry ~30s.
- no tools visible → bearer header isn't being forwarded; check client logs.

Health probe:

```bash
curl -H "Authorization: Bearer $NEURA_API_TOKEN" \
  https://api.neura.abhirupghosh.com/mcp/design-system/health
```

## 3. Scenarios — task-oriented playbooks

The eight scenarios below cover the actual work an agent does against
this surface. Each is ≤25 lines. Skim, copy, ship.

### 3.1 Inspect a block

**Goal:** find a block, then load its full row.

```
1. list_components({ category: "action", include_drafts: true })
   → { items: [{slug: "button", name: "Button", …}], next_offset, total }
2. get_component({ slug: "button" })
   → { slug, name, when_used, how_behaves, interactions, …, components: [...] }
```

**Gotcha:** during bootstrap (May 2026) every block carries `status='draft'`.
The default `list_*` / `search_*` filter is `status='approved'`, so the
returned page will be empty unless you pass `include_drafts=true`. `get_<kind>(slug)`
reads from the base table, not the materialized view, so it returns the row
regardless of status.

### 3.2 Edit the children of a section

**Goal:** change a section's component list — add, remove, reorder, or
tweak `slot_name` / `props_override` / `agent_notes` on existing
children. **Use `set_children`.** It's the canonical batch composition
tool — one round trip, one transaction, diff computed server-side.

```
1. set_children({
     parent_kind: "section", parent_slug: "dashboard-hero",
     child_kind: "component",
     children: [
       { slug: "kpi-card", slot_name: "primary" },
       { slug: "trend-chart" },
       { slug: "filter-bar", slot_name: "header", props_override: { dense: true } },
     ],
   })
   → { added: [...], updated: [...], removed: [...], reordered: true,
       dry_run: false, parent: { id, slug, name, kind } }
```

**Why `set_children` over `add_section_component` + `remove_section_component`:**
- One round trip; atomic — no partial states on retry.
- Diff is computed server-side: caller describes the desired list, server
  figures out which junctions to INSERT / UPDATE / DELETE.
- Positions rewrite to match input order for free — no separate reorder call.
- Idempotent: re-sending the same payload yields `added=updated=removed=[]`.

**Worked examples — all three modes, copy-paste:**

```jsonc
// Add-only: append two new components to an empty section
{
  "name": "set_children",
  "arguments": {
    "parent_kind": "section", "parent_slug": "dashboard-hero",
    "child_kind": "component",
    "children": [
      { "slug": "kpi-card", "slot_name": "primary" },
      { "slug": "trend-chart" }
    ]
  }
}

// Reorder-only: same components, new order
{
  "name": "set_children",
  "arguments": {
    "parent_kind": "section", "parent_slug": "dashboard-hero",
    "child_kind": "component",
    "children": [
      { "slug": "trend-chart" },
      { "slug": "kpi-card", "slot_name": "primary" }
    ]
  }
}

// Mixed add + update + remove: insert "filter-bar", update kpi-card's slot,
// drop trend-chart implicitly by leaving it out
{
  "name": "set_children",
  "arguments": {
    "parent_kind": "section", "parent_slug": "dashboard-hero",
    "child_kind": "component",
    "children": [
      { "slug": "filter-bar", "slot_name": "header" },
      { "slug": "kpi-card", "slot_name": "secondary", "props_override": { "dense": true } }
    ]
  }
}
```

**Gotcha:** an empty `children` list **deletes every existing link** under
the parent. Pass `dry_run: true` first if you're uncertain — the server
returns the same `added/updated/removed/reordered` shape without
writing.

**Supported pairs:** `(section, component)`, `(screen, section)`,
`(flow, page)`, `(flow, flow)`. For `(flow, flow)`, every child must
share one `branch_label` — call `set_children` per branch.

**Per-step alternatives still exist:** `add_section_component`,
`remove_section_component`, etc. remain available for incremental edits
in long-running sessions (e.g. adding one component at a time as the
user clicks). For any reconcile-style edit, prefer `set_children`.

**Not supported by `set_children`:**
- `page → screen` — screens point at pages via FK (`screens.page_id`),
  not a junction. Use `create_screen` with `page_slug` to attach a new
  screen, or REST `PATCH /api/design-system/screens/{slug}` (body:
  `{"page_slug": "..."}`) to move an existing screen.
- `sequence → sequence_step` — sequence steps are tree-shaped
  (`parent_step_id` self-ref). Use `add_sequence_step` /
  `remove_sequence_step` for tree operations.

### 3.3 Publish a new component

**Goal:** seed a new component end-to-end and queue it for human approval.

```
1. list_block_schemas({ kind: "component" })
   → Pydantic JSON Schema with required fields + descriptions
2. create_component({ payload: { slug, name, when_used, how_behaves,
                                  interactions, information, category } })
   → row lands with status='draft' and a paired revisions audit row
3. set_block_code({ target_kind: "component", slug, language: "react_tsx",
                    source: "..." })
4. (optional) trigger_shotgun({ target_kind: "component", slug, n_variants: 6 })
   → poll get_shotgun_run(run_id) until status='complete'
5. Human approval happens in the Neura UI — MCP cannot promote past 'draft'.
```

**Gotcha:** writes require a per-user bearer; the shared `API_AUTH_TOKEN`
is rejected with `client/write_requires_user_token`. List-tool reads still
work with the shared token.

### 3.4 Update a token value

**Goal:** change the `value` (or `description` / `usage_notes`) of an
existing design token in place. The row UUID and audit lineage are
preserved.

```
1. update_token({
     family: "color",
     name: "brand/500",
     patch: { value: { hex: "#5b52f0" }, description: "warmer indigo" }
   })
   → returns the updated row
```

**Gotcha:** `patch` must carry at least one of `value` / `description` /
`usage_notes`. An empty `{}` raises `client/empty_patch` so a templating
slip doesn't silently no-op. Unknown `(family, name)` raises
`client/not_found`. The natural-key shape matches every other MCP write
that touches tokens; the UUID-keyed REST `PATCH
/api/design-system/tokens/{token_id}` still exists for legacy callers.

### 3.5 Regenerate variants with feedback

**Goal:** iterate a shotgun run — generate variants, leave feedback per
variant, then ask for a fresh batch shaped by that feedback.

```
1. trigger_shotgun({ target_kind: "component", slug,
                      n_variants: 6, prompt: "..." })
   → { run_id, status: "queued" }
2. get_shotgun_run({ run_id }) (poll until status='complete')
   → { variants: [{ prototype_id, image_url, …, feedback: [] }, ...] }
3. submit_prototype_feedback({ prototype_id, body: "more padding, less shadow" })
   (repeat per variant you want to steer)
4. trigger_shotgun({ target_kind: "component", slug,
                      n_variants: 6, parent_run_id: <prior run_id> })
   → fresh batch incorporates all submitted feedback on the parent run.
```

**Gotcha:** each variant costs ~$0.05 against the OpenAI image model; the
server caps `n_variants ≤ 12` per call. Polling `get_shotgun_run` returns
the full denormalised payload (variants + feedback per variant) — cheap
but verbose.

### 3.6 Find a token by family

**Goal:** discover what families exist, then list the tokens in one.

```
1. list_token_families() → ["color", "typography", "space", ...]
2. list_tokens({ family: "color" }) → { items: [...] }
3. get_token({ family: "color", name: "brand/500" }) → full row
```

**Gotcha:** `list_tokens` returns `[]` if `family` is not set — the
parameter looks optional in the schema but is effectively required.
There is **no separate `search_tokens` tool** (the Codex audit flagged
this as a naming-clarity issue); use the `family` filter on `list_tokens`
as the substitute. `list_token_families` is the discovery preamble.

### 3.7 Read the canonical screenshot for a block

**Goal:** fetch the live rendition (the one prototype row marked
`is_live_rendition=TRUE`) for any block kind.

```
1. get_canonical_image({ target_kind: "component", slug: "button" })
   → { image_url: "https://pub-…/prototypes/component/button.png",
       prototype_id, captured_at, … }
```

**Gotcha:** returns `null` if no live rendition exists yet; trigger a
shotgun run first or check `list_shotgun_runs({ target_kind, slug })` to
see what's been generated.

### 3.8 Bulk seed (Pepper-style)

**Goal:** seed a new flow tree — components, then sections, then screens,
then a page, then a flow with all its junctions — in one transaction.

```
1. seed_block_graph({
     tree: {
       tokens:     [{ family: "color", name: "brand-500", value: {hex: "#abc"} }],
       components: [{ slug: "stat-card", name: "Stat Card", when_used: "...", ... }],
       sections:   [{ slug: "metrics", name: "Metrics", ...,
                      components: [{ slug: "stat-card", slot_name: "main" }] }],
       screens:    [{ slug: "dashboard", name: "Dashboard", ...,
                      sections: [{ slug: "metrics" }] }],
       pages:      [{ slug: "home", screens: ["dashboard"] }],
       flows:      [{ slug: "onboard", pages: [{ slug: "home", is_entry: true }] }],
     },
     dry_run: true,        // preview the plan
     idempotency_key: "seed-onboard-2026-05-21"
   })
   → { tokens: { added: [...], updated: [], unchanged: [] }, ... }
2. seed_block_graph({ ...same tree, dry_run: false })
   → actually writes; second call with same idempotency_key short-circuits.
```

**How matching works:** every block matches by **natural key** — slug for
blocks, `(family, name)` for tokens. A match becomes an UPDATE with the
patch fields you set; a miss becomes an INSERT stamped `status='draft'`.
Junction rows reconcile by `(parent, child)` like `set_children` does:
new pairing = INSERT, existing pairing = UPDATE, missing pairing = DELETE,
positions rewrite to 1..N from input order.

**Idempotency:** if you pass `idempotency_key: "..."`, a row lands in the
`seed_runs` audit table at the end of the transaction. A second call with
the same key returns the recorded summary without touching the schema. A
failed run records `status='failed'` and is retryable.

**`dry_run: true`:** returns the full plan (added / updated / unchanged
per kind) and rolls the transaction back at the end — nothing is written.
Useful for reviewing a seed PR before it lands.

**Order doesn't matter** in the input — the writer walks the dependency
DAG itself: tokens → components → sections (+ section_components) →
screens (+ screen_sections) → pages → flows (+ flow_pages + flow_flows)
→ sequences. A child can reference a sibling that lives earlier in the
same payload; unknown slugs raise `foreign_key_not_found` with the
offending name in the message.

## 4. What MCP can't do

Hard limits worth knowing before you try:

- **No status promotion past `proposed`.** `submit_for_review` lifts a
  block from `draft` → `proposed`. The `proposed → approved` /
  `proposed → rejected` transitions stay human UI actions; no MCP tool
  exists for them.
- **No DDL.** Schema migrations live in the design-system Postgres role
  and are not exposed via MCP. New tables / columns require a real
  Alembic migration.
- **No `update_<block>` MCP tools yet.** REST has `PATCH
  /api/design-system/<kind>/{slug}` for partial block updates.
  `update_token` exists (natural-key), but block-level updates still go
  through REST.
- **For junction edits, use `set_children` or `seed_block_graph`** (batch
  composition writes — both add/update/remove/reorder in one transaction).
  The per-step `add_*` / `remove_*` tools stay available for incremental
  edits in long-running sessions but are no longer the recommended path.
- **Field schemas are Pydantic-bounded.** Each `create_<kind>` accepts only
  the fields advertised in `list_block_schemas({ kind })`. Extra keys are
  rejected by `extra="forbid"`; status is forced to `'draft'` server-side.

## 5. Tool reference

Read tools accept either the shared `API_AUTH_TOKEN` or a per-user bearer.
Write tools require a per-user bearer (see "API keys" below). The default
`status` filter on read tools is `approved`; pass `include_drafts=true` to
widen to `('approved', 'draft')` during the bootstrap phase, or
`status=null` to bypass the gate entirely.

<details>
<summary><strong>26 reads — click to expand</strong></summary>

### Blocks — component → section → screen → page → flow

| Tool                | Description                                                  |
|---------------------|--------------------------------------------------------------|
| `search_components` | Lexical ILIKE search over a component's prose fields.        |
| `get_component`     | Full `component_full` row (denormalized view).               |
| `list_components`   | Paginated list with `category` filter.                       |
| `get_section`       | `section_full` with nested components, slot, and position.   |
| `list_sections`     | Paginated list.                                              |
| `get_screen`        | `screen_full` with sections in order.                        |
| `list_screens`      | Paginated list.                                              |
| `get_page`          | `page_full` with screens (default first).                    |
| `list_pages`        | Paginated list.                                              |
| `get_flow`          | `flow_full` with pages in journey order.                     |
| `list_flows`        | Paginated list.                                              |

### Tokens

| Tool                  | Description                                  |
|-----------------------|----------------------------------------------|
| `list_tokens`         | Tokens filtered by `family` (required).      |
| `get_token`           | Single token by `(family, name)`.            |
| `list_token_families` | Distinct families with rows.                 |

### Sequences & actions

| Tool             | Description                                                 |
|------------------|-------------------------------------------------------------|
| `list_sequences` | `action_sequences` rows.                                    |
| `get_sequence`   | Sequence plus its ordered `sequence_steps` tree.            |
| `list_actions`   | Actions filtered by `(owner_kind, owner_slug)` (or all).    |
| `get_action`     | Single action row by UUID.                                  |

### Prototypes & block code

| Tool                       | Description                                                     |
|----------------------------|-----------------------------------------------------------------|
| `get_canonical_image`      | `is_live_rendition=TRUE` prototype for any `(kind, slug)`.      |
| `get_shotgun_run`          | Full denormalised run + variants + feedback.                    |
| `list_shotgun_runs`        | Runs filtered by `(target_kind, slug)` or all.                  |
| `list_prototype_feedback`  | Feedback for one `prototype_id`.                                |
| `get_block_code`           | Current code for `(target_kind, slug, language)`.               |
| `list_block_code`          | All current code rows for a block (all languages).              |
| `list_block_code_history`  | Full version history for `(target_kind, slug, language?)`.      |

### Schema docs (offline; no DB roundtrip)

| Tool                 | Description                                                |
|----------------------|------------------------------------------------------------|
| `search_schema_docs` | Substring search across committed `schema-docs.json`.      |
| `get_schema_field`   | Docs for a single `(table, field)` pair.                   |
| `fetch_docs`         | List doc registry entries (no arg) or fetch one by slug.   |
| `list_block_schemas` | Pydantic JSON Schemas for each `create_<kind>` payload.    |

</details>

<details>
<summary><strong>21 writes — click to expand</strong></summary>

All writes require a per-user bearer; shared-token callers receive
`client/write_requires_user_token`. Every create stamps `status='draft'`
and writes a paired `revisions` audit row in the same transaction.

### Bulk composition (preferred)

| Tool                | Description                                                                                                  |
|---------------------|--------------------------------------------------------------------------------------------------------------|
| `seed_block_graph`  | Bulk-seed a full block tree in one transaction (tokens → components → … → sequences + every junction).       |
| `set_children`      | Reconcile a parent's child list to a desired state (add + update + remove + reorder, atomic).                |

`seed_block_graph` is the new **canonical path** for spinning up a flow's
worth of blocks from one payload — tokens, components, sections, screens,
pages, flows, sequences, plus every junction between them, all under one
`async with conn.transaction()`. Each block matches an existing row by
natural key (slug; or `(family, name)` for tokens) so re-running the same
tree is a no-op. `dry_run: true` prints the plan without writing.
`idempotency_key: "..."` short-circuits a successful re-run via the
`seed_runs` audit table.

`set_children` is the canonical path for editing a parent block's
junction children in isolation (after the initial seed). Per-pair-supported:
`(section, component)`, `(screen, section)`, `(flow, page)`, `(flow, flow)`.
Diff is computed by matching input children to existing junctions by the
**child block's slug** — new slug = INSERT, same slug = UPDATE, missing
slug = DELETE. Positions rewrite to 1..N from input order. Use
`dry_run: true` to preview the diff without writing. Empty `children: []`
deletes every
existing link under the parent.

### Block creates

| Tool                | Description                                              |
|---------------------|----------------------------------------------------------|
| `create_component`  | Insert a `components` row.                               |
| `create_section`    | Insert a `sections` row.                                 |
| `create_screen`     | Insert a `screens` row (FK to page by slug).             |
| `create_page`       | Insert a `pages` row.                                    |
| `create_flow`       | Insert a `flows` row (no prose fields).                  |
| `create_sequence`   | Insert an `action_sequences` row.                        |
| `create_token`      | Insert a `design_tokens` row by `(family, name)`.        |
| `update_token`      | Patch a token by natural key (family, name). Empty patch → `empty_patch`. Mirrors REST `PATCH /tokens/{id}`. |
| `create_action`     | Insert an `actions` row (polymorphic owner).             |

### Junctions (link tables, incremental)

For batch composition (add + update + remove + reorder in one call),
use `set_children` above. The per-step `add_*` tools below stay
available for incremental edits — useful in long-running sessions that
add children one at a time as a user interacts.

| Tool                    | Links                                              |
|-------------------------|----------------------------------------------------|
| `add_section_component` | `section_components` (`section_id` → `component_id`) |
| `add_screen_section`    | `screen_sections` (`screen_id` → `section_id`)     |
| `add_flow_page`         | `flow_pages` (`flow_id` → `page_id`)               |
| `add_flow_flow`         | `flow_flows` (parent/child flow nesting)           |
| `add_sequence_step`     | `sequence_steps` (tree-shaped within a sequence)   |

### Block code & prototypes

| Tool                                | Description                                       |
|-------------------------------------|---------------------------------------------------|
| `set_block_code`                    | Upsert new current version of `(block, language)`.|
| `trigger_shotgun`                   | Kick off N image variants for `(target_kind, slug)`.|
| `submit_prototype_feedback`         | Leave structured feedback on one variant.         |
| `promote_prototype_to_canonical`    | Flip one variant to `is_live_rendition=TRUE` and demote the prior canonical (one transaction). Mirrors REST `PATCH /prototypes/{id}`. |

### Lifecycle

The MCP write surface owns the `draft → proposed` transition — that's
the moment a designer agent hands a row off to a human reviewer.
Approval past `proposed` (to `approved` or `rejected`) stays a human UI
action; MCP cannot promote a row that far.

| Tool                  | Description                                                                                              |
|-----------------------|----------------------------------------------------------------------------------------------------------|
| `submit_for_review`   | Lift a block's status from `draft` → `proposed`. Re-submit or post-approval submit → `invalid_state`.    |

`submit_for_review` accepts `target_kind` ∈ {component, section, screen,
page, flow, sequence}. **Tokens are not supported** — the `design_tokens`
table has no `status` column (it's an append-only registry); passing
`target_kind='token'` is rejected at the input layer.

</details>

<details>
<summary><strong>7 deletes + 4 link-removes — click to expand</strong></summary>

All destructive tools require a per-user bearer. Idempotent: missing
target returns `{deleted: false, was_present: false}`, not an error.
Every successful delete writes a `revisions` row with
`creation_strategy='deleted'`.

### Block deletes

| Tool                | Mode               | Notes                                              |
|---------------------|--------------------|----------------------------------------------------|
| `delete_component`  | soft / hard        | Inbound FK from `section_components.component_id`. |
| `delete_section`    | soft / hard        | Inbound FK from `screen_sections.section_id`.      |
| `delete_screen`     | soft / hard        | No hard inbound FKs in current schema.             |
| `delete_page`       | soft / hard        | Inbound FK from `flow_pages.page_id`.              |
| `delete_flow`       | soft / hard        |                                                    |
| `delete_sequence`   | soft / hard        | Inbound FK from `sequence_steps.sequence_id`.      |
| `delete_token`      | **physical only**  | `design_tokens` has no status column.              |

**Soft delete (default, `hard=false`):** sets `status='deprecated'`. The row
stays addressable. Read tools that gate on `status='approved'` (or the
wider `include_drafts` set) stop returning it.

**Hard delete (`hard=true`):** issues `DELETE FROM`. When an inbound
`ON DELETE RESTRICT` FK still points at the target, the response is:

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

Run the matching `remove_*` tool(s) first, then retry.

**Approval gate:** `status='approved'` rows are protected behind `force=true`.
Without it: `client/approved_row_requires_force`.

**Tokens are different:** the `design_tokens` table has no `status` column,
so `delete_token` is physical-only. The signature is the minimal
`(family, name)` form; previous `hard` and `force` parameters were no-ops
and were removed in the 2026-05 cleanup.

### Link removes

| Tool                       | Removes from        | Position re-densified within         |
|----------------------------|---------------------|--------------------------------------|
| `remove_section_component` | `section_components`| parent `section_id`                  |
| `remove_screen_section`    | `screen_sections`   | parent `screen_id`                   |
| `remove_flow_page`         | `flow_pages`        | parent `flow_id`                     |
| `remove_sequence_step`     | `sequence_steps`    | `(sequence_id, parent_step_id)` sibling |

After removing a middle row, positions re-densify in the same transaction:

```text
Before:  [1: A, 2: B, 3: C]
remove_section_component(section, B)
After:   [1: A, 2: C]
```

`remove_sequence_step` takes the step's UUID (steps have no slug);
fetch it via `get_sequence` first.

</details>

<details>
<summary><strong>1 admin / refresh — click to expand</strong></summary>

### `refresh_views`

Refresh the five `*_full` materialized views without waiting for the cron
tick. Per-user-gated, accessible to every authenticated Neura user.

```json
{ "name": "refresh_views", "arguments": {} }                       // refresh all
{ "name": "refresh_views", "arguments": { "kinds": ["component"] } } // refresh one
```

Returns per-kind status, refresh mode (`concurrent` vs `non_concurrent`),
and `duration_ms`. Concurrent refreshes never block readers;
non-concurrent ones briefly hold an `AccessExclusiveLock`. Per-kind errors
are non-fatal — other views are still attempted.

</details>

<details>
<summary><strong>3 MCP resources — click to expand</strong></summary>

Documentation resources are committed into the Neura wheel and serve
at request time with no DB roundtrip.

| URI                          | MIME              | Content                                |
|------------------------------|-------------------|----------------------------------------|
| `design-system://schema-doc` | `text/markdown`   | Full `design_system_schema_v2.md`.     |
| `design-system://agent-guide`| `text/markdown`   | The agent navigation guide.            |
| `design-system://field-docs` | `application/json`| Full `schema-docs.json` re-export.     |

</details>

### Operational contracts

<details>
<summary><strong>Structured error envelope, pagination, input limits — click to expand</strong></summary>

#### Error envelope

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

- `category=client` — caller-side problem; don't retry without changing inputs.
- `category=server` — unexpected error; full traceback logged under
  `correlation_id`. Raw SQL / asyncpg errors are never surfaced.
- `category=external` — dependency unavailable; always carries `retry_after_s`.

#### Pagination

Every `list_*` returns:

```json
{ "items": [...], "total": 76, "next_offset": 50, "limit": 50, "offset": 0 }
```

`next_offset` is null when the page returned the last rows.

#### Input limits (enforced before the tool body runs)

| Field   | Min | Max | Default |
|---------|-----|-----|---------|
| `limit` | 1   | 200 | 20 / 50 |
| `offset`| 0   | —   | 0       |
| `query` | 1   | 500 | —       |

#### Materialized-view consistency

`list_<kind>` and `search_*` read from `*_full` materialized views.
`get_<kind>(slug)` reads from base tables — strongly consistent after
`create_<kind>`. Use `refresh_views` to make a new row visible to
view-backed tools without waiting for cron.

#### Health & readiness

- `GET /health` — always HTTP 200; body's `status` field is `healthy` /
  `degraded` / `unhealthy`. Use for status-page rendering.
- `GET /ready` — HTTP 200 when `healthy`, 503 otherwise. Use for
  orchestrator readiness probes.

```json
{
  "status": "healthy",
  "checks": {
    "db_pool":     { "status": "healthy", "latency_ms": 4, "pool_status": "connected" },
    "schema_docs": { "status": "healthy", "field_count": 131 }
  },
  "transport": "streamable_http",
  "tool_count": 58,
  "checked_at": "2026-05-20T04:30:00Z"
}
```

#### Write-specific error codes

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

</details>

### API keys

<details>
<summary><strong>Shared-token + per-user-token issuance — click to expand</strong></summary>

The MCP server accepts two kinds of bearer simultaneously:

1. **Shared `API_AUTH_TOKEN`** — same env var that gates
   `/api/design-system/*`. Read-only. Single rotation point.
2. **Per-user token** stored in `users.api_token`. Required for all
   write / delete / remove / refresh tools. Same column that gates the
   REST routes via `api_auth_dependency`.

Auth resolution on every MCP request:

```
Bearer <token>
  ├─ matches API_AUTH_TOKEN?            → accept (logs as tok:<hash12>)
  └─ row in users.api_token AND
     is_active = TRUE?                  → accept (logs as user:<uuid>)
  └─ otherwise                          → 401
```

Inactive users are rejected even if their token still matches.

#### Get a per-user token (recommended)

- **Easiest:** visit `https://neura.abhirupghosh.com/settings/api-keys` and
  click "Generate Token". The value is shown once at mint time.
- **Operator CLI:** `scripts/user-api-token.py` (admin flow for managing
  tokens for other users):

```bash
uv run python scripts/user-api-token.py --email you@abhirupghosh.com          # print
uv run python scripts/user-api-token.py --email you@abhirupghosh.com --rotate # new
uv run python scripts/user-api-token.py --email you@abhirupghosh.com --revoke # null
```

Requires `DATABASE_URL` (or `MYSQL_*`) env vars. Operator-only by design —
there is no public mint endpoint.

#### Why per-user over shared

- **Independent rotation** — your key doesn't break every other consumer.
- **Grep-able logs** — accepted requests log `client_id=user:<uuid>`.
- **Cheap revocation** — flip `is_active` or `--revoke`; immediate.

#### Rotating the shared token

```bash
openssl rand -base64 48 | tr -d '=+/' | cut -c1-64
railway link neura
railway environment production
railway service neura-api
railway variables --set "API_AUTH_TOKEN=<new-value>"
railway redeploy -y --service neura-api
```

Every existing client gets `401` until they pick up the new value.
Coordinate the cutover.

#### Local development

If you're running Neura locally on `:8000` with `API_AUTH_TOKEN=dev-token`:

```json
{
  "mcpServers": {
    "neura-design-system": {
      "type": "http",
      "url": "http://localhost:8000/mcp/design-system/",
      "headers": { "Authorization": "Bearer dev-token" }
    }
  }
}
```

</details>

## 6. Deep links

- [`design-system://agent-guide`](./agent_guide.md) — full navigation guide
  for the design-system schema.
- [`design-system://schema-doc`](./schema_v2.md) — schema reference
  (`design_system_schema_v2.md`).
- [`design-system://field-docs`](./schema_docs.json) — per-field
  documentation as structured JSON.

For internal Neura engineers: the live setup page at
[`https://api.neura.abhirupghosh.com/mcp/design-system/setup`](https://api.neura.abhirupghosh.com/mcp/design-system/setup)
serves this file directly — edits land at the URL on the next deploy.
