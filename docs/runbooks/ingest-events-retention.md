---
doc_id: runbooks.ingest-events-retention
title: "Runbook: ingest_events Retention and Space Reclaim"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-11-12'
last_updated: '2026-11-12'
last_reviewed_at: '2026-11-12'
review_due_at: '2027-02-10'
review_cadence: 90d
human_summary: Operating the daily ingest_events retention cron and returning the freed space to the volume with VACUUM FULL or pg_repack after the first large delete.
machine_summary: Runbook for process_ingest_events_retention (daily 05:30 UTC, batched tenant-scoped deletes, INGEST_EVENTS_RETENTION_* settings and kill switch), the log event ingest_events.retention.done, the first-run expectation (about 321k rows / 6 GB), and the one-off VACUUM FULL ingest_events (ACCESS EXCLUSIVE, blocks webhook inserts) or pg_repack alternative.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- database
- arq-worker
- org-brain
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.ingest-events
disclosure_group: procedure
source_paths:
  md: docs/runbooks/ingest-events-retention.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - ingest_events retention cron implementation
  review_required_fields:
  - owners
changelog:
- date: '2026-11-12'
  author: claude-code
  change_type: created
  summary: Retention cron operations and the one-off VACUUM FULL / pg_repack procedure.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Runbook: ingest_events retention and space reclaim

## Scope

`ingest_events` rows are written and materialized inside the webhook request
(`neura.server.app._safe_enqueue_ingest_event`); nothing reads them back later.
The worker cron `process_ingest_events_retention`
(`src/neura/queue/jobs/ingest_events_retention.py`, daily at 05:30 UTC) deletes
rows whose `created_at` is older than `INGEST_EVENTS_RETENTION_DAYS`. Each batch
is one tenant-scoped `DELETE` of up to `INGEST_EVENTS_RETENTION_BATCH_SIZE` rows,
oldest first by `id`, followed by a `INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS`
pause. A run stops when a batch comes back short or after
`INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN` rows. Settings and defaults are listed
in the [table doc](../encyclopedia/db/ingest-events.md#retention).

## Check a run

Each run logs `ingest_events.retention.done` with `deleted`, `batches`, `cutoff`
and `capped` on the `neura-worker` service. `capped=true` means the cap was hit
and older rows remain for the next day. A failed batch logs
`ingest_events.retention.batch_failed` with the rows deleted so far; those
batches are already committed, and the next run continues from the oldest
remaining row.

Read-only check of what is left:

```sql
SELECT count(*) FILTER (WHERE created_at < localtimestamp - interval '30 days') AS past_window,
       count(*) AS total,
       pg_size_pretty(pg_total_relation_size('ingest_events')) AS on_disk
FROM ingest_events;
```

## Turn it off

Set `INGEST_EVENTS_RETENTION_ENABLED=false` on `neura-worker` and redeploy. To
slow it down instead, lower `INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN` or raise
`INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS`.

## First run after deploy

When the cron first ships, production holds about 392k rows (8.1 GB, 7.75 GB of
it TOAST payloads), and about 321k rows (about 6 GB) are older than 30 days. The
first 05:30 UTC run deletes those in about 65 batches of 5,000.

- Deleting toasted rows writes WAL for every TOAST page it touches, up to about
  the size deleted. Check that the Postgres volume has several GB free before the
  first run. If it does not, lower `INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN`
  (for example to 50000) so the backlog drains over several days.
- A `DELETE` does not shrink the table. Autovacuum marks the space reusable for
  new rows, but the files stay about 8 GB until the table is rewritten.

## Return the space (one-off)

Do this once, after the first run reports `capped=false` and the check above
shows `past_window` near 0. The rewritten table is about 1 to 2 GB.

### Option A: `VACUUM FULL`

`VACUUM FULL` takes an ACCESS EXCLUSIVE lock for the whole rewrite: webhook
inserts into `ingest_events` (and any read of it) wait until it finishes. On
about 1 to 2 GB of live data expect a few minutes. It needs free disk for the
new copy (about the live size) while the old files still exist.

1. Pick a quiet window. By this week's traffic that is 03:00 to 16:00 UTC.
2. Confirm free disk of at least the live table size.
3. From a session with a lock timeout, so it gives up instead of queueing behind
   a long transaction and blocking everything behind it:

   ```sql
   SET lock_timeout = '5s';
   SET statement_timeout = '30min';
   VACUUM (FULL, VERBOSE, ANALYZE) ingest_events;
   ```

   On `lock_timeout`, retry a little later.
4. Re-run the check query and confirm `on_disk` dropped.

Webhook requests that arrive during the rewrite wait on the lock; the insert
runs in a background task after the HTTP response, so GitHub and Slack still get
their acknowledgement. An insert that fails is logged as `ingest.enqueue_failed`
and its materialization is skipped for that event.

### Option B: `pg_repack`

If the `pg_repack` extension is available on the Postgres service
(`SELECT * FROM pg_available_extensions WHERE name = 'pg_repack'`), it rewrites
the table online and holds the exclusive lock only briefly at the start and end:

```bash
pg_repack --table=public.ingest_events --no-superuser-check "$DATABASE_URL"
```

It needs about twice the live table size free and a primary key (the table has
one). Railway's managed image may not ship it; then use option A.

## Follow-ups

- Stop storing `raw_event` in `event_payload`, or insert rows as `processed`.
- Remove the unscheduled `EventProcessor` / `process_ingest_events` path and the
  unread `enrich_queue`.
