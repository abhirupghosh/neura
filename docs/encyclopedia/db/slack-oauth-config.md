---
doc_id: encyclopedia.db.slack-oauth-config
title: '`slack_oauth_config` Table'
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
human_summary: Singleton table — admin-set Slack OAuth client credentials (client_id,
  client_secret, default_scopes).
machine_summary: Migration 010; singleton holding admin Slack OAuth client config;
  read by /api/slack/oauth/authorize URL build.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- slack-integration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - encyclopedia.db.user-slack-tokens
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/slack-oauth-config.md
  html: docs/encyclopedia/db/slack-oauth-config.html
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

# `slack_oauth_config` table

> **Companion HTML:** [slack_oauth_config.html](slack_oauth_config.html)

Singleton row with the Slack OAuth client credentials. Configured via `/api/slack/admin/config` (admin only).

## Source of truth

- Migration: [`010_slack_oauth_config.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | STRING(36) PK |
| `client_id / client_secret` | STRING(255) / TEXT NOT NULL |
| `default_scopes` | TEXT NOT NULL |
| `created_at / updated_at` | DateTime NOT NULL |

## Foreign keys

- (none)

## Indexes

- `PK only`

## RLS posture

Singleton; admin-only.

## Governing decisions

- (none recorded yet)

## Related

- [Slack OAuth API](../../api/slack-oauth.md)

[mig]: ../../../src/neura/db/migrations/versions/010_slack_oauth_config.py

