---
doc_id: runbooks.production-rollback
title: "Runbook — Production Rollback"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for rolling back a failed Neura production deploy via Railway redeploy-previous, git-revert hotfix, or database restore — covering scope boundaries, signals, three rollback flavors, and SEV escalation triggers.
machine_summary: Production rollback runbook covering Railway redeploy-previous-deployment flow, git revert + redeploy hotfix flow, database point-in-time restore flow, when Postgres state forbids rollback, smoke verification, and escalation.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- railway
- ops
- database
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.production-deploy
  - runbooks.migration-rollback
  - runbooks.railway-postgres-cutover
disclosure_group: procedure
source_paths:
  md: docs/runbooks/production-rollback.md
  html: docs/runbooks/production-rollback.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: claude-opus-5.5
  change_type: updated
  summary: Any added migration revision, additive or not, blocks a plain redeploy of the old image (its boot runs alembic upgrade head against a revision it does not know); downgrade from the current image first, then redeploy.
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
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 11
summary: Runbook for rolling back a failed Neura production deploy via Railway redeploy-previous, git-revert hotfix, or database restore.
---

# Runbook — Production Rollback

> **Companion HTML:** [production-rollback.html](production-rollback.html)

## Scope

Covers reverting a production Railway deploy that has degraded Neura's
public surface — api, auth, frontend, or worker. Three rollback flavors
exist (Railway redeploy-previous, git revert, point-in-time DB restore)
and they are **not interchangeable**: schema-changing deploys can only
be reversed by routing through [`migration-rollback`][migration-rollback]
first. This runbook explains how to pick the right flavor.

**Out of scope:** rolling back a preview environment (just close the PR),
rolling back a third-party (Linear/Slack/GitHub) integration change,
rolling back a docs-only change. For database migration rollback
specifically, route to [`migration-rollback`][migration-rollback].

## Alert / signal

Customer-reported:

* Frontend returns 5xx on `/projects` or `/chat`.
* Webhooks from GitHub/Linear/Slack stop persisting (DM in
  `#eng-incidents` from someone whose ticket didn't sync).
* Chat sends but assistant message never finishes (
  `messages.role='assistant' AND status='streaming'` rows pile up).

Operator-side:

* `curl -fsS https://api.neura.abhirupghosh.com/health` returns non-200.
* `railway status --service neura-api` reports `CRASHED` or
  `FAILED`.
* Sentry/Langfuse error rate for the last deploy is >10x baseline.
* `git log -1 --format=%h main` was deployed <60 minutes ago.

If the deploy is older than ~1 hour and there's no smoking gun pointing
to it, suspect a non-deploy cause (Postgres outage, R2 outage, MCP
upstream outage) and route elsewhere.

## Severity

* **SEV-3** — non-critical surface degraded (worker queue backed up,
  one MCP tool failing). Hotfix-forward is usually cheaper than rollback.
* **SEV-2** — `neura-frontend` 5xxing OR `neura-worker` not processing
  jobs OR webhook ingestion partially failing. Roll back the failing
  service only.
* **SEV-1** — `neura-api` or `neura-auth` returning 5xx on `/health`,
  OR data loss/corruption observed (chat messages missing, RLS bypass).
  Page on-call and roll back **all four services** together to the last
  known-good revision.

## Cause: bad code, no schema change

**Diagnosis.** The failing deploy did not include an Alembic migration.
Confirm:

```bash
# Compare HEAD~1 of main with HEAD on the migrations directory.
git log -1 --format=%h --name-only main \
  -- src/neura/db/migrations/versions/ | tail -20
```

If there are **no** new files in `src/neura/db/migrations/versions/`
since the last known-good commit, this flavor applies.

**Recovery.**

1. **Identify the last healthy deployment ID.** Railway keeps deploy
   history:
   ```bash
   railway deployments --service neura-api --json \
     | jq '.[0:5] | .[] | {id, status, createdAt}'
   ```
   Pick the most recent `SUCCESS` deployment before the failing one.
2. **Redeploy that image** in the Railway dashboard: Service →
   Deployments → click the green checkmark on the target deploy →
   "Redeploy". Railway re-runs the same image; no rebuild.
3. **Repeat for every service whose deploy is bad.** Order: `neura-api`
   first (it serves the proxy backend for the frontend), then
   `neura-auth`, then `neura-frontend`, then `neura-worker`.
4. **Smoke-test.** Run all three `/health` probes and one persistence
   probe:
   ```bash
   curl -fsS https://api.neura.abhirupghosh.com/health
   curl -fsS https://neura.abhirupghosh.com/health
   curl -fsS https://neura-auth.up.railway.app/health
   ```
   Then send a deterministic chat message through the frontend as
   the test user from [`agent-e2e-testing`][e2e].
5. **Open a hotfix PR** that reverts the bad commit (`git revert
   <sha>`). Land it and re-deploy via
   [`production-deploy`][deploy] so `main` matches what's running.

## Cause: bad code, includes a forward-only schema change

**Diagnosis.** The failing deploy added a column/table/index that the
rolled-back image does not know about, OR dropped a column the
rolled-back image depended on. Confirm:

```bash
git diff main~1..main -- src/neura/db/migrations/versions/
```

If the diff shows a new migration that already ran on production
(check `SELECT version_num FROM alembic_version` — if it matches a
head that includes the new migration, it ran), this flavor applies.

**Recovery.**

1. **Decide whether the schema is compatible with the old image.**
   * **Any change that added a migration revision — additive or not —
     blocks a plain redeploy of the old image.** The `neura-api` boot
     command runs `alembic ... upgrade head` for the main tree and the
     telemetry tree (`Dockerfile` `CMD`); when `alembic_version` holds a
     revision the old image's tree does not contain, Alembic fails and
     the container refuses to start uvicorn, so the whole API stays
     down. Downgrade to the old image's head **from the current image**
     first (step 2), even when the schema change itself is harmless to
     the old code.
   * Additive change (new column with default, new table, new index)
     → once the downgrade has put `alembic_version` back at the old
     image's head, redeploying the old image is safe; continue with the
     "Cause: bad code, no schema change" recovery above. Check the
     feature's runbook first for a kill switch that needs no migration
     at all (e.g. `docs/telemetry-analytics.md` §7.4 for session
     digests).
   * Destructive change (dropped column, renamed column, narrowed
     type) → old image will SQL-error. Do **not** redeploy the old
     image before the downgrade in step 2.
2. **Route to** [`migration-rollback`][migration-rollback]. Run the
   Alembic downgrade (`downgrade -1`, or to the revision recorded
   before the deploy) from the current image **before** redeploying
   the previous image.
   Once `alembic_version` reflects the pre-migration revision, return
   here and run the rollback steps above.
3. **Do not edit the database by hand to "match" the old schema.**
   Alembic is the only writer of `alembic_version`; any manual DDL
   leaves the migration ledger lying and breaks every future deploy.

## Cause: data corruption / RLS bypass

**Diagnosis.** Customers report seeing each other's data, or
tenant-scoped queries return rows from another tenant. Confirm with a
spot check against production (read-only):

```sql
SET LOCAL app.current_tenant_id = '<tenant-uuid-A>';
SELECT COUNT(*) FROM chat_message
 WHERE tenant_id != '<tenant-uuid-A>';
-- Expected: 0. Non-zero means RLS is bypassed for that table.
```

If non-zero, this is **SEV-1**. Stop reads/writes from the application
layer immediately.

**Recovery.**

1. **Freeze writes** — set `NEURA_READ_ONLY=1` on `neura-api` and
   `neura-worker` (if the env-var gate exists; otherwise scale to 0
   replicas).
2. **Quantify the blast radius** — how many rows in which tables since
   the bad deploy started:
   ```sql
   SET LOCAL app.current_tenant_id = '<any-tenant-uuid>';
   SELECT COUNT(*) AS suspect_rows
     FROM chat_message
    WHERE created_at >= '<bad-deploy-utc-timestamp>';
   ```
3. **Point-in-time restore.** Railway managed Postgres supports PITR
   from the dashboard (Database → Backups → Restore at point in time).
   Pick a timestamp ~5 minutes **before** the bad deploy started.
   This creates a new Postgres database; do not overwrite the existing
   one until restore is verified.
4. **Swap `DATABASE_URL`.** Update Infisical `prod`:
   ```bash
   infisical secrets set --env=prod DATABASE_URL="<restored-db-url>"
   ```
   Then sync to Railway per [`infisical-railway-sync`][infisical].
5. **Redeploy all services** so they pick up the new `DATABASE_URL`,
   then unfreeze writes.
6. **File a SEV-1 postmortem** in `docs/projects/`. RLS bypass is a
   security incident, not just an outage.

## Escalation

* **SEV-1 triggers**: data corruption, RLS bypass, both `neura-api` and
  `neura-auth` simultaneously down, or any rollback that requires
  point-in-time DB restore. Page Abhirup via Slack DM and post in
  `#eng-incidents`. GitHub Issue required within 1 hour.
* **SEV-2 triggers**: single critical service down, hotfix-in-progress.
  Notify the merge author of the failing PR.
* **Code ownership**: Railway/deploy paths owned by `platform`. Schema
  changes owned by PR author (check `git blame`).
* **Past incidents**:
  * `NEURA-539` — lifespan-handler outage (taught us to read
    `lifespan.db_failed` before assuming a clean redeploy will fix it).
  * `NEURA-562` — preview-env degraded-boot pattern.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |
| 2026-10-04 | claude-opus-5.5 | Any added migration revision blocks a plain old-image redeploy; downgrade from the current image first. |

[deploy]: production-deploy.md
[migration-rollback]: migration-rollback.md
[infisical]: infisical-railway-sync.md
[e2e]: agent-e2e-testing.md
