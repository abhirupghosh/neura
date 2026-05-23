---
doc_id: runbooks.migration-rollback
title: "Runbook — Migration Rollback"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for rolling back an Alembic migration on Neura production Postgres — covering safe-to-downgrade detection, partial-apply recovery, manual SQL forward-fix, and when to escalate to point-in-time restore.
machine_summary: Migration rollback runbook covering alembic downgrade -1 prerequisites, alembic_version mid-state detection, forward-fix vs downgrade decision tree, manual DDL repair steps, RLS-aware downgrade order, and SEV-1 PITR escalation.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- database
- alembic
- ops
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.production-rollback
  - runbooks.production-deploy
  - runbooks.railway-postgres-cutover
  - runbooks.rls-verification
disclosure_group: procedure
source_paths:
  md: docs/runbooks/migration-rollback.md
  html: docs/runbooks/migration-rollback.html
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
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 12
summary: Runbook for rolling back an Alembic migration on Neura production Postgres.
---

# Runbook — Migration Rollback

> **Companion HTML:** [migration-rollback.html](migration-rollback.html)

## Scope

Covers reverting an Alembic migration that has (a) partially applied,
(b) fully applied but ships with a regression, or (c) needs to be
removed because the corresponding deploy is being rolled back. Operates
against production Postgres only — preview-env Postgres should be
re-seeded from production via
[`seed-preview-postgres`][seed-preview], not downgraded.

**In scope:** migrations under
`src/neura/db/migrations/versions/`. The Alembic config is at
`src/neura/db/migrations/alembic.ini`; head is whatever
`alembic heads` reports.

**Out of scope:** Better Auth's `bun x auth migrate` schema
(orthogonal, managed by `neura-auth`), agent-workbench's separate
migration runner (`src/neura/agent_workbench/migrations/runner.py`;
forward-only by design), and design-system schema (separate Postgres
instance, owned by `design-system-schema` repo).

## Alert / signal

Reach for this runbook when:

* `./scripts/deploy-production.sh` aborts at the `alembic upgrade head`
  step. Confirm:
  ```bash
  railway logs --service neura-api --build 2>&1 \
    | grep -A 5 -i alembic | tail -30
  ```
* Production logs show `relation "<name>" does not exist` or
  `column "<col>" does not exist` 500s immediately after a deploy. The
  rolled-out image expects a column the database doesn't have (or
  vice versa).
* `alembic_version.version_num` doesn't match `alembic heads`:
  ```sql
  -- Connect as a privileged user; alembic_version is global, not
  -- tenant-scoped, so no SET LOCAL needed here.
  SELECT version_num FROM alembic_version;
  ```
  Compare to:
  ```bash
  uv run alembic -c src/neura/db/migrations/alembic.ini heads
  ```

## Severity

* **SEV-3** — migration applied cleanly but the new column has a bug
  (default is wrong, index isn't being used, etc.). No partial-apply
  state. Forward-fix in a new migration is almost always cheaper than
  downgrade.
* **SEV-2** — migration applied but the rolled-out app code breaks on
  it (or the migration broke the previous app code). Single-revision
  downgrade is safe; route below.
* **SEV-1** — migration partially applied: `alembic_version.version_num`
  is the new head, but the migration's `upgrade()` raised mid-way and
  some DDL committed while other DDL didn't. The schema is in an
  intermediate state that neither the old nor new code can read.
  Page on-call.

## Cause: clean apply, but the migration was wrong

**Diagnosis.** `alembic_version.version_num` is exactly the new head;
no exceptions in the deploy logs. Application errors are about logic
(e.g. a `NOT NULL` constraint we shouldn't have added, an index missing
a `WHERE` clause).

**Forward-fix is preferred.** A downgrade rewrites history; a
forward-fix is auditable and lets every developer's local Postgres
follow the same path.

**Recovery.**

1. **Write a new migration** that fixes the issue.
   ```bash
   uv run alembic -c src/neura/db/migrations/alembic.ini \
     revision -m "fix bad <thing> from <NNN>"
   ```
2. **Author the `upgrade()` to repair the schema** and a sensible
   `downgrade()` that reverses the repair.
3. **Test locally** against the same Postgres image as production
   (`pgvector/pgvector:pg16`).
4. **Land the PR**, then deploy via
   [`production-deploy`][deploy]. The new migration runs as part of
   the deploy.

Do not downgrade just to "undo" a bad migration — the next developer
to run `alembic upgrade head` will re-apply the same buggy code.

## Cause: clean apply, but app code is incompatible

**Diagnosis.** The migration applied cleanly. The deployed app image
SQL-errors on every request because it depends on a column the
migration dropped/renamed/narrowed. `alembic_version.version_num` is
the new head; no partial apply.

This is the flavor that routes back from
[`production-rollback`][prod-rollback] "bad code, includes schema
change".

**Recovery.**

1. **Confirm the migration has a working `downgrade()`.** Open
   `src/neura/db/migrations/versions/<NNN>_*.py` and read the
   `downgrade()` function. If it's `pass` or `raise NotImplementedError`,
   you cannot downgrade — go to the "partial apply" flavor below for
   the manual-DDL path.
2. **Quiesce write traffic.** Set `NEURA_READ_ONLY=1` on `neura-api`
   and `neura-worker` if the gate exists; otherwise scale them to 0
   replicas briefly.
3. **Run the downgrade against production:**
   ```bash
   railway run --service neura-api uv run alembic \
     -c src/neura/db/migrations/alembic.ini downgrade -1
   ```
   Expect a transaction commit message. `SELECT version_num FROM
   alembic_version;` should now return the previous head.
4. **Redeploy the previous app image** via the Railway dashboard
   per [`production-rollback`][prod-rollback].
5. **Unfreeze writes.** Smoke-test the previously-failing route.
6. **Open a follow-up PR** that rewrites the migration to be
   backwards-compatible (additive + dual-write, then a separate
   destructive cleanup PR after the next deploy).

## Cause: partial apply (mid-state)

**Diagnosis.** `alembic_version.version_num` is the new head, but
the application reports schema errors that look like the migration is
half-done. Inspect each DDL the migration was supposed to run:

```sql
-- For each table/index/constraint the migration touches:
SELECT relname, relkind FROM pg_class WHERE relname = '<expected-name>';
SELECT indexname FROM pg_indexes WHERE indexname = '<expected-index>';
SELECT conname FROM pg_constraint WHERE conname = '<expected-constraint>';
```

If some are present and some are missing, you're in a partial-apply
state. **This is SEV-1.**

**Recovery.**

1. **Quiesce traffic immediately.** Scale `neura-api` and
   `neura-worker` to 0 replicas. Leave `neura-frontend` running —
   without an API, it'll serve a maintenance page.
2. **Pick a recovery direction.**
   * **Forward-fix path (preferred when downgrade is impossible):**
     finish the DDL by hand inside a transaction, then mark
     `alembic_version` correctly. Example for a half-applied migration
     that created two tables and stopped:
     ```sql
     BEGIN;
     -- Idempotent DDL: only create what's missing.
     CREATE TABLE IF NOT EXISTS missing_table_2 (
       id UUID PRIMARY KEY,
       tenant_id UUID NOT NULL,
       ...
     );
     -- If the migration registered an RLS policy, recreate it:
     ALTER TABLE missing_table_2 ENABLE ROW LEVEL SECURITY;
     ALTER TABLE missing_table_2 FORCE ROW LEVEL SECURITY;
     CREATE POLICY tenant_isolation ON missing_table_2
       USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
     -- alembic_version was already set to the new head when the
     -- migration started; leave it alone.
     COMMIT;
     ```
   * **Downgrade path (only when the migration's `downgrade()` is
     known-good and idempotent):**
     ```bash
     railway run --service neura-api uv run alembic \
       -c src/neura/db/migrations/alembic.ini downgrade -1
     ```
     `downgrade()` functions in Alembic are typically NOT idempotent
     for partial-apply states — they assume the upgrade fully ran.
     Read the source before running this.
3. **Verify** with `SELECT version_num FROM alembic_version;` and a
   spot check of the schema: every DDL the migration claims it ran
   should either all exist (forward-fix) or none exist (downgrade).
4. **If neither direction works** — e.g. the partial state corrupted
   data — escalate to point-in-time restore per
   [`production-rollback`][prod-rollback] "Data corruption / RLS
   bypass" flavor.
5. **Scale `neura-api` and `neura-worker` back up.** Verify
   `/health` and one chat persistence smoke.
6. **File a SEV-1 postmortem.** Partial-apply means an Alembic
   migration body raised mid-transaction — usually a missing DEFAULT,
   a CHECK violation against existing data, or a non-deferred FK.
   Document the root cause.

## Cause: RLS migration rollback (special case)

**Diagnosis.** The migration being rolled back enabled RLS on one or
more tenant-scoped tables (e.g. `029_org_brain_rls.py`). Downgrading
removes the RLS policies, which means a re-applied bug in the app
code could leak cross-tenant data.

**Recovery.**

1. **Do not run downgrade if production has been live with RLS for
   >1 hour.** Application code may have started relying on the
   `app.current_tenant_id` GUC being set. Pulling RLS out from under
   it is a silent footgun.
2. **Forward-fix instead.** Write a new migration that adjusts the
   specific policy that's misbehaving:
   ```python
   def upgrade() -> None:
       op.execute("DROP POLICY tenant_isolation ON <table>")
       op.execute(
           "CREATE POLICY tenant_isolation ON <table> "
           "USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid)"
       )
   ```
3. **Verify post-fix with** [`rls-verification`][rls-verify] before
   declaring the rollback done.

## Escalation

* **SEV-1 trigger**: partial-apply state, OR any rollback that
  requires direct SQL against production, OR an RLS migration
  rollback that's been live >1 hour. Page Abhirup, post in
  `#eng-incidents`, Linear ticket within 1 hour.
* **SEV-2 trigger**: clean downgrade of a single revision needed to
  restore service. Notify the PR author who introduced the migration.
* **Code ownership**: the migration's PR author. Find via
  `git blame src/neura/db/migrations/versions/<NNN>_*.py`. Alembic
  config + dialect helpers owned by `platform`.
* **Past incidents**:
  * `NEURA-562` — preview-env startup gate; reminded us that
    `NEURA_SKIP_DB_LIFESPAN` doesn't gate Alembic, only the runtime
    `db_pool` connection.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[deploy]: production-deploy.md
[prod-rollback]: production-rollback.md
[seed-preview]: seed-preview-postgres.md
[rls-verify]: rls-verification.md
