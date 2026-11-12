---
doc_id: encyclopedia.db.ingest-events
title: '`ingest_events` Table'
section: encyclopedia
type: schema-table
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-11-12'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Org-brain table ingest_events — append-only ingestion event log — what
  arrived (slack message, github pr, linear issue, meeting transcript) before being
  projected into entities/facts.
machine_summary: Migration 028_org_brain_schema.py creates ingest_events (RLS attached
  in 029_org_brain_rls.py). Tenant-scoped via app.tenant_id GUC.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- org-brain
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.ingest-events-retention
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/ingest-events.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-12'
  author: claude-code
  change_type: updated
  summary: Documented the daily retention cron and its settings; corrected the id type.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---

# `ingest_events` table

Append-only ingestion event log — what arrived (Slack message, GitHub PR, Linear issue, meeting transcript) before being projected into entities/facts.

## Source of truth

- Migration: [`028_org_brain_schema.py (+ 029_org_brain_rls.py for RLS policies)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | BIGINT identity PK (insert order) |
| `tenant_id` | STRING NOT NULL — RLS scope |
| `(see migration for full column list)` |  |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- consult migration 028 for FKs

## Indexes

- `consult migration 028 for indexes`

## RLS posture

Tenant-scoped (per ADR-0005 + migration 029). RLS policies use `current_setting('app.tenant_id')`; reads/writes set the GUC before each query.

## Retention

Rows are written and materialized in the same webhook request
(`neura.server.app._safe_enqueue_ingest_event`); nothing reads them back later.
The worker cron `process_ingest_events_retention` (daily 05:30 UTC,
`src/neura/queue/jobs/ingest_events_retention.py`) deletes rows whose
`created_at` is older than the retention window, oldest first by `id`, in
tenant-scoped batches with a pause between batches and a per-run cap.
`enrich_queue.ingest_event_id` is `ON DELETE SET NULL`.

| Setting | Default | Meaning |
|---|---|---|
| `INGEST_EVENTS_RETENTION_ENABLED` | `true` | Kill switch for the cron |
| `INGEST_EVENTS_RETENTION_DAYS` | `30` | Rows older than this are deleted |
| `INGEST_EVENTS_RETENTION_BATCH_SIZE` | `5000` | Rows per `DELETE` statement |
| `INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN` | `500000` | Per-run cap; the rest waits for the next day |
| `INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS` | `0.5` | Sleep between batches |

Each run logs `ingest_events.retention.done` with `deleted`, `batches`,
`cutoff` and `capped`. Deleting rows does not shrink the table on disk; the
[retention runbook](../../runbooks/ingest-events-retention.md) covers the
first run and the one-off `VACUUM FULL` / `pg_repack` that returns the space.

## Governing decisions

- [ADR-0005](../../decisions/adr-0005.md)

[mig]: ../../../src/neura/db/migrations/versions/028_org_brain_schema.py (+ 029_org_brain_rls.py for RLS policies)

