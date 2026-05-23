---
doc_id: reviews.pr.index
title: Pull Request Documentation
section: reviews
type: index
doc_kind: section_index
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: "PR Archive \u2014 Neura Docs Neura Docs \u203A Home \u203A PR Archive\
  \ ARCHIVE Pull Request Documentation Per-PR breakdowns of significant changes shipped\
  \ to main . Each entry captures what landed, why, and the verification evidence.\
  \ Ph."
machine_summary: Index of documented Neura PRs, currently covering the Phase 0a Postgres
  cutover stack from driver configuration through Railway SSL production readiness.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
- postgres-cutover
- reviews
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reviews
source_paths:
  md: docs/pr/index.md
  html: docs/pr/index.html
metadata_quality:
  state: human_reviewed
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-05-20'
  author: codex-docs-pass
  change_type: updated
  summary: Replaced generated index text with an agent-readable PR archive map and
    retrieval guidance.
  content_changed: true
  reviewers: []
  related_pr: '153'
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, paired documentation surface, and initialized
    the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 150
summary: PR archive index for significant Neura changes, starting with the Phase 0a
  Postgres cutover stack.
---
# Pull Request Documentation

This archive records PRs whose operational or architectural context is useful after
merge. It is not a changelog for every commit; it is a retrieval surface for future
agents and reviewers who need to answer "why did this exist?", "what changed?", and
"how was it verified?"

## Phase 0a — Postgres Cutover

| PR | Purpose | Read When |
|---|---|---|
| [#66](66-driver-config.md) | Add the Postgres configuration seam: asyncpg dependency, dialect-aware settings, pool branch, and Alembic URL normalization. | You need to understand how Neura decides between MySQL and Postgres. |
| [#67](67-migrations-and-repos.md) | Rewrite migrations and repository SQL to run on both engines. | You are adding a migration, repository upsert, or dialect-specific SQL. |
| [#68](68-rls-ci-perf-auth.md) | Add tenant context, Postgres CI, performance guardrails, and Better Auth dialect selection. | You are touching tenant isolation, auth-server DB selection, or cutover perf checks. |
| [#69](69-railway-ssl.md) | Add Railway SSL handling, the production runbook, and Postgres-safe auth-server verification bootstrap. | You are operating the production cutover or debugging Railway Postgres connectivity. |

## Maintenance Rules

- Add both `.md` and `.html` for every documented PR.
- Keep the Markdown agent-readable: summary, changed surfaces, risks, verification,
  and follow-up boundaries.
- Keep the HTML reviewer-readable: first-screen status, detailed changed areas,
  test evidence, and links to related runbooks or initiative summaries.
- Update `.docs-pairs.yaml` when adding a new pair.

HTML source: [index.html](index.html).
