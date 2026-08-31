---
doc_id: decisions.0012-three-layer-docs-schema-rule
title: 0012. Three-Layer Docs Schema Rule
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
human_summary: Every schema change ships its docs in three layers in the same PR —
  Layer 1 (the SQLAlchemy mapped_column carries comment=… and the model docstring
  cites the governing ADR), Layer 2 (auto-generated per-table reference docs), Layer
  3 (domain encyclopedia indexes the new table). Migration headers declare tenant
  scope so agents reading the migration can tell whether RLS applies.
machine_summary: Three-layer docs rule for DB changes — (1) source-of-truth annotations
  on mapped_column(comment=...) and docstrings naming ADR + §Decision references,
  (2) generated reference under docs/architecture/schema or docs/reference/db, (3)
  domain index entry under docs/encyclopedia/. Migration header includes Tenant scope
  -- Yes or No. neura docs check fails if any of the three drift. Documented in ~/.claude/skills/md-doc-author/SKILL.md
  §4.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- docs-governance
- db
related_docs:
  implements: []
  depends_on:
  - decisions.0006-paired-md-html-docs
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0005-postgres-with-rls-for-multitenancy
disclosure_group: decisions
source_paths:
  md: docs/decisions/0012-three-layer-docs-schema-rule.md
  html: docs/decisions/0012-three-layer-docs-schema-rule.html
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
  summary: Authored ADR body — three-layer rule that every schema change moves all
    three layers in one PR; source-of-truth annotations live on SQLAlchemy columns.
  content_changed: true
  reviewers: []
  related_pr: null
order: 120
summary: Architecture decision — schema changes ship three docs layers (column comments,
  generated reference, domain index) in one PR.
---

# 0012. Three-Layer Docs Schema Rule

> **Companion HTML:** [0012-three-layer-docs-schema-rule.html](0012-three-layer-docs-schema-rule.html)

- Status: accepted
- Decision date: 2026-05-23 (this overhaul; codified in md-doc-author skill §4)
- Deciders: @abhirup
- Historical ticket: project 012 (this overhaul)
- Shipped surface: `~/.claude/skills/md-doc-author/SKILL.md` §4, `src/neura/docs_cli.py`, per-model docstrings going forward

## Context

The audit run at the start of project 012 found that schema documentation in `docs/` was systematically stale:

- 34 Alembic migrations had landed; encyclopedia indexes named 4 of the resulting tables.
- 40+ SQLAlchemy models had no `mapped_column(comment=…)` annotations, so `tbls`-style generators had nothing to draw from.
- Migration headers were inconsistent — some declared "Tenant scope: Yes" or "No"; most said neither, leaving agents reading the migration unable to tell whether RLS applies.

The forcing constraint comes from agent navigation: when an agent is asked "what's in the `meeting_user_preferences` table and is it tenant-isolated?", it should be able to answer from docs without reading SQL. Today it can't. The fix is not a one-time backfill (which decays); it's a structural rule about what every schema-changing PR includes.

Pepper's docs-enhancements project established a working version of this rule (referenced from the md-doc-author skill §4). The neura overhaul adopts it verbatim with one neura-specific addition: the migration header's `Tenant scope` line.

## Decision

Every schema-changing PR must move three docs layers in the same PR. A migration that lands without all three layers fails `neura docs check` and is blocked at CI.

### §1 — Layer 1: source-of-truth annotations on SQLAlchemy models

Every `mapped_column` carries a `comment=…` argument with a one-line semantic description. Every model docstring cites the governing ADR (`ADR-NNNN`, `§Decision <n>`) when the table is implementing an ADR. Tenant-scoped tables have a class-level note: `Tenant scope: Yes (RLS policy: <policy_name>)` or `Tenant scope: No`.

The `comment=` is the source of truth: Layer 2 generators read it; Layer 3 indexes link to it.

### §2 — Layer 2: generated reference per table

For every table, there is a generated reference doc under `docs/architecture/schema/<table>.md` (for core architectural tables) or `docs/reference/db/<table>.md` (for feature-specific tables). These docs have `sync_mode: generated` and `source_of_truth: manifest_generated_metadata` (per [ADR-0006](0006-paired-md-html-docs.md) §5). The content is regenerated from the model's `comment=` fields; hand-edits are clobbered.

Phase 2 PR2 (reference-author) ships Layer 2 for the existing tables; future schema PRs regenerate.

### §3 — Layer 3: domain encyclopedia index

For every area (org-brain, design-system, meetings, identity, …) there is `docs/encyclopedia/<area>.md` listing the tables in that area as `` `table_name` `` with one-line summaries and a link to the Layer 2 page. A new table that lacks an encyclopedia entry is invisible to agents asking "what tables are in <area>?".

### §4 — Migration header declares tenant scope

Every Alembic migration's docstring (the upper triple-quote block) includes one of:

```
Tenant scope: Yes
Tenant scope: No
```

This is the load-bearing line for agents that read migrations to understand cross-cutting impact. Agents reading a "Tenant scope: Yes" migration know that the new table will be inert until `tenant_scope()` is called.

### §5 — `neura docs check` enforces the rule

The CLI's check command validates:

- Every model class found under `src/neura/db/models/` has a matching Layer 2 doc.
- Every Layer 2 doc's `generated_from` pointer resolves to a model that exists.
- Every Layer 2 doc has at least one inbound link from an encyclopedia (Layer 3) doc.
- Every migration file has a `Tenant scope: …` line in its docstring.

Failures block CI. New tables added without all three layers fail loudly at PR review time.

### §6 — Backfill for existing data is in scope for this overhaul

Layer 3 (encyclopedia indexes) is backfilled by PR3 of this overhaul (architecture-author). Layer 2 (generated reference) is backfilled by PR2 (reference-author). Layer 1 (column comments + ADR-referencing docstrings) is a follow-up — too large to fold into the docs overhaul; tracked as project 013 once 012 ships.

## Consequences

### Positive

- Agents can answer "what's in this table?" and "is it tenant-isolated?" from docs alone, without SQL.
- Schema drift is visible at PR time, not at agent-confusion time.
- The `Tenant scope: Yes/No` migration header is a one-line gate that catches the common "forgot to add RLS" error.
- The rule scales to any future area (new ML feature store, new audit log table, …) without re-inventing the docs pattern.

### Negative

- Every schema PR is bigger by one or two doc files. Real cost, paid out in PR review time.
- Layer 1 backfill is large (40+ models). Without a one-time effort, the rule's value is degraded for the legacy surface.
- Generated Layer 2 docs need a generator (which we don't have yet — Phase 2 PR2 ships the first batch hand-shaped). Tracking the generator as a follow-up.

### Neutral

- The rule is opinionated about agent-readability: it privileges machine-traversable structure over prose-only narratives. Acceptable trade-off given the agent-heavy audience.

## Alternatives considered

1. **Layer 2 only (auto-generated reference, no encyclopedia or column comments).** Rejected — generators that read SQL columns produce blandly-named output ("created_at: timestamp"). Without column comments, the reference is no more informative than the schema.
2. **Layer 3 only (manually-maintained domain indexes).** Rejected — manually maintained docs decay; this is exactly the failure mode the audit found. The three-layer rule forces freshness via the column-comment seed.
3. **Wiki-only (docs in a separate repo).** Rejected because the schema lives in the code repo; cross-repo drift is harder to detect at PR time than same-repo drift.

## Implementation outline

1. The md-doc-author skill §4 (sourced from agent-skills) is the writing-side contract.
2. Going forward, every schema PR template includes a checklist for the three layers.
3. `neura docs check` extends to walk `src/neura/db/models/` and verify Layer 2 coverage.
4. PR2 of this overhaul lands Layer 2 backfill for the existing 40+ models.
5. PR3 lands Layer 3 (encyclopedia indexes for org-brain, design-system, meetings, identity, …).
6. Layer 1 backfill is tracked as project 013 (`docs/projects/013-schema-comments-backfill/spec.md`).

## Open questions

- Whether to fail CI on missing `comment=` annotations for new models (strict) vs warn (current Phase 2 plan, until Layer 1 backfill completes).
- Whether to extend the rule to Pydantic API models (request/response shapes) — they're not schema, but they're a similar reference surface. Tracked as a follow-up.
