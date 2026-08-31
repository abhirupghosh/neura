---
doc_id: decisions.0005-postgres-with-rls-for-multitenancy
title: 0005. Postgres + RLS for Multi-Tenancy
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Tenant isolation is enforced at the database layer via Postgres Row-Level
  Security policies of the form USING (tenant_id = current_setting('app.current_tenant_id')).
  Application code sets the GUC via tenant_scope() inside every transaction; forgetting
  it returns empty result sets, not cross-tenant leaks.
machine_summary: Tenant-scoped tables carry tenant_id column and an RLS policy keyed
  on the app.current_tenant_id GUC. neura.db.tenant_context.tenant_scope() asyncpg
  helper sets the GUC via SET LOCAL inside an active transaction so it auto-clears
  on commit/rollback. v1 is single-tenant ('platform') but the signature is multi-tenant-ready.
  Personal-tier tables additionally use app.current_owner_user_id for per-user encryption.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- db
- tenant-context
- auth
related_docs:
  implements: []
  depends_on:
  - decisions.0013-postgres-cutover-from-mysql
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0004-better-auth-and-per-user-tokens
disclosure_group: decisions
source_paths:
  md: docs/decisions/0005-postgres-with-rls-for-multitenancy.md
  html: docs/decisions/0005-postgres-with-rls-for-multitenancy.html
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
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — Postgres RLS with GUC-set tenant context inside an
    active transaction; v1 single-tenant but signature multi-tenant-ready; personal-tier
    owner GUC for per-user encryption tables.
  content_changed: true
  reviewers: []
  related_pr: null
order: 50
summary: Architecture decision — tenant isolation enforced at the DB via Postgres
  RLS keyed on a per-transaction GUC.
---

# 0005. Postgres + RLS for Multi-Tenancy

> **Companion HTML:** [0005-postgres-with-rls-for-multitenancy.html](0005-postgres-with-rls-for-multitenancy.html)

- Status: accepted
- Decision date: 2026-Q1 (Postgres cutover, see [ADR-0013](0013-postgres-cutover-from-mysql.md))
- Deciders: @abhirup
- Historical ticket: none (carried forward from the Postgres cutover PRs #66–#69)
- Shipped surface: `src/neura/db/tenant_context.py`, every migration touching tenant-scoped tables

## Context

Neura's data model is multi-tenant by design even though v1 ships as single-tenant (one shared `tenant_id = 'platform'`). The choice of *where* to enforce tenant isolation has three options:

1. **Application-only filtering.** Every query includes `WHERE tenant_id = :tenant_id`. A forgotten predicate is a cross-tenant data leak — a security failure mode that no amount of code review reliably catches.
2. **Schema-per-tenant.** Each tenant gets its own Postgres schema. Strong isolation but migration cost scales linearly with tenant count; cross-tenant analytics requires `UNION ALL` over N schemas.
3. **Row-level security.** Tenant column on every relevant table + Postgres RLS policies that filter on a session-set value. Forgetting to set the value returns empty rows, not cross-tenant leaks — a *liveness failure*, not a *correctness failure*.

The forcing constraint: Neura agents and webhooks run in many code paths (FastAPI routes, Celery-ish background tasks, Slack mention handlers, MCP tools). Application-only filtering means every one of those code paths must remember the predicate; reviews have already caught two such omissions before merge. Schema-per-tenant is overkill for the v1 single-tenant deployment and the migration cost is real.

## Decision

Adopt Postgres Row-Level Security as the primary tenant isolation mechanism. Every tenant-scoped table carries a `tenant_id` column and an RLS policy `USING (tenant_id = current_setting('app.current_tenant_id'))`. Application code sets the GUC inside an active transaction via [`tenant_scope()`][tenant-scope]; the policy enforces isolation regardless of what the SQL says.

### §1 — RLS column + policy on every tenant-scoped table

Every tenant-scoped table follows the same shape:

```sql
ALTER TABLE <table> ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'platform';
ALTER TABLE <table> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <table> FORCE ROW LEVEL SECURITY;  -- includes table owners
CREATE POLICY tenant_isolation ON <table>
  USING (tenant_id = current_setting('app.current_tenant_id', true))
  WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true));
```

`FORCE ROW LEVEL SECURITY` is non-negotiable: without it, the role that owns the table bypasses the policy. We FORCE because our DB user is the same role that runs migrations.

The `, true` argument to `current_setting` is the *missing-OK* form — it returns NULL when the GUC is unset rather than raising. NULL ≠ any `tenant_id` value, so unset GUC means empty result set (the liveness failure mode), not cross-tenant leak.

### §2 — GUC is set per-transaction via `tenant_scope()`

[`tenant_scope(conn, tenant_id, owner_user_id=None)`][tenant-scope] is an async context manager that calls `SELECT set_config('app.current_tenant_id', $1, true)` inside an active transaction. The `is_local=true` (third arg) scopes the setting to the current transaction so it auto-clears on commit or rollback — the connection is safe to return to the pool without leaking the previous tenant's GUC to the next caller.

`tenant_scope` raises `RuntimeError` if the connection is not in a transaction. This is critical: Postgres treats `SET LOCAL` outside a transaction as a no-op, so the GUC would silently leak across pool checkouts.

### §3 — v1 default tenant + multi-tenant-ready signature

`DEFAULT_TENANT_ID = "platform"` and v1 deployments use this value universally. The signature of `tenant_scope` already accepts a `tenant_id` argument so a future Phase 0b that pulls tenant from the authenticated user record will not require touching call sites — only the resolver in front of `tenant_scope` changes.

### §4 — Personal-tier owner GUC for per-user encryption

Some tables (encrypted user secrets, personal calendar caches) need *per-user* isolation inside a single tenant. These tables carry an `owner_user_id` column and a second RLS policy keyed on `app.current_owner_user_id`. [`owner_user_scope()`][owner-scope] sets the second GUC; the two GUCs combine multiplicatively in the policy `USING (tenant_id = ... AND (owner_user_id IS NULL OR owner_user_id = current_setting(...)))`.

### §5 — RLS is Postgres-only; MySQL deploys no-op

The helpers in `tenant_context.py` are no-ops on MySQL. During the Postgres cutover ([ADR-0013](0013-postgres-cutover-from-mysql.md)) the codebase ran against both engines; RLS doesn't exist on MySQL, so isolation there reverted to application-level predicates. Post-cutover this is theoretical — there are no production MySQL deployments — but the no-op preserves compatibility for any local-dev MySQL still in use.

## Consequences

### Positive

- Forgetting tenant context returns empty rows, not cross-tenant data. The failure mode is loud (visibly broken endpoint) rather than silent (visible-but-wrong data).
- Background workers and scheduled tasks share the same enforcement mechanism as HTTP routes — there's no second tenant model for non-request code paths.
- Auditors can verify isolation by inspecting `pg_policies` rather than reading every query in every code path.
- The migration cost for adding a new tenant-scoped table is one `ALTER TABLE … ENABLE ROW LEVEL SECURITY` + one policy. The application code just needs to ensure it's inside `tenant_scope()`.

### Negative

- RLS overhead per query is real (Postgres evaluates the policy on every row access); not measurable at v1 volume but worth benchmarking before we cross 1M rows/table.
- The "empty result set" failure mode is hostile to debugging — a missing `tenant_scope()` wrapper looks like a data-loss bug from the caller's perspective. Mitigated by structured logging in `tenant_scope` itself and a contract test that asserts every API route wraps its DB calls in `tenant_scope`.
- `SET LOCAL` semantics require an active transaction; this leaks into the API of every helper that touches the DB and forces explicit transactions where pgbouncer-style implicit transactions would be more convenient.
- Bypassing RLS for admin/reconciliation tasks requires a `SECURITY DEFINER` function or a separate superuser role. Today we use neither; reconciliation runs with `tenant_scope(DEFAULT_TENANT_ID)`.

### Neutral

- The `owner_user_id` second GUC (§4) is currently used by two tables (encrypted user OAuth tokens, calendar caches). Adding more is cheap; removing is awkward because policies are forever.

## Alternatives considered

1. **Application-only `WHERE tenant_id = :t`.** Rejected — review caught two omissions pre-cutover, and the failure mode is silent cross-tenant data leak. Unacceptable for any v0.x → v1.x security posture.
2. **Schema-per-tenant.** Rejected for v1's single-tenant footprint. Migration cost scales with tenant count and cross-tenant analytics is awkward. Revisit if we reach 100+ tenants.
3. **Application-level enforcement via SQLAlchemy event listeners.** Considered — would auto-inject the WHERE predicate via SQLAlchemy's `before_compile` hook. Rejected because (a) bypasses raw SQL (we have raw asyncpg queries), (b) doesn't extend to migrations, (c) Postgres RLS is strictly stronger and the engine-level enforcement is the point.

## Implementation outline

1. `src/neura/db/tenant_context.py` defines `tenant_scope`, `owner_user_scope`, `set_tenant_context`, `set_owner_user_context`, and `DEFAULT_TENANT_ID`.
2. Every API route wraps its DB calls in `async with tenant_scope(conn, tenant_id):` after starting a transaction.
3. Every migration creating a tenant-scoped table includes the four-line RLS block (column + ENABLE + FORCE + policy). See [`029_org_brain_rls.py`][rls-migration] for the canonical pattern.
4. Tests at `tests/db/test_tenant_context.py` assert: GUC scoping is transaction-local, missing transaction raises, two concurrent connections do not see each other's GUC.
5. Contract test in `tests/server/test_route_tenant_pinning.py` walks every registered FastAPI route and asserts a `tenant_scope` wrap in the handler path (best-effort static analysis, not bulletproof, but catches new-route omissions).

## Open questions

- Whether to expose a `SECURITY DEFINER` admin role for cross-tenant reaper tasks. Today we just use `DEFAULT_TENANT_ID`; once we have a second tenant in production, that won't work.
- Whether to enforce RLS in `pg_dump` for backups (default: backups include all rows regardless of policy). Backup encryption + restricted access mitigates today.

[tenant-scope]: ../../src/neura/db/tenant_context.py
[owner-scope]: ../../src/neura/db/tenant_context.py
[rls-migration]: ../../src/neura/db/migrations/versions/029_org_brain_rls.py
