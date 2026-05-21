---
doc_id: reviews.pr.66-driver-config
title: "PR #66 \u2014 Driver + URL + Alembic config"
section: reviews
type: review
doc_kind: review
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: "PR 66 \u2014 Driver + URL + Alembic config Neura Docs \u203A Home\
  \ \u203A PR Archive \u203A 66 PHASE 0a STEP 1 PR 66 \u2014 Driver + URL + Alembic\
  \ config Purely additive scaffolding: asyncpg dependency, dialect-aware Settings\
  \ , DatabasePool Postg."
machine_summary: 'PR 66 introduced the additive Postgres entry points: asyncpg dependency,
  dialect-aware Settings URL derivation, DatabasePool Postgres connect/health branches,
  Alembic asyncpg normalization, and env documentation while preserving MySQL behavior.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- postgres-cutover
- migrations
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
  md: docs/pr/66-driver-config.md
  html: docs/pr/66-driver-config.html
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
  summary: Replaced generated snippet text with code-grounded PR summary, surfaces,
    verification, and follow-up guidance.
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
order: 110
summary: PR 66 added the first Postgres cutover seam without changing production MySQL
  behavior.
---
# PR #66 — Driver + URL + Alembic config

PR #66 is the first Phase 0a cutover step. It makes Neura capable of recognizing
Postgres configuration without moving any runtime path away from MySQL yet.

## What Landed

- `pyproject.toml` adds `asyncpg` while retaining the MySQL driver for the cutover
  window.
- `src/neura/config.py` derives `database_dialect`, `async_database_url`, and
  `sync_database_url` from explicit env or the `DATABASE_URL` scheme.
- `src/neura/db/connection.py` adds a Postgres `DatabasePool` branch for connect,
  disconnect, and health checks. Query execution remains intentionally stubbed for
  Postgres until PR #67.
- `src/neura/db/migrations/env.py` normalizes MySQL and Postgres URL schemes so
  Alembic can run sync MySQL migrations or asyncpg Postgres migrations from the
  same migration history.
- `.env.example` documents the new dialect and Postgres environment variables.

## Why It Was Safe To Merge First

The change is additive. Existing MySQL deploys still default to `mysql`, existing
repositories still use the MySQL execution path, and the Postgres pool refuses query
execution until the repository audit lands. This keeps the branch from creating a
half-working Postgres mode that silently accepts writes.

## Verification Evidence

- Settings tests cover dialect priority, URL parsing, and async/sync URL emission.
- Database pool tests cover dialect validation, mocked asyncpg lifecycle, and
  health-check routing.
- Smoke validation confirmed a `postgresql+asyncpg://` URL resolves to Postgres
  without mutating the MySQL fields.

## Follow-Up Boundary

Do not use PR #66 alone as evidence that Postgres is operational. The required next
step is PR #67, which implements Postgres query execution, rewrites migrations, and
audits repository SQL.

HTML source: [66-driver-config.html](66-driver-config.html).
