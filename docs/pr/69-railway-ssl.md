---
doc_id: reviews.pr.69-railway-ssl
title: "PR #69 \u2014 Railway SSL support + cutover runbook + auth-server fix"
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
human_summary: "PR 69 \u2014 Railway SSL + runbook + auth-server fix Neura Docs \u203A\
  \ Home \u203A PR Archive \u203A 69 PHASE 0a STEP 7 PR 69 \u2014 Railway SSL support\
  \ + cutover runbook + auth-server fix Closes the SSL gap that local validation surfaced\
  \ Railwa."
machine_summary: PR 69 added Railway Postgres SSL handling, the production cutover
  runbook, and dialect-aware auth-server verification-table bootstrap so Better Auth
  can boot against Postgres.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- auth
- infrastructure
- railway
- postgres-cutover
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
  md: docs/pr/69-railway-ssl.md
  html: docs/pr/69-railway-ssl.html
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
  summary: Replaced generated companion text with production cutover and auth-server
    fix documentation.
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
order: 140
summary: PR 69 closed the Railway SSL gap and made auth-server startup compatible
  with Postgres.
---
# PR #69 — Railway SSL support + cutover runbook + auth-server fix

PR #69 closes the production-specific gap in the Postgres cutover stack: Railway
managed Postgres requires SSL, and the auth-server's startup bootstrap also needed
to stop assuming MySQL DDL.

## What Landed

- `src/neura/config.py` and `src/neura/db/connection.py` understand `POSTGRES_SSL`
  and Postgres URL SSL query parameters.
- `src/neura/db/migrations/env.py` strips runtime SSL query parameters before giving
  the URL to SQLAlchemy, then reinjects the right asyncpg connect args.
- `docs/railway-postgres-cutover.md` documents the managed Railway plugin path,
  pgvector fallback path, migration order, smoke tests, rollback, and cleanup window.
- `auth-server/src/index.ts` factors the Better Auth `verification` table bootstrap
  into a dialect-aware helper that emits valid Postgres DDL and indexes.

## Why It Mattered

Local Postgres validation does not prove Railway production readiness. Railway's
managed database rejects unencrypted connections, so a codebase that passes local
`alembic upgrade head` can still fail during production boot unless SSL handling is
explicit in both app runtime and migration runtime.

## Verification Evidence

- `tests/test_migration_env_ssl.py` covers SSL URL parsing, env fallback, and
  `verify-full` context creation.
- Auth-server tests cover Postgres bootstrapping of the `verification` table.
- The remaining live validation item is exercising the SSL path against an actual
  Railway preview or production database.

## Agent Retrieval Notes

Use this page for "why did Railway need separate SSL handling?" or "what fixed the
Better Auth Postgres boot crash?" Use `docs/railway-postgres-cutover.md` for the
operator command sequence.

HTML source: [69-railway-ssl.html](69-railway-ssl.html).
