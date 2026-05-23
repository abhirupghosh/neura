---
doc_id: architecture.tenant-context-propagation
title: "Neura Tenant Context Propagation"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Code-grounded architecture note for propagating tenant and owner context through request, queue, ingest, cron, admin, migration, and test paths protected by Postgres RLS."
machine_summary: "Tenant context propagation guidance for app.current_tenant_id, app.current_owner_user_id, tenant_scope, owner_user_scope, with_tenant, TenantContextMiddleware, org-brain RLS policies, ingest repositories, and admin purge paths."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- tenant-isolation
- database
- rls
- org-brain
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  - architecture.postgres-cutover
  governed_by:
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.postgres-cutover
  - architecture.org-brain
  - architecture.security
recommended_next_docs:
- architecture.security
- architecture.postgres-cutover
disclosure_group: reference
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Polished structure during Phase 2 PR3 — added component table, failure modes, governing-ADR refs, fixed migration changelog dupes. Body content preserved from the existing migrated doc.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: codex
  change_type: updated
  summary: Rewrote tenant-context guidance against current middleware, transaction GUC helpers, org-brain RLS policies, ingest repositories, crons, and tests.
  content_changed: true
  reviewers: []
  related_pr: null
order: 40
summary: "Code-grounded architecture note for propagating tenant and owner context through Postgres RLS-protected request, queue, ingest, cron, admin, migration, and test paths."
source_paths:
  md: docs/architecture/tenant-context-propagation.md
  html: docs/architecture/tenant-context-propagation.html
---

# Neura Tenant Context Propagation

> **Companion HTML:** [tenant-context-propagation.html](tenant-context-propagation.html)

## Components

| Component | Source | Purpose |
|---|---|---|
| `set_tenant_context` | [`db/tenant_context.py`][tctx] | `SELECT set_config('app.current_tenant_id', $1, true)`. |
| `set_owner_user_context` | [`db/tenant_context.py`][tctx] | Personal-tier owner GUC. |
| `tenant_scope` | [`db/tenant_context.py`][tctx] | Composite — requires active txn; binds both GUCs. |
| `with_tenant` | [`db/tenant_context.py`][tctx] | Pool-aware context manager — acquires conn + opens txn + applies `tenant_scope`. |
| `TenantContextMiddleware` | [`server/middleware.py`][mw] | Resolves `request.state.tenant_id`. |
| `029_org_brain_rls` migration | [`db/migrations/versions/029_org_brain_rls.py`][rls_mig] | `ENABLE ROW LEVEL SECURITY` + `FORCE` on org-brain tables. |
| `DEFAULT_TENANT_ID` | [`db/tenant_context.py`][tctx] | `"platform"` — single-tenant default. |
| `IngestEventRepository` | [`ingest/repository.py`][ingest_repo] | Tenant-scoped lease + drain. |
| `AdminPurgeRepository` | [`db/repositories/admin_purge_repo.py`][admin_purge] | Scoped helpers; no RLS bypass. |

Neura's org-brain RLS boundary is implemented with transaction-local Postgres
settings:

- `app.current_tenant_id`: required for tenant-scoped org-brain tables.
- `app.current_owner_user_id`: required for personal-tier org-brain tables that
  carry `owner_user_id`.

These settings must be bound in the same transaction as the protected SQL.
Binding them outside a transaction is a bug: `tenant_scope` and
`owner_user_scope` explicitly reject that state.

## Current Code Contract

`src/neura/db/tenant_context.py` provides four public helpers:

| Helper | Contract |
|---|---|
| `set_tenant_context(conn, tenant_id)` | Calls `SELECT set_config('app.current_tenant_id', $1, true)` after rejecting an empty tenant id. |
| `set_owner_user_context(conn, owner_user_id)` | Calls `SELECT set_config('app.current_owner_user_id', $1, true)` after rejecting an empty owner user id. |
| `tenant_scope(conn, tenant_id, owner_user_id=None)` | Requires `conn.is_in_transaction()`, sets tenant context, optionally sets owner context, and relies on transaction commit or rollback to clear both GUCs. |
| `with_tenant(pool, tenant_id='platform', owner_user_id=None)` | Acquires a pooled asyncpg connection, opens a transaction, applies `tenant_scope`, and yields the connection for protected SQL. |

The code uses `set_config(..., true)` instead of `SET LOCAL` because bound
parameters keep tenant and owner ids out of SQL strings. The final `true`
argument makes the setting local to the transaction.

## Request Context

`TenantContextMiddleware` in `src/neura/server/middleware.py` writes
`request.state.tenant_id`. In v1 the value is always
`DEFAULT_TENANT_ID == "platform"` unless a test installs the middleware with a
different default.

Important limitation: the middleware only stores request state. It does not
automatically wrap every repository call in `with_tenant`. A request handler or
repository touching an RLS-protected table must still execute SQL through a
tenant-scoped transaction:

```python
async with with_tenant(pool, request.state.tenant_id) as conn:
    rows = await conn.fetch(sql, *args)
```

For personal-tier tables, pass the authenticated user id:

```python
async with with_tenant(
    pool,
    request.state.tenant_id,
    owner_user_id=current_user_id,
) as conn:
    await conn.execute(sql, *args)
```

## RLS Policy Coverage

Migration `029_org_brain_rls` enables and forces RLS for Phase 0 org-brain
tables on Postgres. The tenant-scoped policy is:

```sql
tenant_id = current_setting('app.current_tenant_id', true)
```

The personal-tier policy is:

```sql
tenant_id = current_setting('app.current_tenant_id', true)
AND owner_user_id = current_setting('app.current_owner_user_id', true)
```

Tenant-scoped tables covered by the migration:

- `source_acl_state`
- `entities`
- `edges`
- `entity_audit_log`
- `person_identifier`
- `projection_dependency`
- `ambiguous_reference`
- `redactions`
- `fact_schema`
- `typed_facts`
- `ingest_events`
- `enrich_queue`

`retrieval_audit_log` has an extra check: both `tenant_id` and
`asker_tenant_id` must match `app.current_tenant_id`.

Personal-tier tables covered by owner context:

- `entities_personal`
- `edges_personal`

Existing pre-org-brain tables such as `users`, `projects`, `conversations`,
and token/config tables are not covered by this RLS migration.

## Queue and Worker Context

Durable event rows carry `tenant_id`. `IngestEventRepository` scopes queue
operations with the event tenant:

- `enqueue_event` writes through `_execute_scoped`.
- `get_by_idempotency_key`, `mark_processed`, and retry/failure updates use
  `_execute_scoped`.
- `lease_pending_events` opens a transaction and sets tenant context before
  `FOR UPDATE SKIP LOCKED`.
- `enqueue_enrichment` uses `_execute_insert_scoped` on Postgres so the insert
  and `RETURNING id` run under tenant context.

`EventProcessor` receives a tenant id, defaults to `platform`, and leases
events through the repository for that tenant. `SourceEventMaterializer`
materializes entity and edge rows inside `with_tenant(self._db, event.tenant_id)`
so all entity and edge upserts share the same tenant GUC transaction.

## Cron Context

Cron harness and org-brain cron services carry tenant ids explicitly:

- `src/neura/crons/harness.py` stores checkpoints, leases, and run records by
  `(job_name, tenant_id)`.
- `brain_lint.py`, `enrichment_sweep.py`, and `tier_leak_canary.py` pass
  `tenant_id` through their context objects and repository calls.

Future multi-tenant cron loops should iterate tenant ids and run one transaction
per tenant. Crons that touch personal-tier tables must also iterate owner user
ids and bind `owner_user_id`; a tenant-only context intentionally cannot see
personal rows.

## Admin, Eval, and Migration Context

Admin tools still operate under RLS. `AdminPurgeRepository` includes scoped
helpers that use `with_tenant` and owner-aware context for personal rows. Bulk
admin actions that span owners should split work into owner-scoped
transactions. The current design does not introduce an application-side RLS
bypass.

Eval and integration tests should declare the tenant and, for personal-tier
checks, the owner or asker user id. Isolation tests should include missing
tenant, wrong tenant, missing owner, and wrong owner cases.

Alembic DDL migrations can create or alter RLS-protected tables without tenant
GUCs. Data migrations that read or write protected rows should be
tenant-explicit and process one tenant per transaction. Use
`DEFAULT_TENANT_ID` only when the migration is intentionally single-tenant.

## Testing Contract

The current test anchors are:

- `tests/test_tenant_context.py`: validates GUC SQL, empty-value rejection,
  active-transaction enforcement, `with_tenant`, owner context, and middleware
  defaulting.
- `tests/db/test_org_brain_rls_migration.py`: statically verifies all expected
  RLS policies, `FORCE ROW LEVEL SECURITY`, personal owner policies, and
  downgrade order.
- `tests/test_phase1_postgres_compat.py`: pins audited compatibility cases that
  previously had MySQL-specific behavior.

When adding a new RLS-protected repository path, add tests that prove it binds
tenant context in the same transaction as the protected SQL.

## Failure modes

- **Forgotten `with_tenant` wrap.** Queries return `[]` silently because
  `current_setting('app.current_tenant_id', true)` is `NULL`. Mitigated by
  repository helpers (`_execute_scoped`) and integration tests.
- **Tenant id set outside transaction.** `tenant_scope` raises
  `RuntimeError` if `conn.is_in_transaction()` is False — defense
  against the silent-empty-result failure above.
- **Personal-tier write missing owner GUC.** Personal-tier RLS policy
  requires *both* `app.current_tenant_id` and `app.current_owner_user_id`;
  missing either → 0 rows visible / 0 rows mutable. Mitigated by
  signature: `with_tenant(pool, tenant_id, owner_user_id=...)` makes the
  call site explicit.
- **Migration mixes tenants.** Bulk data migrations that span tenants
  silently apply to all rows when run outside a tenant transaction.
  Mitigation: one tenant per transaction; `DEFAULT_TENANT_ID` only when
  intentionally single-tenant.
- **`retrieval_audit_log` double-equality bypass.** This table requires
  both `tenant_id = current_setting(...)` *and* `asker_tenant_id =
  current_setting(...)`. Forgetting the asker comparator on multi-tenant
  joins would surface another tenant's data; the migration encodes
  both.

## Governing decisions

- [ADR-0005 — Postgres + RLS for multi-tenancy](../decisions/0005-postgres-rls.md)

[tctx]: ../../src/neura/db/tenant_context.py
[mw]: ../../src/neura/server/middleware.py
[rls_mig]: ../../src/neura/db/migrations/versions/029_org_brain_rls.py
[ingest_repo]: ../../src/neura/ingest/repository.py
[admin_purge]: ../../src/neura/db/repositories/admin_purge_repo.py
