---
doc_id: api.github-user
title: "Act on GitHub as yourself: /api/github-user"
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-11-18'
last_updated: '2026-11-18'
last_reviewed_at: '2026-11-18'
review_due_at: '2027-02-16'
review_cadence: 90d
human_summary: 'Reference for /api/github-user. PR review screens approve, request changes, comment, reply, resolve, request reviewers, toggle draft, close/reopen and merge as the signed-in user through the Neura GitHub App user access token, so approvals count as the user''s real reviews.'
machine_summary: "FastAPI github_user_router (bearer + rate limit) and github_user_public_router in src/neura/server/api_github_user.py, prefix /api/github-user. GitHub App user-to-server tokens (ghu_ access, ghr_ refresh, PKCE S256, state + HttpOnly cookie, pending bind via signed-in /connect/complete). Tokens Fernet-encrypted with GITHUB_TOKEN_ENCRYPTION_KEY in user_github_tokens (migration 097); refresh serialized by SELECT FOR UPDATE; disconnect revokes the grant (DELETE /applications/{client_id}/grant) and deletes the row. Every write is audited in github_user_action_audit. Writes need a dashboard web session (shared proxy token + signed user), not a personal API token."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- github-integration
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.github-app
  - api.router
disclosure_group: reference
source_paths:
  md: docs/api/github-user.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-11-18'
  author: claude-code
  change_type: updated
  summary: Documented OUTBOUND_DRY_RUN simulated responses for PR actions.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-11-18'
  author: claude-code
  change_type: created
  summary: Authored with the GitHub user-action API and migration 097.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Act on GitHub as yourself: /api/github-user

PR review screens act on GitHub **as the signed-in Neura user**: approve, request
changes, comment, reply to and resolve review threads, request reviewers, convert
to draft or mark ready, close or reopen, and merge. Approvals are the user's real
reviews and count toward required approvals.

## Design

The token is a **GitHub App user access token** issued by the existing Neura GitHub
App, not a classic OAuth App token with `repo` scope:

- It can only do what both the App's installation permissions and the user's own
  access allow, and only on repositories where the App is installed. A classic
  `repo` token reaches every repository the user can see.
- It expires after 8 hours and comes with a rotating refresh token (6 months),
  when the App has "Expire user authorization tokens" on (the default).
- Actions show as the user on GitHub (with the App badge) and reuse the App
  permissions already granted: `pull_requests: write`, `contents: write`,
  `issues: write`, `metadata: read`.

Client credentials come from `github_app_config` (manifest flow, client secret
encrypted) and fall back to `GITHUB_APP_CLIENT_ID` / `GITHUB_APP_CLIENT_SECRET`.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/github-user` |
| Source | [`src/neura/server/api_github_user.py`][src] |
| Auth | bearer + signed proxy user; writes need a web session; `launch` / `callback` public |
| Audience | engineer |

## Routes

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/connection` | signed-in user | Status: `not_connected`, `active`, `reconnect_required` (never a token) |
| `DELETE` | `/connection` | signed-in user | Revoke the grant on GitHub, delete the stored tokens |
| `POST` | `/connect` | web session, verified, company email | Returns `launch_url` |
| `GET` | `/connect/launch?state=` | public | Sets the browser-binding cookie, redirects to GitHub |
| `GET` | `/connect/callback` | public | Exchanges the code (PKCE), parks an encrypted pending connection, lands on `/settings#github_user_pending=` |
| `POST` | `/connect/complete` | web session, verified | Binds the pending connection to the user who started it |
| `POST` | `/prs/{owner}/{repo}/{number}/merge` | web session | `merge_method` (`merge`/`squash`/`rebase`), required `expected_head_sha` |
| `POST` | `/prs/{owner}/{repo}/{number}/approve` | web session | Optional `body`, optional `expected_head_sha` (sent as `commit_id`) |
| `POST` | `/prs/{owner}/{repo}/{number}/request-changes` | web session | Required `body` |
| `POST` | `/prs/{owner}/{repo}/{number}/comments` | web session | Conversation comment |
| `POST` | `/prs/{owner}/{repo}/{number}/threads/{thread_id}/replies` | web session | Reply (GraphQL thread node id) |
| `POST` | `/prs/{owner}/{repo}/{number}/threads/{thread_id}/resolve` | web session | Resolve thread |
| `POST` | `/prs/{owner}/{repo}/{number}/threads/{thread_id}/unresolve` | web session | Unresolve thread |
| `POST` | `/prs/{owner}/{repo}/{number}/reviewers` | web session | `reviewers` and/or `team_reviewers` |
| `POST` | `/prs/{owner}/{repo}/{number}/draft` | web session | Convert to draft |
| `POST` | `/prs/{owner}/{repo}/{number}/ready-for-review` | web session | Mark ready for review |
| `POST` | `/prs/{owner}/{repo}/{number}/close` | web session | Close without merging |
| `POST` | `/prs/{owner}/{repo}/{number}/reopen` | web session | Reopen |

"Web session" means the dashboard proxy (shared bearer plus an `X-User-Id` signed with the
dedicated `PROXY_IDENTITY_SIGNING_KEY`).
A personal Neura API token can read the status and disconnect, but cannot act on
GitHub as its owner. Thread routes check that the thread belongs to the PR in the
path before writing.

## Dry run (`OUTBOUND_DRY_RUN`)

When `OUTBOUND_DRY_RUN` is true (preview environments), every PR action route
answers with a simulated success and `dry_run: true`, and **nothing reaches GitHub**:
no token refresh, no read, no write. The connection is still checked from the database
(409 `github_not_connected` / `github_reconnect_required` as usual), request bodies are
still validated, and the action is audited (`outcome: ok`, `detail.dry_run: true`) and
logged as `outbound.dry_run` with metadata only. Checks that need GitHub (head SHA
match, thread belongs to the PR, mergeability) are not performed. Every real response
carries `dry_run: false`. Connect (the OAuth code exchange) still runs. Disconnect and
switching GitHub accounts delete the local row but do not revoke the grant on GitHub,
because a preview database can be a production restore.

## Errors

Errors carry `detail: {code, message, ...}`.

| Status | `code` | Meaning |
|---|---|---|
| 409 | `github_not_connected` | No connection. Show the Connect banner. |
| 409 | `github_reconnect_required` | Refresh rejected or expired, App changed, or GitHub returned 401 twice. |
| 409 | `head_sha_mismatch` | Head moved since the user loaded the PR (`expected_head_sha`, `actual_head_sha`). |
| 409 | `not_mergeable`, `already_merged`, `pr_not_open` | Merge or state preconditions. |
| 403 | `github_forbidden` | GitHub refused (permission, branch protection, App not installed). |
| 403 | `web_session_required` | Called with a personal API token. |
| 403 | `dedicated_identity_key_required` | `PROXY_IDENTITY_SIGNING_KEY` is unset or equals `API_AUTH_TOKEN`. |
| 404 | `github_not_found`, `thread_not_found` | Not visible to the user through the App, or thread not on this PR. |
| 422 | `github_validation` | GitHub rejected the input (for example approving your own PR). |
| 429 | `github_rate_limited` | User rate limit. |
| 502 | `github_unavailable`, `github_unreachable` | GitHub upstream failure. |
| 503 | `app_not_configured`, `unavailable` | App credentials or storage missing. |

## Threat model

- **Login CSRF / account binding:** `state` is 32 random bytes, single use,
  10 minute TTL, and bound to the starting browser by an HttpOnly, Secure,
  SameSite=Lax cookie on the API host. The callback never writes a credential:
  it parks an encrypted pending connection, and only the signed-in user who
  started the flow can bind it (`/connect/complete`), so a forwarded launch link
  cannot attach a victim's GitHub account to an attacker's Neura account.
- **Code interception:** PKCE S256.
- **Open redirect:** the redirect URI and the post-callback landing page are fixed
  server-side (`IDENTITY_OAUTH_PUBLIC_BASE`, `FRONTEND_PUBLIC_URL`); callback errors
  map to fixed codes and never echo query values.
- **Token handling:** access and refresh tokens are Fernet-encrypted at rest and in
  Redis, decrypted only for the GitHub call, never returned, never logged; error
  messages carry GitHub's short `message` field only.
- **Scope minimization:** a GitHub App user token is limited to App permissions,
  App-installed repositories and the user's access. Neura stores no `repo` scope.
- **Races:** merge passes `sha` to GitHub and pre-checks the head; approve and
  request-changes refuse a moved head when `expected_head_sha` is sent.
- **Revocation:** disconnect deletes the grant on GitHub (best effort) and the local
  row, and wins over a connect that lands while it runs: once it answers, Neura
  holds no token for the user. A row stored meanwhile is deleted too (for the same
  GitHub account it is already dead, since GitHub's grant revoke kills every token
  of that App and user; for another account its grant is revoked as well). It first
  records a per-user cutoff in Redis (Redis `TIME`, never lowered; if that write
  fails the disconnect answers 503 before revoking or deleting anything). A pending
  connection whose flow started before the cutoff (`minted_at`, stamped at
  `POST /connect` on the same clock) is refused at `/connect/complete`. That covers
  one parked after a 5xx and auto-finished on a later reload, and one whose store
  lands after a whole disconnect ran (the cutoff is read again after the store and
  the row removed; if that re-read fails, the store is undone too and the
  request answers 503 with the handle kept for a retry). Only the refused token is
  revoked (`DELETE /applications/{client_id}/token`), never its grant, so a fresh
  connection of the same GitHub account survives. A flow also never overwrites a
  connection stored after it started. The whole grant is revoked only by a
  user-initiated disconnect, and by an account switch (for the account being
  replaced, after the new one is saved). An admin purge deletes
  `user_github_tokens` rows.
- **Connection marker:** every connect restarts `created_at` (shown as
  `connected_at`); a token refresh keeps it. Settings uses it to tell a lost
  response of this attempt from a connection made elsewhere.

## Owner setup

On the GitHub App settings page (not changed by code):

1. Add the callback URL `https://api.neura.abhirupghosh.com/api/github-user/connect/callback`
   (GitHub Apps accept up to 10).
2. Keep "Expire user authorization tokens" on.
3. Leave "Request user authorization (OAuth) during installation" **off**: when it
   is on, GitHub ignores the Setup URL, which the install callback
   (`/api/github-app/install/callback`) depends on.
4. Make sure the App's client secret is available: the manifest-registered row in
   `github_app_config`, or `GITHUB_APP_CLIENT_ID` + `GITHUB_APP_CLIENT_SECRET` in
   Infisical (prod).
5. `GITHUB_TOKEN_ENCRYPTION_KEY` must be set (it already protects the App secrets).
6. `PROXY_IDENTITY_SIGNING_KEY` must be set on the backend and the dashboard proxy, to a
   value different from `API_AUTH_TOKEN`. Without it the act-as-user routes answer 403
   `dedicated_identity_key_required`, because a shared-bearer-signed `X-User-Id` could be
   minted by any holder of `API_AUTH_TOKEN` (MCP clients included).

## Backing tables

- `user_github_tokens`: one row per user, ciphertext only.
- `github_user_action_audit`: one row per attempted action (success or failure),
  metadata only (no tokens, no comment bodies).

[src]: ../../src/neura/server/api_github_user.py
