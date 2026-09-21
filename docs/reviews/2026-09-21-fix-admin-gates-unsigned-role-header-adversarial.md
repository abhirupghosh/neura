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

---

## Rebase onto main (post-#379/#380) — 2026-09-21

`origin/main` moved after the review above: **#379** (telemetry "analytics
honesty"), **#380** (reader robustness) and **#382** landed. Rebasing surfaced
a semantic interaction that neither reviewer could have seen, because the code
it conflicts with did not exist at review time.

### The rebase itself

`git merge-tree origin/main HEAD` predicted conflicts in
`src/neura/server/api_auth.py` and `tests/test_api_auth.py`. `git rebase
origin/main` produced **none**: the branch's first commit (`740c842a`, "never
persist a role from the unsigned X-User-Role header") had already landed on
main as `e04a4120` via #379, so git dropped it as already-applied
(`warning: skipped previously applied commit 740c842a`) and the remaining six
commits replayed cleanly. The predicted conflict *was* that duplicate — both
sides rewrote the same regions, and once one side is recognised as the same
patch there is nothing left to reconcile.

Verified rather than assumed, since a clean rebase can still lose work:

- `api_auth.py` and `test_api_auth.py` at the new HEAD are **byte-identical**
  to their pre-rebase versions — the end state is this branch's design.
- The only commit main added to `api_auth.py` / `test_api_auth.py` /
  `user_repo.py` / `dependencies.py` since the old merge base is the duplicate
  itself, so nothing of main's was dropped.
- The five test functions present in main's `test_api_auth.py` and absent from
  ours are all deliberate deletions by later commits on this branch:
  `test_proxy_role_overrides_existing_user_by_{id,email}` (the header override
  this branch removes) and `test_reactivates_soft_deleted_user_by_email` /
  `test_creates_user_when_reactivation_row_disappears` /
  `test_reactivation_never_persists_a_role_from_the_header` (they test
  `UserRepository.reactivate`, which this branch deletes).
- `api_telemetry.py` picked up all of main's new code; the branch's only edit
  there (`_require_admin` delegating to `authz.require_admin`) replayed on top.

### The interaction: `_is_org_admin` silently undid the fix

#379 added `_is_org_admin`, `_resolve_read_scope` and
`GET /api/telemetry/capabilities` to `src/neura/server/api_telemetry.py`.
`_is_org_admin` resolved the role by **re-reading `users.role` from the DB**:

```python
row = await repo.get_by_id(_user_id(request))
is_admin = row is not None and row.is_active is not False and row.role == "admin"
```

That was correct *against main*, and its docstring said so at length: the
unsigned `X-User-Role` header could overwrite `request.state.user.role`, so a
DB re-read keyed by the signed id was the only trustworthy answer.

Against **this branch** it inverts into a bypass. Two facts collide:

1. `_populate_user_from_proxy` adopts a `users` row by the *unsigned*
   `X-User-Email` whenever the signed `X-User-Id` is absent from `users`, and
   `_drop_admin_on_unverified_email_link` demotes such a row to `viewer`
   **in memory**. The stored row is deliberately never written to.
2. `_is_org_admin` then looked that same row up **by id** and read its
   *stored* role — `admin` — throwing the demotion away.

So an attacker who signs an unused id (any `API_AUTH_TOKEN` holder can, until
`PROXY_IDENTITY_SIGNING_KEY` is deployed — finding 3 above) and sends an
admin's `X-User-Email` was served as a viewer by every `_require_admin` route
this branch hardened, and then handed `scope=org` and every other user's
telemetry by the one gate that re-read the DB. `/capabilities` would have
reported `can_read_org: true` to the same caller. The narrower the fix got in
`api_auth`, the wider this hole opened — the demotion only exists in memory, so
any consumer that goes back to the database defeats it by construction.

### The fix

`_is_org_admin` now delegates to `neura.server.authz.is_admin` on
`request.state.user`, the same helper every other admin gate in the app uses:

```python
async def _is_org_admin(request: Request) -> bool:
    return is_admin(getattr(request.state, "user", None))
```

The DB re-read is **dropped entirely**, not kept as an `AND` — with the header
no longer authority, `request.state.user.role` *is* the stored role, minus the
in-memory reductions (`is_active: false`, the unverified-email demotion) that
are the whole point. An `AND` would have been sound but would have left a
second authority in the codebase for the next change to diverge from, plus an
OLTP round-trip per request.

Consequences, all deliberate:

- **Fails closed the same way**, on a smaller surface: no user on the request
  (or an inactive one) → not admin. The old `user_repo`-missing / DB-error
  branches are gone because there is no lookup left to fail.
- **The per-request memo and the batch prime are deleted.** They existed to
  collapse ten identical `users` reads in a `MAX_BATCH_QUERIES` batch; the
  answer is now a field read, so `post_telemetry_agg_batch` issues **zero**
  role lookups. The prime line ahead of the `asyncio.gather` went with them.
- **`/capabilities` and the batch dispatchers need no separate change** —
  both already route through `_is_org_admin`, so they inherit the fix and
  cannot disagree with `_resolve_read_scope`. This was checked, not assumed.

### Wider audit

A fresh-context subagent swept `src/neura/` for any other authorization
decision that re-derives identity or role from headers, or from a DB lookup
keyed by anything other than the verified `request.state.user`. **No other
instance.** Cleared, with reasons:

- Every admin gate (`api_admin_purge`, `api_github_app`,
  `api_admin_orchestration`, `api_automations`, `dependencies`) already goes
  through `neura.server.authz` on `request.state.user`.
- The only `x-user-*` header reads in `src/neura/` are inside `api_auth.py`
  itself — signed id, reduce-only `is-active`, log-only role, and the
  email/name used for identity adoption. No router or MCP path reads them.
- `get_by_id` / `get_by_email` calls elsewhere are not authorization: `api_me`
  (own row, reads `api_token` only), `api_agent_orchestrator` (display names),
  `api_projects_members` (resolves the *target*; the caller's authority comes
  from `require_project_role_for_request` first), `admin_purge_repo` (password
  re-confirmation, *after* `_require_admin`), `auth_routes` (credential-backed
  legacy login), `slack/chat_harness` (attribution), `mcp_auth`
  (`get_by_api_token` — the row *is* the token holder).
- #379/#380's other files (`telemetry_agg_repo`, `telemetry_parallelism_repo`,
  `telemetry_repo`, `schemas/telemetry_agg`, `telemetry/branching`,
  `derivation/event`) contain no role logic at all.

### Tests

Route-level, through the **real** `api_auth_dependency` → `_populate_user_from_proxy`
path — a stub on `request.state.user` cannot express this bug, because the bug
is that something bypassed that population step. In
`tests/test_admin_gate_role_header.py`:

- `test_capabilities_denies_org_read_to_an_unverified_email_link` — signed
  unused id + an admin's `X-User-Email` → `is_admin: false`,
  `can_read_org: false`, and the users repo is touched exactly twice
  (`get_by_id`, `get_by_email_any_status`) — the scope gate adds no lookup.
- `test_scope_org_rejects_an_unverified_email_link` — the same caller on
  `GET /api/telemetry/agg/sessions?scope=org` → **403**, repo never queried.
- `test_capabilities_allows_a_genuine_stored_admin` /
  `test_scope_org_allows_a_genuine_stored_admin` — signed id **==**
  `users.id` of an admin row → 200, `can_read_org: true`, and the repo is
  called with `user_id=None`, proving the org read really does widen and the
  403 above denies something real.
- `test_spoofed_role_header_cannot_buy_an_org_read` — the original bug
  restated at the scope gate: stored viewer + `X-User-Role: admin` → 403.

`tests/test_api_telemetry_agg.py` had three classes encoding the old "the DB
row wins over `request.state.user`" contract; they are rewritten to the new
one rather than deleted, keeping the adversarial cases and inverting their
direction:

- `TestAggScopeFailsClosed` — now asserts `ctx.user_repo.get_by_id` is
  **never awaited**, that an unwired `user_repo` is irrelevant, and (the
  replacement for `test_role_comes_from_db_row_not_request_state`) that a
  stored `admin` row **cannot** undo an in-memory demotion.
- `TestTelemetryCapabilities` — same inversion, plus a deactivated admin.
- `TestBatchUsesTheSameRoleAuthority` (was
  `TestAdminLookupIsResolvedOncePerRequest`) — a 10-slot batch issues **zero**
  role lookups, every slot returns `forbidden` for a demoted caller, and a
  broken `user_repo` can no longer affect a batch at all.

### Docs corrected

`docs/telemetry-analytics.md` described the gate as "read server-side from
`users.role` … keyed by the HMAC-signed `X-User-Id` — *not* from
`request.state.user.role`, which the proxy overwrites". Every clause of that
is now false. Rewritten to state the new authority, to record *why* a DB
re-read is a bypass rather than a defence, and to drop the "memoises per
request" claim from the role-granting runbook. `docs/encyclopedia/db/users.md`
gained the telemetry read scopes in the list of what an empty admin query
blocks, and a note that the unverified-email-link demotion costs those scopes
too. The comment in `api_auth.py` that named `api_telemetry._require_admin` as
the motivating re-reader was rewritten, since no gate re-reads any more.

### Gates at the new HEAD

- `uv run ruff check src tests` — clean.
- `uv run ruff format --check src tests` — clean (803 files).
- `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` — **4345 passed,
  326 skipped, 6 failed**; all 6 in `tests/test_gitnexus_integration.py`
  (environmental — the GitNexus index/CLI is unavailable in this worktree),
  unchanged from the review above.
- Frontend: `bun install --frozen-lockfile`, `bunx tsc --noEmit -p .` —
  **0 errors** (main fixed the 20 pre-existing TS2352s in the transcripts
  test files via #382), and `bun run test src/lib
  "src/app/(dashboard)/transcripts"` — **37 files, 476 tests, all passing**.

### Residual risk, unchanged

Findings 1–3 of the review above still stand as written, and DEPLOY NOTES
steps 1–5 are still required. The reconciliation step is now slightly
broader in effect: revoking an admin also revokes their org-scope telemetry
reads, which previously came from a separate code path.
