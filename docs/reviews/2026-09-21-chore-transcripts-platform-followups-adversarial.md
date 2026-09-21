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
    `agg_failures_hourly.hook_blocks` into blocking / non-blocking;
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

1. **Re-slot the telemetry migration before merging.** Phase 1C lands its own
   telemetry revision `014` first. In
   `src/neura/db/migrations_telemetry/versions/014_split_hook_blocks.py`, rename
   the file to `015_split_hook_blocks.py` and change `revision = "014"` →
   `"015"` and `down_revision = "013"` → `"014"`. Nothing else in the file
   refers to either number. Then confirm a single head:

   ```bash
   infisical run -- uv run alembic -c alembic_telemetry.ini heads
   ```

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
