---
doc_id: api.admin-purge
title: Admin Purge Router — /admin/purge
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: 'Reference for /admin/purge: GDPR/compliance-driven user-data purge.
  Two endpoints — /preview computes impact, /execute deletes scoped rows with a legal-basis
  annotation.'
machine_summary: FastAPI router at /admin/purge; admin-only; calls AdminPurgeService
  to compute impact summaries and cascade-delete user data with audit trail.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- admin
- compliance
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.users
  - encyclopedia.db.entities
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.admin-orchestration
disclosure_group: reference
source_paths:
  md: docs/api/admin-purge.md
  html: docs/api/admin-purge.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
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
---

# Admin Purge Router — /admin/purge

> **Companion HTML:** [admin-purge.html](admin-purge.html)

GDPR/compliance-driven user-data purge. Two endpoints — `/preview` summarizes
the impact (which rows across which tables get deleted), and `/execute` runs
the cascade with a legal-basis annotation written to the audit log.

## Mount

| Field | Value |
|---|---|
| Prefix | `/admin/purge` (mounted under `/api` via `api_router`) |
| Source | [`src/neura/server/api_admin_purge.py`][src] |
| Auth | admin role required |
| Audience | engineer (operator) |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/admin/purge/preview` | admin | [`preview`][r1] |
| `POST` | `/api/admin/purge/execute` | admin | [`execute`][r2] |

## Schemas

- `PurgePreviewRequest` — `target_user_id`, optional `tenant_id`, optional `legal_basis`.
- `PurgeTargetUserResponse` — fields the operator must confirm before execute.
- `PurgeImpactSummary` / `PurgeImpactResponse` — per-table row counts that would be deleted.
- `PurgePreviewResponse` — wraps target + impact.
- `PurgeExecuteResponse` — outcome with audit-log ID.

`legal_basis` must come from `legal_basis_options()` (e.g. `gdpr_article_17`).

## Failure modes

- `401` — auth missing.
- `403` — non-admin caller.
- `404` — target user does not exist.
- `409` — execute called without a recent preview (anti-foot-gun).
- `422` — invalid `legal_basis`.

## Service

The router thin-wraps [`AdminPurgeService`][svc] which actually computes the impact
and runs the deletion transaction.

[src]: ../../src/neura/server/api_admin_purge.py
[svc]: ../../src/neura/server/admin_purge_service.py
[r1]: ../../src/neura/server/api_admin_purge.py#L92
[r2]: ../../src/neura/server/api_admin_purge.py#L114

