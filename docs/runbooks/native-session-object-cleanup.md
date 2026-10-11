---
doc_id: runbooks.native-session-object-cleanup
title: "Runbook — Native Session Object Cleanup and Async Finalize"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-10'
last_updated: '2026-10-10'
last_reviewed_at: '2026-10-10'
review_due_at: '2027-01-08'
review_cadence: 90d
human_summary: Operating the worker jobs that finalize version-two native session uploads and reclaim abandoned or orphaned ciphertext objects under employee-sessions/, plus the documented (not applied) R2 lifecycle backstop.
machine_summary: Runbook for process_native_session_finalize, process_native_session_upload_cleanup (hourly :22) and process_native_session_orphan_sweep (daily 03:52); kill switches SESSION_FINALIZE_ASYNC and SESSION_OBJECT_CLEANUP_ENABLED; diagnosis SQL for stuck finalizing/failed uploads; R2 lifecycle backstop caveat that a prefix age rule would delete finalized snapshots.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- native-session-handoff
- r2
- arq-worker
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.034-employee-native-session-handoff
  - runbooks.agent-workbench-r2-setup
disclosure_group: procedure
source_paths:
  md: docs/runbooks/native-session-object-cleanup.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - native-session server hardening implementation
  review_required_fields:
  - owners
changelog:
- date: '2026-10-10'
  author: claude
  change_type: updated
  summary: Uploads released for a worker root-key problem (encryption_unavailable) are kept by cleanup and resumable.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: created
  summary: Cleanup jobs, async finalize operations and the R2 lifecycle backstop (documented, not applied).
  content_changed: true
  reviewers: []
  related_pr: null
---

# Runbook — Native Session Object Cleanup and Async Finalize

## Scope

Version-two native session snapshots (project 034) store client-encrypted artifacts in
object storage at `employee-sessions/<owner>/<upload-uuid>/<index>` (bucket
`SESSION_STATE_BUCKET`, or `R2_BUCKET` when that is empty, so the bucket may be shared
with evidence objects). Three arq worker jobs operate on that prefix:

| Job | Schedule | Does |
|---|---|---|
| `process_native_session_finalize` | enqueued by `POST .../v2/uploads/<id>/finalize` | Streams each object back, decrypts, re-verifies hashes, re-validates in memory, appends the immutable record. |
| `process_native_session_upload_cleanup` | hourly at :22 | Deletes objects + upload rows for uploads expired more than 1 h ago and referenced by no snapshot (abandoned, failed finalize, lost duplicate race). |
| `process_native_session_orphan_sweep` | daily at 03:52 | Deletes objects older than 7 days whose upload ID has no upload row and no snapshot reference. Cursor in Redis `native-sessions:orphan-sweep:cursor`. |

Objects referenced by a snapshot row are never deleted: snapshot rows are immutable
(delete trigger) and both sweeps exclude every upload ID a snapshot references. Keys
that do not match the exact artifact grammar are never deleted, even under the prefix.

## Alert / signal

- Worker log `native_session.upload_cleanup.done` / `native_session.orphan_sweep.done`
  with `failures > 0` on consecutive runs.
- Worker log `native_session.finalize.done status=pending` repeatedly, or API log
  `native_session.finalize_enqueue_failed`; employees report
  `finalize_timeout` / "temporarily unavailable" from `neura sessions backfill`.
- Bucket usage under `employee-sessions/` growing while snapshot count is flat.

## Severity

SEV-2 when finalize is stuck (employees cannot publish new large sessions; nothing is
lost, uploads expire after 24 h and are re-captured). SEV-3 for cleanup failures (cost
only). SEV-1 only if objects of finalized snapshots are missing (pulls fail
`integrity_mismatch`/`not_found`): stop cleanup with the kill switch first.

## Cause (per flavor) + Recovery

### A. Finalize never completes (`finalizing` rows pile up)

1. **Find stuck claims.** On the main DB:
   `SELECT status, finalize_error, count(*) FROM employee_session_uploads WHERE expires_at > now() GROUP BY 1, 2;`
   Expect only a handful of `finalizing` rows younger than 30 minutes.
2. **Worker configuration.** `pending` rows with `finalize_error = 'encryption_unavailable'`
   mean the worker cannot use `SESSION_STATE_ENCRYPTION_KEY` (missing, invalid, or a
   different value from the API's: compare the `key_fingerprint` of the
   `native_session.readiness.*` startup events). For 14 days after their expiry,
   cleanup does not reclaim these uploads while no snapshot has the same identity, and
   the owner's next sync resumes them even though expired; after that they are ordinary
   abandoned uploads. `finalize_unavailable` means the enqueue failed (Redis) or an
   unexpected worker error. `object_storage_unavailable` means the worker lacks R2
   credentials or R2 is failing. Fix the worker variables in Infisical (see
   `infisical-railway-sync.md`); clients re-request automatically.
3. **Worker down.** A `finalizing` claim older than 30 minutes is re-claimed by the
   owner's next `finalize` request or `backfill` run (it resumes the same upload).
4. **Bypass the worker.** Set `SESSION_FINALIZE_ASYNC=false` on the API and redeploy:
   finalize then completes inside the request (large snapshots may outlive client
   timeouts; the client resumes polling on its next run).

### B. Cleanup failures

1. Read `failures` in the job result. A failed object delete keeps the upload row; the
   next run lists the exact upload prefix again (idempotent).
2. Persistent failures: check R2 credentials allow `ListObjectsV2` and `DeleteObject`
   on the bucket.

### C. Suspected over-deletion (SEV-1)

1. Set `SESSION_OBJECT_CLEANUP_ENABLED=false` on the worker and redeploy.
2. For an affected snapshot: `SELECT upload_id FROM employee_session_snapshots WHERE id = '<record>';`
   then list `employee-sessions/<owner>/<upload_id>/`. Escalate with the record IDs.

## R2 lifecycle backstop (documented, NOT applied)

A lifecycle rule is a reasonable backstop if the worker cleanup is ever disabled for a
long time, but **an age-based expiration rule on `employee-sessions/` would delete
finalized snapshots**: pending and finalized objects share the prefix, and R2
lifecycle conditions are prefix + age only (no tag or metadata filter). Safe options:

1. **Now:** `abort incomplete multipart uploads after 1 day` on `employee-sessions/`.
   The CLI uses single presigned PUTs, so this only reaps stray multipart state.
2. **If an expiry backstop is wanted:** first change finalize to copy objects from a
   pending prefix (for example `employee-sessions-pending/`) to the final prefix, then
   add `delete objects older than 7 days` on the pending prefix only.
3. **Never** add an object-expiration rule on `employee-sessions/` itself unless the
   product adopts a snapshot retention period of exactly that age.

Applying any rule is an infrastructure change for the bucket owner; this repository
does not apply lifecycle rules to any bucket.

## Verification

- `process_native_session_upload_cleanup` returns `failures: 0` and
  `SELECT count(*) FROM employee_session_uploads WHERE expires_at < now() - interval '2 hours' AND NOT EXISTS (SELECT 1 FROM employee_session_snapshots s WHERE s.upload_id = employee_session_uploads.id);`
  trends to 0.
- A test backfill of a large session reports `finalized` and `neura sessions pull`
  of that record succeeds.

## Escalation

Platform on-call. Include upload/record UUIDs, statuses and `finalize_error` codes;
never native bytes, presigned URLs or data keys.

## Changelog

- 2026-10-10 — claude — created with the cleanup jobs and async finalize.
- 2026-10-10 — claude — key-released uploads (`encryption_unavailable`) are kept by cleanup and resumable; release order lives in native-session-v2-release.md.
