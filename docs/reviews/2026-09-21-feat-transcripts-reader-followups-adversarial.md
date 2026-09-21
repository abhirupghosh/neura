# Adversarial review — feat/transcripts-reader-followups

- Date: 2026-09-21
- Status: **passed** (both reviewers ran to completion; every finding either
  fixed with a regression test or rejected on reproduction)
- Reviewers: **Codex CLI** (v0.154.0, model gpt-6-astra, cold read — see the
  caveat below) and an independent **Claude Opus 5 subagent** (fresh context,
  cold read, read-only). The implementing session did not self-review;
  resolution was done by a third session that reproduced every finding before
  acting on it.
- Scope: 6 commits vs `origin/main`, 22 files — the reader follow-ups to the
  merged PR #380. Branch classification is now versioned
  (`BranchClassification.version`) and a new self-scoped
  `GET /sessions/{id}/branches` serves a bounded whole-session
  seq → classification map, so the reader re-stamps ALL retained events when
  the version moves; `_summarize_event_payload` carries `uuid` / `parentUuid` /
  `isSidechain` additively; expanded fork and plumbing groups are flattened
  into virtual rows with a seq → virtual-index map; Gantt nesting is resolved
  by JSONL uuid with an iterative cycle-safe depth walk; a timed-out
  cross-session search gets a narrower-window control; Base UI `Menu.Item`
  handlers moved from `onSelect` to `onClick`.
- **Codex caveat — findings are diff-only.** Codex's bubblewrap sandbox cannot
  start on this host (user namespaces disabled; `unshare --user` is `EPERM`),
  so its first `--sandbox read-only` run aborted with zero findings. The
  successful run was given the whole `git diff origin/main...HEAD` (3,995
  lines) on stdin with an instruction not to attempt shell commands. It could
  not read unchanged surrounding code, run migrations, or execute a single
  test. Its silence on the backend — `api_telemetry.py`, `branching.py`, the
  SQL, authorization — should be read as *not exercised*, not as *clean*. The
  Opus reviewer did run the full suite and did attack the backend; see
  "Areas the Opus reviewer cleared".

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | A `/branches` response whose own walk failed (`branching:"unavailable"`/`"degraded"`, empty `abandoned`, `truncated:false`) is read as "nothing is abandoned" and CLEARS correct per-page stamps; line 282 then takes `branching` from the same degraded source, so the fork frame disappears too and no banner discloses it | — | MAJOR | **CONFIRMED** (repro test fails on both statuses before the fix) | **Fixed** — re-stamp gated on the map being `computed`; `branching` sourced from whichever classification the rows are carrying |
| 2 | A stale (older) branch map is applied over events that already arrived classified under a newer version; the one-shot `requestedVersionRef` guard can make the wrong stamps permanent on a non-live session | MAJOR | — | **CONFIRMED as a latent defect; not reachable in today's single-process deploy** | **Fixed anyway** — classifications now carry `classified_at` and the reader refuses a map older than the stamps it would overwrite; refresh guard re-keyed per version *pair* |
| 3 | `focusedIndex` is reset for every stream reshape except a branch-map re-stamp, so the roving tabindex / `aria-selected` / arrow cursor silently move to an unrelated row — or, when the stream shrinks past the cursor, to no row at all | MINOR | MINOR | **CONFIRMED** (repro reproduces Opus's case (b) exactly: zero tab stops) | **Fixed** — `focusedIndex` reset during render when the *applied* classification changes, matching the `queryAtFocus` guard |
| 4 | `export function isSessionLive` from an App Router `page.tsx` is an invalid page export and breaks `next build` type-checking while Vitest stays green | MAJOR | — | **REJECTED — not reachable on Next 16.1.6** | See *Rejected findings* |
| 5 | `connect-button.tsx:110` is the last Base UI `Menu.Item` still driven by `onSelect`; it never fires, so "Add another installation" is a dead control with no error surface | — | MAJOR (out of branch scope) | **CONFIRMED** (test asserts 0 calls with `onSelect`, 1 with `onClick`) | **Fixed** — `onClick`, plus the first interaction test for this component |

## Fixes made

### 1 + 2 — the map is only the authority when it can improve on the page

Commit `9bdc322`. Both findings are the same condition read two ways: the
re-stamp block trusted the whole-session map whenever it had *loaded*.

**The degrade half (finding 1) is the dangerous one.** The route's own failure
contract (ADR-0023 Decision 3, never 5xx) returns HTTP 200 with
`branching:"unavailable"`, `abandoned: []` and `truncated: false`. On the wire
that is byte-for-byte a healthy walk over a session with nothing abandoned.
Applied as the latter it does not merely fail to help — the sparse-map rule
forces every retained event to `branch:"active", fork_id:null`, and line 282
(`branchMap?.branching ?? data?.branching`) preferred the degraded source, so
`groupForks` went false and the fork frame went with it. `branchingDegraded`
keys on the literal `"degraded"`, so `"unavailable"` disclosed nothing at all.
Net effect: two discarded turns re-presented as ordinary conversation, with the
real post-rewind answer still sitting in the same page payload. The repro
(`ignores a branch map whose own walk is unavailable` / `…is degraded`) fails
on both statuses against the pre-fix component.

**The ordering half (finding 2) needed a protocol change, not a guard.**
`branch_version` is a digest — it says two classifications *differ*, never
which came first. Both directions of mismatch are legitimate:

- map ahead of the page (the poll saw the rewind first, on a session frozen at
  one page with no "Load more" to press) — the map must win, and there is an
  existing test pinning exactly that;
- map behind the page (two processes, two independent 30s classification
  caches, one still holding the pre-rewind answer) — the page must win.

No frontend-only rule separates those two: arrival order does not track
classification recency, and version equality cannot order a mismatch. So
`BranchClassification` gained `classified_at`, a wall-clock epoch second
(wall clock precisely because the two values compared can come from different
processes), emitted by both routes as `branch_classified_at` and deliberately
**not** folded into the digest — a re-walk that reaches the same answer must
not read as a reclassification, or the reader would re-stamp and drop the
reader's keyboard cursor on every poll tick. Both timestamps absent, as on a
backend predating the field, leaves the old map-always-wins behaviour intact.

The `requestedVersionRef` guard is now keyed on the version *pair*, so a
refresh that moves the map without converging earns one more attempt instead
of being locked out, while a backend still serving the same cached version is
asked exactly once.

On reachability: the deployed shape is a single uvicorn process with no
`--workers` and no Railway replica count, so both routes share one
`_branch_cache` and a mismatch self-heals on the first refresh. Finding 2 is
therefore *latent*, one dashboard setting from live — which is a reason to fix
it, not a reason to reject it.

### 3 — a re-stamp is a reshape like any other

Same commit. `focusedIndex` is an index into `virtualItems`, and
`tabbable = focusedIndex === null ? meta.isFirstRendered : focusedIndex === index`
— so a stale in-range index moves the roving tabindex and `aria-selected` onto
an unrelated event, and a stale out-of-range index leaves **no** tabbable row
while DOM focus is still parked on an unmounted one. The source comment claimed
"every other reset lives next to the state change that reshapes the stream",
and that is exactly why this one was missed: the re-stamp is the only reshape
with no state change to sit beside. It arrives from a poll, on its own
schedule, with the reader's hands on the keyboard.

Reset during render alongside the `queryAtFocus` guard (React re-runs the pass
before committing, so the stale index never reaches the DOM), keyed on the
classification actually **applied** — so a map the reader is now correctly
ignoring does not move the cursor either. `pendingFocus` is cleared on the same
key. The repro reproduces Opus's case (b) precisely: `0` tab stops after the
stream shrinks past the cursor.

### 5 — the last `onSelect` menu item

Commit `d45aa6e`. `MenuItemProps` (`@base-ui/react/menu/item/MenuItem.d.ts`)
declares `onClick` and `closeOnClick` and nothing else; `onSelect` type-checks
only because `BaseUIComponentProps<'div', …>` carries React's DOM
text-selection handler and `DropdownMenuItem` spreads it straight onto the div.
A repo-wide grep confirms this was the only survivor of the
`ViewTabMenu.tsx` / `composer.tsx` migration — every other `onSelect` in `src/`
is a custom component prop.

So "Add another installation" closed the menu and did nothing: no install URL
fetched, no navigation to GitHub, and — because `handleInstall` never ran —
neither `setInstalling` nor `setError` moved, so the dead control had no tell.
Out of this branch's nominal scope, fixed here because it is the same defect
the branch exists to sweep and the grep was part of the task. The new
`connect-button.test.tsx` asserts 0 handler calls under `onSelect` and 1 under
`onClick` (verified by temporarily reverting the fix).

## Rejected findings

### 4 — `isSessionLive` exported from `page.tsx` does not break `next build`

Codex's mechanism is the old Next page-export validator, which emitted
`checkFields<Diff<{default, metadata, …}, TEntry, ''>>()` and rejected any
export outside the allowed set. **Next 16.1.6 does not generate that.** The
regenerated `.next/types/validator.ts` uses a structural constraint:

```ts
type __IsExpected<Specific extends AppPageConfig<"/transcripts/[id]">> = Specific
const handler = {} as typeof import("../../src/app/(dashboard)/transcripts/[id]/page.js")
type __Check = __IsExpected<typeof handler>
```

`extends` on object types permits extra properties — there is no excess-property
check at the type level — so an additional named export is structurally fine.

Verified three ways rather than by reading, because "the tests import it fine"
is exactly the evidence Codex flagged as insufficient:

1. `bunx next typegen` regenerated the validator against the branch, then
   `bunx tsc --noEmit` — clean.
2. **Proved the validator is live**, not merely absent: appending
   `export const generateStaticParams = 5;` to the same page produced
   `validator.ts(306,31): error TS2344: … Types of property 'generateStaticParams'
   are incompatible`. The page module *is* being checked; the extra export just
   is not a violation.
3. `bunx next build` — `✓ Compiled successfully`, `ƒ /transcripts/[id]`
   emitted, exit 0.

Rejected on "not reachable on the version we build with", not on "another
mechanism would catch it". See *Follow-ups* for the hygiene half.

## Follow-ups

1. **Move `isSessionLive` out of `page.tsx`** into a sibling module (e.g.
   `_lib/session-live.ts`) imported by both the page and the test. Not a bug on
   Next 16.1.6 (finding 4 above), but Next has rejected extra page exports
   before and could again; the page module is also the one file in the route
   where an extra export costs nothing to avoid. Cosmetic, no behaviour change.
2. **Anchor focus to identity rather than index.** Finding 3 is fixed by
   *resetting* `focusedIndex` on a reshape, which is what every other reshape
   in this file does. Both reviewers noted the better version: store a
   `focusedSeq` and resolve it through the existing seq → virtual-index map
   after each re-derive, so the cursor survives a reclassification on the row
   the reader was actually on. Larger change, touches every reset site.
3. **Content-derived group ids churn on a re-stamp.** A group's id is
   `group-${firstId}-${lastId}`, so a re-stamp that moves its boundaries
   silently reverts an explicitly-expanded group to its default and leaves an
   orphan key in `expandedGroups`. Raised by the Opus reviewer as a judgement
   call and not filed; recorded here because the fix to finding 3 makes the
   re-stamp path more visible, not less. Orphan keys are bounded by the number
   of distinct groupings a session sees.
4. **`_set_route_metrics_headers` serialises the response body twice** to size
   it, so a 12.5k-entry branch map is serialised once for the header and once
   by FastAPI. Bounded and consistent with the other telemetry routes; noted by
   the Opus reviewer and not filed.

## Areas the Opus reviewer cleared

Recorded so nobody re-spends the time. All of these were attacked with the full
suite running (backend, Postgres-backed integration, frontend, `tsc`):

- **Gantt** (`gantt-rows.ts`). 20k linear main-thread chain: 73 ms, all depth 0.
  20k pure-sidechain chain: 50 ms, depth 1 (the `inc = 0` rule refuses to
  inflate depth on a near-linear chain). A 2-node uuid cycle terminates at depth
  1 rather than hanging. Depth assignment is order-independent.
- **Authorization and cost of `GET /sessions/{id}/branches`.**
  `sessions_repo.get_for_user` (ownership-scoped raw SQL) runs *before*
  `_cached_branch_classification`, and the 404 test asserts
  `list_lineage_for_session.assert_not_awaited()` — the session-id-keyed cache
  is never reachable cross-user. Router carries `read_rate_limit_dependency` +
  `api_auth_dependency`; `_MAX_BRANCH_MAP_SEQS` caps the array and the reader
  honours `truncated` by applying positive marks only.
- **`uuid` / `parentUuid` / `isSidechain` exposure.** Bounded by
  `MAX_SUMMARY_LINEAGE_CHARS`; the MCP `search_transcripts` path never reaches
  `_summarize_event_payload`; no consumer enumerates payload keys exhaustively;
  no row renders raw payload JSON.
- **Re-stamp protocol under version races.** Old frontend + new backend and new
  frontend + old backend both degrade correctly. Keying the SWR map on the
  session alone (not the version) is correct and well-tested.
- **The `onSelect` → `onClick` migration itself.** Enter and Space still
  activate: Base UI's `useButton` dispatches a synthetic click for both on a
  non-native composite item. `closeOnClick={false}` is the right Base UI
  equivalent of the old `event.preventDefault()`.
- **`IS_REACT_ACT_ENVIRONMENT`** is set at module scope in the individual test
  files, not in a global setup (`vitest.config.ts` still declares no
  `setupFiles`), and vitest's per-file isolation keeps it from leaking. It is
  not masking act warnings elsewhere. (The new `connect-button.test.tsx`
  follows the same file-scoped pattern.)
- **Narrower-window search control.** `days` is clamped to the backend's
  `ge=1, le=365` before it reaches the SWR key and omitted entirely when unset,
  so `handleRetry` rebuilds the page-1 key byte-identically.
- **Virtualization flattening.** Deep links resolve to the member row via the
  identity-based `groupIdForSeq` + `bySeq`; `handleJumpToSeq` resolves its index
  against exactly the state the next render will be in;
  `aria-activedescendant` only ever names a mounted row.

## Residual risks

- **`classified_at` is a wall clock across processes.** Two API processes with
  skewed clocks could order two classifications wrongly. The window that
  matters is the 30s classification cache and the error is bounded by the skew;
  NTP-managed hosts are far inside it. Equal versions skip the comparison
  entirely, and a tie (`>=`) falls back to the map, which is the previous
  behaviour.
- **The degrade path is now silent rather than wrong.** With the gate in place,
  a `/branches` response whose walk failed leaves the per-page stamps alone and
  says nothing. That is the correct direction — it preserves what the events
  route got right — but the reader still has no banner for "the whole-session
  map is currently unavailable", only for a `degraded` *page*. A reader on a
  session whose map has been failing for a while sees stamps that are simply
  older, with no cue.
- **Finding 2's fix is unexercised in production shape.** The ordering
  comparison only does work when two processes disagree, which today's
  single-process deploy cannot produce. It is covered by unit tests on both
  sides (`test_both_routes_carry_the_ordering_stamp`,
  `does not put an older classification back over newer page stamps`) and by
  nothing else.
- **`focusedIndex` reset is a reset, not a re-anchor.** A reclassification
  arriving while the reader is mid-keyboard-navigation now drops the cursor to
  the top of the visible window rather than moving it to the wrong row. Better,
  still not invisible. Follow-up 2.

## Gates

- `uv run ruff check src tests` — pass
- `uv run ruff format --check src tests` — pass (800 files)
- `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` — **4,327 passed**,
  327 skipped, 6 failed. All 6 are the pre-declared environmental
  `tests/test_gitnexus_integration.py` failures (no GitNexus index in the
  worktree).
- `TELEMETRY_DATABASE_URL=… uv run alembic -c alembic_telemetry.ini upgrade head`
  then `uv run pytest tests/test_telemetry_reader_integration.py --no-cov -q` —
  **8 passed** against the local empty test container (`neura-031-ts2`,
  `127.0.0.1:55442`). No production access.
- `cd frontend && bun run test "src/app/(dashboard)/transcripts" src/lib
  src/components/github src/components/database-views` — **577 passed**, 42
  files. Includes the 9 `database-views` tests this branch repaired and the new
  `connect-button` suite.
- `bunx eslint` on the five touched frontend files — 0 errors, 0 warnings.
- `bunx tsc --noEmit` — clean (0 errors). The `TS2352` casts noted as
  pre-existing on `origin/main` are not present on this branch.
- `bunx next typegen && bunx next build` — `✓ Compiled successfully`, exit 0.
  Run specifically to settle finding 4; not part of the normal gate set.

## DEPLOY NOTES

1. **No migration.** Nothing was added to either Alembic tree. The telemetry
   `upgrade head` above was run only to make the local integration tests
   executable against an empty container.
2. **Deploy the backend before (or with) the frontend.** Both API responses
   widen additively: `EventListResponse` and `SessionBranchMapResponse` each
   gain `branch_classified_at: float = 0.0`. A frontend deployed **ahead** of
   the backend sees the field absent on both sides, both default to `0`, the
   comparison is a tie, and the reader falls back to map-always-wins — i.e.
   exactly the behaviour merged in PR #380, including finding 2's latent
   defect. Correct, not broken, but the finding-2 fix is inert until the
   backend lands. A backend deployed ahead of the frontend is a no-op (the old
   client ignores the field).
3. **Nothing to roll back in data.** Both fixes are read-path only. Reverting
   either commit restores the previous rendering with no cleanup.
4. **Expect fewer re-stamps, not more.** After this change the reader ignores
   any `/branches` response that is `unavailable`/`degraded` or older than the
   stamps it holds. If a dashboard counts re-stamp-driven mutations, the number
   goes down; that is the fix.
5. **If API replicas are ever scaled past 1**, the finding-2 path goes from
   latent to live and the `classified_at` ordering starts doing real work.
   Worth knowing before that setting is changed: the reader will then
   legitimately show slightly older classification on retained pages rather
   than flip-flopping between two caches, and `telemetry.branching.failed`
   remains the signal to watch.
6. **`GET /sessions/{id}/branches` is new and self-scoped.** It 404s for a
   session the caller does not own, ownership is checked before the
   process-global classification cache is consulted, and there is no parameter
   for naming another user's session. No new secret, no new env var, no new
   rate-limit bucket — it rides `read_rate_limit_dependency` with the other
   telemetry reads.
