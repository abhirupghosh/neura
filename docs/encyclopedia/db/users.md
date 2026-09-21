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
    honoured, so users.role is the only grant; documents the list/grant/revoke SQL,
    the pre-deploy admin check and reconciliation, that sign-in never writes role
    or is_active, and PROXY_IDENTITY_SIGNING_KEY.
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
what the row says. Signing the header would not have helped while the signing
key *is* the shared token: a caller who can sign a user id could sign any role.

Four consequences operators must know:

1. **Better Auth roles do not propagate.** Better Auth (the separate
   `neura-auth` service) is where the dashboard thinks roles live. An admin
   there whose Neura `users` row says `viewer` has no admin API access, and
   promoting someone in Better Auth changes nothing on this side.
2. **First login never mints an admin.** A row created by proxy first-login is
   always `viewer`. Promotion is an explicit grant on the row — see below.
3. **Sign-in never writes to an existing row, and an email-matched link is
   never privileged.** When the signed `X-User-Id` is absent from `users`, the
   population step may still adopt a row matching the forwarded email — the
   legacy-id link — but it adopts it *as stored*: no role write, no
   `is_active` write. Because the email header carries no signature, an
   `admin` row matched that way is served as `viewer` for that request (in
   memory; the column is untouched). Linking a Better Auth id to a legacy
   admin row is an operator `UPDATE`, not a side effect of signing in.
4. **`is_active` is local state.** Deactivation here is not overridden by
   `X-User-Is-Active: true` from the proxy, and nothing in the request path
   sets it back to `TRUE`. Reinstating a user is the `UPDATE` below.

### The signed id still *is* the identity

Reading role from this column settles what a caller may do once the backend
knows who they are; it does not settle who they are. That comes from
`X-User-Id` plus its HMAC — and while the HMAC key is `API_AUTH_TOKEN`, every
holder of that shared bearer (the dashboard proxy, but also each external
agent wired to the hosted MCP servers, which authenticate with the same token)
can sign a stored admin's id and be that admin.

`PROXY_IDENTITY_SIGNING_KEY` separates the two capabilities. Set it to a fresh
random value on **both** the backend and the dashboard proxy — they read the
same variable name — and the shared bearer stops being an identity-minting
key. Leaving it unset keeps the old behaviour; the backend logs
`api.identity_signing_key_is_shared_bearer_token` once per process while that
is the case. Rotate the two together: a value set on only one side fails every
signature and signs the dashboard out.

### Granting and revoking admin

No endpoint or script updates `role` or `is_active` on an existing row today.
`scripts/seed_users.py` only INSERTs (it skips emails that already exist;
`--reset` deletes and re-creates with the role hard-coded in `SEED_USERS`).
Changing someone's role is a deliberate SQL statement against the main app
database (`DATABASE_URL`):

```sql
-- Who are the admins?
SELECT id, email, name, is_active FROM users WHERE role = 'admin' ORDER BY email;

-- Grant.
UPDATE users SET role = 'admin', updated_at = NOW() WHERE email = 'person@abhirupghosh.com';

-- Revoke (back to the default non-privileged role).
UPDATE users SET role = 'viewer', updated_at = NOW() WHERE email = 'person@abhirupghosh.com';

-- Reinstate a deactivated user (sign-in no longer does this).
UPDATE users SET is_active = TRUE, updated_at = NOW() WHERE email = 'person@abhirupghosh.com';
```

`viewer`, not `agent`: `agent` is the agent-service identity that pairs with
`agent_slot` (migration `005_seed_users` creates `agent@abhirupghosh.com` that way),
while `viewer` is the default the code writes for a human first login and for
the no-database fallback. Every statement matches on `email`, which is
`UNIQUE NOT NULL` — verify the affected row count is exactly 1. An inactive
admin (`is_active = false`) is treated as a non-admin, so deactivation revokes
the privilege without a role change.

### Pre-deploy check

Before shipping a release that tightens role handling, confirm the people who
need admin actually hold it in *this* database — otherwise they lose access at
deploy time:

```bash
psql "$DATABASE_URL" -c \
  "SELECT email, role, is_active, id, created_at FROM users WHERE role = 'admin' ORDER BY email;"
```

An empty result means nobody can reach `/api/admin/*`, the GitHub App admin
routes, `/api/telemetry/admin/purge`, `/api/proxy/admin/*`, org-scope
automation creates, or the cross-user telemetry read scopes
(`/api/telemetry/*?scope=org` and `scope=user` for somebody else's id, plus
`can_read_org` on `/api/telemetry/capabilities`). Grant with the `UPDATE`
above before deploying, not after.

Two further checks belong to the same pass, because the code now treats this
column as authority and will faithfully honour whatever is in it:

- **Reconcile the list against an approved roster held outside this table.**
  Before the role header was ignored, a first login carrying
  `X-User-Role: admin` minted an admin row, so a present-day `role = 'admin'`
  is not by itself evidence of a deliberate grant. Compare each row against
  who is supposed to be an admin (an HR/ops list, not a query over `users`)
  and revoke the rest with the `UPDATE` above. `created_at` and `id` shape
  help: a row whose `id` looks like a Better Auth identifier and whose
  `created_at` matches a sign-in rather than a migration was created by the
  proxy path.
- **Check each remaining admin's `id` is the one their dashboard session
  presents.** An admin whose Better Auth id differs from `users.id` reaches
  their row through the email link, which is served as `viewer` — they keep
  the dashboard but silently lose admin (the backend logs
  `api.admin_dropped_for_unverified_email_link` with both id prefixes). That
  demotion is uniform: it costs them the org-scope telemetry reads too, since
  `api_telemetry._is_org_admin` reads the same in-memory role rather than
  re-reading the stored one. Fix it by re-pointing `users.id` at the Better
  Auth id, or by granting admin on the row that already matches it.

## Governing decisions

- [ADR-0004](../../decisions/adr-0004.md)

## Related

- [Me API](../../api/me.md)
- [Auth API](../../api/auth.md)
- [Better Auth ADR](../../decisions/0004-better-auth.md)

[mig]: ../../../src/neura/db/migrations/versions/004_users.py

