# Adversarial review — feat/transcripts-1a-analytics-honesty

- Date: 2026-09-21
- Status: **passed** (both reviewers ran; every finding resolved or explicitly
  deferred)
- Reviewers: **Codex CLI** (`codex exec`, model gpt-6-astra, cold read) and an
  independent **Claude subagent** (fresh context, cold read, read-only). The
  implementing session did not self-review.
- Scope: 9 commits vs `origin/main`, 32 files — server-enforced self/user/org
  read scope on `/api/telemetry/agg/*`, `/parallelism` and
  `/transitions/aggregated` (plus their batch dispatchers) with a server-side
  `_is_org_admin` re-read of `users.role`; `GET /api/telemetry/capabilities`;
  `AggResponse.truncated`; telemetry migration 013 (drop + recreate
  `agg_failures_hourly` with the real `hook_blocking_error` literal); frontend
  presets gating org comparisons on the capability flag; dead Composer
  `viz`/`dim2` state removed; repo filter wired; runbook corrected.
- Note on overlap: this branch's first commit (`e04a4120`, "never persist a
  role from the unsigned X-User-Role header") also exists on the security
  branch as the same patch. It is reviewed here as part of the branch because
  `_is_org_admin`'s guarantee depends on it.

## How the reviewers ran

**Codex** did *not* complete on the first attempt. `codex exec --sandbox
read-only -C <worktree>` returned zero findings because its bubblewrap sandbox
could not start on this host — every shell command died with `bwrap: loopback:
Failed RTM_NEWADDR: Operation not permitted`, so Codex never read the diff and
said so explicitly. Per the skill's retry-once step it was re-run with the full
`git diff origin/main...HEAD` (6423 lines) piped on stdin and an instruction not
to run commands; that run completed in ~13 min at reasoning effort `low`. Raw
transcripts: `/tmp/codex-adversarial-1a.log` (failed) and
`/tmp/codex-adversarial-1a-retry.log` (findings).

**What that costs.** Codex reviewed diff text only. It could not open unchanged
files, so it explicitly declined to clear the proxy-identity / auth path
end-to-end (`api_auth.py`'s `X-User-Id` / `X-User-Role` handling outside the
hunks) and could not verify migration 013 against a live Timescale instance
(policy re-add, grants, dependent objects after `DROP … CASCADE`). Those
remain **unreviewed rather than cleared**. The Claude reviewer covered both by
reading the unchanged files and comparing 013 against 005 line by line, but
neither reviewer had prod access, so the Timescale behaviour in
[Residual risks](#residual-risks) is reasoned, not observed.

A dash in a reviewer column below means "that reviewer did not raise it",
which is not the same as "that reviewer cleared it".

## Consensus table

| # | Finding | Codex | Claude | Verdict | Resolution |
|---|---------|-------|--------|---------|------------|
| 1 | `/agg/*` truncation cuts *inside* a bucket: `ORDER BY bucket DESC LIMIT n+1` caps rows, not buckets, so the oldest surviving bucket returns an arbitrary subset of its dimension rows while `truncated` claims only that older buckets went | MAJOR | MAJOR (reproduced against a capturing fake pool) | **CONFIRMED** | **Fixed** — `_drop_partial_leading_group` aligns the cut to a bucket boundary; a half-filled boundary bucket is dropped whole. 5 regression tests incl. a multi-dimension invariant across every interesting `limit` |
| 2 | `/parallelism` gained a mandatory `LIMIT` with no probe, no flag and no `truncated` field — the opposite of what the same branch did for `/agg/*` | MAJOR | MINOR | **CONFIRMED** | **Fixed** — `list_parallelism` returns `(rows, truncated)` via a `limit + 1` probe with the same whole-day alignment; `ParallelismListResponse.truncated` on the GET route and the batch slot; `<TruncationNotice />` wired into the concurrency panel with list-shaped copy |
| 3 | Per-engineer coaching's `TruncationNotice` watches only `sessionsData`; the own-tools and org-tools slots feed the tool-mix percentages and can cap independently | MAJOR | — | **CONFIRMED** | **Fixed** — the notice now covers every slot the sections consume; 3 tests (own slot, org slot, neither) |
| 4 | `useCanReadOrg()` / `useOwnUserId()` read SWR `data` and ignore `error`, so they fail **open** after a failed revalidation despite the docstring's "false on any error" | MAJOR | — | **CONFIRMED** | **Fixed** — both return the closed answer whenever `error` is set. Two tests seed a successful capabilities response and *then* fail the revalidation — the success→failure transition the existing error tests could not reach from an empty cache |
| 5 | The repo filter reaches the sessions and tokens slots but not the parallelism slot, producing an unlabelled mixed-scope screen under one "repo = …" chip | MAJOR | — | **CONFIRMED (fixed differently)** | **Fixed by labelling.** Codex's suggested fix is not available: `telemetry_fact_parallelism` is keyed `(user_id, day)` with no repo column (migration 006). The panel now says the repo filter does not apply to it. Adding the dimension is [followup 1](#followups) |
| 6 | The P50 ghost is gated on `canReadOrg` (a permission) rather than on an actual peer population, so the flat-zero-ghost bug the branch exists to fix survives for an admin | MAJOR | — | **CONFIRMED** | **Fixed** — `computeP50Ghost` returns `null` for an empty peer population; the ghost, the "(org P50 dashed)" label and the P50-relative suggestions all key off whether a ghost exists. A dedicated describe block covers admin-with-no-peers |
| 7 | Every preset sends `scope` on every sub-query including the default `scope:"self"`; the batch dispatchers reject unknown parameter names and `frontend` / `neura-api` are separate Railway services, so a new bundle against an old backend errors every slot of every preset | — | MAJOR | **CONFIRMED** | **Fixed** — new `scopeParam()` omits the server default. Verified against `railway.toml`: `neura-api` builds the root `Dockerfile`, `neura-frontend` builds `frontend/Dockerfile`, resolved per-service — one commit, two independent deploys |
| 8 | `_is_org_admin`'s request-scoped memo never fires on the path it was written for: `post_telemetry_agg_batch` runs sub-queries through `asyncio.gather`, so all of them reach `get_by_id` before any writes `request.state` | — | MINOR | **CONFIRMED** | **Fixed** — the flag is primed once before the gather. A 10-slot batch now issues one `users` lookup (pinned by test); the transient-blip test was rewritten because the blip now lands on the prime, which deliberately does not cache its failure |
| 9 | `deserializeFromUrl` accepts an independent `?primitive=` while the rendered component is chosen by `?preset=`, so the URL and the rendered view can disagree with no control able to repair it | MINOR | — | **CONFIRMED** | **Fixed** — `primitive` follows a named preset; the dimension is clamped to that primitive's `VALID_DIMENSIONS`. A saved view (no `preset` key) still reads both from the URL, because there it is the only source |
| 10 | Per-engineer coaching hardcodes `group_by`, so the Composer's Dimension control changes the URL and nothing else — the same dead-control class the diff removed `viz`/`dim2` for | MINOR | — | **CONFIRMED** | **Fixed** — `PRESETS_WITH_FIXED_DIMENSION` drives a `dimensionLocked` prop; the Composer renders Dimension as a read-only badge there, the way it already does `primitive` |
| 11 | Team-productivity panel copy branches on `canReadOrg` (permission) instead of the effective scope, so an admin filtered to one engineer reads "across the team" over one person's data | MINOR | — | **CONFIRMED** | **Fixed** — copy derives from `rowScope === "org"`. The same pattern in failure-mining and tool-skill-roadmap was checked and is already correct (both spell `canReadOrg \|\| filterUser`) |

## Fixes made

Three commits, fixes before the record:

- `6cf04ee1` `fix(telemetry)` — findings 1, 2, 8. Backend only.
- `84e5608f` `fix(transcripts)` — findings 3, 4, 5, 6, 7, 11. Frontend +
  `ParallelismResponse.truncated`.
- `f65f6905` `refactor(transcripts)` — findings 9, 10.

New tests, all of which fail on the parent commit:

| Area | Tests |
|------|-------|
| `tests/test_telemetry_agg_repo.py` | `TestQueryTruncationIsBucketAligned` (5), `TestParallelismTruncation` (4) |
| `tests/test_api_telemetry_agg.py` | `TestParallelismTruncationIsReported` (3), `test_the_memo_is_primed_before_the_gather` |
| `frontend/src/lib/api/telemetry-agg.test.ts` | capability success→failure transition (2), `scopeParam` (2) |
| `.../presets/per-engineer-coaching.test.tsx` | multi-slot truncation (3), `PerEngineerCoachingPreset with the role but no peers` (4), `computeP50Ghost` null contract (2) |
| `.../presets/team-productivity.test.tsx` | parallelism truncation notice (2), repo-filter caveat (2), admin-filtered-to-one-engineer copy (1) |
| `frontend/src/lib/composer.test.ts` | preset-derived primitive + dimension clamp (5), `PRESETS_WITH_FIXED_DIMENSION` (1) |
| `.../_components/composer.test.tsx` | Dimension live vs read-only (2) |

Four pre-existing tests were rewritten rather than deleted, because the
contract they pinned changed and the *reason* is worth keeping:
`test_a_failed_lookup_is_not_cached_as_false` (the blip now lands on the
prime), `computeP50Ghost`'s "flat-zero ghost" and "yields 0 for a bucket with
no samples" (the empty-population case now returns `null`; the in-series gap
case is kept and pinned separately), and the three `scope=self` wire
assertions (now assert the parameter is *absent*).

## Rejected findings

None. Every finding was reproduced or confirmed by reading both sides of the
diff. Finding 5 is the only one resolved differently from the reviewer's
suggestion, and the reason is a schema fact, not a disagreement: migration 006
creates `telemetry_fact_parallelism` with `PRIMARY KEY (user_id, day)` and no
repo column, so "forward `repo_name` to the parallelism slot" is not
implementable without widening the rollup. Labelling the panel is the honest
interim; widening it is [followup 1](#followups).

## Followups

1. **Repo dimension on the parallelism rollup.** `telemetry_fact_parallelism`
   has no repo column, so the repo filter cannot narrow the concurrency panel;
   today the panel says so. Widening it means a telemetry migration, a change
   to `process_parallelism_rollup`, and a decision about what "overlap within
   one repo" means when a session touches several (the extras writer already
   records non-primary repos). Not a blocker — the screen no longer lies about
   it.
2. **Chart-layer gaps (`values: (number | null)[]`).** `computeP50Ghost` now
   refuses to draw a ghost with no peer population at all, but a bucket with
   no peers *inside* an otherwise populated series still reads `0`. Fixing it
   properly means teaching `ChartSeries`, `line.tsx`, `area.tsx`,
   `stacked-bar.tsx` and `pivotAggToChart` to carry nulls — too wide for a
   review-resolution pass, and the same `?? 0` default in `pivotAggToChart`
   affects every preset, not just this one. A test pins the current behaviour
   so the followup starts from a known state rather than a surprise.
3. **Truncation is still row-capped, not bucket-capped.** The cut is now
   aligned to a bucket boundary, which makes every returned bucket complete —
   but a `limit` too small to hold one bucket returns zero rows with
   `truncated: true`. A caller who wants "the last N complete buckets whatever
   their width" needs a bucket-cap parameter (resolve the retained bucket set
   first with `SELECT DISTINCT time_bucket(...) ORDER BY 1 DESC LIMIT n`, then
   fetch every dimension row for those buckets). Worth doing if operators hit
   the empty-response case in practice.
4. **`apply_proxy_user_fields` still overwrites the in-memory role from the
   unsigned `X-User-Role`.** `_require_admin` (sole caller: `POST
   /api/telemetry/admin/purge`) still trusts it. Pre-existing, not introduced
   here, and not reachable from a browser — the Next proxy builds its header
   set from an allow-list derived from the session (`route.ts:333`). The
   telemetry read path does not depend on it: `_is_org_admin` re-reads
   `users.role` from the DB keyed by the HMAC-signed id. Flagged as context by
   the Claude reviewer, recorded here so it does not get lost.

## Residual risks

- **Migration 013 was not run against a live Timescale.** Neither reviewer had
  prod access. The recreate SQL is byte-identical to `005_continuous_aggregates.py:213`
  apart from the literal (verified line by line), both refresh policies are
  re-added after the `DROP … CASCADE`, `WITH NO DATA` keeps it legal inside
  Alembic's transaction (the same shape 005 already ran in prod), `downgrade()`
  restores 005's tree, and nothing else in the repo depends on
  `agg_failures_hourly`. What *cannot* be settled without a server is whether
  the recreated CAGG reads empty or silently falls back to a live scan until
  it is refreshed — that depends on the Timescale version's
  `materialized_only` default (true since 2.13). Treat the post-deploy refresh
  step as mandatory rather than belt-and-braces. See [DEPLOY NOTES](#deploy-notes).
- **Codex's auth-path abstention stands.** It declined to clear
  `api_auth.py`'s `X-User-Id` / `X-User-Role` handling outside the diff hunks
  because it could not open the file. The Claude reviewer read it and confirmed
  the mint-an-admin-row path is closed and `ctx.user_repo` really is wired
  (`bootstrap.py:305` / `main.py:83`), so the probe is not dead on arrival —
  but that is one reviewer, not two.
- **The `scope` wire fix narrows the window, it does not close it.** A
  non-admin's batch is now byte-identical to the pre-scope contract, so the
  common case survives a backend that has not rolled out. An *admin*, or
  anyone with `?user_id=` in the URL, still sends `scope` and still gets
  `invalid_params` per slot against an old backend. That is acceptable — an
  old backend could not have served those asks correctly anyway (it would have
  honoured a bare `user_id` cross-user, which is the vulnerability this branch
  closes) — but it means **deploy the backend first**.
- **Sum-of-CAGG approximation is unchanged.** `sessions` / `distinct_users`
  sum per-hour CAGG rows, which over-counts a user active across several
  hourly buckets. Pre-existing, documented in the repo docstring, and the
  dashboard labels the column "active user-hours". Not in scope here.

## DEPLOY NOTES

Order matters. The backend is the dependency.

1. **Deploy `neura-api` before `neura-frontend`.** They are separate Railway
   services (`railway.toml`: `dockerfilePath` resolved per service — root
   `Dockerfile` for `neura-api` / `neura-worker`, `frontend/Dockerfile` for
   `neura-frontend`), so one commit is two independent deploys. An old bundle
   against the new backend is safe (no `scope` → `self`, and
   `ParallelismResponse.truncated` is additive). The reverse is not, for admins.
2. **Run the telemetry migration:**

   ```bash
   infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head
   ```

   This drops and recreates `agg_failures_hourly` with the correct
   `hook_blocking_error` literal. It comes back `WITH NO DATA`.

3. **Re-materialise the CAGG immediately after** — this is not optional, the
   failure-mining preset reads empty until it runs:

   ```bash
   infisical run -- uv run python scripts/refresh_telemetry_caggs.py
   ```

   `CALL refresh_continuous_aggregate(...)` commits per chunk and cannot run
   inside a transaction block, which is why Alembic cannot do it. The 1-minute
   live policy catches the last 7 days on its own within ~60s; only the >7d
   history waits on this script (or on the daily historical policy ticking
   naturally).

4. **Expect `hook_blocks` to go from structurally-zero to non-zero.** Migration
   005's filter matched nothing, so every historical `hook_blocks` reading was
   `0`. Anyone comparing failure-mining before and after will see a step
   change; it is the bug being fixed, not a regression.
5. **Behaviour change worth announcing.** A non-admin opening a shared
   `?user_id=<someone else>` link now gets a visible refusal banner instead of
   silently relabelled self data. Intended.
6. **No main-app-DB migration.** Nothing in `alembic.ini`'s tree changes.
7. **No new environment variables.** `/api/telemetry/capabilities` reads
   `users.role` through the existing `ctx.user_repo`.

## Gates

| Gate | Result |
|------|--------|
| `uv run ruff check src tests` | pass |
| `uv run ruff format --check src tests` | pass (797 files) |
| `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` | 4234 passed, 319 skipped, 6 failed — all 6 in `tests/test_gitnexus_integration.py`, environmental (the gitnexus index/CLI is unavailable in this worktree) |
| `cd frontend && bun run test "src/app/(dashboard)/transcripts" src/lib` | 403 passed, 35 files |
| `bunx eslint <every file touched on this branch>` | clean |

Known pre-existing on `origin/main` and untouched here: 9 vitest failures in
`src/components/database-views`, `tsc` TS2352 errors in two transcripts test
files, 1 eslint error in `session-chrome.tsx`.
