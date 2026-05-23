---
doc_id: runbooks.rls-verification
title: "Runbook — RLS Verification"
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
human_summary: Runbook for verifying row-level security policies are active and correctly scoped across all tenant-scoped tables in Neura production — covering pg_policies introspection, live tenant-pinned read tests, and bypass detection.
machine_summary: RLS verification runbook covering pg_policies + pg_class introspection, tenant-pinned SET LOCAL app.current_tenant_id read probes against org-brain tables, personal-tenant owner-scoped check, FORCE ROW LEVEL SECURITY assertion, and bypass-detection escalation.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- database
- security
- multi-tenancy
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.migration-rollback
  - runbooks.production-rollback
  - runbooks.railway-postgres-cutover
disclosure_group: procedure
source_paths:
  md: docs/runbooks/rls-verification.md
  html: docs/runbooks/rls-verification.html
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
order: 30
summary: Runbook for verifying row-level security policies are active across all tenant-scoped tables in Neura production.
---

# Runbook — RLS Verification

> **Companion HTML:** [rls-verification.html](rls-verification.html)

## Scope

Covers verifying that Neura's tenant-scoped Postgres tables have
row-level security policies enabled, forced, and correctly scoped to
the `app.current_tenant_id` GUC. The canonical RLS migration is
[`029_org_brain_rls.py`][migration-029]; later migrations
(e.g. `030_meeting_user_preferences.py`) extend the pattern.

**In scope:**

* The org-brain tenant-scoped tables: `source_acl_state`, `entities`,
  `edges`, `entity_audit_log`, `person_identifier`,
  `projection_dependency`, `ambiguous_reference`, `redactions`,
  `fact_schema`, `typed_facts`, `ingest_events`, `enrich_queue`.
* The `retrieval_audit_log` table (extra `asker_tenant_id` check).
* The personal-tenant tables: `entities_personal`, `edges_personal`
  (scoped on tenant AND `app.current_owner_user_id`).
* Meeting tables: `meeting_user_preferences`, `meeting_brief_deliveries`.

**Out of scope:** non-tenant-scoped tables (global config, alembic
ledger). Application-level authz (covered by per-route middleware,
not RLS).

## Alert / signal

Run verification:

* **Routine** — after any deploy that touches a migration in
  `src/neura/db/migrations/versions/`, regardless of whether the
  migration claims to add RLS.
* **Triggered** — a customer reports seeing data that isn't theirs
  (tenant bleed-through), or a Linear ticket lands titled "data from
  org X visible in org Y".
* **Pre-merge gate** — any PR that adds a new tenant-scoped table or
  modifies the org-brain schema; the PR author should run this runbook
  against a local Postgres before merging.

Operator-side telemetry:

* `pg_policies` returns fewer rows than `TENANT_SCOPED_TABLES` +
  `TENANT_SCOPED_TABLES_WITH_EXTRA_CHECKS` +
  `PERSONAL_TENANT_SCOPED_TABLES` defined in
  [`029_org_brain_rls.py`][migration-029].
* A tenant-pinned read returns rows from another tenant (see Cause:
  RLS bypass below).
* Sentry event tagged `rls.bypass_detected` (if the app-level guard
  fires; see `src/neura/db/tenant_context.py`).

## Severity

* **SEV-3** — verification finds a policy is mis-named or missing on
  a non-critical table (audit log, queue). Fix forward in a new
  migration.
* **SEV-2** — a tenant-scoped table has RLS **enabled but not forced**
  (`ENABLE` without `FORCE`). The table owner can bypass RLS; if the
  app connects as the owner, RLS is effectively off. Force it in a
  new migration within 24h.
* **SEV-1** — a tenant-pinned read returns cross-tenant rows. Active
  data exposure. Page on-call, freeze writes, run the rollback path
  in [`production-rollback`][prod-rollback] "Data corruption / RLS
  bypass" flavor.

## Cause: routine post-deploy verification

**Diagnosis.** No customer complaint, just confirming the latest
deploy didn't regress RLS coverage.

**Recovery (verification).**

1. **Enumerate every table that should have RLS.** The canonical list
   is in [`029_org_brain_rls.py`][migration-029] constants. Newer
   migrations extend it (`030_meeting_user_preferences.py` adds
   `meeting_user_preferences` and `meeting_brief_deliveries`).
2. **Query `pg_class` for ENABLE + FORCE state.** Connect to
   production via Railway (read-only role preferred):
   ```sql
   -- alembic_version is global; this query doesn't need a tenant pin
   -- because we're introspecting the catalog, not reading tenant rows.
   SELECT relname,
          relrowsecurity,    -- true if ENABLE ROW LEVEL SECURITY
          relforcerowsecurity -- true if FORCE ROW LEVEL SECURITY
     FROM pg_class
    WHERE relname IN (
       'source_acl_state', 'entities', 'edges', 'entity_audit_log',
       'person_identifier', 'projection_dependency',
       'ambiguous_reference', 'redactions', 'fact_schema',
       'typed_facts', 'ingest_events', 'enrich_queue',
       'retrieval_audit_log', 'entities_personal', 'edges_personal',
       'meeting_user_preferences', 'meeting_brief_deliveries'
    )
    ORDER BY relname;
   ```
   Every row should report `t | t` (enabled AND forced). Any `f`
   in either column is a SEV-2.
3. **Enumerate policies per table.** Expect exactly one policy per
   tenant-scoped table, named `rls_<table>_tenant_isolation` (or
   `rls_<table>_tenant_owner_isolation` for personal tables):
   ```sql
   SELECT schemaname, tablename, policyname, cmd, qual, with_check
     FROM pg_policies
    WHERE schemaname = 'public'
    ORDER BY tablename, policyname;
   ```
   Compare `qual` and `with_check` against the canonical clauses:
   * Tenant-scoped: `(tenant_id = current_setting('app.current_tenant_id'::text, true))`
   * Personal-tenant: `((tenant_id = current_setting('app.current_tenant_id'::text, true)) AND (owner_user_id = current_setting('app.current_owner_user_id'::text, true)))`
   * `retrieval_audit_log`: includes both `tenant_id` AND
     `asker_tenant_id` clauses.
4. **Live-pin a tenant and probe.** Pick a tenant with known
   non-trivial data; the probe must return zero rows for any other
   tenant:
   ```sql
   BEGIN;
   SET LOCAL app.current_tenant_id = '<tenant-uuid-A>';
   -- Should return ONLY tenant A's rows.
   SELECT DISTINCT tenant_id FROM entities;
   COMMIT;
   ```
   Expected: a single row with `tenant_id = '<tenant-uuid-A>'`.
   Multiple distinct `tenant_id` values means the policy isn't
   filtering correctly → SEV-1.
5. **Cross-pin probe.** Run the same probe pinned to a different
   tenant; rows must be disjoint:
   ```sql
   BEGIN;
   SET LOCAL app.current_tenant_id = '<tenant-uuid-B>';
   SELECT COUNT(*) FROM entities;
   -- Should return only tenant B's count.
   COMMIT;
   ```

## Cause: missing or weakened policy

**Diagnosis.** Step 2 or 3 above reports a policy that's enabled-but-not-forced,
or a policy whose `qual` doesn't match the canonical clause (someone
hand-edited a policy, or a migration introduced a regression).

**Recovery.**

1. **Identify the offending table.** From the `pg_policies` query
   output, note the policy whose `qual` deviates.
2. **Write a forward-fix migration** that drops and recreates the
   policy with the canonical clause. Use the helper pattern from
   [`029_org_brain_rls.py`][migration-029]:
   ```python
   def upgrade() -> None:
       op.execute("DROP POLICY IF EXISTS rls_<table>_tenant_isolation ON <table>")
       op.execute("ALTER TABLE <table> ENABLE ROW LEVEL SECURITY")
       op.execute("ALTER TABLE <table> FORCE ROW LEVEL SECURITY")
       clause = "tenant_id = current_setting('app.current_tenant_id', true)"
       op.execute(
           f"CREATE POLICY rls_<table>_tenant_isolation ON <table> "
           f"USING ({clause}) WITH CHECK ({clause})"
       )
   ```
3. **Land the PR**, deploy via [`production-deploy`][deploy].
4. **Re-run the verification queries** to confirm the policy is now
   canonical.

## Cause: RLS bypass — cross-tenant data leak

**Diagnosis.** Step 5 above returned rows from a different tenant
than the one pinned. This is active data exposure. **SEV-1.**

**Recovery.**

1. **Freeze writes immediately.** Scale `neura-api` and `neura-worker`
   to 0 replicas.
2. **Determine the blast radius.** For each table flagged by the
   probe, count rows that may have been read by the wrong tenant
   since the regression landed. Cross-check Sentry / Langfuse for
   suspicious requests:
   ```sql
   -- Audit log of tenant-pinned reads, if present.
   SELECT asker_tenant_id, tenant_id, COUNT(*)
     FROM retrieval_audit_log
    WHERE asker_tenant_id != tenant_id
      AND created_at >= '<suspected-regression-start>'
    GROUP BY asker_tenant_id, tenant_id;
   ```
3. **Route to** [`production-rollback`][prod-rollback] "Data
   corruption / RLS bypass" flavor for the PITR + DATABASE_URL swap.
4. **File a SEV-1 security postmortem.** Notify affected customers
   within 72 hours per our breach-notification policy. Add an entry
   to the bug journal (`/log-bug` tagged `security`, `rls`).

## Escalation

* **SEV-1 trigger**: any cross-tenant read confirmed; any `rls.bypass`
  Sentry event; any `relforcerowsecurity=false` on a table containing
  customer PII. Page Abhirup via Slack DM and post in
  `#eng-incidents`. Linear ticket within 1 hour. Customer notification
  decision within 24 hours.
* **SEV-2 trigger**: any `relrowsecurity=true` paired with
  `relforcerowsecurity=false`. Fix-forward within 24h; no customer
  notification needed if no exposure confirmed.
* **Code ownership**: RLS migrations + helpers owned by `platform`.
  Tenant-context plumbing owned by `database` (see
  `src/neura/db/tenant_context.py`).
* **Past incidents / linked work**:
  * Bug journal entry: any prior `rls` tag in `.claude/bugs/JOURNAL.md`.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[migration-029]: ../../src/neura/db/migrations/versions/029_org_brain_rls.py
[prod-rollback]: production-rollback.md
[deploy]: production-deploy.md
