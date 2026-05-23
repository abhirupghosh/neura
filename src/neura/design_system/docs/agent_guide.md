# `design_system` — agent navigation guide

This is the short, dense, query-oriented guide. If you are an AI agent reading this database to compose UI, start here. The exhaustive schema reference is `design_system_schema_v2.md` at the repo root; come back to that for column-level questions.

---

## Who you are, what you do

You are an agent that **composes UI** for the Neura Extension and Workshop surfaces. The DB is your retrieval source for: which primitive solves a UX problem, which section combines primitives into a recognizable pattern, which screen composes sections, which page composes screens, which flow stitches pages into a user journey. Plus the canonical visual rendition (live screenshot) for every block, the design tokens that drive its styling, and the action sequences that capture multi-step user journeys with branching.

The DB is the source of truth. Code in `src/components/` is the implementation of what the DB describes.

---

## Connect

Three role tiers exist. Pick the one that matches your write needs:

| Role | Use when | Limits |
|---|---|---|
| `design_system_reader` | Retrieval, search, RAG, analytics (most agents) | 20 conns, 30s statement_timeout, **SELECT only** |
| `design_system_editor` | Writing rows back (Neura's editing UI, automated curation) | 10 conns, 60s statement_timeout, full DML |
| `postgres` (admin) | Migrations, schema changes, seeding | Don't use unless you're running a migration |

Connection strings live in 1Password under `design_system / railway-credentials`. Two host options:
- Public (devs/CI): `viaduct.proxy.rlwy.net:<port>` — accessible from anywhere over TLS.
- Private (services on Railway): `postgres.railway.internal:5432` — faster, only resolvable inside the Railway project.

The Postgres instance is shared with Neura. Stay in the `design_system` database — never reach across to `railway` or `postgres`.

---

## The mental model in 60 seconds

Five-level hierarchy (concrete to abstract):

```
component  →  section  →  screen  →  page  →  flow
   ↑           ↑            ↑          ↑         ↑
primitive   composed     full-screen  product   user
            of primitives canvas     surface    journey
```

Each level is its own table with the **four agent-facing prose fields**:

- `when_used` — what UX problem this block solves; when to reach for it.
- `how_behaves` — visual/state behavior (hover, focus, loading, disabled).
- `interactions` — keyboard model, ARIA, touch targets.
- `information` — what data it accepts/displays.

**Always read all four** before you decide to use a block. They are how the schema captures what code can't.

Three structural patterns to know:

1. **Junctions wire levels together**: `flow_pages`, `screen_sections`, `section_components`. They carry `position` (dense, 1..N) and often `slot_name`. Use them to walk down the hierarchy.
2. **Polymorphic satellites** (one row references any block level): `prototypes`, `block_states`, `animations`, `state_transitions`. They use `target_kind` (enum: `flow|page|screen|section|component|token|animation|sequence`) + `target_id`. To find prototypes for a section, query `WHERE target_kind='section' AND target_id=$1`.
3. **Sequences sit alongside the hierarchy** as a sixth lens: `action_sequences` + `sequence_steps` capture *user journeys with branching* (decision fan-outs, confidence gates). They reference screens but model the *flow of intent*, not the visual tree.

---

## Tables, grouped by why you'd query them

### Hierarchy (the spine — 5 tables)

```
flows           one row per canonical user journey
pages           one row per product page (surface)
screens         one row per full-screen canvas
sections        one row per composable section
components      one row per primitive (button, input, dialog, etc.)
```

Every row carries: `id` (UUID), `slug` (kebab-case, unique), `name`, the **four prose fields**, `status` (`block_status` enum), `version`, `created_by`, `created_at`, `updated_at`, `canonical_prototype_id` (FK to `prototypes`), `embedding` (`vector(1536)` — NULL today).

Component-specific: `category` (`component_category` enum, 11 values), `tags TEXT[]`, `component_path`, `props_schema JSONB`, `default_props JSONB`.
Section-specific: `shell_area` (`shell_area` enum), `layout_config JSONB`, `parent_section_id` (self-ref for nesting).
Screen-specific: `screen_position` (`screen_position` enum), `surface` (`surface` enum: `extension|workshop|both`).
Page-specific: `surface`, `parent_page_id` (self-ref).
Flow-specific: `user_persona`, `surface`, `success_criteria`, `design_principles`, `anti_patterns`, `feature_area`, `actions_summary`.

### Junctions (3 tables — walk the hierarchy)

```
flow_pages         (flow_id,  page_id,    position, transition_kind, transition_params)
screen_sections    (screen_id,section_id, position, slot_name, props_override)
section_components (section_id,component_id, position, slot_name, props_override)
```

`position` is dense (1..N, no gaps) within a parent. `slot_name` is free-form (`"header"`, `"kpi/1"`, `"main/primary"`).

### Polymorphic satellites (4 tables — apply to any block level)

```
prototypes         visual artifact for a block (screenshot, sketch, video)
block_states       declared states (hover, error, loading, expanded)
state_transitions  edges between states
animations         declarative animation specs
block_animations   junction: which animations apply to which block in which state
```

Every satellite has `target_kind` + `target_id` instead of a typed FK. To get all prototypes for a component:

```sql
SELECT p.* FROM prototypes p
WHERE p.target_kind = 'component' AND p.target_id = $1
ORDER BY p.is_live_rendition DESC, p.created_at DESC;
```

**Live-rendition convention.** Exactly one prototype per block has `is_live_rendition=TRUE`, `source='rendered'`, `model='storybook_capture'`. Its `image_url` is the canonical screenshot. The parent block's `canonical_prototype_id` points to it. To get the canonical visual for any row:

```sql
SELECT pr.image_url FROM components c
JOIN prototypes pr ON pr.id = c.canonical_prototype_id
WHERE c.slug = $1;
```

### Sequences (3 tables — branching user journeys)

```
action_sequences   one row per canonical journey (e.g. "QA agent uses an AI-suggested reply")
sequence_steps     tree of steps (parent_step_id self-ref) with branching
actions            atomic action vocabulary referenced by steps
```

Sequences model *user intent* and *decision points*, not visual structure. Read `action_sequences_explainer.md` if you need the why. The headline patterns sequences capture:
- Decision fan-outs (`trigger_kind='decision'` step branches into N children).
- Confidence gates (a step is conditional on a score).
- Learning-signal emission (a step records an outcome for future agent training).

### Design tokens (1 table — 10 families)

```
design_tokens   typed token rows; family ∈ {color, spacing, typography, radius, shadow,
                                            motion, opacity, z_index, breakpoint, icon}
```

`value JSONB` shape is family-specific (a `color` token holds a CSS color string; `motion` holds duration + easing; `breakpoint` holds px ranges). See `design_system_schema_v2.md` § 14 for the per-family JSON shape.

### Workflow (1 table)

```
revisions   immutable history of block edits with reviewer, approval state, diff_summary
```

Every UPDATE to a block of any kind should produce a revision row. Don't bypass.

### Materialized views (5 — START HERE FOR RETRIEVAL)

```
component_full   denormalized component + canonical prototype + tags
section_full     section + components-it-contains (with positions) + canonical prototype
screen_full      screen + sections + components transitively
page_full        page + screens + sections + components
flow_full        flow + pages + screens + sections + components
```

These are the **fast retrieval surfaces**. Don't reconstruct hierarchies with hand-written joins for read paths — use the views.

Example: "give me everything needed to render section `dashboard-01`":

```sql
SELECT * FROM section_full WHERE slug = 'dashboard-01';
```

Returns one row with the section's prose, its `canonical_prototype_id` image URL, and a JSONB array of every component in it with slot/position.

Refresh after writes:

```sql
REFRESH MATERIALIZED VIEW CONCURRENTLY component_full;
-- repeat for the affected level and everything above it
```

---

## The status workflow (critical)

`block_status` enum: `draft → proposed → approved → rejected → deprecated`.

**Rule:** an agent doing UI composition should ONLY trust rows with `status='approved'`. `draft` and `proposed` rows may have AI-drafted prose that hasn't been human-reviewed yet. Filter on every retrieval query:

```sql
SELECT * FROM components WHERE status = 'approved' AND embedding <-> $1 < 0.3;
```

The seeder never sets `status='approved'`. That flip is a human decision. As of the most recent seeding, all 76 rows are `draft` awaiting review.

---

## Enums you'll encounter

| Enum | Values | What it discriminates |
|---|---|---|
| `block_kind` | `flow / page / screen / section / component / token / animation / sequence` | The polymorphic discriminator on satellite tables (`target_kind`). |
| `block_status` | `draft / proposed / approved / rejected / deprecated` | Workflow state on every block row. |
| `component_category` | `form / navigation / feedback / data_display / layout / overlay / utility / typography / media / disclosure / action` | Coarse grouping for components. |
| `shell_area` | `main / sidebar_left / sidebar_right / header / modal` | Where in the screen shell a section lives. |
| `surface` | `extension / workshop / both` | Which Neura product surface a flow/page/screen belongs to. |
| `screen_position` | `pre / primary / post / overlay / detached` | Where in the linear story a screen sits within its page. |
| `prototype_source` | `llm_generated / sketch / rendered / figma / screenshot / video` | How the prototype was produced. `rendered` = screenshot of live code (preferred for is_live_rendition=TRUE). |
| `prototype_model` | `claude_opus_4_7 / dalle_3 / figma_export / storybook_capture / other` | Producer of the prototype. |
| `trigger_kind` | `time / event / signal / decision / condition / manual` | What kicks off a transition or sequence step. Unified system — superseded the three older free-text trigger columns. |

---

## Common queries (copy-paste these)

### Find a component by capability (semantic — once embeddings are populated)

```sql
-- Replace $1 with your query embedding (1536-dim).
SELECT slug, name, when_used, category
FROM components
WHERE status = 'approved'
ORDER BY embedding <=> $1
LIMIT 5;
```

### Find a component by capability (lexical — works today)

```sql
SELECT slug, name, when_used
FROM components
WHERE status = 'approved'
  AND (when_used ILIKE '%' || $1 || '%'
    OR how_behaves ILIKE '%' || $1 || '%'
    OR information ILIKE '%' || $1 || '%');
```

### What blocks contain a specific primitive

```sql
SELECT s.slug AS section_slug, sc.position, sc.slot_name
FROM section_components sc
JOIN components c ON c.id = sc.component_id
JOIN sections   s ON s.id = sc.section_id
WHERE c.slug = $1
ORDER BY s.slug, sc.position;
```

### Walk down: every component in a flow

```sql
SELECT flow_slug, page_slug, screen_slug, section_slug, component_slug, slot_name
FROM flow_full
WHERE flow_slug = $1;
```

### Pull the canonical screenshot for any block

```sql
SELECT pr.image_url, pr.thumbnail_url
FROM prototypes pr
WHERE pr.target_kind = $1   -- 'component' | 'section' | 'screen' | 'page' | 'flow'
  AND pr.target_id   = $2
  AND pr.is_live_rendition = TRUE;
```

### Inspect a sequence step-by-step

```sql
WITH RECURSIVE walk AS (
  SELECT id, parent_step_id, position, trigger_kind, action_id, screen_id, 1 AS depth
  FROM sequence_steps WHERE sequence_id = $1 AND parent_step_id IS NULL
  UNION ALL
  SELECT s.id, s.parent_step_id, s.position, s.trigger_kind, s.action_id, s.screen_id, w.depth + 1
  FROM sequence_steps s JOIN walk w ON s.parent_step_id = w.id
)
SELECT * FROM walk ORDER BY depth, position;
```

### Resolve a design token by name within a family

```sql
SELECT name, value, usage_notes
FROM design_tokens
WHERE family = $1 AND name = $2 AND status = 'approved';
```

### See what's still in draft awaiting human review

```sql
SELECT slug, name, when_used FROM components WHERE status = 'draft' ORDER BY slug;
SELECT slug, name, when_used FROM sections   WHERE status = 'draft' ORDER BY slug;
```

---

## Conventions and invariants

- **Slugs are kebab-case and stable.** Use them as your primary handle when humans will see your output. Use UUIDs for FK joins inside SQL.
- **Position is dense.** Every junction's `position` runs `1..N` with no gaps within a parent. If you write, maintain density.
- **Prose fields are never empty.** A row with NULL prose is a bug; the seeder enforces NOT NULL. If you encounter empty prose, treat the row as missing.
- **The canonical FK points to a live rendition.** If `canonical_prototype_id` is set, the referenced prototype has `is_live_rendition=TRUE`. Don't point it at anything else.
- **The status gate is sacred.** Don't `UPDATE block SET status='approved'` programmatically. Human approval only.
- **Materialized views drift after writes.** Refresh them in the same transaction or on a cron. Stale views are common and silent.
- **Embeddings are NULL today.** When you populate them, use `text-embedding-3-small` for the 1536-dim text vectors (or a model of the same dimensionality). Image embeddings on prototypes are 1024-dim (CLIP ViT-L compatible).

---

## Things NOT to do

- ❌ Don't write directly to materialized views.
- ❌ Don't insert a `prototypes` row without setting both `target_kind` and `target_id`.
- ❌ Don't set `is_live_rendition=TRUE` on more than one prototype per `(target_kind, target_id)` — there's a partial unique index, you'll get an error.
- ❌ Don't bypass the status workflow. If you need an admin override, you're doing something wrong.
- ❌ Don't reach into Neura's `railway` or `postgres` databases. Stay in `design_system`.
- ❌ Don't trust `when_used` prose verbatim if `status != 'approved'` — it may be a Claude draft that hasn't been reviewed.
- ❌ Don't ALTER TYPE on enums casually. Migrations live in `migrations/*.sql` and ship with the PR that needs them.

---

## Editing composition with `set_children`

If you're calling the MCP server (not raw SQL), use **`set_children`** for
junction reconciliation. The mental model is different from REST
PATCH/POST: you describe the **desired** state, the server computes the
diff.

```
set_children({
  parent_kind: "section",
  parent_slug: "dashboard-hero",
  child_kind: "component",
  children: [
    { slug: "kpi-card", slot_name: "primary" },
    { slug: "trend-chart" },
    { slug: "filter-bar", slot_name: "header", props_override: { dense: true } },
  ],
})
→ { added, updated, removed, reordered, dry_run, parent }
```

Match key is the **child block's slug**. The server reads the current
children, diffs against the input, and applies inserts / updates /
deletes in one transaction. Positions rewrite to 1..N from the input
order — reorder is free.

Supported `(parent_kind, child_kind)` pairs:

- `(section, component)` → `section_components`
- `(screen, section)` → `screen_sections`
- `(flow, page)` → `flow_pages`
- `(flow, flow)` → `flow_flows` (one `branch_label` per call)

**Footguns to internalize:**

- **An empty `children` list deletes every existing child** under the
  parent. If you mean "leave it alone", don't call `set_children` at all.
- **Match is by slug.** A typo in `slug` creates a *new* junction row
  pointing at the wrong child — it doesn't fail loudly.
- **`dry_run: true` previews the diff** without writing. Use it when
  uncertain; the result still reports `added` / `updated` / `removed`
  in the shape the writer *would* produce.
- **flow→flow reconciles one branch at a time.** Pass the same
  `branch_label` on every child. Mixing branches in one call raises
  `invalid_input` (split into per-branch calls instead).

**Not supported by `set_children`** (use these instead):

- `page → screen` — screens point at pages via FK (`screens.page_id`),
  not a junction. Use `create_screen` with `page_slug` to attach, or
  REST `PATCH /api/design-system/screens/{slug}` (body
  `{"page_slug": ...}`) to move.
- `sequence → sequence_step` — steps are tree-shaped (`parent_step_id`
  self-ref). Use `add_sequence_step` / `remove_sequence_step`.

The per-step tools `add_section_component`, `remove_section_component`,
`add_screen_section`, `remove_screen_section`, `add_flow_page`,
`remove_flow_page`, `add_flow_flow`, `add_sequence_step`, and
`remove_sequence_step` remain available for **incremental** edits in
long-running sessions (e.g. an agent appending children one at a time
as the user interacts). For any reconcile-style edit, prefer
`set_children`.

---

## Bulk seeding with `seed_block_graph`

`set_children` reconciles one parent's children. `seed_block_graph`
extends the same "diff-by-natural-key" mental model to a **full block
tree**: tokens, components, sections, screens, pages, flows, sequences,
plus every junction between them — all in one transaction.

```
seed_block_graph({
  tree: {
    tokens:     [{ family: "color", name: "brand-500", value: {hex:"#abc"} }],
    components: [{ slug: "stat-card", name: "Stat Card", when_used: "...", ... }],
    sections:   [{ slug: "metrics", name: "Metrics", ...,
                   components: [{ slug: "stat-card", slot_name: "main" }] }],
    screens:    [{ slug: "dashboard", name: "Dashboard", ...,
                   sections: [{ slug: "metrics" }] }],
    pages:      [{ slug: "home", screens: ["dashboard"] }],
    flows:      [{ slug: "onboard", pages: [{ slug: "home", is_entry: true }] }],
  },
  dry_run: false,
  idempotency_key: "seed-onboard-2026-05-21"
})
```

**Same diff rules as `set_children`:**

- Match by **natural key** — slug for blocks, `(family, name)` for tokens.
- Same slug = UPDATE (only the fields you set); new slug = INSERT
  stamped `status='draft'`; junction rows reconcile by `(parent, child)`.
- Re-running the same payload returns "all unchanged" — idempotent at
  the row level.
- `dry_run: true` returns the plan (`added` / `updated` / `unchanged` per
  kind) and rolls the transaction back at the end.
- `idempotency_key: "..."` short-circuits a successful re-run via the
  `seed_runs` audit table. A failed run records `status='failed'` and
  is retryable.

**Order doesn't matter in your input.** The writer walks the DAG: tokens
→ components → sections (+ section_components) → screens (+
screen_sections) → pages → flows (+ flow_pages + flow_flows) →
sequences. A child can reference a sibling that lives earlier in the
same payload; unknown slugs raise `foreign_key_not_found`.

**When to reach for it:** any time you're seeding more than ~3 blocks at
once or hooking up a flow's worth of junctions from one designer-agent
prompt. The single-transaction guarantee means no orphan rows on
partial failure.

---

## Lifecycle: `submit_for_review`

Every MCP create stamps `status='draft'` because the surface explicitly
keeps approval a human action. `submit_for_review` is the one transition
MCP owns — it lifts a block from `draft` → `proposed`, which is the
signal a designer agent hands a row off for human review.

```
submit_for_review({ target_kind: "component", slug: "stat-card" })
→ { ..., status: "proposed" }
```

**What MCP cannot do:** the `proposed → approved` / `proposed → rejected`
transitions stay human UI actions. There is no MCP tool that promotes
past `proposed`.

**Supported `target_kind`s:** component, section, screen, page, flow,
sequence. **Tokens are not supported** — `design_tokens` has no `status`
column (it's an append-only registry per §14).

**Errors:**

- Already `proposed` / `approved` / `rejected` / `deprecated` →
  `client/invalid_state` with the current status named in the message,
  so the caller can branch on what they got back.
- Unknown slug → `client/not_found`.

---

## How writes happen (if you're an editor-tier agent)

Single-row update flow:

```sql
BEGIN;
  -- 1. Update the block row.
  UPDATE components SET when_used = $1, updated_at = NOW(), version = version + 1
   WHERE slug = $2 RETURNING id;

  -- 2. Write a revision.
  INSERT INTO revisions (target_kind, target_id, diff_summary, changed_by, changed_at)
  VALUES ('component', $id, $diff_text, $agent_name, NOW());

  -- 3. Recapture / re-link prototype if visual changed (separate pipeline).

COMMIT;

-- 4. Refresh the affected materialized view OUTSIDE the txn.
REFRESH MATERIALIZED VIEW CONCURRENTLY component_full;
```

For block-to-block edge writes (e.g. adding a component to a section), the same pattern applies to `section_components`, with `position` chosen to maintain density.

---

## Where to look next

- **Full schema reference (column types, constraints, comments):** `design_system_schema_v2.md` in the repo root. Use this for column-level questions.
- **Interactive diagram:** `design_system_schema_v2_interactive.html` — open in a browser, click tables to see relationships.
- **Sequences design rationale:** `action_sequences_explainer.md`.
- **Replication / setup:** `README.md` § "Replicating the seed on a new machine".
- **Live data via Storybook:** the canonical visual reference at https://6a04530c6d598f2bee940bd5-omhpdegnef.chromatic.com (deep-linkable via `?path=/story/<id>`).
- **Live screenshots:** `image_url` on every prototype row resolves to `https://pub-a69558430f4e4d0098ffab6abe889506.r2.dev/prototypes/{kind}/{slug}.png`. Public, no auth.

---

## What this DB is not

- It is **not** a content management system. The schema captures design *primitives and patterns*, not application content.
- It is **not** the source of UI rendering. Code is. The DB describes the code's intent, capabilities, and visual artifact.
- It is **not** versioned per-row history in the way git is. `revisions` capture *what changed* and *who approved*, but you can't `git checkout` a block at a prior version. `version` is an integer, not a snapshot.
- It is **not** a place to store user data. Sequences capture *canonical* journeys (the design); recorded user traces go to an analytics store (separate system).
