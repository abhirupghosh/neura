# Adversarial review — fix/admin-gates-unsigned-role-header

- Date: 2026-09-21
- Status: **passed** (both reviewers ran to completion; every blocker and
  major is fixed on the branch)
- Reviewers: **Codex CLI** (`codex exec`, `--sandbox read-only`, cold read)
  and an independent **Claude subagent** (fresh context, cold read). The
  implementing session did not self-review; a third session resolved.
- Scope: 4 commits vs `origin/main` at review time (HEAD `506ae651`) —
  `src/neura/server/{api_auth,authz,api_admin_orchestration,api_admin_purge,api_automations,api_github_app,api_telemetry,dependencies}.py`,
  `tests/test_{api_auth,server_authz,admin_gate_role_header}.py`,
  `docs/encyclopedia/db/users.{md,html}`. No migration, no frontend, no SQL
  in the diff.
- Codex run caveat: the first attempt failed outright — its bubblewrap
  sandbox could not create user namespaces (`bwrap: loopback: Failed
  RTM_NEWADDR`), so every shell call died before `git` ran. The successful
  run was fed the diff (1253 lines / 51 KB) on stdin with "you cannot run
  shell". **Codex therefore saw the diff and not the surrounding
  code**, and said so on several items. The Claude reviewer had the full
  tree and wrote executable repros to `/tmp`.

## What the branch claimed, and what was actually true

The branch's premise: the dashboard proxy path set `request.state.user.role`
from the **unsigned** `X-User-Role` header (only `X-User-Id` is HMAC-signed,
keyed by the shared `API_AUTH_TOKEN`), so a holder of that token could pass
every admin gate. The fix made `users.role` the only authority.

Both reviewers independently found the same gap: the branch fixed *what a
caller may do* without fixing *who the caller is*. Two unsigned/over-broad
inputs still chose the identity — the email header, and an HMAC key that is
the shared bearer token itself — so a shared-token holder still reached admin
by a different route. Under this repo's security-finding policy those are not
dismissible ("an attacker could do that another way" is never a reason);
neither reviewer could establish "not reachable" or "already prevented", and
the resolver could not either. All three are fixed.

One escalation neither reviewer had the context for turned up during
resolution: `auth-server/src/auth.ts` gates sign-up on the `@abhirupghosh.com`
**suffix only**, with no address verification, so the email-match path was
reachable with *no* shared token at all — register an address a legacy admin
row already claims but Better Auth has not yet seen, and the row (with its
`role = 'admin'`) became yours.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | Unsigned `X-User-Email` selects which stored row the request becomes; an admin row brings its role | BLOCKER | BLOCKER | CONFIRMED (repro passed on branch) | **Fixed** — `_drop_admin_on_unverified_email_link` serves an email-matched admin row as `viewer`, in memory, never writing the column. Link still resolves (legacy-id linking is why the branch exists); the privilege does not |
| 2 | `reactivate()` on the email path restores a locally deactivated row — and its admin role — from `X-User-Is-Active` | MAJOR | BLOCKER | CONFIRMED (repro passed on branch) | **Fixed** — sign-in no longer writes to an existing row at all. `UserRepository.reactivate` had no other caller and is deleted; reinstating is an operator `UPDATE` |
| 3 | The identity HMAC key *is* `API_AUTH_TOKEN`, so any shared-token holder can sign a stored admin's id | BLOCKER | MAJOR | CONFIRMED | **Fixed (opt-in)** — `PROXY_IDENTITY_SIGNING_KEY` keys the signature on backend and proxy. Unset → old behaviour plus a once-per-process warning. **Requires the deploy step below to take effect** |
| 4 | `scripts/phase3_official_e2e.py` grants itself admin via `X-User-Role`; every admin step now 403s | — | MAJOR | CONFIRMED (repro passed on branch) | **Fixed** — header dropped, `NEURA_PHASE3_E2E_USER_ID`/`_USER_EMAIL` documented as the pre-granted admin identity, signing follows the dedicated key |
| 5 | Rows whose `role='admin'` was written by the old header-driven path stay admin, and the new checks trust that column | MAJOR | — | CONFIRMED (not verifiable here — no prod access) | **Fixed as process** — the pre-deploy section now reconciles admins against a roster held *outside* `users` rather than only inventorying them |
| 6 | `reactivate(role=existing.role)` round-trips the role through a stale read; a concurrent demotion is silently restored | MINOR | — | CONFIRMED | **Fixed** — resolved by finding 2's removal; nothing round-trips the column any more |
| 7 | Four comments cite `api_telemetry._is_org_admin`, a symbol that does not exist | — | MINOR | CONFIRMED (`grep -rn '_is_org_admin' src tests` → only the four self-references) | **Fixed** — all four now point at `api_telemetry._require_admin`, which really does gate `POST /api/telemetry/admin/purge` |
| 8 | Revoke recipe writes `role = 'agent'` and calls it "the default non-privileged role" | — | MINOR | CONFIRMED (`agent` pairs with `agent_slot`; `viewer` is what the code writes) | **Fixed** — recipe and prose use `viewer`, with the distinction spelled out |
| 9 | `api_telemetry._is_org_admin` might be a missed admin gate | UNCONFIRMED | — | **REJECTED** | Already prevented: `api_telemetry.py:66` imports `require_admin` from `neura.server.authz` and the local `_require_admin` (line 669) is a thin delegate. The symbol Codex worried about does not exist (see 7) |

## Fixes made

`e5f75776` — `fix(auth): derive the proxy caller's identity only from the signed id`
(findings 1, 2, 3, 6)

- `_drop_admin_on_unverified_email_link` in `src/neura/server/api_auth.py`:
  an email-matched row whose id differs from the signed id is adopted with
  `role` reduced to `viewer` for that request, logging
  `api.admin_dropped_for_unverified_email_link` with both id prefixes. The
  stored column is untouched, so this demotes a request, never a person.
- The email branch no longer reactivates, on the ordinary path or the
  first-login race path. `UserRepository.reactivate` is deleted with a
  comment at its former site recording why.
- `PROXY_IDENTITY_SIGNING_KEY` added to `neura.config.Settings`, consumed by
  `_get_identity_signing_key()` and by `signUserId()` in
  `frontend/src/app/api/proxy/[...path]/route.ts`; documented in
  `.env.example`. `_warn_once_if_signing_key_is_shared_bearer_token` fires
  once per process while the fallback is in use.
- Stale `api_telemetry._is_org_admin` references corrected (finding 7).

Regression tests — each fails if its fix is reverted:

- `tests/test_api_auth.py::TestPopulateUserFromProxy` —
  `test_unsigned_email_header_cannot_adopt_an_admin_row`,
  `test_email_link_keeps_admin_when_the_signed_id_matches`,
  `test_deactivated_admin_is_not_restored_by_proxy_headers`,
  `test_soft_deleted_user_is_not_reactivated_by_proxy_headers` (asserts the
  repo saw two reads and no write of any kind),
  `test_email_match_still_adopts_a_non_admin_row` (the legacy linking this
  branch depends on is unchanged).
- `tests/test_api_auth.py::TestIdentitySigningKey` — the dedicated key
  verifies, the shared bearer stops verifying, and the unset case falls back.
- `tests/test_admin_gate_role_header.py` —
  `test_signed_unused_id_plus_admin_email_cannot_reach_an_admin_route` drives
  a real admin route (`POST /api/admin/purge/preview`) through the real
  `api_auth_dependency` with a genuine signature, and
  `test_signed_id_of_a_stored_admin_is_still_that_admin` pins the trust
  boundary the branch does *not* move.

`4d5b63d7` — `fix(e2e): stop the phase 3 harness granting itself admin by header`
(finding 4). Header dropped, admin prerequisite documented in the module
docstring and `docs/reference/scripts.md`, signing switched to the dedicated
key, `tests/test_phase3_official_e2e.py` updated to assert both.

`ced8e81e` — `docs(users): correct the revoke role and add the admin reconciliation step`
(findings 5, 8). Also documents that sign-in never writes `role` or
`is_active`, what an email-matched admin row now gets, and how to rotate
`PROXY_IDENTITY_SIGNING_KEY`.

## Rejected findings

- **Codex, unconfirmed: `api_telemetry._is_org_admin` may be a missed gate.**
  Rejected as *already prevented here*. `src/neura/server/api_telemetry.py:66`
  imports `require_admin` from `neura.server.authz`; the module-local
  `_require_admin` at line 669 delegates to it and is the only gate on
  `POST /api/telemetry/admin/purge`. The named symbol does not exist anywhere
  in the repo — that is finding 7, a comment bug, not a gate bug. Codex's own
  runner had already cleared this.

Nothing else was rejected. In particular, findings 1 and 3 were **not**
dismissed on the "the shared token already implies full trust" reasoning that
would have been available: the policy forbids it, and the token's holder set
(every external agent wired to `/mcp/design-system`, `/mcp/pr-evidence`,
`/mcp/agent-memory`) is wide enough that the reasoning would have been wrong
as well as disallowed.

## Reviewers' suggested fixes not taken, and why

- *"Drop the email fallback entirely"* (Opus 1a). Not taken: the branch's
  legacy-id linking depends on it, and `users.email` is `UNIQUE`, so falling
  through to the INSERT would raise rather than sign anyone in. Reducing the
  privilege instead keeps every legitimate caller working.
- *"HMAC the email the same way the id is signed"* (Opus 1b). Not taken: it
  buys nothing under the stated threat model, because the signing key is the
  same shared token — a caller who can sign an id can sign an email. Finding
  3's key split is the version of this that actually changes the answer.
- *"Refuse adoption when the signed id does not match the matched row"*
  (Codex 2). Not taken as a hard refusal: it would 403 **every request**, not
  just admin ones, for any admin whose Better Auth id differs from their
  legacy `users.id` — a likely production state that cannot be checked from
  here. Demoting the request is fail-closed for privilege without a blind
  lockout, and the deploy notes tell the operator how to find and link those
  rows.

## Residual risks

1. **Finding 3 is opt-in.** Until `PROXY_IDENTITY_SIGNING_KEY` is set on both
   services, any holder of `API_AUTH_TOKEN` can still sign a stored admin's
   id and be that admin. `test_signed_id_of_a_stored_admin_is_still_that_admin`
   encodes this deliberately. The seeded admin UUID is public (migration
   `005_seed_users`, `CLAUDE.md`), so this is not a guessing game.
2. **Whoever holds the identity-signing key can be any user.** That is the
   design, not a bug — but it means the new key must be treated as a
   credential of the same class as a session secret, not as a config knob.
3. **Email-keyed adoption still binds a request to someone else's row.** The
   fix removes the *privilege*, not the binding: with sign-up unverified
   (`auth-server/src/auth.ts` checks the suffix only), registering an
   unclaimed `@abhirupghosh.com` address that a legacy row holds still reaches
   that row's data as a viewer. This is pre-existing and outside the diff
   both reviewers saw; it is the first follow-up below and deserves its own
   ticket.
4. **An admin whose Better Auth id differs from `users.id` silently loses
   admin** on deploy (they keep the dashboard). The warning log and the
   pre-deploy check are the detection; there is no user-visible message.
5. **Admin rows minted by the old header path stay admin** until the
   reconciliation step runs. The code cannot distinguish them; only a roster
   held outside `users` can.

## Follow-ups

- Verify email ownership at sign-up (`auth-server/src/auth.ts`) — enable
  `requireEmailVerification` or restrict to magic-link — and/or replace
  email-keyed adoption with an explicit `better_auth_id` link column, so
  identity is never inferred from an unverified address. Covers residual 3.
- Add a frontend test asserting `signUserId` prefers
  `PROXY_IDENTITY_SIGNING_KEY`; backend and the phase-3 script are covered,
  the proxy is not.
- Give role and `is_active` changes an operator surface (admin endpoint or a
  `scripts/` entry) instead of raw SQL, now that `reactivate` is gone and
  every change is a hand-written `UPDATE`.
- Consider failing closed at startup when `API_AUTH_TOKEN` is set and
  `PROXY_IDENTITY_SIGNING_KEY` is not, once the key is deployed everywhere —
  the current warning is easy to miss.

## Gates

- `uv run ruff check src tests` — clean.
- `uv run ruff format --check src tests` — clean (798 files).
- `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` — 4170 passed,
  316 skipped, 6 failed; all 6 in `tests/test_gitnexus_integration.py`
  (environmental, the GitNexus index/CLI is unavailable in this worktree).
- `cd frontend && bun run test "src/app/(dashboard)/transcripts" src/lib` —
  30 files, 306 tests, all passing. `bun run test src/app/api/proxy` — 26
  passing. `bunx eslint 'src/app/api/proxy/[...path]/route.ts'` — clean.
  `bunx tsc --noEmit` — 20 errors, all the known pre-existing TS2352s in the
  transcripts test files.

## DEPLOY NOTES

Run steps 1–3 **before** merging/deploying; they cannot be done after without
a window where the wrong people hold admin or the right people cannot sign in.

1. **Reconcile the admin list.** `psql "$DATABASE_URL" -c "SELECT email, role,
   is_active, id, created_at FROM users WHERE role = 'admin' ORDER BY
   email;"`. Compare against an approved roster held *outside* this table —
   before this branch, a first login carrying `X-User-Role: admin` minted an
   admin row, so the column is not evidence of a grant. Revoke the rest with
   `UPDATE users SET role = 'viewer', updated_at = NOW() WHERE email = …`.
   An empty result means nobody can reach `/api/admin/*`, the GitHub App
   admin routes, `/api/telemetry/admin/purge`, `/api/proxy/admin/*`, or
   org-scope automation creates.
2. **Check each remaining admin's `users.id` is their Better Auth user id.**
   If it is not, they reach their row through the email link and are served
   as `viewer` — dashboard fine, admin silently gone. Fix by re-pointing
   `users.id` at the Better Auth id, or by granting admin on the row that
   already matches it. Watch for
   `api.admin_dropped_for_unverified_email_link` in the logs after deploy.
3. **Expect deactivated users to stay deactivated.** Sign-in no longer
   reactivates a soft-deleted row. Anyone who was relying on "sign in again
   to come back" needs `UPDATE users SET is_active = TRUE, updated_at =
   NOW() WHERE email = …`.

Then, to actually close finding 3 (the branch is deployable without this, but
the shared token remains an admin credential until it is done):

4. **Set `PROXY_IDENTITY_SIGNING_KEY` to a fresh random value on the backend
   *and* the dashboard proxy, in the same change.** Both read that variable
   name. A value set on only one side fails every signature and signs the
   whole dashboard out — deploy them together, and rotate them together.
   `infisical secrets set --env=prod PROXY_IDENTITY_SIGNING_KEY=…` (prod
   only; dev/staging import from it). Until it is set, the backend logs
   `api.identity_signing_key_is_shared_bearer_token` once per process.
5. **If the Phase 3 live E2E is run**, provision its admin identity once and
   export `NEURA_PHASE3_E2E_USER_ID` / `NEURA_PHASE3_E2E_USER_EMAIL` for it
   (SQL in the `scripts/phase3_official_e2e.py` module docstring). Export
   `PROXY_IDENTITY_SIGNING_KEY` to the harness too once step 4 is done.

No migration, no schema change, no backfill. Rollback is a plain revert: the
three commits touch no persisted state, and `PROXY_IDENTITY_SIGNING_KEY`
becomes inert the moment the backend no longer reads it — unset it on the
proxy in the same rollback so the two stay in step.
