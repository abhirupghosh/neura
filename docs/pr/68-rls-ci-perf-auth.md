---
doc_id: reviews.pr.68-rls-ci-perf-auth
title: "PR #68 \u2014 RLS scaffolding + CI + perf gate + Better Auth"
section: reviews
type: review
doc_kind: review
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: "PR 68 \u2014 RLS + CI + Perf + Better Auth Neura Docs \u203A Home\
  \ \u203A PR Archive \u203A 68 PHASE 0a STEPS 4, 5, 6, 8 PR 68 \u2014 RLS scaffolding\
  \ + CI + perf gate + Better Auth Four small, independent additions bundled because\
  \ they're all inf."
machine_summary: PR 68 added tenant context helpers, request middleware tenant defaults,
  Postgres CI services, a p95 performance regression harness, and Better Auth MySQL/Postgres
  dialect selection.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- auth
- database
- tenant-isolation
- ci
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reviews
source_paths:
  md: docs/pr/68-rls-ci-perf-auth.md
  html: docs/pr/68-rls-ci-perf-auth.html
metadata_quality:
  state: human_reviewed
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-05-20'
  author: codex-docs-pass
  change_type: updated
  summary: Replaced generated companion text with agent-readable RLS, CI, performance,
    and Better Auth documentation.
  content_changed: true
  reviewers: []
  related_pr: '153'
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, paired documentation surface, and initialized
    the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 130
summary: PR 68 introduced tenant context, Postgres CI coverage, cutover performance
  guardrails, and Better Auth dialect selection.
---
# PR #68 — RLS scaffolding + CI + perf gate + Better Auth

PR #68 bundles the infrastructure pieces that make the Postgres cutover governable:
tenant-scoped SQL, CI coverage, performance regression checks, and auth-server
dialect selection.

## What Landed

- `src/neura/db/tenant_context.py` adds `tenant_scope`/`with_tenant` helpers that
  set transaction-local Postgres GUCs for tenant and owner context.
- `src/neura/server/middleware.py` sets the v1 request tenant on `request.state`
  so API handlers have an explicit tenant value before repositories touch protected
  tables.
- `.github/workflows/ci.yml` starts a pgvector Postgres service and runs Alembic
  against it, so migration drift is caught before merge.
- `scripts/perf_baseline.py` and `tests/test_spike_postgres_perf.py` define the
  cutover performance gate. The gate compares Postgres p95 values against a MySQL
  baseline once current measurements are provided.
- `auth-server/src/auth.ts` chooses `pg.Pool` or `mysql2/promise` from the database
  URL scheme and keeps MySQL-only deploys from importing `pg` on startup.

## Operational Meaning

RLS is not fully enforced by this PR alone. It establishes the application convention
for how every request, cron, worker, and future repository transaction must carry
tenant context. Actual protected tables and policies arrive in later entity/graph
migrations.

## Verification Evidence

- Tenant context tests exercise missing/wrong tenant behavior and owner context.
- The performance test is inert until `POSTGRES_PERF_CURRENT` points to current
  measurements, then fails when p95 exceeds the MySQL baseline by more than 10%.
- Auth-server `bun test` covers the URL classifier and both database pool paths.

## Agent Retrieval Notes

Use this page for "how does Neura pass tenant context into Postgres?" and "where is
the cutover perf gate defined?" For production SSL and Railway cutover steps, use
PR #69 and `docs/railway-postgres-cutover.md`.

HTML source: [68-rls-ci-perf-auth.html](68-rls-ci-perf-auth.html).
