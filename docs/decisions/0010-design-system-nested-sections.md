---
doc_id: decisions.0010-design-system-nested-sections
title: 0010. Design-System Schema v2 — Nested Sections
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Design-system sections can nest under other sections via parent_id,
  letting Storybook (dss) and Next.js dev render the same layout from one DB source
  instead of layout-wrapping at codegen time. The set_children MCP tool reconciles
  a single parent's children list, and was hardened against duplicate-slug-induced
  UniqueViolation during the 1..N position rewrite.
machine_summary: Section table gains parent_id (self-FK), enabling sub-sections under
  sections. The shotgun and design-system writers retain primary block insertion semantics;
  nested children are surfaced via set_children which now uses list-valued grouping
  (not dict comprehension) over current_by_slug so duplicate slugs survive the read
  step and the position rewrite picks the lowest-positioned representative.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- design-system
- mcp
- db
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0003-mcp-transport-streamable-http
  - decisions.0009-fastmcp-mounted-inside-fastapi
disclosure_group: decisions
source_paths:
  md: docs/decisions/0010-design-system-nested-sections.md
  html: docs/decisions/0010-design-system-nested-sections.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — design-system v2 schema with nested sections via parent_id;
    set_children reconciliation hardened against duplicate slugs.
  content_changed: true
  reviewers: []
  related_pr: null
order: 100
summary: Architecture decision — design-system sections support nesting via parent_id
  so dss + Next render the same layout from DB.
---

# 0010. Design-System Schema v2 — Nested Sections

> **Companion HTML:** [0010-design-system-nested-sections.html](0010-design-system-nested-sections.html)

- Status: accepted
- Decision date: 2026-05-22 (commit `42d173c`, PR #164 — "feat(design-system): nested sections — DB foundations + set_children dupe-fix")
- Deciders: @abhirup, @jordan
- Historical ticket: PR #164 (nested sections + dupe-fix), companion dss-side prep in `abhirupghosh/state-based-section-overrides`
- Shipped surface: `src/neura/design_system/models.py`, `src/neura/design_system/writers.py`, `src/neura/design_system/mcp_server.py` (`set_children` tool)

## Context

Neura's design-system schema v1 modeled sections as a flat list under a screen. Layout wrapping — "this card is inside that grid, which is inside that hero" — was reconstructed at codegen time by the dss (design-system-schema) Storybook renderer via a `shapeSection` transform. The Next.js dev runtime did not run `shapeSection`; it read sections in flat order and rendered them sequentially.

The result was two render paths for the same logical layout:

- **Storybook (dss).** Ran `shapeSection` at codegen time, wrapping flat sections into nested layout blocks based on heuristics.
- **Next dev (frontend).** Read sections flat from `/design-system` API and rendered without wrapping.

The two diverged visibly. A change that looked right in Storybook routinely broke in Next, or vice versa. The root cause: Storybook's heuristic-driven wrapping was applied at one layer; Next's flat read happened at a different layer; the DB carried neither version of truth.

The forcing constraint was the "Storybook == Next dev by construction" guarantee we wanted for designer iteration. Without it, every designer change requires double-verification across both renderers, which is hostile UX.

## Decision

Add a `parent_id` self-FK column to the `section` table so sections can nest under other sections. The DB becomes the source of truth for layout structure; both Storybook and Next read the same nested tree. Layout-wrapping logic moves out of codegen and into the schema. The `set_children` MCP tool reconciles a single parent's child list and was hardened against a duplicate-slug bug during the rollout.

### §1 — `section.parent_id` self-FK enables nesting

The `section` table gains a nullable `parent_id` column with a self-FK to `section.id`. Top-level sections (those directly under a screen) have `parent_id = NULL`; nested sub-sections carry the parent section's UUID. The existing `parent_screen_id` continues to hold the root anchor for queries that need "all sections of this screen."

Queries that materialize the full tree do one recursive CTE per screen:

```sql
WITH RECURSIVE tree AS (
  SELECT s.* FROM section s WHERE s.parent_screen_id = $1 AND s.parent_id IS NULL
  UNION ALL
  SELECT s.* FROM section s JOIN tree t ON s.parent_id = t.id
)
SELECT * FROM tree ORDER BY tree.position;
```

### §2 — Writers retain primary-block semantics; nesting is reconciliation-driven

`writers.py` continues to insert one primary section per create call. Nested children are not implied by the insert — they are explicitly composed via the `set_children` MCP tool. This keeps individual section writes simple and idempotent; nesting structure is a separate concern.

### §3 — `set_children` reconciles a single parent

The MCP `set_children` tool ([`design_system/writers.py`][writers]) takes a parent ID and a desired ordered list of child slugs. It computes the diff against the current DB state and applies it atomically:

- Children present in DB but not in the input list are detached (their `parent_id` set to NULL or to the new parent if reassigned).
- Children present in input but not DB are linked.
- Children present in both have their `position` (1..N) refreshed to match input order.

The entire diff applies in one transaction; intermediate states are not visible to readers.

### §4 — Duplicate-slug dupe-fix in `set_children` (PR #164 stabilization)

The first cut of `set_children` materialized current state via a dict comprehension keyed by child slug:

```python
current_by_slug = {r["child_slug"]: r for r in current_rows}  # ❌ silently drops dupes
```

When two existing children shared a slug (which the schema permitted; the unique constraint was on `(parent_id, position)`, not on slug), the second row silently overwrote the first in `current_by_slug`. The orphan row remained in DB but was invisible to the diff. The subsequent 1..N position rewrite then collided on the orphan's old position, raising `UniqueViolation`.

The fix groups by slug into a list and picks the lowest-positioned representative:

```python
current_by_slug: dict[str, list[Row]] = defaultdict(list)
for r in current_rows:
    current_by_slug[r["child_slug"]].append(r)
# Process all duplicates explicitly; never silently overwrite.
```

This shipped in PR #164 (`f4e5c3...` per the commit body). Without the fix, set_children was non-idempotent in the presence of duplicate slugs — re-running the same input would crash on the second call.

### §5 — Migration path: backfill `parent_id = NULL` for v1 data

The migration that adds `parent_id` defaults it to NULL for every existing row. v1 deployments continue to render flat (Storybook applied wrapping; Next did not). dss-side prep in `abhirupghosh/state-based-section-overrides` (commit `551cafa`) stops applying `shapeSection` heuristics once nested DB data exists. The cutover is per-screen: a screen with all nested children defined renders the new way; a screen without them still renders flat.

## Consequences

### Positive

- Storybook and Next dev render from the same DB structure — divergence is eliminated by construction.
- Designers can express nested layouts (grids inside heroes inside page wrappers) once, in the DB, and both renderers see the same structure.
- The recursive-CTE query is cheap (N=section count per screen, typically <100); index on `(parent_id, position)` keeps it sub-millisecond.
- Removing `shapeSection` from codegen reduces dss complexity — fewer heuristics, fewer ways to be wrong.

### Negative

- Existing screens with implicit wrapping (no `parent_id` set) continue to render flat. Migration to nested is per-screen, manual work for the design team.
- Recursive CTE means tree depth is unbounded in schema; runaway recursion would only fail on the query side. Practically every screen is ≤3 levels deep so this is theoretical.
- `set_children` is a write-heavy operation when a parent's list changes; the position rewrite is O(N) writes. At v1 N is ≤50; at 1000 we'd revisit.

### Neutral

- The unique constraint on `(parent_id, child_slug)` was not added in PR #164 even though it would prevent the duplicate-slug class entirely. Deferred because legacy data may have intentional duplicates pending migration; tracked as a follow-up.

## Alternatives considered

1. **Keep `shapeSection` and add it to Next.** Considered. Rejected because the heuristic was a pile of historic decisions specific to dss; porting it to Next would duplicate the rot rather than retire it.
2. **Materialize layout as a JSON tree column on `screen`.** Rejected — denormalized JSON is hard to query, hard to migrate, and loses per-section row-level addressability for tools like `update_section_component`.
3. **Adjacency-list via a separate `section_nesting` link table.** Rejected — adds a join for every read and the self-FK is structurally simpler. Adjacency list wins when nesting is many-to-many; section nesting is strictly tree-shaped, so self-FK is appropriate.

## Implementation outline

1. Migration adds `parent_id` to `section` with NULL default and self-FK to `section.id` on delete cascade.
2. `src/neura/design_system/models.py` updates the `Section` Pydantic model with `parent_id: UUID | None`.
3. `src/neura/design_system/writers.py` updates `set_children` per §3 + §4. The list-valued grouping is the load-bearing change.
4. MCP tool surface (`mcp_server.py`) re-exports `set_children` unchanged at the protocol level; only internals change.
5. View-backed `list_sections` / `search_sections` join in nested children where requested via an `include_nested` flag.
6. Tests at `tests/design_system/test_set_children.py`, `tests/design_system/test_nested_sections.py` cover idempotency, duplicate slugs, position rewrites, and the recursive query shape.

## Open questions

- Whether to add a unique constraint on `(parent_id, child_slug)`. Would eliminate the dupe class entirely but blocks legacy data — needs a one-shot dedupe migration first.
- Whether `set_children` should support a "destructive" mode (delete children removed from the list) vs the current "detach" semantics (set `parent_id = NULL`). Today detach is safer; destructive would be opt-in.

[writers]: ../../src/neura/design_system/writers.py
