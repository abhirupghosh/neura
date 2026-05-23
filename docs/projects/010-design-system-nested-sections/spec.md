---
doc_id: projects.010-design-system-nested-sections
title: 010. Design-System Schema v2 — Nested Sections
section: projects
type: spec
doc_kind: project_spec
status: shipped
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: "Design-system schema v2 — nested sections. Moves layout-wrapping shape out of the dss codegen-time shapeSection transform and into the DB as real sub-sections, so Storybook renders identically to Next dev by construction. Bundles DB foundations + a set_children duplicate-slug correctness fix landed in PR #164 (commit 42d173c)."
machine_summary: "Project spec for design-system schema v2 (nested sections). PR #164 (commit 42d173c) landed: (1) sections.parent_section_id + sections.position + sections.slot_name + sections.config_override columns enabling N-level nesting; (2) writers.py set_children dupe-fix replacing dict-comprehension current_by_slug (which silently overwrote duplicates and crashed the 1..N position rewrite with UniqueViolation) with a list-valued grouping where the lowest-positioned DB row per slug wins as canonical and extras sweep into removed; (3) SectionsWriter.create threading position/slot_name/config_override through the INSERT and enforcing the (parent IS NULL) = (position IS NULL) invariant at the writer boundary; (4) tests for nested-section composition, duplicate-slug reconciliation, and orphan handling. Pairs with the dss-side renderer prep on abhirupghosh/state-based-section-overrides (commit 551cafa)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- design-system
- database
related_docs:
  implements: []
  depends_on:
  - projects.003-design-system
  governed_by:
  - decisions.0010-design-system-nested-sections
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.003-design-system
  - architecture.mcp-transport
disclosure_group: overview
source_paths:
  md: docs/projects/010-design-system-nested-sections/spec.md
  html: docs/projects/010-design-system-nested-sections/spec.html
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
  author: docs-overhaul-project-author
  change_type: updated
  summary: Filled spec from commit 42d173c (PR #164) and ADR-0010.
  content_changed: true
  reviewers: []
  related_pr: null
order: 10
summary: Design-system schema v2 — nested sections. DB foundations + set_children dupe-fix landed in PR #164.
---

# 010. Design-System Schema v2 — Nested Sections

> **Companion HTML:** [spec.html](spec.html)
> **Parent initiative:** [003-design-system/spec.md](../003-design-system/spec.md) — the broader design-system project that v1 shipped.

## Problem

The design-system schema v1 (project [003-design-system](../003-design-system/spec.md)) modeled `sections` as a flat list under each `screen` / `page`. Real designs have nested layouts: a "two-column" section contains a "left column" sub-section that contains a "card stack" sub-section that contains three "card" components. The v1 workaround was the **dss codegen-time `shapeSection` transform**: at code generation time, the dss (design-system-schema) codegen would synthesize wrapper components to express nesting. Two problems followed:

1. **Storybook ≠ Next dev.** Storybook rendered the sections as the DB has them (flat); Next dev rendered them as the codegen synthesized them (nested). A designer agent that composed a layout in Storybook saw a different tree than the engineer running `next dev`. The two surfaces drifted continuously.
2. **`set_children` correctness bug with duplicate slugs.** The Level 2 composition tool `set_children` reconciled a parent's child list by building `current_by_slug = {r['child_slug']: r for r in current_rows}`. When the DB legitimately had two rows with the same slug (e.g., two "header" sections at positions 0 and 5), the dict comprehension silently overwrote the second. The reconciliation then computed wrong "kept vs removed" sets, and the subsequent `1..N` position rewrite crashed with `UniqueViolation` on the partial unique index. This was a real production failure mode, not a theoretical concern.

The fix is to push the layout-wrapping shape out of codegen and into the DB as real sub-sections, so Storybook and Next dev render the same tree by construction — and to fix the `set_children` dupe-handling at the same time.

## Goal

Ship the schema v2 foundation that turns `sections` into an N-level tree (via `parent_section_id` + `position`), thread the new columns through `SectionsWriter.create` with the invariant that `(parent IS NULL) = (position IS NULL)` enforced at the writer boundary, and fix `set_children` so duplicate slugs are reconciled deterministically (lowest-positioned DB row wins as canonical; extras sweep into removed) — so a single transactional `set_children` call no longer crashes when the DB carries legitimate duplicates.

## Non-goals

- **dss renderer changes.** The dss-side renderer prep lives on `abhirupghosh/state-based-section-overrides` (commit 551cafa); the work pairs but is a separate landing.
- **Migrating existing flat sections to nested.** Existing sections continue to work as flat (parent NULL, position NULL); nesting is opt-in per new authoring path.
- **A new visual editor.** Designer agents continue to compose via `/mcp/design-system` MCP tools; no new web UI here.
- **Recursive depth limit enforcement.** v1 of the nested schema permits arbitrary depth; pathological deep nesting is a follow-on hardening task.
- **Cascading delete semantics.** Delete-by-parent cascade decisions are deferred to a follow-on; current behavior is "explicit per-child delete required."

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Schema | New columns on `sections`: `parent_section_id` (nullable FK to `sections.id`), `position` (int, nullable), `slot_name` (text, nullable), `config_override` (JSONB, nullable). Partial unique index on `(parent_section_id, position)` to prevent two children at the same slot. | Alembic migration under `src/neura/design_system/migrations/` |
| Invariant | `(parent_section_id IS NULL) = (position IS NULL)` enforced at `SectionsWriter.create()` boundary — error names the violated invariant by name so callers can self-correct | `src/neura/design_system/writers.py::SectionsWriter.create` |
| set_children | Replaced `current_by_slug = {r['child_slug']: r for r in current_rows}` (silently dropped duplicate slugs) with list-valued grouping. Lowest-positioned DB row per slug becomes the canonical match; extras sweep unconditionally into `removed`. Docstring spells out the rule. | `src/neura/design_system/writers.py::set_children` |
| MCP tool surface | `set_children` MCP tool re-exposed via `src/neura/design_system/mcp_server.py` with the fixed dupe-handling | `src/neura/design_system/mcp_server.py` |
| Tests | Coverage for: (a) creating a nested section with parent + position + slot_name + config_override; (b) attempting to create with parent set but position NULL (raises invariant violation); (c) `set_children` reconciliation against a parent that has legitimate duplicate slugs; (d) `set_children` 1..N position rewrite no longer crashes with UniqueViolation; (e) deep nesting smoke (4 levels) | `tests/test_design_system_*.py`, `tests/test_design_system_set_children_*.py` |
| dss companion | dss-side renderer prep on `abhirupghosh/state-based-section-overrides` (commit 551cafa) — paired but landed separately | external (`dss` repo) |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Invariant at boundary | `(parent IS NULL) = (position IS NULL)` is enforced at `SectionsWriter.create()` — the writer is the boundary, not the DB constraint, so the error message names the invariant by name. The partial UNIQUE index on `(parent_section_id, position)` is a secondary defense. |
| Idempotency | `set_children` is transactional and re-running the same input is a no-op (lowest-positioned canonical wins; extras swept; positions rewritten to 1..N deterministically). |
| Correctness over silence | The previous `current_by_slug = {r['child_slug']: r for r in current_rows}` silently dropped duplicates. The fix surfaces dupes via a list-valued grouping rather than swallowing them — every removed row is logged. |
| Reversibility | Migration adds nullable columns; existing flat sections still work (all four new columns NULL). Downgrade drops the columns and the partial index. |
| Audit | Every `SectionsWriter.create` writes a paired `revisions` audit row in the same transaction (carried over from v1). |
| Tenant scope | Design-system Postgres is single-tenant; nesting changes do not touch tenant semantics. |
| ADR cited | Per [ADR-0010](../../decisions/0010-design-system-nested-sections.md), schema v2 nested sections is the load-bearing decision; v1 flat schema remains valid for existing rows. |

## Tests / verification

| Gate | How |
|---|---|
| Migration | Smoke-test: migration adds the four new columns; downgrade drops them. Partial unique index `(parent_section_id, position) WHERE parent_section_id IS NOT NULL` is present. |
| Writer invariant | `SectionsWriter.create(parent_section_id=X, position=None)` raises a named invariant error. `SectionsWriter.create(parent_section_id=None, position=5)` likewise. `SectionsWriter.create(parent_section_id=X, position=0)` and `SectionsWriter.create(parent_section_id=None, position=None)` succeed. |
| set_children reconciliation | Given a parent with `(slug=header, position=0)` and `(slug=header, position=5)` in the DB and an input of `[{slug: header}]`, the lowest-positioned row (position 0) is kept; the position-5 row is in the `removed` set. |
| set_children 1..N rewrite | After reconciliation, surviving rows are renumbered `1..N` without `UniqueViolation`. (The previous bug crashed here.) |
| Nested composition | `SectionsWriter.create` + subsequent `set_children` on the new parent produces a 2-level tree with the right `(parent, position)` rows. |
| Deep smoke | 4-level nested tree (page → section → sub-section → sub-sub-section → component) builds in one transaction via `seed_block_graph`. |

## Exit criteria

- [x] Alembic migration adds `parent_section_id` + `position` + `slot_name` + `config_override` to `sections`.
- [x] Partial unique index `(parent_section_id, position) WHERE parent_section_id IS NOT NULL` present.
- [x] `SectionsWriter.create` threads the four new columns + enforces invariant.
- [x] `set_children` dupe-handling fixed (list-valued grouping; lowest-positioned canonical).
- [x] Tests cover invariant violation paths, dupe reconciliation, and the prior crash regression.
- [x] PR #164 landed (commit 42d173c).
- [x] ADR-0010 written.

## Open questions

1. **Recursive depth limit** — currently no enforced cap. Pathological deep nesting (e.g., 50 levels) would slow recursive queries. Add a cap if real designs ever approach 10 levels.
2. **Cascading delete** — what happens to children when a parent is `delete_component`'d (soft to `deprecated`)? Current behavior is "children stay; orphan rows accumulate." A follow-on should either cascade-deprecate or block delete when children exist.
3. **dss renderer pairing** — the dss-side renderer change (commit 551cafa) needs to land in production at the same time as this schema change to avoid Storybook drift during the rollout window. Tracked in dss repo.
4. **Position renumbering policy** — `set_children` rewrites positions to 1..N. If designers want to express "leave gaps" (positions 0, 5, 10), the current API does not support that. v1.1.

## References

- ADR: [decisions/0010-design-system-nested-sections.md](../../decisions/0010-design-system-nested-sections.md) — schema v2 nested-sections decision.
- Parent project: [003-design-system/spec.md](../003-design-system/spec.md) — broader design-system initiative.
- Architecture: [architecture/mcp-transport.md](../../architecture/mcp-transport.md) — MCP server posture.
- Commit: 42d173c — `feat(design-system): nested sections — DB foundations + set_children dupe-fix`.
- PR: #164.
- Companion (dss repo): commit 551cafa — `abhirupghosh/state-based-section-overrides`.
- Source: `src/neura/design_system/writers.py`, `src/neura/design_system/models.py`, `src/neura/design_system/mcp_server.py`.
