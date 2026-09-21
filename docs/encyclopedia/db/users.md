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
last_updated: '2026-09-21'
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
- date: '2026-09-21'
  author: admin-gates-role-header
  change_type: updated
  summary: Added the operator section on role authority — X-User-Role is no longer
    honoured, so users.role is the only grant; documents the list/grant/revoke SQL
    and the pre-deploy admin check.
  content_changed: true
  reviewers: []
  related_pr: null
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

## `role` is the only authority for admin access

**This column is the sole source of truth for every admin gate.** The Next.js
proxy forwards an `X-User-Role` header alongside the signed `X-User-Id`, but
only the id carries an HMAC (key: `API_AUTH_TOKEN`). `X-User-Role` is
therefore attacker-controlled for anyone holding that shared token, and the
backend ignores it: `neura.server.api_auth._populate_user_from_proxy` never
copies it onto `request.state.user`, and `neura.server.authz.require_admin` /
`is_admin` — which every router's `_require_admin` delegates to — read only
what the row says. Signing the header would not have helped: the signing key
*is* the shared token, so a caller who can sign a user id could sign any role.

Two consequences operators must know:

1. **Better Auth roles do not propagate.** Better Auth (the separate
   `neura-auth` service) is where the dashboard thinks roles live. An admin
   there whose Neura `users` row says `viewer` has no admin API access, and
   promoting someone in Better Auth changes nothing on this side.
2. **First login never mints an admin.** A row created by proxy first-login is
   always `viewer`, and reactivating a soft-deleted row carries the stored role
   over. Promotion is an explicit grant on the row — see below.

### Granting and revoking admin

No endpoint or script updates `role` on an existing row today.
`scripts/seed_users.py` only INSERTs (it skips emails that already exist;
`--reset` deletes and re-creates with the role hard-coded in `SEED_USERS`), and
`UserRepository.reactivate` deliberately preserves the stored value. Changing
someone's role is a deliberate SQL statement against the main app database
(`DATABASE_URL`):

```sql
-- Who are the admins?
SELECT id, email, name, is_active FROM users WHERE role = 'admin' ORDER BY email;

-- Grant.
UPDATE users SET role = 'admin', updated_at = NOW() WHERE email = 'person@abhirupghosh.com';

-- Revoke (back to the default non-privileged role).
UPDATE users SET role = 'agent', updated_at = NOW() WHERE email = 'person@abhirupghosh.com';
```

Both statements match on `email`, which is `UNIQUE NOT NULL` — verify the
affected row count is exactly 1. An inactive admin (`is_active = false`) is
treated as a non-admin, so deactivation revokes the privilege without a role
change.

### Pre-deploy check

Before shipping a release that tightens role handling, confirm the people who
need admin actually hold it in *this* database — otherwise they lose access at
deploy time:

```bash
psql "$DATABASE_URL" -c \
  "SELECT email, role, is_active FROM users WHERE role = 'admin' ORDER BY email;"
```

An empty result means nobody can reach `/api/admin/*`, the GitHub App admin
routes, `/api/telemetry/admin/purge`, `/api/proxy/admin/*`, or org-scope
automation creates. Grant with the `UPDATE` above before deploying, not after.

## Governing decisions

- [ADR-0004](../../decisions/adr-0004.md)

## Related

- [Me API](../../api/me.md)
- [Auth API](../../api/auth.md)
- [Better Auth ADR](../../decisions/0004-better-auth.md)

[mig]: ../../../src/neura/db/migrations/versions/004_users.py

