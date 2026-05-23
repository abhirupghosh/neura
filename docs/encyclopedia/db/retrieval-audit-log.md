---
doc_id: encyclopedia.db.retrieval-audit-log
title: '`retrieval_audit_log` Table'
section: encyclopedia
type: schema-table
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Org-brain table retrieval_audit_log — append-only log of retrieval
  queries against the brain (which agent / which query / which results returned).
machine_summary: Migration 028_org_brain_schema.py creates retrieval_audit_log (RLS
  attached in 029_org_brain_rls.py). Tenant-scoped via app.tenant_id GUC.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- org-brain
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0005-postgres-with-rls-for-multitenancy
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/retrieval-audit-log.md
  html: docs/encyclopedia/db/retrieval-audit-log.html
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

# `retrieval_audit_log` table

> **Companion HTML:** [retrieval_audit_log.html](retrieval_audit_log.html)

Append-only log of retrieval queries against the brain (which agent / which query / which results returned).

## Source of truth

- Migration: [`028_org_brain_schema.py (+ 029_org_brain_rls.py for RLS policies)`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `tenant_id` | STRING NOT NULL — RLS scope |
| `(see migration for full column list)` |  |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- consult migration 028 for FKs

## Indexes

- `consult migration 028 for indexes`

## RLS posture

Tenant-scoped (per ADR-0005 + migration 029). RLS policies use `current_setting('app.tenant_id')`; reads/writes set the GUC before each query.

## Governing decisions

- [ADR-0005](../../decisions/adr-0005.md)

[mig]: ../../../src/neura/db/migrations/versions/028_org_brain_schema.py (+ 029_org_brain_rls.py for RLS policies)

