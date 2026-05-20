---
doc_id: reviews.pr.67-migrations-and-repos
title: "PR #67 \u2014 Dialect-aware migrations + repository audit"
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
human_summary: "PR 67 \u2014 Dialect-aware migrations + repository audit Neura Docs\
  \ \u203A Home \u203A PR Archive \u203A 67 PHASE 0a STEPS 2 + 3 PR 67 \u2014 Dialect-aware\
  \ migrations + repository audit The largest PR in the stack. All 27 Alembic migrations\
  \ and."
machine_summary: PR 67 made the existing migration history and core repository writes
  dialect-aware across MySQL and Postgres, adding pgvector/pg_trgm extension setup,
  SQL dialect helpers, asyncpg execute paths, and repository upsert rewrites.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- postgres-cutover
- repositories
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
  md: docs/pr/67-migrations-and-repos.md
  html: docs/pr/67-migrations-and-repos.html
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
  summary: Replaced generated companion text with code-grounded migration and repository
    audit notes for agents.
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
order: 120
summary: PR 67 replayed the migration history on Postgres and moved repository SQL
  through dialect-aware helpers.
---
# PR #67 — Dialect-aware migrations + repository audit

PR #67 is the heavy code-path PR in the Phase 0a stack. It converts the existing
schema and repository layer from "MySQL only" to "MySQL or Postgres" without
collapsing migration history.

## What Landed

- `src/neura/db/migrations/dialect_helpers.py` centralizes type/default/index
  differences so the historical Alembic revisions can emit valid DDL for both
  engines.
- Existing revisions were preserved and rewritten where needed for JSONB, text
  columns, boolean defaults, trigger semantics, and Postgres-safe index creation.
- `027_pgvector_extension.py` installs `vector` and `pg_trgm`, preparing the later
  retrieval/entity graph work without adding embedding tables in this PR.
- `src/neura/db/sql_dialect.py` adds placeholder conversion, identifier quoting,
  upsert construction, and dialect-specific insert ID behavior.
- `src/neura/db/connection.py` fills in the Postgres `execute`/`execute_many` path
  on top of asyncpg.
- Thirteen repository classes move their upsert and ordering SQL through the new
  dialect helpers, including Linear, Slack, GitHub App, user-token, and project
  member repositories.

## Risk Areas

- `BaseRepository._transaction` still lacks a Postgres transaction path in this PR.
  Callers that require multi-statement transactions must remain on MySQL until that
  follow-up is implemented.
- MySQL table kwargs and `with_variant` type choices intentionally remain so old
  MySQL environments can still migrate during the transition.

## Verification Evidence

- Alembic upgrade and downgrade were exercised on real Postgres with pgvector.
- SQL generation was checked for both MySQL and Postgres.
- Repository tests cover dialect-specific upsert SQL and insert ID behavior.
- A live Postgres smoke verified `LinearTeamRepository.upsert` through
  `ON CONFLICT DO UPDATE`.

## Agent Retrieval Notes

Use this page when answering "where did the Postgres repository support land?" or
"which migration helpers should a new migration use?" For runtime tenant/RLS behavior,
jump to PR #68 and `docs/designs/neura-tenant-context-propagation.md`.

HTML source: [67-migrations-and-repos.html](67-migrations-and-repos.html).
