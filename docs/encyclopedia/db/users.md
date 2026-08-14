---
doc_id: encyclopedia.db.users
title: '`users` Table'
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
human_summary: Authoritative users table — id, email, name, bcrypt password_hash,
  optional legacy api_token + agent_slot, role, is_active.
machine_summary: Migration 004 creates the users table. Holds email + bcrypt password_hash
  + legacy api_token column (new tokens live in user_api_tokens); role enum
  (admin/agent/member); agent_slot for default-bound agent identity.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- database
- auth
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0004-better-auth-and-per-user-tokens
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.auth
  - api.me
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/db/users.md
  html: docs/encyclopedia/db/users.html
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

# `users` table

> **Companion HTML:** [users.html](users.html)

Authoritative user records. One row per human or agent identity. Holds Better Auth password material, the rotating per-user API token (stored as a SHA-256 fingerprint when minted via `/api/me/api-token`), and the role enum that gates admin endpoints. `agent_slot` distinguishes ambient agent identities from human users.

## Source of truth

- Migration: [`004_users.py`][mig]
- ORM model: not yet a SQLAlchemy class (raw SQL access only).

## Key columns

| Column | Notes |
|---|---|
| `id` | STRING(36) PK |
| `email` | STRING(255) UNIQUE NOT NULL |
| `name` | STRING(255) NOT NULL |
| `password_hash` | STRING(255) NOT NULL — bcrypt hash |
| `api_token` | STRING(255) UNIQUE NULLABLE — **legacy**. New tokens live in [`user_api_tokens`](user-api-tokens.md). Auth fallback only when the hash is unknown; a revoked hash is a hard deny. |
| `role` | STRING(20) NOT NULL DEFAULT 'agent' (admin | agent | member) |
| `agent_slot` | STRING(100) NULLABLE |
| `is_active` | BOOLEAN NOT NULL DEFAULT TRUE |
| `created_at / updated_at` | DateTime NOT NULL — updated_at via trigger |

## Foreign keys

- (none)

## Indexes

- `idx_users_email`
- `idx_users_api_token`
- `idx_users_agent_slot`

## RLS posture

Not tenant-scoped. RLS off; admin endpoints are role-gated in app code.

## Governing decisions

- [ADR-0004](../../decisions/adr-0004.md)

## Related

- [Me API](../../api/me.md)
- [Auth API](../../api/auth.md)
- [Better Auth ADR](../../decisions/0004-better-auth.md)

[mig]: ../../../src/neura/db/migrations/versions/004_users.py

