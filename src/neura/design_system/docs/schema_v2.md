# Design-System Schema — v2.3 (Plain-English Mirror)

> **Product context (v2.3):** This schema currently powers **Pepper**, a single-surface (web) AI-support product. Earlier drafts (v2 / v2.2) assumed a multi-surface product (Neura Extension + Workshop). v2.3 removes the multi-surface assumptions: the `surface` enum and the `flows.surface` column are gone. In v2.3 a "surface" is simply a block (page / screen / section / component); flows themselves do not carry surface.

## What changed in v2.3

- **`surface` enum dropped.** Was `(extension, workshop, both)`. Pepper has one surface (web). The enum had no other consumers.
- **`flows.surface` column dropped.** Surfaces are blocks (pages/screens/sections/components), not flows. Flow-level concepts that drove the column move into `user_persona`, `design_principles`, `anti_patterns` where they truly belong.
- **`flow_flows` junction added.** Parent → child flow relationship (a parent flow decomposes into N child flows, one per named branch / failure path). Carries `branch_label` and sibling `position`. See §6.2.
- **Parent action_sequence is computed.** The parent flow does not own a "summation" action_sequence row. Its canonical journey is derived by traversing `flow_flows` in branch_label/position order; each child flow owns its own action_sequence(s). No flag on `action_sequences` is needed.
- **`flow_full` view updated.** Now aggregates `child_flows` as well as pages and satellites.

See `migrations/003_drop_flow_surface_add_flow_flows.sql` for the diff.

---

# Neura Design-System Schema — v2.2 (Plain-English Mirror)

This document mirrors `design_system_schema_v2.sql` table-by-table in everyday language. The structure follows the SQL file 1:1 — same section numbers, same order — so you can use it as a reference manual without reading the SQL.

---

## What this database is for

It's the internal "brain" for an AI agent that composes UI for the Neura Extension and Workshop. It's the source of truth for every visual and behavioral building block the product is made of: components, sections, screens, pages, flows, design tokens, prototypes, states, animations, actions, action sequences (designed and recorded), and the approval workflow that wraps all of it.

### The hierarchy

The building blocks nest:

**flow → page → screen → section → component**

- A **flow** is a high-level journey across pages.
- A **page** is a route (URL).
- A **screen** is one visual state of that page (a wizard step, an empty state, a loading state).
- A **section** is a region inside a screen (sidebar, header, modal).
- A **component** is the atomic UI building block (a button, an input).

Several "satellite" concepts attach to *any* of these block kinds: prototypes (visual samples), states (hover/loading/empty), actions (events), animations, and revisions (the approval history). They attach polymorphically — each carries an `owner_kind` ("component" / "screen" / etc.) and an `owner_id` to point at the specific row.

**Action sequences** are different: they're standalone (not owned by a single block) because a user journey often crosses screens. Each *step* inside a sequence carries its own block context.

### What changed in v2.1 vs v2

Two new tables and one enum tweak:

- `action_sequences` — canonical, designed user journeys
- `sequence_steps` — the canonical step shape, with a tree shape that supports branching
- `block_kind` enum now includes `'sequence'` so sequences themselves can have prototypes and revisions

**Important — recorded traces live elsewhere.** Earlier drafts of v2.1 also had a `recorded_traces` table for runtime telemetry. That's been moved out of this database: traces will live in a separate analytics store (Snowflake / BigQuery / etc.) that mirrors the `sequence_steps` shape and adds runtime-only fields (when the step happened, how long it took, what was observed). Comparison between canonical journeys and recorded traces will happen via ETL, not via direct SQL JOIN.

### Decisions resolved during v2.1

- **No tenant scoping.** Every customer gets the same component library; we won't add `tenant_id` columns.
- **`emits_signals` is derived.** The sequence-level signal list will be auto-maintained by a trigger that watches the step rows (the trigger itself is still to be implemented — see open items).
- **Recorded loops** (e.g., 5x Regenerate) will create one row per iteration in the analytics store.

### What changed in v2.2

Schema-level changes:

- **`token_family` enum** — design_tokens now has a typed family column with 10 supported values, each with a documented JSON value shape and usage guidance (color, spacing, typography, radius, shadow, motion, opacity, z-index, breakpoint, icon).
- **`design_tokens.usage_notes`** — a new plain-text field for AI context per token ("CTAs only," "inline warning for medium-confidence," etc.).
- **`screen_position` enum** — replaces the old linear `position_in_page` integer on screens. Captures *which layout region* a screen fills in its parent page (main, navbar, left_sidebar, right_sidebar, header_bar, footer_bar, modal, overlay, drawer, bottom_sheet). Linear ordering is dead; action_sequences governs progression.
- **Flows refactor** — dropped `feature_area` and `success_stories` (not useful for AI sub-component builders). Added five AI-context prose fields: `user_persona`, `surface`, `success_criteria`, `design_principles`, `anti_patterns`. `use_cases` retained.
- **`prototypes.is_live_rendition`** — boolean flag marking the always-current screenshot of live code. At most one per block (enforced by partial unique index).
- **Three new materialized views** — `component_full`, `section_full`, `screen_full`. Plus the existing `page_full` and `flow_full` were enhanced to include their polymorphic satellites (states, prototypes, actions, animations, revisions).

Documentation / convention changes:

- **Block state coverage clarified** — components, sections, screens, and pages all use `block_states` for their named variants (hover, disabled, loading, empty, etc.). "Which screen is currently showing on a page" is **not** modeled as a `block_state`; it's captured by `action_sequences` (the journey defines screen progression). A future "page state-machine" view will derive the screen graph from sequence steps.
- **Live rendition convention** — for any block, the canonical "current truth" image is a screenshot of the rendered code, stored as a prototype with `is_live_rendition = TRUE`. Storybook itself is the live visual reference for engineers and designers but does *not* live in this table. Hand-drawn sketches, LLM renders, and Figma exports are reference artwork only.

What changed earlier in v2 vs v1 (kept for context): pages were added as route-bound containers, screens became sub-states of a page, block_states were introduced for hover/loading/etc., state_transitions came in as a directed graph of state changes, animations became a first-class library, and prototypes gained image embeddings for visual search.

---

## Setup

The schema relies on two Postgres extensions:

- **`vector`** — enables the `vector(N)` column type used throughout for AI embeddings (semantic search via cosine similarity).
- **`pgcrypto`** — provides `gen_random_uuid()`, used as the default value for every primary key.

---

## Enums (named option sets)

Two enumerated types are defined globally before any table uses them.

### `block_status`

Lifecycle state for any block. Possible values:

- **draft** — work in progress
- **proposed** — submitted for review
- **approved** — accepted into the design system
- **rejected** — turned down
- **deprecated** — was approved, now being phased out

### `block_kind`

Discriminator for "what kind of thing this is" — used by every polymorphic satellite table (prototypes, block_states, actions, etc.) to know which table their `owner_id` points to. Values:

- **flow**
- **page**
- **screen**
- **section**
- **component**
- **token** *(added in v2)*
- **animation** *(added in v2)*
- **sequence** *(added in v2.1 — lets action sequences own prototypes & revisions)*

---

## 1. Design tokens

Design tokens are the named atoms of the visual language — colors, spacing values, type styles, radii, shadows, motion curves, opacities, z-indexes, breakpoints, and icons. The `design_tokens` table stores them in a single typed list.

**What each token row stores:**

- **`id`** *(UUID, required, row id, default generated)* — row identifier.
- **`family`** *(enum: color / spacing / typography / radius / shadow / motion / opacity / z_index / breakpoint / icon, required)* — one of the 10 supported families. Replaces the old free-text `namespace` column.
- **`name`** *(string, required)* — the specific token within that family (`primary-600`, `space-4`, `heading-1`, `icon-info`).
- **`value`** *(JSON, required)* — the actual value. **Shape is determined by the family** (see §1.1).
- **`description`** *(string, optional)* — a short label, e.g. *"primary brand purple"*.
- **`usage_notes`** *(string, optional, new in v2.2)* — plain-text guidance for AI agents and humans choosing this token. Examples:
  - `color.primary-600` → *"CTAs only. Never use for body text or borders."*
  - `spacing.space-4` → *"Default gap between sibling sections."*
  - `icon.icon-warning` → *"Inline warning for medium-confidence states (50–75%)."*
- **`alias_of`** *(UUID, optional, FK → design_tokens)* — if this token is a rename of another (e.g. `brand-purple` aliases `primary-600`), points there.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — a visual sample (swatch, type specimen, spacing rule).
- **`embedding`** *(vector, 1536 dimensions, optional)* — semantic vector built from family + name + description + usage_notes.
- **`created_at`, `updated_at`** *(timestamp, default now)* — provenance timestamps.

**Uniqueness:** the combination of (`family`, `name`) must be unique. You can't have two `color.primary-600` tokens.

### 1.1 Token families and their JSON shapes

Each family has a documented JSON value shape (enforced by convention since JSONB doesn't allow per-row schema enforcement). The agent and humans authoring tokens should follow these shapes.

| Family | JSON value shape | What it's for |
| --- | --- | --- |
| **color** | `{"hex": "#RRGGBB", "rgb": [r,g,b], "hsl": [h,s,l]}` | Brand palette, semantic colors (success/warning/danger), neutrals. Always cite intent in `usage_notes`. |
| **spacing** | `{"px": int, "rem": number}` | Paddings, margins, gaps. Prefer the rem value at the consumer; px is source of truth. |
| **typography** | `{"family": "Inter", "weight": 600, "size_px": 24, "line_height": 1.5, "letter_spacing": "0.01em"}` | Heading/body styles. One token per style, not per axis. |
| **radius** | `{"px": int}` | Corner rounding. Keep the scale short (xs/sm/md/lg/full). |
| **shadow** | `{"x": int, "y": int, "blur": int, "spread": int, "color": "#hex+alpha", "inset": bool}` | Elevation tiers. Multiple shadows = JSON array of these. |
| **motion** | `{"duration_ms": int, "easing": "ease-in\|ease-out\|cubic-bezier(...)\|spring"}` | Timing primitives. The animations table consumes these. |
| **opacity** | `{"value": 0.0..1.0}` | Standardized fade levels (disabled, overlay scrim, etc.). |
| **z_index** | `{"value": int}` | Stacking layers. Keep a short ordered scale. |
| **breakpoint** | `{"min_px": int, "max_px": int}` | Responsive thresholds (mobile/tablet/desktop/wide). |
| **icon** | `{"type": "svg\|png\|lottie", "source_url": "https://...", "fallback_url": "..." (optional), "size_px": int (optional)}` | Named iconography. Document each icon's intent in `usage_notes`. |

---

## 2. Components (atoms)

A component is the lowest-level reusable UI brick — a button, an input, a tag, a tooltip. The `components` table is the catalogue.

**What each component row stores:**

- **`id`** *(UUID, required, row id, default generated)* — row identifier.
- **`slug`** *(string, required, unique)* — short identifier (`primary-button`).
- **`name`** *(string, required)* — the display name (`Primary Button`).
- **Four prose fields** (every reusable block in the schema has these — written for an AI agent to read):
  - **`when_used`** *(string, required)* — when to reach for this component.
  - **`how_behaves`** *(string, required)* — what it does when present.
  - **`interactions`** *(string, required)* — how the user can interact with it.
  - **`information`** *(string, required)* — what information it conveys.
- **`storybook_ref`** *(string, optional)* — link to its Storybook entry.
- **`component_path`** *(string, optional)* — path to its source code.
- **`props_schema`** *(JSON, optional)* — a JSON Schema describing valid props.
- **`default_props`** *(JSON, optional)* — default values for those props.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — the visual reference (a screenshot, an LLM render, a Figma export).
- **`category`** *(enum: form / navigation / feedback / data_display, optional)* — coarse grouping.
- **`tags`** *(list of strings, optional)* — free-form tags.
- **`embedding`** *(vector, 1536 dimensions, optional)* — semantic vector.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')* — lifecycle state.
- **`version`** *(integer, required, default 1)* — bumps when a breaking change ships.
- **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)* — provenance.

**Indexes:** semantic embedding, GIN index on tags, and a combined (category, status) index for filtered browsing.

---

## 3. Sections (composable, recursive)

A section is a region inside a screen — a sidebar, a modal, a header block. Sections are made of components and (optionally) nested sections.

**What each section row stores:**

- **`id`** *(UUID, required, row id, default generated)* — row identifier.
- **`slug`** *(string, required, unique)* — short identifier.
- **`name`** *(string, required)* — display name.
- **`parent_section_id`** *(UUID, optional, FK → sections)* — self-reference for nested sections (a sidebar containing a sub-sidebar).
- The four prose fields:
  - **`when_used`** *(string, required)*
  - **`how_behaves`** *(string, required)*
  - **`interactions`** *(string, required)*
  - **`information`** *(string, required)*
- **`shell_area`** *(enum: main / sidebar_left / sidebar_right / header / modal, optional)* — semantic placement hint.
- **`layout_config`** *(JSON, optional)* — describes internal layout (grid, flex, etc.).
- **`storybook_ref`** *(string, optional)* — Storybook link.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — visual reference.
- **`embedding`** *(vector, 1536 dimensions, optional)* — semantic vector.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')*, **`version`** *(integer, required, default 1)*, **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)*.

### Linking components into sections — `section_components`

A separate table holds the membership: which components are placed inside which sections, in what order, and with what overrides.

Each row stores:

- **`id`** *(UUID, required, row id, default generated)*.
- **`section_id`** *(UUID, required, FK → sections, cascade on delete)* — the section.
- **`component_id`** *(UUID, required, FK → components, restrict on delete)* — the component slotted into it.
- **`position`** *(integer, required)* — ordering within the section. Combination (section_id, position) is unique.
- **`slot_name`** *(string, optional)* — if the section has named slots (e.g. `primary-cta`), which one this fills.
- **`props_override`** *(JSON, optional)* — prop values that override the component's defaults.
- **`agent_notes`** *(string, optional)* — free-text guidance for the AI agent.

---

## 4. Pages

A page is the addressable unit of the app — 1:1 with a route (URL). One page may own multiple screens that represent different states-with-structure at that URL (e.g. an onboarding wizard at `/onboarding` has step-1, step-2, step-3 screens). **Flows traverse pages, not screens.**

**What each page row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`slug`** *(string, required, unique)*.
- **`name`** *(string, required)*, **`description`** *(string, required)*.
- **`route_path`** *(string, required, unique)* — the URL pattern (`/tickets/:id`).
- **`purpose`** *(string, required)* — what this page is for (*"Agent's main work surface for resolving a ticket"*).
- The four prose fields, all *(string, required)*: **`when_used`**, **`how_behaves`**, **`interactions`**, **`information`**.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — visual reference.
- **`embedding`** *(vector, 1536 dimensions, optional)* — semantic vector.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')*, **`version`** *(integer, required, default 1)*, **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)*.

---

## 5. Screens

A screen is a sub-region of its parent page. A page is composed of layout regions (main content, navbar, sidebars, header, footer, modals, overlays); each screen fills one of those regions. The page is *where* (the URL); each screen is *what fills which region*.

Smaller intra-screen variants (button hover, modal open) live in `block_states` (§8), not as separate screens.

**What each screen row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`slug`** *(string, required, unique)*, **`name`** *(string, required)*, **`description`** *(string, required)*.
- **`page_id`** *(UUID, required, FK → pages, restrict on delete)* — which page this screen belongs to.
- **`position_in_screen`** *(enum: main / navbar / left_sidebar / right_sidebar / header_bar / footer_bar / modal / overlay / drawer / bottom_sheet, required, default 'main', replaces v2's `position_in_page`)* — the layout region this screen fills in its parent page. **Linear wizard ordering is no longer the model** — action_sequences govern which screen comes after which.
- **`is_default_screen`** *(boolean, required, default false)* — which screen renders by default at the route. Typically the `main` screen.
- The four prose fields, all *(string, required)*: **`when_used`**, **`how_behaves`**, **`interactions`**, **`information`**.
- **`purpose`** *(string, optional)* — short description of intent.
- **`storybook_ref`** *(string, optional)* — Storybook link.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)*, **`embedding`** *(vector, 1536 dimensions, optional)*.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')*, **`version`** *(integer, required, default 1)*, **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)*.

**Constraints worth knowing:**

- **One default per page** — exactly one screen per page can be marked `is_default_screen = TRUE`.
- **One screen per region per page** — a page typically has at most one screen per `position_in_screen` value (e.g., one navbar screen, one main screen). Enforced by a unique index on `(page_id, position_in_screen)`. If you ever need multiple variants in a region, drop the index and use action_sequences to govern which is active at a time.

### 5.1 Why ordering moved out of this table

In v2 we had `position_in_page INT`, which assumed every multi-screen page was wizard-like (step 1 → step 2 → step 3). That's only true for onboarding-style flows; most pages have screens that relate non-linearly (a main view + a sidebar + a modal). The `screen_position` enum captures the layout role each screen plays, and the **order in which screens are visited** is captured by `action_sequences` instead — the journey defines what comes after what.

### Linking sections into screens — `screen_sections`

A junction table just like `section_components`:

- **`id`** *(UUID, required, row id, default generated)*.
- **`screen_id`** *(UUID, required, FK → screens, cascade on delete)* — the screen.
- **`section_id`** *(UUID, required, FK → sections, restrict on delete)* — the section slotted into it.
- **`position`** *(integer, required)* — ordering. Combination (screen_id, position) is unique.
- **`shell_area`** *(enum: main / sidebar_left / sidebar_right / header / modal, optional)* — override of the section's default placement.
- **`config_override`** *(JSON, optional)* — overrides to the section's layout config.

---

## 6. Flows

A flow is a high-level user journey across pages. Examples: *"onboard a new customer,"* *"escalate a ticket,"* *"build a draft response."*

**Refactored in v2.2 to focus on AI context.** The old `feature_area` and `success_stories` columns were removed — they weren't useful for an AI agent trying to build sub-components for the flow. They've been replaced with five prose fields that *are* useful: who the flow is for, where it lives, what success looks like, which UX patterns to follow, and what to avoid.

**What each flow row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`slug`** *(string, required, unique)*, **`name`** *(string, required)*, **`description`** *(string, required)*.
- **`user_persona`** *(string, required, new in v2.2)* — who performs this flow, written as a brief. Drives copy, density, vocabulary choices for sub-components.
  - *Example:* *"QA Agent resolving a Freshdesk ticket. Mid-to-senior support tier. Reads quickly, judges quality fast, distrusts AI that gets in the way."*
- **`surface`** *(enum: extension / workshop / both, required, new in v2.2)* — where this flow lives. Massive impact on layout density, screen-size assumptions, and expected interaction patterns.
- **`success_criteria`** *(string, required, new in v2.2)* — what does success look like at the end of this flow? Drives terminal-state design.
  - *Example:* *"Reply sent to customer; ticket marked resolved; agent moves to next."*
- **`design_principles`** *(string, required, new in v2.2)* — which UX patterns this flow **must** follow.
  - *Example:* *"Confidence gating (≥75% one-click, 50–75% edit, <50% hidden). Non-blocking suggestions. Transparent sourcing on every AI output."*
- **`anti_patterns`** *(string, required, new in v2.2)* — what to **never** do in this flow.
  - *Example:* *"Never auto-open modals. Never require AI-generated fields. Never block the agent on AI latency >500ms."*
- **`use_cases`** *(list of strings, optional)* — tag-array of use-case slugs this flow serves (retained from v2).
- **`actions_summary`** *(JSON, optional)* — denormalized rollup of the actions the flow involves (kept fresh by a trigger — see open items).
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)*, **`embedding`** *(vector, 1536 dimensions, optional)*.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')*, **`version`** *(integer, required, default 1)*, **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)*.

### 6.1 Why these specific AI-context fields?

Imagine an AI agent being asked: *"Build me the empty state for the suggested-draft block in the QA Agent's draft-handling flow."* To do a good job, the agent needs to know:

- **Who's looking at this?** (`user_persona` — affects tone, density)
- **Where will it render?** (`surface` — extension side-panel is narrow; workshop has room)
- **What does done look like?** (`success_criteria` — so the empty state hints at progress toward it)
- **What rules apply?** (`design_principles` — confidence gating means the empty state at <50% confidence should hide the suggestion)
- **What's forbidden?** (`anti_patterns` — don't auto-open modals to prompt action)

Those five fields give the agent enough to make decisions. `feature_area` and `success_stories` didn't.

### Linking pages into flows — `flow_pages`

(Renamed from `flow_screens` in v1 — flows now traverse pages.)

- **`flow_id`** — the flow
- **`page_id`** — the page in the sequence
- **`position`** — order (unique within a flow)
- **`is_entry`** — whether this is an entry point
- **`is_exit`** — whether this is an exit point
- **`transitions`** — JSON map of action-name → next page ID (e.g. `{"submit":"page-uuid","cancel":"page-uuid"}`)

---

## 7. Prototypes (visual artifacts)

Every block can have one or more prototypes attached — the actual visual samples. A prototype could be an LLM render, a hand-drawn sketch, a rendered React preview, a Figma export, a real screenshot, or a video.

This is the **polymorphic** table that the satellites use: every row has `target_kind` (block_kind) and `target_id` to point at whatever it visualizes.

### 7.1 How `canonical_prototype_id` ties to an actual image

The linkage chain from a block to its visual is:

```
<block_table>.canonical_prototype_id
   → prototypes.id
      → prototypes.image_url   (URL to PNG / JPG / WebP / SVG in S3 / R2 / CDN)
      → prototypes.video_url   (optional MP4 / WebM for animations)
      → prototypes.thumbnail_url  (optional smaller preview)
```

`image_url` is a URL string. The actual binary asset lives in object storage (S3, R2, etc.) — the database only stores the pointer. For Figma sources, the URL points at a rendered export of the frame (not the Figma file itself); store the original Figma frame URL in `notes` if you need to round-trip back.

### 7.2 Convention — live renditions vs reference artwork

> **Any block's *live rendition* should be sourced directly from a screenshot of its rendered code.** A CI job captures the deployed component (or a Storybook render) and uploads the resulting screenshot as a prototype row with `is_live_rendition = TRUE`.

This is the always-current visual truth of the block.

**Storybook serves as the live visual reference for engineers and designers** — it lives outside this table. The prototype row marked `is_live_rendition = TRUE` is the captured artifact derived from that Storybook render.

By convention, **at most one prototype per block carries `is_live_rendition = TRUE`** (enforced by a partial unique index). All other prototypes — sketches, LLM renders, Figma exports — are reference artwork (`is_live_rendition = FALSE`). They communicate intent before code exists, or capture historical/aspirational visuals.

### 7.3 What each prototype row stores

- **`id`** *(UUID, required, row id, default generated)*.
- **`target_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)* — what kind of block this prototype visualizes.
- **`target_id`** *(UUID, required, polymorphic FK — points at the row of the table named by `target_kind`)* — the specific block.
- **`source`** *(enum: llm_generated / sketch / rendered / figma / screenshot / video, required)* — how this prototype was produced. The preferred source for `is_live_rendition = TRUE` is `rendered`.
- **`image_url`** *(string, required)* — URL to the binary asset.
- **`video_url`** *(string, optional)* — MP4 / WebM for animation previews.
- **`thumbnail_url`** *(string, optional)* — smaller cached version.
- **`image_embedding`** *(vector, 1024 dimensions, optional)* — CLIP-style visual embedding for image search.
- **`is_live_rendition`** *(boolean, required, default false, new in v2.2)* — true if this is the always-current code screenshot. At most one per block.
- **`prompt`** *(string, optional)* — the LLM prompt, if generated.
- **`model`** *(enum: claude_opus_4_7 / dalle_3 / figma_export / storybook_capture / other, optional)* — which producer made this prototype.
- **`parent_id`** *(UUID, optional, FK → prototypes)* — pointer to the prototype this iterates on (lineage).
- **`notes`** *(string, optional)* — free text (e.g., Figma frame URL when source is figma).
- **`created_by`** *(string, optional)*, **`created_at`** *(timestamp, default now)* — provenance.

After prototypes are defined, the schema wires up `canonical_prototype_id` foreign keys on every block table (`design_tokens`, `components`, `sections`, `pages`, `screens`, `flows`, `action_sequences`) — they point back to a row in `prototypes`. Done in this order because of FK cycles.

---

## 8. Block states *(introduced in v2, polymorphic)*

A named state of any block: `component.hover`, `section.collapsed`, `screen.loading`, `page.empty`. Captures variants smaller than a whole new screen.

### 8.1 What block_states covers (and what it doesn't)

**Covered — yes, this handles everything you'd expect:**

- **Components** — hover, disabled, highlighted, focused, selected, loading, error, empty. All captured as block_states with `owner_kind = 'component'`. Variants between them are captured in `state_transitions` (§10).
- **Sections** — collapsed, expanded, loading, empty, error. Same pattern, `owner_kind = 'section'`.
- **Screens** — loading, empty, error, refreshing. Same pattern, `owner_kind = 'screen'`.
- **Pages** — loading, error, transitional. Same pattern, `owner_kind = 'page'`.

**Not covered — by design:**

- **"Which screen is currently showing on a page"** is *not* modeled as a block_state. A page is composed of multiple screens (each filling a layout region — main, navbar, sidebar, modal, etc.); which screen replaces which is captured by **action_sequences**, not block_states. The journey defines screen progression.
- That means there's no single SQL query today that returns "the page-level state graph." It can be **derived** from `sequence_steps` where steps reference different screens on the same page. A future materialized view (`page_state_machine`) will surface this — see open items.

This split keeps `block_states` focused on the small intra-block variants (the LOAD / HOVER / DISABLED axis) and `action_sequences` focused on the journey (the GO HERE / NEXT / BACK axis).

### 8.2 What each block_state row stores

- **`id`** *(UUID, required, row id, default generated)*.
- **`owner_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)* — which kind of block this state belongs to.
- **`owner_id`** *(UUID, required, polymorphic FK — points at the row of the table named by `owner_kind`)* — the specific block.
- **`name`** *(enum: default / hover / disabled / highlighted / focused / selected / loading / error / empty / collapsed / expanded / refreshing / transitional, required)* — the named state.
- **`description`** *(string, required)* — agent-readable explanation.
- **`trigger_kind`** *(enum, optional, see §8.3)* — what kind of event causes this state.
- **`trigger_params`** *(JSON, optional)* — kind-specific params for the trigger (see §8.3 for shapes).
- **`visual_changes`** *(JSON, optional)* — declarative diff from the base render, e.g. `{"bg_token":"primary-700","cursor":"pointer"}`. Lets the agent describe state visuals without a screenshot.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — visual sample.
- **`embedding`** *(vector, 1536 dimensions, optional)* — semantic vector.
- **`is_default`** *(boolean, required, default false)* — marks the "base" state.
- **`created_at`** *(timestamp, default now)*.

**Uniqueness:** within a block, state names are unique. Exactly one state per block can be `is_default = TRUE` (enforced by partial unique index).

### 8.3 The unified trigger system (new in v2.2)

In v2 there were three different free-text `trigger` columns — one on `block_states`, one on `state_transitions`, one on `block_animations` — each using slightly different conventions (`mouse:hover` vs `hover` vs `on_mount`). v2.2 consolidates them into a single structured system used by all three tables.

**`trigger_kind`** is one enum used everywhere. The values are:

| Category | Values |
| --- | --- |
| **Pointer / mouse** | `mouse_hover`, `mouse_leave`, `click`, `right_click`, `double_click` |
| **Keyboard / focus** | `focus`, `blur`, `key_press` |
| **Lifecycle** | `mount`, `unmount`, `enter_viewport`, `leave_viewport` |
| **Data** | `data_loading`, `data_loaded`, `data_error` |
| **State / props** | `prop_change`, `state_change` |
| **Actions / events** | `action_fire`, `event_fire` |
| **Timing** | `timer` |
| **Sequence** | `sequence_start`, `sequence_step`, `sequence_end` |

**`trigger_params`** is a JSON object carrying any kind-specific parameters. Shape examples:

- `click`, `mouse_hover`, `focus`, `mount`: `{}` (no params needed)
- `key_press`: `{"key": "Enter"}`
- `timer`: `{"duration_ms": 200}`
- `prop_change`: `{"prop": "disabled", "from": true, "to": false}`
- `state_change`: `{"from_state_id": "uuid-or-null", "to_state_id": "uuid"}`
- `action_fire`: `{"action_id": "uuid"}` or `{"action_name": "submit"}`
- `event_fire`: `{"event_name": "ticket.submitted"}`
- `sequence_step`: `{"step_ref": "review_draft"}`

---

## 9. Animations *(NEW in v2 — first-class reusable library)*

A library of named, parameterized animations (`fade-in-200`, `slide-up-soft`, `shake-on-error`). Reusable across blocks.

**What each animation row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`slug`** *(string, required, unique)*, **`name`** *(string, required)*, **`description`** *(string, required)*.
- **`duration_ms`** *(integer, required)*, **`delay_ms`** *(integer, required, default 0)*, **`easing`** *(string, required)* — timing knobs (`ease-in-out`, `cubic-bezier(0.4,0,0.2,1)`, `spring`). `easing` stays as a string because cubic-bezier curves are open-ended.
- One of three implementation forms (at least one must be filled — CHECK constraint):
  - **`keyframes`** *(JSON, optional)* — declarative keyframes.
  - **`framer_motion_config`** *(JSON, optional)* — Framer Motion config.
  - **`css_class`** *(string, optional)* — escape hatch for hand-authored CSS.
- **`preview_video_url`** *(string, optional)* — cached pointer to a preview video.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — the richer prototype reference.
- **`category`** *(enum: entrance / exit / attention / transition / micro, optional)*.
- **`tags`** *(list of strings, optional)* — free-form tags.
- **`embedding`** *(vector, 1536 dimensions, optional)* — semantic vector.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')*, **`version`** *(integer, required, default 1)*, **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)*.

### Binding animations to blocks — `block_animations`

- **`id`** *(UUID, required, row id, default generated)*.
- **`owner_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)* — which kind of block gets animated.
- **`owner_id`** *(UUID, required, polymorphic FK)*.
- **`animation_id`** *(UUID, required, FK → animations, restrict on delete)*.
- **`trigger_kind`** *(enum, required, see trigger system in §8.3)* — when to play the animation.
- **`trigger_params`** *(JSON, optional)* — kind-specific params.
- **`config_override`** *(JSON, optional)* — per-binding overrides (duration, easing).
- **`created_at`** *(timestamp, default now)*.

**Uniqueness:** the combination (`owner_kind`, `owner_id`, `animation_id`, `trigger_kind`, `trigger_params`) is unique — you can't bind the same animation to the same block on the same trigger twice.

---

## 10. State transitions *(NEW in v2 — how a block moves between states)*

Models the directed graph of state changes for a block. Where `block_states` captures the *states*, this captures the *edges*.

**What each transition row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`owner_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)* — which kind of block this transition belongs to.
- **`owner_id`** *(UUID, required, polymorphic FK)*.
- **`from_state_id`** *(UUID, optional, FK → block_states)* — starting state. **`NULL` means "from any state"**.
- **`to_state_id`** *(UUID, required, FK → block_states)* — destination state.
- **`trigger_kind`** *(enum, required, see §8.3)* — the kind of event causing the change.
- **`trigger_params`** *(JSON, optional)* — kind-specific params (e.g. `{"duration_ms": 200}` for a `timer` trigger).
- **`description`** *(string, optional)* — human/agent-readable note.
- **`conditions`** *(JSON, optional)* — gate, e.g. `{"prop":"disabled","value":false}`.
- **`animation_id`** *(UUID, optional, FK → animations)* — animation to play during the transition.
- **`action_id`** *(UUID, optional, FK → actions)* — action to fire (wired after `actions` exists due to FK ordering).
- **`priority`** *(integer, required, default 100)* — when multiple transitions match the same event, higher wins.
- **`created_at`** *(timestamp, default now)*.

---

## 11. Actions (the structured event surface)

An action is a structured, named event a user (or the system) can perform on a block: `click`, `submit`, `change`, `navigate`, `shortcut`.

**What each action row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`owner_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)*.
- **`owner_id`** *(UUID, required, polymorphic FK)*.
- **`name`** *(string, required)* — short identifier.
- **`kind`** *(enum: click / submit / change / navigate / shortcut, required)*.
- **`description`** *(string, optional)*.
- **`event_name`** *(string, optional)* — the structured event emitted, e.g. `'ticket.submitted'`.
- **`destination_screen`** *(UUID, optional, FK → screens)* — navigation target.
- **`destination_page`** *(UUID, optional, FK → pages)*.
- **`payload_schema`** *(JSON, optional)* — JSON Schema describing the event payload.
- **`created_at`** *(timestamp, default now)*.

After `actions` exists, the schema wires `state_transitions.action_id` back to it.

---

## 12. Revisions (the approve/reject/modify loop)

The audit trail and review workflow. Any block can have a revision history — proposals, approvals, rejections, with full snapshots.

**What each revision row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`target_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)* — what's being revised.
- **`target_id`** *(UUID, required, polymorphic FK)*.
- **`payload`** *(JSON, required)* — snapshot of the proposed state of the block.
- **`parent_id`** *(UUID, optional, FK → revisions)* — pointer to a prior revision (lineage).
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'proposed')*.
- **`proposed_by`** *(string, required)*, **`decided_by`** *(string, optional)*, **`decided_at`** *(timestamp, optional)*, **`rationale`** *(string, optional)*.
- **`creation_strategy`** *(string, optional)* — which workflow produced this revision (`from-components`, `from-page`, `from-sections`, `dream`). Kept as string for extensibility as new workflows are added.
- **`created_at`** *(timestamp, default now)*.

**Indexes:** by target (for "show me everything proposed on screen X") and a partial index on pending proposals.

---

## 13–17. Materialized views — one query per block level

*(Expanded in v2.2 to cover every block in the hierarchy, not just pages and flows. Flattened in v2.3 — base-block fields now project as top-level columns instead of being nested inside a single jsonb blob, and every view exposes `canonical_image_url`.)*

Every block in the hierarchy has a `_full` materialized view. Each view aggregates the base row — projected **flat**, one column per base-table field — plus all polymorphic satellites attached to that block (states, prototypes, actions, animations, revisions) as `jsonb` arrays, plus structural children where applicable. Each view also LEFT JOINs `prototypes` on `canonical_prototype_id` and exposes the resulting `image_url` as `canonical_image_url`, so the UI agent never has to do a second lookup just to get the canonical thumbnail. The UI-composition agent issues one read against the appropriate view and gets enough context to render or reason about that block without writing joins.

### Shape contract

For every `<block>_full` view:

| Section | Shape |
|---|---|
| Base-block fields | top-level columns mirroring the underlying `<block>` table |
| `canonical_image_url` | `text` — derived from `canonical_prototype_id → prototypes.image_url` |
| Structural children (e.g. `components`, `nested_sections`, `sections`, `screens`, `pages`) | `jsonb` array |
| Polymorphic satellites (`states`, `prototypes`, `actions`, `animations`, `revisions`) | `jsonb` array |

Only the aggregated arrays remain as `jsonb`; everything that lives on the base row is a flat column.

### 13. `component_full`

Returns the flat columns of `components` (slug, name, when_used / how_behaves / interactions / information, props_schema, default_props, category, tags, status, version, …, plus `canonical_image_url`) plus its `states`, `prototypes` (ordered with `is_live_rendition` first), `actions`, `animations` (with their binding triggers), and `revisions`. The atom-level context load.

### 14. `section_full`

Returns the flat columns of `sections` (plus `canonical_image_url`) along with its `components` (with `position`, `slot_name`, props overrides), any `nested_sections`, and the full set of satellites (`states`, `prototypes`, `actions`, `animations`, `revisions`).

### 15. `screen_full`

Returns the flat columns of `screens` (plus `canonical_image_url`) along with its `sections` (ordered, with per-screen shell-area and config overrides), and the full set of satellites.

### 16. `page_full` *(enhanced in v2.2, flattened in v2.3)*

Returns the flat columns of `pages` (plus `canonical_image_url`) along with all its `screens` (each carrying its sections and screen-level states), and the page-level satellites (`states`, `prototypes`, `actions`, `revisions`). Screens are ordered with the default screen first, then by `position_in_screen`.

### 17. `flow_full` *(enhanced in v2.2, flattened in v2.3)*

Returns the flat columns of `flows` (plus `canonical_image_url`) along with all its `pages` (in flow-position order, with entry/exit flags), and the flow-level satellites (`states`, `prototypes`, `revisions`).

### Refresh strategy

Materialized views are eventually consistent. The current expectation is scheduled refresh; if hot reads matter, swap to trigger-based refresh later. Each view has a `UNIQUE INDEX` on `(id)` so refreshes can run with `REFRESH MATERIALIZED VIEW CONCURRENTLY` without blocking readers. None of these are streaming.

---

## 15. Action sequences *(NEW in v2.1)*

A named, authored sequence of user actions that crosses one or more blocks. Standalone — not owned by a single block. The steps inside it carry their own block context.

This is the design-time blueprint: *"here's how this journey is supposed to flow."*

**What each sequence row stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`slug`** *(string, required, unique)*, **`name`** *(string, required)*, **`description`** *(string, required)*.
- **`feature_area`** *(string, optional)* — *(legacy; flagged for removal in v2.3, see open items)*.
- **`starts_on_kind`** *(enum: flow / page / screen / ..., optional)* / **`starts_on_id`** *(UUID, optional, polymorphic FK)* — entry anchor.
- **`ends_on_kind`** *(enum, optional)* / **`ends_on_id`** *(UUID, optional, polymorphic FK)* — terminal anchor.
- Prose fields, all *(string)*:
  - **`when_used`** *(required)* — *"agent uses AI-suggested reply draft"*.
  - **`user_goal`** *(required)* — *"send reply using draft, with edits if needed"*.
  - **`preconditions`** *(optional)* — *"ticket open in source system, side panel visible"*.
  - **`expected_outcome`** *(optional)* — *"reply sent; signal 2 logged if edited"*.
- **`emits_signals`** *(list of enum: signal_1 / signal_2 / signal_3, optional, derived from steps via trigger)* — e.g. `{'signal_1','signal_2'}`.
- **`canonical_prototype_id`** *(UUID, optional, FK → prototypes)* — visual reference (e.g. a video walkthrough).
- **`embedding`** *(vector, 1536 dimensions, optional)*.
- **`status`** *(enum: draft / proposed / approved / rejected / deprecated, required, default 'draft')*, **`version`** *(integer, required, default 1)*, **`created_by`** *(string, optional)*, **`created_at`, `updated_at`** *(timestamp, default now)*.

---

## 16. Sequence steps *(NEW in v2.1 — canonical shape, tree)*

The canonical step shape. Each row belongs to one `action_sequence` and describes one step inside the designed journey.

> **Recorded traces are not stored in this table.** Runtime telemetry lives in a separate analytics store that mirrors this shape with extra runtime fields (when the step happened, how long it took, what was observed). Each loop iteration in a recorded trace becomes its own row in the analytics store.

**Tree structure for branching:**

- **`parent_step_id`** *(UUID, optional, FK → sequence_steps, cascade on delete)* — pointer to the step above this one in the tree. NULL on root.
- **`branch_label`** *(enum: primary / cancel / error / regenerate / retry / edit / discard / high_conf / med_conf / low_conf / alternative, optional)* — `NULL` on the root primary step; named on alternates.
- **`position`** *(integer, required)* — ordering within siblings under the same parent + branch.

This is how branching works: a parent step can have multiple children, each with a distinct branch label. At a decision point ("agent reviews draft") you get four children — Use-as-is (primary, label NULL), Edit (`edit`), Regenerate (`regenerate`), Discard (`discard` or `cancel`).

**What else each step stores:**

- **`id`** *(UUID, required, row id, default generated)*.
- **`sequence_id`** *(UUID, required, FK → action_sequences, cascade on delete)* — the canonical sequence this step belongs to.
- **`action_id`** *(UUID, optional, FK → actions, restrict on delete)* — which action is performed (reuses the existing actions table).
- **`on_kind`** *(enum: flow / page / screen / section / component / token / animation / sequence, required)*, **`on_id`** *(UUID, required, polymorphic FK)* — *which block* this step happens on. Required, because sequences cross blocks.
- **`precondition_state_id`** *(UUID, optional, FK → block_states)* — expected block state before this step.
- **`postcondition_state_id`** *(UUID, optional, FK → block_states)* — expected block state after.
- **`branch_condition`** *(JSON, optional)* — gate, e.g. `{"field":"assessment.confidence","op":">=","value":0.75}` — how confidence-gated branches are expressed.
- **`emits_signal`** *(enum: signal_1 / signal_2 / signal_3, optional)* — learning signal emitted at this step. A trigger rolls these up into the parent sequence's `emits_signals` array.
- **`input_example`** *(JSON, optional)* — example payload for this step (canonical only).
- **`notes`** *(string, optional)* — free text.
- **`created_at`** *(timestamp, default now)*.

**Constraints worth knowing:**

- **Sibling ordering:** within the same `(sequence_id, parent_step_id, branch_label)`, `position` must be unique.
- **Cycles allowed:** `parent_step_id` can point back to an earlier step — that's how a "Regenerate"-style loop is expressed in the canonical journey.

---

## Open items

### Still open

1. **Re-embedding triggers** — when prose fields change, queue an embedding refresh. Likely a workflow runner (Temporal), not a Postgres trigger.
2. **`actions_summary` refresh on flows** — keep that denormalized JSON in sync via trigger.
3. **Visibility conditions on `screen_sections`** — if sections show/hide based on state, add a `visibility_condition` JSON column.
4. **MEMORY.md from the whiteboard** — is it cross-run agent memory (separate system) or per-flow context (column on flows)?
5. **emits_signals derivation trigger** — implement the trigger that maintains `action_sequences.emits_signals` from `sequence_steps.emits_signal`. Decision is made (derived); plumbing is not yet built.
6. **Analytics-store mirror schema** — define the trace-side step shape in the warehouse (adds `occurred_at`, `duration_ms`, `output_observed`, `session_id`, `user_id`) and the ETL contract that lets canonical and recorded be compared.
7. **`sequence_full` materialized view** — one query for an agent to load an entire journey tree. Design and add once sequences are populated.
8. **Page state-machine view** *(new)* — derive a "screens reachable from screen X on this page, via which actions, under what conditions" view from `sequence_steps` where steps reference different screens on the same page. Surfaces the page-level state graph without duplicating it as data.
9. **Live-rendition capture job** *(new)* — CI workflow that screenshots each component from its rendered code and upserts a prototype row with `is_live_rendition = TRUE`. Runs on component-code changes.
10. **`action_sequences.feature_area`** *(new)* — still present on the sequences table. Consider replacing with the same `user_persona` / `surface` / `success_criteria` / `design_principles` / `anti_patterns` set we adopted on flows. Did not change unilaterally — confirm intent first.

### Resolved during v2.1

- **Tenant scoping — not needed.** Product is single-tenant; every customer gets the same library. Revisit only if white-label becomes a requirement.
- **Recorded traces — separate analytics store.** Not in this Postgres DB.
- **Sequence `emits_signals` — derived.** Trigger-maintained from per-step `emits_signal` (implementation pending).
- **Recorded loop semantics — one row per iteration.** No change to this DB; relevant to the analytics-store mirror.

### Resolved during v2.2

- **Token families defined.** Ten families with documented JSON value shapes (color, spacing, typography, radius, shadow, motion, opacity, z-index, breakpoint, icon). Stored as a `token_family` enum, plus `usage_notes` per row for AI context.
- **Block state coverage clarified.** block_states covers component/section/screen/page intra-block variants. Page-level "which screen is showing" is handled by action_sequences, with a future `page_state_machine` view to derive it.
- **canonical_prototype_id linkage documented.** Chain is `block.canonical_prototype_id → prototypes.image_url → object storage`. Live renditions sourced from screenshots of code; Storybook is the human-facing reference and lives outside this table.
- **position_in_page replaced with position_in_screen.** Enum capturing layout region (main / navbar / sidebars / header_bar / modal / etc.) rather than linear ordering. Progression governed by action_sequences.
- **Flows AI-context refactor.** Dropped `feature_area` and `success_stories`; added `user_persona`, `surface`, `success_criteria`, `design_principles`, `anti_patterns`.
- **Materialized views at every block level.** Added `component_full`, `section_full`, `screen_full`; enhanced `page_full` and `flow_full` to include satellites.

---

Sources: `design_system_schema_v2.sql`, [QA Agent — Flows and Screens](https://linear.app/platform/document/qa-agent-flows-and-screens-88b105840a7d)
