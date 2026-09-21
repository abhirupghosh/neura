# Adversarial review — chore/transcripts-platform-followups

- Date: 2026-09-21
- Status: **passed with fixes** (both reviewers ran to completion; Codex on the
  second attempt)
- Reviewers: **Codex CLI** (`codex exec --sandbox read-only`, model gpt-6-astra,
  cold read, diff-on-stdin) and an independent **Claude Opus 5** reviewer (fresh
  context, cold read, with the worktree and a local test database). The
  implementing session did not self-review. Resolution was done by a third
  session that reproduced every finding before acting on it.
- Scope: 8 commits vs `origin/main`, 49 files — the platform follow-ups from the
  transcripts work:
  - main-DB migration `073_github_pr_comment_mining`, which widens
    `github_pr_comments` into a review-feedback corpus (inline anchors, commit
    ids, `diff_hunk`, thread/reply ids, review id, author type, `is_bot`,
    `reviewer_kind` TEXT+CHECK from an allowlist in
    `src/neura/github/reviewer_kind.py`, `reactions_json`, `html_url`,
    timestamps, GraphQL `reviewThreads` resolution state) **and fixes the
    timestamp-binding bug that had kept the table structurally empty**;
  - webhook ingestion for `pull_request_review_comment` / `issue_comment` /
    `pull_request_review`;
  - a new resumable, rate-limit-aware `scripts/backfill_github_pr_comments.py`
    (never run here, against anything);
  - the comment keyset-cursor decode fix in `api_github.py`;
  - telemetry migration `014_split_hook_blocks`, splitting
    `agg_failures_hourly.hook_blocks` into blocking / non-blocking (reviewed
    as `014`; re-slotted to `015_split_hook_blocks` after the merge — see
    *Integration with main*);
  - CI gating the frontend on `tsc` / `eslint` / `vitest` plus a new
    auth-server job;
  - the `session-chrome.tsx` set-state-in-effect lint fix;
  - one tool-class taxonomy JSON fixture pinned across backend and frontend;
  - `AUTH_REQUIRE_EMAIL_VERIFICATION` in the auth server (default off).
- Codex caveat: its bubblewrap sandbox could not create user namespaces, so the
  first attempt produced no findings and Codex explicitly refused to report a
  clean review. The successful run was given `git diff origin/main...HEAD` on
  stdin rather than the checked-out tree, so its file:line anchors are derived
  from hunk headers and are approximate, and it could run no verification at
  all — no migration apply, no pytest, no frontend build.
- Codex did **not** review migration 073, telemetry 014, the `api_github.py`
  cursor fix, the CI changes, or `AUTH_REQUIRE_EMAIL_VERIFICATION`. Those areas
  were covered by the Opus reviewer (who applied both migrations up and down
  against a local test database and ran all four gates) and spot-checked again
  during resolution; they are *reviewed*, just not by two passes.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | `_is_rate_limit_signal` calls every HTTP 403 throttling, so a permission error aborts the whole run — and every rerun aborts in the same place | MAJOR | — | **CONFIRMED, and inverted** — the 403s that *can* reach the script are precisely the non-rate-limit ones | **Fixed** — classification moved to `neura.github.sync.is_rate_limit_error`, keyed on GitHub's rate-limit / abuse-detection wording, HTTP 429, and the exhausted-retry `TypeError`; the tests that pinned "Resource not accessible by integration" as throttling are rewritten |
| 2 | `pending = stale[:max_prs]` caps attempts, not successes, so a permanently failing head PR starves the backlog on every run | MAJOR | — | **CONFIRMED** | **Fixed** — the cap counts successful syncs, with attempts bounded by `_FAILURE_ATTEMPT_BUDGET` (25) so an all-failing repo still stops |
| 3 | Resume marker written as `now()` at completion time, so a comment edited between fetch and checkpoint is permanently skipped | MAJOR | — | **CONFIRMED** | **Fixed** — the instant the fetch started is captured and stamped; worst case is now a redundant re-sync |
| 4 | The runbook budgets the GraphQL thread call at "1 point" and concludes REST binds first; the real cost is ~52 points, so GraphQL binds ~17x sooner — and `_sync_review_threads` swallows the resulting throttle while the PR is still stamped | — | MAJOR | **CONFIRMED** (node-count arithmetic: `100 + 100x50 + 100 = 5,200` nodes = 52 points; ~95 PRs/hour) | **Fixed** — budget table corrected with the arithmetic and the two ceilings; a GraphQL rate limit now propagates as a per-PR failure, so the PR is not stamped and the two-strike stop can see it |
| 5 | `github_pr_comments` has a *global* `(github_comment_id, kind)` key while `github_prs` fans out per project, so the last project in every writer's loop steals the single comment row after the earlier ones have recounted | — | MINOR | **CONFIRMED, severity raised to major** — also reachable with a single project, via the `project_id IS NULL` row webhooks write before a repo is linked, and via the backfill, which selects `github_prs` by `repo_full_name` with no project filter | **Fixed** — migration 073 re-keys the table to `(pr_id, github_comment_id, kind)`; verified against the real schema that three PR rows for one repo now each keep their own copy |
| 6 | SQL `LIKE '%mcp_%'` / `'browser_%'` leave the underscore as a wildcard while the frontend compares literally, so the two classifiers disagree | MINOR | MAJOR | **CONFIRMED** — `neura-mcp-ping` is `mcp` server-side and `other` client-side; hyphenated MCP server names are the norm here | **Fixed** — patterns escape the underscore (`%mcp\_%`, `browser\_%`); the fixture gains `neura-mcp-ping`, `mcp-registry`, `mcpx_tool`, `browserXagent_step`, `browserXclick`, and the parity test's `_like_matches` now models LIKE's backslash escape |
| 7 | Event-type precedence exists only in the frontend; the SQL keeps name predicates live alongside the `type` predicates, so the classes do not partition | MINOR | — | **CONFIRMED** — an `mcp_call` carrying the tool name `read` matches both the `mcp` and the `file_read` filter | **Fixed** — every name predicate now carries a `_NOT_TYPE_CLASSIFIED` guard; fixture gains four type+conflicting-name cases |
| 8 | `prs_remaining` counts only unattempted PRs, under-reporting outstanding work | MINOR | — | **CONFIRMED** | **Fixed** — it now counts every stale PR the run did not check point; the tests asserting the old totals are rewritten |
| 9 | The script promises one JSON document on stdout but structlog's default `PrintLogger` also writes there, so any warning corrupts the contract | MINOR | — | **CONFIRMED** — reproduced by importing the module and logging | **Fixed** — `main` routes structlog to stderr (via a proxy that resolves `sys.stderr` at write time, so pytest's per-test capture cannot leave a closed file behind); the test helper now parses *all* of stdout, and a degraded run asserts it |
| 10 | `_sync_review_threads` discards every truncation signal — `ReviewThreadsResult.has_more`, and the nested `comments(first: 50)` which has no pagination at all | — | MINOR | **CONFIRMED** | **Fixed** — the nested connection now returns `pageInfo.hasNextPage`; either truncation logs `github.sync_review_threads_truncated` and reports `ThreadSyncOutcome.complete=False`, surfaced as a new `threads_incomplete` counter on `SyncStats` and in the backfill summary |
| 11 | The set-state-in-effect fix only hides the expansion on session change; the state survives and reappears on return, unlike the reset it replaced | MINOR | checked-clean ("benign") | **NOT A DEFECT** — see *Rejected* below | **Rejected**, but the A→B→A behaviour is now asserted so the intent is explicit |

## Areas both reviewers cleared

Webhook HMAC path (untouched); the webhook never 500ing
(`GitHubWebhookProcessor.process` swallows everything); redelivery idempotency
via the natural-key upsert; `deleted` actions on both comment surfaces; the FK
on comments (the PR row is upserted before any comment in every handler);
`reviewer_kind` spoofing (inputs are HMAC-verified webhook payloads or GitHub
REST, and the allowlisted logins are already-registered accounts);
`hook_blocks` rolling deploy (the old key is preserved, and migrations run
before uvicorn in the Dockerfile CMD so code never precedes schema); the auth
flag default (explicit `false` is better-auth's own default, the
`/send-verification-email` route is genuinely absent when off, and the runbook
documents both the existing-unverified-user lockout and the `emailVerified`
count query).

## Verified during resolution

- **Migration 073** — `upgrade` → `downgrade 072` → `upgrade head` clean against
  a fresh database in the local test container, *after* the re-key in finding 5
  was added. All columns are nullable or NOT NULL + server default; the three
  CHECKs and two indexes build; the constraint swap round-trips.
- **Telemetry migration 014** — `upgrade` and `downgrade 013` both clean, column
  set correct in each direction, both refresh policies re-attached, no policy
  leak after downgrade. The revision ids are plain `"013"` / `"014"`, so the
  re-slot to `015` at merge time is a two-line edit (`revision` and
  `down_revision`); nothing else in the file references either number. **The
  collision with Phase 1C's own 014 is expected and is not a finding.**
- **The multi-project fan-out** (finding 5) — replayed against the real schema in
  a scratch database: two project rows plus the `project_id IS NULL` row for one
  repo now each hold their own copy of comment 7777, where the old key left one
  row total.
- **The two classifier divergences** (findings 6 and 7) — reproduced by running
  both classifiers before the fix, then pinned in the shared fixture so either
  side going out of step turns one of the two suites red.

## Rejected

**Finding 11 — session-chrome A→B→A.** Codex is right that the behaviour
changed: the effect it replaced reset the expansion on *every* `sessionId`
change, whereas keying the state by `sessionId` means returning to a
previously-visited session restores its expanded chip. That is a deliberate
improvement, not a defect. The app-router page is reconciled rather than
remounted on navigation, so the old single `expandedId` slot was shared by every
session that passed through the component; keying it gives each session its own.
Nothing downstream can go stale — the preview only renders when the remembered
id is still among the *current* session's children, and session ids are unique
to one parent. There is no count/list divergence and no crash path. The A→B→A
case is now asserted in `session-chrome.test.tsx` so the next reader does not
have to rediscover which semantics were intended.

## Follow-ups

1. **`raise last_exc` in `GitHubClient._request`.** When the rate-limit retries
   are exhausted the client falls off its loop and raises
   `TypeError: exceptions must derive from BaseException`, which
   `is_rate_limit_error` has to string-match. The root fix is to raise
   `GitHubAPIError(403, "rate limit exceeded after N retries")` there. Not done
   on this branch because it changes behaviour for every caller of the client,
   not just the two touched here.
2. **Shrink the GraphQL thread query.** `comments(first: 50)` inside
   `reviewThreads(first: 100)` is 5,000 of the 5,200 requested nodes. Paginating
   the nested connection (now that it reports `hasNextPage`) and dropping both
   `first:` values would cut the per-PR cost several-fold for the typical PR,
   which has a handful of threads with a handful of replies each. Out of scope
   here: it is a rewrite of `get_review_threads`' pagination, and the current
   code is correct, just expensive.
3. **A `threads_synced_at` marker.** A PR whose REST half landed but whose
   GraphQL half was unavailable or truncated is still stamped
   `comments_synced_at`, so the documented remedy is `--force`, which re-pays all
   three REST calls per PR. A separate marker for the thread pass would let a
   plain rerun resume only the GraphQL half. Needs a column, so it belongs with
   the next migration rather than as a late amendment to 073.
4. **`GET .../prs/{n}/comments` does not degrade on a GraphQL rate limit.**
   `api_admin_orchestration.py` maps the 403 through `_map_github_error_to_http`
   and errors the whole response, so exhausting the shared GraphQL budget breaks
   the PR review page for everyone until it refills. Pre-existing (that endpoint
   is untouched by this branch), but this branch raises GraphQL consumption
   sharply, so it is newly likely. The runbook documents the interaction; the
   fix is to render the REST half with null overlay fields instead.

## Residual risks

- **Nothing here has been run against GitHub or a production database.** The
  backfill script, the corpus columns and the rate-limit stop are all exercised
  only under respx-mocked tests. The runbook says so at the top; treat the first
  production run as the validation run.
- **The ~95 PRs/hour GraphQL ceiling is arithmetic, not measurement.** It is
  derived from GitHub's documented node-count formula applied to the query as
  written. The first real run should confirm it before anyone plans a large
  backfill around the number.
- **Migration 073 re-keys a table that is empty everywhere.** That is what makes
  the constraint swap a plain DDL change with no data migration. It was verified
  empty in production by the Opus reviewer via the two writers' timestamp bug;
  if any row has appeared since, the `create_unique_constraint` will fail loudly
  rather than silently — which is the right failure, but it is a deploy-time
  failure, so see the deploy notes.
- **The `other` tool class is defined by negation.** Any future name rule added
  to one classifier and not the other still diverges; the fixture only catches it
  if a case of that shape is added. The fixture header now says so explicitly.

## DEPLOY NOTES

Operator steps, in order.

1. ~~**Re-slot the telemetry migration before merging.**~~ **DONE** — carried
   out in the merge described under *Integration with main (post
   #381/#383/#384)* below. The file is now
   `src/neura/db/migrations_telemetry/versions/015_split_hook_blocks.py` with
   `revision = "015"` / `down_revision = "014"`, and
   `alembic -c alembic_telemetry.ini heads` reports a single head `015`. No
   operator action remains; the note is kept so the numbering change is not a
   surprise to anyone who read the original review.

2. **Confirm `github_pr_comments` is still empty before applying 073.** The
   re-key is a plain constraint swap only because there is nothing to migrate.
   If this returns anything but 0, stop and decide what the duplicates mean
   before proceeding:

   ```bash
   infisical run -- psql "$DATABASE_URL" -c "SELECT count(*) FROM github_pr_comments;"
   ```

3. **Apply the main-app migration.**

   ```bash
   infisical run -- uv run alembic upgrade head    # -> 073_github_pr_comment_mining
   ```

4. **Apply the telemetry migration.** The CAGG is dropped and recreated `WITH NO
   DATA`, so historical buckets are empty until re-materialised. The 1-minute
   live policy catches the last 7 days on its own within ~60s; everything older
   waits on the out-of-band refresh (it cannot run inside Alembic's
   transaction):

   ```bash
   infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head
   infisical run -- uv run python scripts/refresh_telemetry_caggs.py
   ```

   Until that script finishes, the failure-mining preset will under-report
   history. It is a read-only analytics surface; no user-facing path depends on
   it.

5. **Do not run the comment backfill yet, and never run it unbounded first.**
   Step 1 is `scripts/backfill_github_prs.py`; the comment pass reads its rows
   and is a silent no-op without them. Then, per
   `docs/runbooks/github-review-comment-backfill.md`:

   ```bash
   infisical run -- uv run python scripts/backfill_github_pr_comments.py \
       --repo abhirupghosh/neura --dry-run
   ```

   `--dry-run` with `--repo` makes no HTTP call at all. For the first real run
   use `--max-prs 90` and leave an hour between runs: **GraphQL, not REST, is
   the binding budget (~95 PRs/hour)**, and exhausting it also breaks the PR
   review page (`GET /api/.../prs/{n}/comments`) for everyone until it refills.
   Run it off-peak.

6. **Read `threads_incomplete` in the summary, not just `threads`.** A non-zero
   value means those PRs' resolution columns are NULL because the GraphQL pass
   was unavailable or truncated — they are stamped as synced, so only `--force`
   refills them. `rate_limited: true` is the other stop signal; wait an hour and
   rerun, since rate-limited PRs are deliberately *not* stamped.

7. **`AUTH_REQUIRE_EMAIL_VERIFICATION` stays unset.** Default off is current
   behaviour. Turning it on requires `RESEND_API_KEY` (it fails closed without
   one) and locks out every existing user whose `emailVerified` is false — count
   them first, per `docs/runbooks/auth-email-verification.md`.

8. **No rollback coupling.** `073` and the telemetry migration are independent
   and both downgrade cleanly. Downgrading `073` after real comment rows exist
   will fail on the restored global unique constraint if one repo is linked to
   more than one project — that is a data decision (which copy survives), not a
   schema one; delete the duplicates first.

## Integration with main (post #381/#383/#384)

- Date: 2026-09-21
- Merge commit: `merge: bring main (#381, #383, #384) into the platform
  follow-ups`, merge base `dbeeea31`, main at `528c2477`.
- Strategy: **merge, not rebase** — the eight commits this record reviews stay
  byte-identical and reviewable.

What arrived from main: **#381** (`users.role` as the sole admin authority, new
`src/neura/server/authz.py`, `api_auth.py` rewrite, `PROXY_IDENTITY_SIGNING_KEY`),
**#383** (Phase 1C ingest hardening: telemetry migration
`014_scope_event_idempotency`, `RequestBodyLimitMiddleware`, `api_telemetry.py`
ingest changes, `/health` drift fields), **#384** (reader follow-ups:
`/sessions/{id}/branches`, flattened virtual rows, the Gantt fix, Base UI
`onSelect` → `onClick`, and the repair of the nine long-red database-views
tests). 95 files changed on main, 10 of them also touched here.

### Conflicts and how they were resolved

| File | Conflict | Resolution |
|---|---|---|
| `docs/_agent/embeddings.v1.jsonl` | **The only textual conflict.** Both sides regenerate the file wholesale | Took ours, then rebuilt the index from the merged docs tree. Hand-merging generated embedding vectors would produce a file neither side's builder would ever emit |

The other nine overlapping files auto-merged. Auto-merge is a statement about
line proximity, not intent, so each was read back rather than trusted:

| File | Both intents preserved? |
|---|---|
| `src/neura/server/api_telemetry.py` | Yes — this branch's `/health` docstring and `hook_blocks` metrics sit beside main's 1C ingest path, the `/health` drift fields and `GET /sessions/{id}/branches` |
| `src/neura/db/repositories/telemetry_repo.py` | Yes — the tool-class partition SQL beside main's per-session idempotency scoping and the edge upsert/budget helpers |
| `src/neura/db/repositories/telemetry_agg_repo.py` | Yes — the `hook_blocks` / `hook_non_blocking_errors` split beside main's drift-scan ceiling |
| `frontend/src/app/(dashboard)/transcripts/[id]/page.tsx` | Yes — the extracted `./tool-class` classifier beside main's branch map, stamp ordering and virtualised stream |
| `docs/telemetry-analytics.md` | Yes — both migration narratives kept, disambiguated by the re-slot |
| `tests/test_api_telemetry_agg.py`, `tests/test_telemetry_agg_repo.py`, `docs/_agent/index.v1.json`, `docs/_agent/staleness.v1.json` | Yes |

Hot spots that turned out **not** to conflict: `frontend/package.json` and
`bun.lock` (main touched neither), `session-chrome.tsx` (main's retry
affordances landed elsewhere), and `frontend/vitest.config.ts` (untouched by
both sides).

### The re-slot

Phase 1C's `014_scope_event_idempotency` and this branch's
`014_split_hook_blocks` were both `revision = "014"`, `down_revision = "013"` —
a split head that would have made `alembic upgrade head` refuse to run. This
branch's migration is the one that has not shipped, so it moved:
`015_split_hook_blocks.py`, `revision = "015"`, `down_revision = "014"`.

**1C's 014 does not touch `agg_failures_hourly`** — it rescopes the
`telemetry_events` idempotency key and adds `ix_telemetry_events_ingested_at`.
So 015 still recreates the CAGG from 013's definition, exactly as reviewed; the
re-slot is a renumbering, not a rebase of the SQL. This is now recorded in the
migration's own docstring so the next reader does not have to re-derive it.

References updated only where they name *this* migration — every mention of
1C's own 014 (including `docs/telemetry-analytics.md` §7.3) was left alone:
`tests/test_telemetry_hook_vocabulary.py`, the `/health` docstring in
`api_telemetry.py`, the metric comment in `telemetry_agg_repo.py`,
`docs/telemetry-analytics.md` §CAGG definitions, and
`frontend/src/lib/api/telemetry-agg.ts`.

### Removed test excludes

`frontend/package.json`'s `test:ci` carried `--exclude` flags for
`database-views/DatabaseViewSurface.test.tsx` and `DatabaseViewTable.test.tsx`,
added here because both were long-red on main. #384 fixed them, so both flags
are gone and `test:ci` is plain `vitest run`. The stale `ci.yml` comment telling
the next reader to drop them went with it.

No competing vitest setup to reconcile: neither side introduced a shared
`setupFiles` entry. `IS_REACT_ACT_ENVIRONMENT` is set per test file on both
sides (`composer.test.tsx` here; `connect-button.test.tsx` and the two
DatabaseView suites on main), and `vitest.config.ts` is untouched by both.

### Interactions found (semantic, not textual)

1. **`tests/test_telemetry_main_db_guard.py` — real breakage, fixed.** #383 added
   a guard asserting that the set of backend modules mentioning a telemetry
   table equals an explicit allowlist, and that allowlist enumerates the
   telemetry Alembic tree *file by file*. Git merged this branch's new migration
   cleanly (main never touched it), so nothing conflicted — but the guard failed
   with `015_split_hook_blocks.py` as an extra item. Allowlisted beside 1C's 014
   under the existing "whole directory is legitimate" heading; it runs on the
   Timescale instance via `alembic_telemetry.ini`, so no main-DB access path is
   reintroduced. **This is the one failure that textual merge review would have
   missed entirely.**
2. **`frontend/src/lib/api/telemetry-agg.ts` — stale reference, fixed.** The
   `hook_non_blocking_errors` doc comment still named migration 014, which after
   the merge means 1C's idempotency rescope.
3. **#381 admin authority — no interaction.** This branch's new backend code
   (`api_github.py`, `scripts/backfill_github_pr_comments.py`, `github/sync.py`,
   `github/client.py`, `github/reviewer_kind.py`, both comment repositories)
   contains **no** reference to `role`, `admin`, `is_admin` or
   `request.state.user`. The two `api_github.py` routers already gate on
   `Depends(api_auth_dependency)`, which #381 rewrote underneath them; nothing
   needs routing through `neura.server.authz`. `UserRepository.reactivate` is
   not called anywhere on this branch.
4. **auth-server `role` field — no escalation.** This branch's
   email-verification work sits in the same better-auth config that declares the
   `role` additional field. That field is `input: false`, so it is not
   client-writable at sign-up — #381 making `users.role` the sole admin
   authority does not turn the new sign-up path into an escalation vector. Main
   did not touch `auth-server/` at all.
5. **`hook_blocks` key compatibility — unchanged, deliberately.** Backend
   `_CAGG_SPECS["failures"].metrics` and the frontend `FailuresMetrics` type
   carry the same five keys in the same order, and the failure-mining preset
   requests and renders both hook keys. `hook_blocks` is kept as its own key
   rather than folded into a sum: this review already cleared the rolling
   deploy on the basis that "the old key is preserved", and because the two
   counters are disjoint by construction, summing them into the old key would
   double-count against the new one. An older bundle asking for `hook_blocks`
   keeps getting a `hook_blocks` number — the blocking half only.

### Gate results (local databases only; no production access)

All gates run against the local `neura-031-ts3` container, never production.

| Gate | Result |
|---|---|
| `alembic -c alembic_telemetry.ini heads` | single head `015` |
| Telemetry `upgrade head` on a fresh `tele_m` | clean 001 → 015 |
| `downgrade 014` then `upgrade head` | clean round-trip; `agg_failures_hourly` goes 7 cols → 6 (`hook_non_blocking_errors` dropped) → 7 again |
| Main tree `alembic -c src/neura/db/migrations/alembic.ini upgrade head` on a fresh `neura_main_m` | clean to single head `073_github_pr_comment_mining`. **No re-slot needed** — main added no main-tree migration since the merge base, so 073 is still the only claimant |
| `ruff check src tests scripts/backfill_github_pr_comments.py` | All checks passed |
| `ruff format --check src tests` | 812 files already formatted |
| `pytest tests --no-cov -q` | **4619 passed, 277 skipped, 6 failed** — the 6 are `tests/test_gitnexus_integration.py::TestGitNexusCLI` and are environmental (no GitNexus index in this worktree) |
| `bunx tsc --noEmit -p .` | clean |
| `bun run lint` (whole frontend, per the CI workflow) | **0 errors**, 5 warnings — all pre-existing on main (`event-list-virtual.tsx` react-compiler, `flower-engine.ts`, `resolve-test-media-kind.ts`, `avatar.tsx`, `test-media-preview.test.tsx`) |
| `bun run test:ci` | 61 files, **792 tests passed** — including both formerly excluded DatabaseView suites |
| `bun run test` | 61 files, 792 tests passed |
| auth-server job (`bun install --frozen-lockfile`, `bunx tsc --noEmit -p .`, `bun test`) | typecheck clean; **45 pass, 0 fail** |

Not run here: the `e2e:install` / `a11y` / `mobile-e2e` steps (they download
Chromium and want a running frontend) and anything requiring `infisical` or a
remote database.
