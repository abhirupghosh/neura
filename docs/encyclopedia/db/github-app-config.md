---
doc_id: encyclopedia.db.github-app-config
title: '`github_app_config` Table'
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
human_summary: Singleton table — admin-set credentials for the registered GitHub App
  (app_id, slug, client_id, client_secret, private_key, webhook_secret).
machine_summary: Migration 019 creates github_app_config; singleton row holds the
  GitHub App registration. Used by HMAC verification + install URL generation + JWT-signed
  install-token mint.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- github-integration
- auth
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.github-app-installations
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/github-app-config.md
  html: docs/encyclopedia/db/github-app-config.html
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

# `github_app_config` table

> **Companion HTML:** [github_app_config.html](github_app_config.html)

Singleton row holding the registered GitHub App's credentials. Created by the admin via the manifest flow (`POST /api/github-app/admin/manifest`). `private_key` is used to sign JWTs that exchange for install tokens; `webhook_secret` verifies GitHub deliveries.

## Source of truth

- Migration: [`019_github_app_tables.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | STRING(36) PK |
| `app_id` | STRING(50) NOT NULL — numeric GitHub App ID |
| `app_name / app_slug` | STRING(255) NOT NULL |
| `client_id / client_secret` | STRING(255) NOT NULL / TEXT NOT NULL |
| `private_key` | TEXT NOT NULL — PEM, used to sign install JWTs |
| `webhook_secret` | TEXT NOT NULL — HMAC of /webhook/github |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `PK only`

## RLS posture

Singleton; not tenant-scoped. Admin-only via app role check.

## Governing decisions

- [ADR-0016](../../decisions/adr-0016.md)

## Related

- [GitHub App API](../../api/github-app.md)
- [GitHub webhook](../../api/webhook-github.md)

[mig]: ../../../src/neura/db/migrations/versions/019_github_app_tables.py

