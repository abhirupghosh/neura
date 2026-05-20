---
doc_id: architecture.neura-tenant-context-propagation
title: Neura Tenant Context Propagation
section: architecture
type: architecture
doc_kind: architecture_note
status: active
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Architecture note for propagating tenant and owner context through
  requests, crons, workers, admin jobs, evals, migrations, and tests under Postgres
  RLS.
machine_summary: Tenant context propagation guidance for app.current_tenant_id and
  app.current_owner_user_id using tenant_scope and with_tenant around RLS-protected
  SQL.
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
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - design.neura-postgres-cutover
  - design.neura-org-brain
disclosure_group: architecture
source_paths:
  md: docs/designs/neura-tenant-context-propagation.md
  html: docs/designs/neura-tenant-context-propagation.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - created_at
  - machine_summary
changelog:
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 40
summary: Architecture note for propagating tenant and owner context through requests,
  crons, workers, admin jobs, evals, migrations, and tests under Postgres RLS.
---

# Neura Tenant Context Propagation

Phase 0 RLS uses transaction-local Postgres settings:

- `app.current_tenant_id`: required for every tenant-scoped table.
- `app.current_owner_user_id`: required for personal-tier tables with `owner_user_id`.

Both settings must be applied inside the same transaction as the protected SQL.
Use `set_config(name, value, is_local=true)` through
`src/neura/db/tenant_context.py`; the setting clears on commit or rollback.

## Request Context

The v1 request tenant is `platform`. Middleware stores it on
`request.state.tenant_id`. Repository code that touches RLS-protected tables
must open a Postgres transaction and call:

```python
async with with_tenant(pool, request.state.tenant_id) as conn:
    ...
```

Personal-tier reads or writes must also pass the authenticated user id:

```python
async with with_tenant(
    pool,
    request.state.tenant_id,
    owner_user_id=current_user_id,
) as conn:
    ...
```

## Cron Context

Cron entrypoints must be tenant-explicit. A cron that runs for the v1 tenant
uses `DEFAULT_TENANT_ID`; future multi-tenant crons iterate tenant ids and open
one transaction per tenant:

```python
async with with_tenant(pool, tenant_id) as conn:
    await run_tenant_cron(conn)
```

Crons that touch personal-tier tables must iterate owner user ids within that
tenant and set `owner_user_id` per transaction. They must not scan all personal
rows under a tenant-only context because personal RLS intentionally hides rows
when `app.current_owner_user_id` is unset.

## Worker Context

Queue rows must carry `tenant_id` in the durable event payload or table row.
Workers set tenant context from the claimed row before reading or writing any
tenant-scoped data:

```python
async with with_tenant(pool, event.tenant_id) as conn:
    await process_event(conn, event)
```

If a worker processes personal-tier payloads, the queued payload must also carry
the target `owner_user_id`, and the worker passes it to `with_tenant`.

## Admin Context

Admin tools still use RLS. Tenant-scoped admin actions set the target tenant
explicitly. Personal-tier admin actions set both the target tenant and the
affected owner user id. Bulk admin jobs that need many owners must iterate owner
ids and run separate transactions; Phase 0 does not add an application-side RLS
bypass.

## Eval Context

Eval fixtures must declare the tenant and, for per-user visibility checks, the
asker or owner user id. Eval runners set `app.current_tenant_id` for every test
case and set `app.current_owner_user_id` only for personal-tier assertions.
Cross-tenant leak tests should include one case with no tenant context and one
case with the wrong tenant; both should return no rows or fail the write check.

## Migration Context

Alembic migrations may create or alter RLS-protected tables without tenant GUCs.
Data migrations that read or write protected tenant data must be tenant-explicit
and should process one tenant per transaction. Migration code must not rely on
the v1 default silently; use `DEFAULT_TENANT_ID` when the migration is truly
single-tenant.

## Test Context

Unit tests can assert generated SQL statically. Integration tests that query
RLS-protected tables must wrap database access with `tenant_scope` or
`with_tenant`. Personal-tier tests set both tenant and owner context:

```python
async with with_tenant(pool, "platform", owner_user_id=user_id) as conn:
    ...
```

Tests that intentionally verify isolation should exercise missing tenant,
wrong tenant, missing owner, and wrong owner cases.
