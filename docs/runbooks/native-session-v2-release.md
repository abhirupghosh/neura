---
doc_id: runbooks.native-session-v2-release
title: "Runbook — Releasing the Native Session Version-Two Transport (#444)"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-10'
last_updated: '2026-10-13'
last_reviewed_at: '2026-10-10'
review_due_at: '2027-01-08'
review_cadence: 90d
human_summary: 'Order-safe release of abhirupghosh/neura#444 (migrations 083/084, API then worker deploy, readiness check, CLI bundle rebuild and lock re-approval, the code-telemetry #17 installer, then backfill), with rollback per stage.'
machine_summary: 'Release order migrations 083_native_session_objects and 084_native_session_finalize via the neura-api startup alembic, neura-api then neura-worker deploy, native_sessions readiness component on /health and native_session.readiness.* log events with matching key_fingerprint, Neura-Session-Wire negotiation checks, scripts/build-employee-cli.sh bundle and digest approval, code-telemetry PR 17 installer /v2/uploads 405 probe, staged backfill; rollback via Railway redeploy, SESSION_FINALIZE_ASYNC, SESSION_OBJECT_CLEANUP_ENABLED and alembic downgrade 084 then 083.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- native-session-handoff
- employee-cli
- arq-worker
- r2
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.034-employee-native-session-handoff
  - runbooks.native-session-object-cleanup
  - runbooks.migration-rollback
  - runbooks.production-deploy
disclosure_group: procedure
source_paths:
  md: docs/runbooks/native-session-v2-release.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - native-session wire negotiation and readiness implementation
  review_required_fields:
  - owners
changelog:
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: Migration 086_native_finalize_admission (finalize verdicts keep the worker's admission identity); only continue restores sub-agent threads (--with-subagents); rollback order now downgrades 086 first.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: Remembered refusals are bound to the issuing server's admission identity (Neura-Session-Admission), never invalid_snapshot, and live 24 hours; child-shaped rows need the Neura-Session-Features capability; continuing a Codex session restores its sub-agent threads beside it.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: Refused sessions are capture gaps found by a client preflight (no upload_failed, no request), sub-agent and workflow sessions are listed only inside their parent (lineage backfill after migration 085), and server refusals are remembered for 7 days; how to read the output, backfill, retry with --rescan, and roll back.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: claude
  change_type: updated
  summary: Repeat backfills and watcher restarts use the local upload ledger and the batch existence check; how to verify, force a rescan, and roll back.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: claude
  change_type: created
  summary: Release order, verification and rollback for the native-session version-two transport.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Runbook — Releasing the Native Session Version-Two Transport (#444)

## Scope

Ships `abhirupghosh/neura#444` (object transport, async finalize, cleanup
jobs, no-repository sessions, recorded Claude permission modes) to production without
breaking the version-one CLI already installed on employee machines (built at
`25a76608`).

**The order is the safety property.** Server before CLI, API before worker, readiness
before any employee uploads:

| Stage | What | Safe because |
|---|---|---|
| 1 | Migrations `083_native_session_objects`, `084_native_session_finalize` | Additive; the deployed API keeps working on the new schema. |
| 2 | `neura-api`, then `neura-worker`, same commit | Wire negotiation keeps v1 CLIs on records they parse. |
| 3 | Readiness check | Catches a worker without the root key before finalize jobs run. |
| 4 | CLI bundle rebuild + lock re-approval | The v2 CLI needs the `/v2` routes from stage 2. |
| 5 | `code-telemetry` PR #17 installer | Its probe refuses to install against a server without `/v2`. |
| 6 | Backfill | Needs 2-5 on every host that ships sessions. |

### Wire compatibility (what makes stages 2 and 4 independent)

The v2 CLI and its workbench MCP bridge send `Neura-Session-Wire: 2` on every request.
A request without it is a v1 client: version-one routes then list only inline records
without `workspace`/`permission_mode`/`tool_grants`/`out_of_workspace_file_history`/`source_only_dependencies` (filtered in SQL), and answer a by-ID read of
anything else with HTTP 409 `client_upgrade_required` (new fields) or
`transport_upgrade_required` (object-stored rows), before any audit row. Every
employee-session response carries `Neura-Session-Wire: 2`, so the v2 CLI reports
`server_upgrade_required` ("The Neura server has not been upgraded ...") on an old
server's unstamped `/v2` 404 (and on an unstamped reply to the backfill dedupe lookup)
instead of "session unavailable". The field list is one
constant, `neura.sessions.wire.WIRE2_METADATA_FIELDS`.

| CLI \ server | Old server | New server |
|---|---|---|
| v1 CLI (`25a76608`) | unchanged | lists/pulls only what it parses; explicit 409 codes otherwise |
| v2 CLI | list/show work; pull/upload fail `server_upgrade_required` | full |

## Alert / signal

- API or worker log `native_session.readiness.degraded` (one `error` event per process
  start), or `/health` showing `components.native_sessions.status: "degraded"`.
- Employees on the v2 CLI see `server_upgrade_required` (server rolled back or not yet
  deployed); employees on the v1 CLI see HTTP 409 for sessions they cannot represent.
- `employee_session_uploads` rows `pending` with `finalize_error = 'encryption_unavailable'`:
  the worker cannot use the root key.

## Severity

SEV-2 if finalize cannot complete (new large sessions cannot publish; nothing is lost:
key-released uploads are kept and resume). SEV-1 if objects of finalized snapshots go
missing (stop cleanup first, see rollback R3).

## Prerequisites

1. #444 (and this branch) merged to `main`; CI green. Railway CLI linked to project
   `neura`, environment `production`.
2. `SESSION_STATE_ENCRYPTION_KEY` exists in Infisical `prod` and reaches **both**
   `neura-api` and `neura-worker` (same value). Both processes read it from their own
   environment through `get_settings()`; the worker does not run the API bootstrap, and
   nothing fetches Infisical at runtime. List key **names** only, never values:

   ```bash
   for s in neura-api neura-worker; do echo "== $s"
     railway variables --service "$s" --environment production --json \
       | jq -r 'keys[] | select(test("^(SESSION_STATE_ENCRYPTION_KEY|R2_)"))'
   done
   ```

   Expected: `SESSION_STATE_ENCRYPTION_KEY`, `R2_ACCESS_KEY_ID`, `R2_BUCKET`,
   `R2_ENDPOINT_URL`, `R2_SECRET_ACCESS_KEY` on both. On 2026-10-10 the R2 names were
   present on both services but `SESSION_STATE_ENCRYPTION_KEY` was listed on neither
   (absent or sealed; sealed variables do not show). Stage 3 is the authoritative check;
   if it is missing, sync it with [infisical-railway-sync.md](infisical-railway-sync.md)
   before stage 2.

## Procedure

### Stage 1 — Migrations 083 and 084

`neura-api`'s container runs `alembic upgrade head` before uvicorn, so deploying the
API applies both migrations. The worker never runs Alembic.

1. Deploy `neura-api` per [production-deploy.md](production-deploy.md).
2. Verify on the main DB:

   ```sql
   SELECT version_num FROM alembic_version;
   -- expect: 084_native_session_finalize
   SELECT column_name FROM information_schema.columns
    WHERE table_name = 'employee_session_uploads' AND column_name = 'finalize_error';
   -- expect: one row
   ```

### Stage 2 — Server, then worker

1. Confirm the API deploy from stage 1 is healthy: `curl -s https://api.neura.abhirupghosh.com/health`
   returns HTTP 200 with `"status":"ok"`.
2. Deploy `neura-worker` at the **same commit** (it registers
   `process_native_session_finalize` and the two cleanup crons). Confirm the
   deployment's `meta.commitHash` equals the API's before moving on.
3. Wire checks (no token needed; nothing is created):

   ```bash
   curl -s -o /dev/null -D - https://api.neura.abhirupghosh.com/api/employee/sessions \
     | grep -i -E '^HTTP|neura-session-wire'
   # expect: HTTP/2 401 and neura-session-wire: 2
   curl -s -o /dev/null -w '%{http_code}\n' \
     https://api.neura.abhirupghosh.com/api/employee/sessions/v2/uploads
   # expect: 405 (the code-telemetry installer probe; 404 = /v2 not deployed)
   ```

4. Optional v1 smoke from a host still on the `25a76608` CLI: `neura sessions list`
   succeeds.

### Stage 3 — Readiness signal

1. API: `curl -s https://api.neura.abhirupghosh.com/health | jq .components.native_sessions`
   → `{"status":"ok","problems":[]}`. Problem codes: `session_state_key_missing`,
   `session_state_key_invalid`, `object_storage_unconfigured`, `database_unavailable`.
   The base `/health` stays HTTP 200 `"ok"` whatever the component says (never a
   restart trigger).
2. Worker (its `/health` is internal): read the startup event.

   ```bash
   railway logs --service neura-api --environment production | grep native_session.readiness
   railway logs --service neura-worker --environment production | grep native_session.readiness
   ```

   Expect one `native_session.readiness.ok` per process with the **same**
   `key_fingerprint` (12 hex chars, a salted SHA-256; the key itself is never logged).
   A different fingerprint means the worker holds a different key: every finalize
   would release with `encryption_unavailable`. Fix the variable and redeploy the
   worker before stage 4.

### Stage 4 — CLI bundle rebuild and lock re-approval

1. From a clean checkout of the released `main` commit:

   ```bash
   scripts/build-employee-cli.sh "$PWD/dist/employee-cli-$(git rev-parse --short HEAD)"
   ```

   It prints `Approved release digest must be delivered independently: <sha256>`.
2. Re-approve: record that digest (of `requirements.lock`, which now pins the new
   `neura-employee` wheel hash) through the independent approval channel the
   installer trusts. The previous approved digest no longer matches; installs refuse
   until the new one is approved.
3. Sanity: the bundle's `neura sessions list` against production succeeds and the
   request carries `Neura-Session-Wire: 2` (visible only in a local proxy or test).

### Stage 5 — code-telemetry PR #17 installer check

`abhirupghosh/code-telemetry#17` makes `scripts/install-neura-cli.sh` probe
`GET {url}/api/employee/sessions/v2/uploads` without a token and activate the new CLI
only on **405**.

1. Merge #17 only after stage 3 is green.
2. On one host, run the installer with the stage 4 bundle. Expect the probe to pass
   and the `bin` symlink to switch. A 404 means the URL points at a server without
   `/v2` (wrong environment or a rolled-back API): stop.
3. Confirm the daemon's health shows the watcher running, then repeat on the other
   two hosts.

### Stage 6 — Backfill

1. One host: `neura sessions backfill`. Expect a counters line
   `{"uploaded":N,"skipped":M,"failed":0}`; any `error: The Neura server has not been
   upgraded` means stages 2-5 are out of order.
2. Watch finalize:

   ```sql
   SELECT status, finalize_error, count(*) FROM employee_session_uploads
    WHERE created_at > now() - interval '1 hour' GROUP BY 1, 2;
   ```

   Expect `finalized`. `pending` + `encryption_unavailable` → worker key (stage 3);
   `pending` + `object_storage_unavailable` → worker R2.
3. Then the remaining hosts.

#### Repeat runs: the upload ledger (2026-10-12)

The CLI records every server-confirmed capture in `~/.neura/native-uploads/ledger.json`
(0700 directory, 0600 file; fingerprints, snapshot IDs, provider and session IDs only),
scoped by API origin and token. A second `backfill` on the same host, or a restarted
`sync --watch`, therefore sends no request for unchanged sessions; a host with no
ledger (new machine, deleted file) asks `POST /v2/uploads/exists` in batches of up to
500 before any `begin`. Deploy the server before relying on the batch check: a CLI
against a server without the route falls back to one `begin` per session, silently.

1. Second run on a host: `neura sessions backfill` prints
   `{"uploaded":0,"skipped":0,"failed":0}` (plus any changed sessions) within seconds.
2. A server whose snapshot data was reset while keeping its API origin (a disposable
   environment) leaves the ledger claiming uploads the server no longer holds. Stop the
   host's watcher first (the code-telemetry daemon, or any running `sync --watch`: a
   running watcher keeps what it loaded in memory until it restarts), then run
   `neura sessions backfill --rescan`. It clears this server's entries on disk when it
   starts and writes back only what the server confirms during the run, so a rescan
   that stops part-way (a failure, Ctrl-C) leaves the rest to be checked next time.
   Deleting `~/.neura/native-uploads/ledger.json` (with the watcher stopped) has the
   same effect. `--no-ledger` runs without reading or writing it.
3. `ledger_unavailable` on stderr: `~/.neura/native-uploads` is not a private directory
   owned by the user (or `~/.neura` is group/world writable, or either is a symlink).
   Fix with `chmod 700 ~/.neura/native-uploads` (or remove the directory); the run
   itself proceeds without the ledger.
4. Rollback: none needed for the ledger (an older CLI ignores the file). The route is
   additive; a server rolled back without it only costs the CLI its batch check.

#### Refused sessions: preflight and remembered refusals (2026-10-12)

Before anything about a new capture is sent, the CLI runs the server's own provider
check on it. A session the server would refuse is printed as `<provider>: <code>
(native bytes omitted).` and counted as `skipped`, not `upload_failed`, so a backfill
whose only problems are such sessions exits 0. Sub-agent and workflow sessions are
uploaded but shown only inside their parent (`neura sessions show <parent>` lists them),
never in `neura sessions list`. A Codex session
stopped mid tool call uploads with an `INTERRUPTED TOOL CALLS` label. A refusal from
the server itself is remembered for that exact capture for 24 hours in the ledger,
together with the server's admission identity (`Neura-Session-Admission`), so the next
run reports it as a gap without uploading it again while the same server build
answers. After any deploy or rollback the identity changes and the capture is offered
again; a server without the header never has its refusals remembered.
`invalid_snapshot` is never remembered.

1. Expected: a few per-session gaps and `"failed":0`. The first run with this CLI
   uploads Codex sub-agent threads again once (their metadata now declares the parent)
   and Claude sessions with Workflow runs (now carried).
2. After the API deploy (migration `085_native_session_lineage`), run
   `infisical run -- uv run python scripts/backfill_native_session_lineage.py` once:
   it links Codex snapshots stored earlier, so their sub-agent threads leave the
   listing. It prints `{"checked", "children", "roots", "failed"}`; re-run if
   `failed` is not 0.
3. After a server deploy, remembered refusals of the previous build are retried
   automatically (the admission identity changed). `neura sessions backfill --rescan`
   (watcher stopped first, as above) still clears them and every confirmation.
4. Expected after the CLI update: `neura sessions continue <codex session>` prints
   `Sub-agent threads: pulling N snapshot(s) ...` and then `Sub-agent threads: N
   restored ...` when the session has sub-agent threads; each is one audited pull of
   that thread (`--no-with-subagents` skips them; `pull` never pulls them). Migration
   `086_native_finalize_admission` runs with the API deploy; a finalize failure
   recorded by a worker still on the older build names no identity and is not
   remembered by clients. An older CLI (no `Neura-Session-Features:
   child-sessions-1`) no longer lists sub-agent threads, interrupted Codex sessions or
   Claude sessions with Workflow runs, and gets `client_upgrade_required` by ID.
5. Rollback: roll the API and worker back, then `alembic downgrade 085_native_session_lineage`
   (drops `finalize_admission`), then `alembic downgrade 084_native_session_finalize`
   (this code reads the lineage table on every listing); the older code lists children
   again. Deploy order matters the other way too: the server first, then the CLI
   bundle (an older server refuses carried Claude workflow paths at `begin`, and an
   older CLI cannot pull a snapshot with a parent or workflow paths; both fail closed).
   An older CLI ignores the refusal section and drops it on its next write;
   a CLI rolled back to before this change uploads and fails those sessions as before.

## Verification

- `/health` component `ok`; API and worker fingerprints equal.
- `neura sessions pull <record>` of a backfilled large session succeeds on a second
  employee's v2 CLI; the same record is absent from a v1 CLI's `neura sessions list`
  when it is object-stored or carries a no-repository workspace / permission mode.
- `process_native_session_upload_cleanup` returns `failures: 0`
  ([native-session-object-cleanup.md](native-session-object-cleanup.md)).

## Rollback

Roll back the latest stage first. No stage deletes snapshot rows (they are immutable).

- **R1. CLI (stages 4-6).** Reinstall the previously approved bundle digest on the
  affected hosts. v1 CLIs keep working against the new server (negotiation). Uploads
  already finalized stay readable by v2 CLIs.
- **R2. Finalize misbehaving.** Set `SESSION_FINALIZE_ASYNC=false` on `neura-api` and
  redeploy: finalize then completes inside the request. Uploads released with
  `encryption_unavailable` are kept and resume on the owner's next sync once the key is
  fixed, even after their 24 h expiry (for up to 14 days past it). Fix the **worker** to
  the API's key: an upload whose data key the API's own key cannot unwrap is released
  and re-uploaded instead of resumed.
- **R3. Cleanup suspected of over-deleting (SEV-1).** Set
  `SESSION_OBJECT_CLEANUP_ENABLED=false` on `neura-worker` and redeploy. Do this
  **before** any migration downgrade.
- **R4. Server code.** Redeploy the previous `neura-api` and `neura-worker`
  deployments. The new schema is additive, so the old code runs on it. v2 CLIs then
  fail with `server_upgrade_required` (no data loss); roll them back with R1.
- **R5. Migrations (only if the schema itself must go).** After R3 and R4, from a
  machine with DB access ([migration-rollback.md](migration-rollback.md)):

  ```bash
  infisical run -- uv run alembic -c src/neura/db/migrations/alembic.ini downgrade 083_native_session_objects
  infisical run -- uv run alembic -c src/neura/db/migrations/alembic.ini downgrade 082_merge_sessions_plane
  ```

  084 down: `finalizing`/`failed` uploads become expired `pending` rows and
  `finalize_error` is dropped, which also removes the key-held marker that protects
  `encryption_unavailable` uploads from cleanup (hence R3 first). 083 down **refuses**
  while any `transport = 2` snapshot exists (object-stored snapshots cannot be
  represented in the v1 schema); it drops the upload tables, leaving their objects for
  manual deletion under `employee-sessions/`. Once v2 snapshots exist, prefer R1-R4 and
  fix forward.

### Reclaiming uploads held for a key problem that will never be fixed

Key-held uploads are kept until the owner resumes them, the same snapshot finalizes
under another upload, or 14 days pass after their expiry (then cleanup reclaims them
like any abandoned upload, so nothing is pinned forever). To release ones nobody will
resume sooner (after the key is fixed and owners have synced), mark them reclaimable;
the hourly cleanup then takes them:

```sql
UPDATE employee_session_uploads SET finalize_error = 'finalize_unavailable'
 WHERE status = 'pending' AND finalize_error = 'encryption_unavailable'
   AND expires_at < now() - interval '7 days';
```

## Escalation

Platform on-call. Include stage, deployment IDs and commit SHAs, `/health` component,
readiness log fields (never key values), upload/record UUIDs and `finalize_error`
codes; never native bytes, presigned URLs or data keys.

## Changelog

- 2026-10-12 — claude — repeat runs: the upload ledger and the batch existence check.
- 2026-10-10 — claude — created with wire negotiation and the readiness signal.
