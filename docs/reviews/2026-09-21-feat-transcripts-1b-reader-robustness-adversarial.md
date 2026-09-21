# Adversarial review — feat/transcripts-1b-reader-robustness

- Date: 2026-09-21
- Status: **passed** (both reviewers ran to completion; Codex on the second attempt)
- Reviewers: **Codex CLI** (`codex exec --sandbox read-only`, model gpt-6-astra,
  cold read) and an independent **Claude Opus 5 subagent** (fresh context, cold
  read). The implementing session did not self-review. Resolution was done by a
  third session that reproduced every finding before acting on it.
- Scope: 7 commits vs `origin/main`, 24 files — server-side rewind/abandoned
  branch classification (`src/neura/telemetry/branching.py`) stamped on
  `GET /sessions/{id}/events`, a new `GET /sessions/{id}/search` with keyset
  pagination and snippet offsets, a virtualized event list
  (`@tanstack/react-virtual`), `body_scan` `timed_out` surfacing, and retry
  affordances.
- Codex caveat: its bubblewrap sandbox could not create user namespaces, so the
  first attempt produced no findings. The successful run was given the full
  `git diff origin/main...HEAD` on stdin rather than the checked-out tree, so
  its file:line anchors are derived from hunk headers and are approximate.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | Survivor sibling `kids[-1]` chosen by file position alone, never vetted — a late hook/tool_result sibling stands in as "the surviving conversation" and inverts the classification | MAJOR | BLOCKER | **CONFIRMED — and worse than either reviewer found** | **Fixed** — survivor now clears the same `is_rewind_shaped` bar as the abandoned candidates, *plus* new rule (e5) below, which is what the real-world case actually needs |
| 2 | Duplicate uuid resolves to the FIRST occurrence, re-parenting re-appended blocks onto an ancestor thousands of seqs earlier and manufacturing a branch point | — | MINOR | **CONFIRMED** (6 of 87 local transcripts carry duplicate uuids; one carries 1,691) | **Fixed** — resolves to the nearest *preceding* occurrence via `bisect`; no preceding copy ⇒ the row is a root |
| 3 | `snippet_offset` is a Python code-point index consumed by JS `String.slice`, which indexes UTF-16 | MINOR | MINOR | **CONFIRMED** | **Fixed** — offset contract is explicitly UTF-16 code units, converted server-side; `match_length` returned alongside it |
| 4 | `matchLength = query.length` disagrees with the backend's whitespace-collapsed needle | — | MINOR | **CONFIRMED** | **Fixed** — server returns `match_length`; client falls back to a collapsed-query length for older responses |
| 5 | Pending jump target resolved through `visibleItems`, so a hit whose match lies outside the 500-char summary can never be resolved after its window loads | MAJOR | — | **CONFIRMED** | **Fixed** — following a hit suspends the in-page filter for that query, and the target also resolves against unfiltered `events`. The test that cleared the query first now keeps it |
| 6 | `?seq=` deep link outside the loaded window is a silent no-op | MAJOR | MINOR | **CONFIRMED** | **Fixed** — URL targets take the same load-around path as search hits, ref-guarded against looping. The test asserting the no-op as intended is replaced |
| 7 | Custom `scrollToFn` ignores `_options`, discarding `adjustments` and `behavior` | MINOR | — | **CONFIRMED** against `@tanstack/virtual-core` source | **Fixed** — extracted as `scrollElementTo`, applies `offset + adjustments` and forwards `behavior` |
| 8 | Branch cache bounded by entry count, not by the per-seq dicts each entry holds | — | MINOR | **CONFIRMED** — 558 MB measured with `tracemalloc` at the ceiling | **Fixed** — second bound on total mapped seqs (~35 MB) plus an expired-entry sweep on insert |
| 9 | Branch classification taken from the latest page only; already-accumulated pages keep their original stamps | MAJOR | — | **CONFIRMED, severity reduced to minor** | **Follow-up** — see *Rejected / re-scoped* below. The source comment that claimed it self-corrects was wrong and is fixed |
| 10 | `ForkGroup` renders every member while the virtualizer treats the fork as one item, so expanding bypasses virtualization | MAJOR | — | **CONFIRMED, severity reduced to minor** | **Follow-up** — see *Rejected / re-scoped* below |

## What finding 1 actually was

Both reviewers identified the defect and both proposed the same fix: vet the
survivor with the existing (e2)/(e3)/(e4) rules. **That fix is necessary but not
sufficient**, which only showed up under reproduction.

The real shape, read out of `~/.claude/projects/.../da7a68eb…jsonl` (1,723
rows): node `f86492f2` (seq 613, a user message) has two children — seq 614, the
live conversation running 11:24:00→12:03:14, and seq 1014, a `stop_hook_summary`
chain flushed to the *tail* of the file. The hook chain is not a leaf: the next
real user turn (seq 1027, 12:03:18) threads off the end of it. So the hook
subtree is substantive, conversational and not a sidechain — it clears every
vetting rule the reviewers proposed, and 311 events of genuine work stay
classified as abandoned.

What separates them is **wall time**. The two subtrees both span
11:23:57→12:03:18: they run *concurrently*, which a rewind never does (the user
watched one branch finish, hit Esc-Esc, and only then did the other begin).
Measured across 87 local transcripts, 192 of the 200 detected forks had a
survivor that *started before the branch it supposedly replaced*.

So the fix is three parts, not one:

1. **Survivor vetting** (`is_rewind_shaped` applied symmetrically), and a branch
   point whose every child is a side-line is skipped entirely.
2. **Rule (e5), temporal disjointness** — the abandoned subtree must finish
   before the surviving subtree starts. `occurred_at` is now projected in
   `list_lineage_for_session` (a plain column, free next to the JSONB detoast
   that already dominates that query) and passed through `classify_branches` as
   an optional field, so an older three-column caller simply gets the relaxed
   answer rather than silence.
3. **Survivor chosen by latest subtree start** rather than highest seq, so a
   genuine rewind that shares its branch point with a deferred hook chain is
   still classified.

Measured effect on the same 87-transcript corpus (145,905 rows):

| | before | after |
|---|---|---|
| events classified abandoned | 4,915 (3.4%) | 119 (0.08%) |
| forks detected | 200 | 5 |
| forks with a `hook_event` "survivor" | 187 | 0 |
| forks whose survivor *predates* the branch it replaced | 192 | 0 |
| transcripts tripping the honesty guard | 0 | 0 |

All 5 surviving forks are temporally coherent — the survivor starts after the
abandoned branch finishes. Three have a `user_message` survivor (the rewind
shape); two have a `tool_result` survivor separated from the abandoned branch by
~25 minutes, which is consistent with a resumed session rather than an artifact. The 50% `MAX_ABANDONED_FRACTION` guard never fired in either
direction — it cannot catch this class of error, which is exactly why the
positive rewind signal has to carry the weight.

## Fixes made

Commit `4c3d8523` — `fix(telemetry)`:

- `src/neura/telemetry/branching.py`: symmetric `is_rewind_shaped` vetting;
  rule (e5) temporal disjointness; survivor selected by latest subtree start;
  duplicate-uuid resolution to the nearest preceding occurrence. Subtree
  aggregation restructured into a `_Stats` dataclass so the conversational flag
  and the time span are folded into the existing post-order pass — this also
  removes a per-candidate `_descendants` walk that was O(nodes × branch points).
- `src/neura/db/repositories/telemetry_repo.py`: `occurred_at` projected in the
  lineage read; `_session_snippet` returns `(snippet, utf16_offset,
  match_length)`; case-insensitive location via `re` rather than `str.lower()`,
  which is not length-preserving for every character (U+0130) and would shift
  the offset it reports.
- `src/neura/server/api_telemetry.py`: `match_length` on
  `SessionEventSearchHit`; branch cache bounded by mapped seqs and swept on
  insert; the inaccurate "corrects itself on the next page" comment replaced
  with what actually happens.
- Regression tests: `TestSurvivorIsVettedToo` (3), `TestTemporalDisjointness`
  (5), `test_reappended_block_does_not_manufacture_a_branch_point`,
  3 snippet-offset tests, 2 cache-bound tests. Every one was confirmed to FAIL
  against the pre-fix code; two early drafts passed for the wrong reason (the
  honesty guard, and a shape that did not exercise the aliasing) and were
  rewritten.

Commit `92a86792` — `fix(transcripts)`:

- `[id]/page.tsx`: filter suspension on jump (`filterSuspendedFor`), unfiltered
  target resolution, deep-link load-around effect.
- `_components/event-list-virtual.tsx`: `scrollElementTo` extracted and honouring
  `adjustments`/`behavior`.
- `_components/session-search-panel.tsx`, `lib/api/telemetry.ts`: server-reported
  `match_length`, documented as UTF-16 code units.
- Tests: 2 tests that locked in the defective behaviour were replaced; 5 added.
  4 of the 5 confirmed to fail pre-fix.

## Rejected / re-scoped findings

No finding was rejected as unreal. Two were confirmed but re-scoped from major
to minor, with the reasoning recorded here rather than silently downgraded.

**Finding 9 — stale branch stamps on retained pages.** Real. The failure needs a
live session, a rewind landing, the 30s cache TTL expiring, and the reader
paging across that boundary without reloading. Two things bound it: the error
direction is the *cheap* one this module is explicitly designed around — an
event that should be collapsed renders inline (phantom work shown), never real
work hidden — and it clears on reload. The safe fix is a protocol change (a
classification version plus a whole-session seq→classification map, re-stamping
every accumulated page) rather than a patch; fork `start_seq`/`end_seq` ranges
are **not** a safe substitute, because a fork's span can contain non-member seqs.
That belongs with the Lane-A paging work. What *was* wrong and is now fixed is
the source comment asserting the staleness self-corrects on the next page.

**Finding 10 — expanded fork groups bypass virtualization.** Real, but bounded
and not a regression. A fork item's `events` are only the abandoned events
currently *loaded* in the browser (≤ pages × 200), not the whole fork; before
this branch the entire stream mounted unvirtualized anyway, so an expanded group
of N rows cost exactly the same. Codex's 10,000-row scenario additionally
requires ~50 "Load more" clicks on a session that is mostly abandoned. The
search auto-expand path cannot reach it at all: when searching, the stream is
derived from `matchedEvents`, so an expanded fork contains only matches. After
finding 1's fix, forks in real data are rare and small (5 forks across 145k
rows, largest 85 events). The second half of the finding — a deep link into a
large expanded group scrolls to the group wrapper rather than the member — is
genuine and is what makes this worth doing eventually; the fix (flattening
expanded groups into virtual items with a seq→virtual-index map) restructures
the stream model and touches plumbing groups, keyboard nav and deep links
together, which is too much to land as a review patch on top of the work that
just built them.

## Follow-ups

1. Version the branch classification and re-stamp accumulated pages (finding 9).
2. Flatten expanded fork/plumbing groups into virtual items with a
   seq→virtual-index map, so mounted row count stays bounded and `scrollToIndex`
   can target a member (finding 10).
3. Browser-level verification of scroll anchoring with variable-height groups.
   `scrollElementTo` is unit-tested, but happy-dom reports a zero scroll box, so
   the end-to-end anchoring behaviour is not covered by the vitest suite.

## Areas both reviewers probed and cleared

Parallel tool-call interleaving (overlapping subtrees correctly stay active);
compaction boundaries (`parentUuid: null` mid-file becomes a new root); cycles,
self-parents and 25k-node chains (explicit-stack DFS over a spanning forest);
non-Claude tools (lineage read gated on `tool == "claude"`, `MIN_LINEAGE_ROWS`
returns `unavailable`); branch-cache cross-user leakage (the route's
404-if-not-owned check runs before the cache is consulted); LIKE-escape
correctness (`_ilike_contains_pattern` escapes `\`, `%`, `_`; the `position()`
needle is the unescaped literal); statement-timeout degradation to
`branching="unavailable"` / `scan="timed_out"` rather than 5xx; API
back-compatibility (`branch`/`fork_id`/`forks`/`branching` all additive with
defaults; the MCP `search_transcripts` tool goes through
`search_messages_for_user`, untouched); virtualization identity keying,
zero-box measurement fallback, and `(index, nonce)` scroll de-duping.

## Residual risks

- **Rule (e5) depends on `occurred_at`.** It is `NOT NULL` in the schema and is
  now always projected, so production always has it. A caller passing the older
  lineage shape gets the pre-(e5) discrimination, which can still mistake a
  deferred hook chain for a rewind. Unparseable and mixed aware/naive stamps are
  covered by tests and relax the rule rather than raising.
- **Timestamps come from the transcript**, so a machine with a stepping clock
  could in principle produce a survivor that appears to predate its abandoned
  sibling and suppress a real rewind. That is the safe direction (phantom work
  shown, not real work hidden).
- **The classifier is now stricter.** 5 forks across 145k rows means genuine
  rewinds are rarer in the UI than the previous build suggested. That is the
  point — the previous number was 200, of which 195 were artifacts — but it does
  mean the fork-collapsing UI gets much less exercise from real data than the
  branch's own tests imply.
- **Validation corpus is one machine's transcripts** (87 files, 145,905 rows,
  Claude only). Sessions from other Claude Code versions or other agent runtimes
  are not represented.

## Gates

- `uv run ruff check src tests` — pass
- `uv run ruff format --check src tests` — pass (798 files)
- `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` — **4,202 passed**,
  323 skipped, 6 failed. All 6 are the pre-declared environmental
  `tests/test_gitnexus_integration.py` failures (no GitNexus index in the
  worktree).
- `cd frontend && bun run test "src/app/(dashboard)/transcripts" src/lib` —
  **379 passed**, 32 files.
- `bunx eslint` on the 6 touched frontend files — 0 errors, 1 pre-existing
  React-Compiler warning on `useVirtualizer`.
- `bunx tsc --noEmit` — 4 `TS2352` errors, all pre-existing `as ReturnType<…>`
  casts in `page.test.tsx` that this branch only displaced.

No Postgres was available, so the real-database integration module
(`tests/test_telemetry_reader_integration.py`) skipped, per the no-production-
access constraint. See DEPLOY NOTES.

## DEPLOY NOTES

1. **No migration.** `occurred_at` is an existing `NOT NULL` column on
   `telemetry_events`; only the `SELECT` list of `list_lineage_for_session`
   changed. Nothing to run before or after merge.
2. **Run the Postgres-backed reader integration tests once on an environment
   that has a DSN** — they skipped here. They are the only coverage that
   exercises `list_lineage_for_session`'s new projection and
   `search_in_session`'s SQL against a real server:
   `TELEMETRY_DATABASE_URL=… uv run pytest tests/test_telemetry_reader_integration.py -q`
3. **API response shape widened, additively.** `SessionEventSearchHit` gains
   `match_length` (defaults to `0`). The frontend treats it as optional and
   falls back to a collapsed-query length, so a frontend deployed ahead of the
   backend is correct for whitespace-free queries and only mis-lengths the
   highlight for queries containing a run of whitespace. No ordering constraint
   between the two deploys.
4. **Expect the abandoned-event count to drop sharply** on any dashboard or
   alert watching it — roughly 40× on the validation corpus (3.4% → 0.08% of
   events). That is the fix, not a regression. If a session that previously
   rendered large collapsed "undone by a rewind" groups now renders them inline,
   that is the corrected behaviour.
5. **Watch `telemetry.branching.degraded`** after deploy. It did not fire on any
   of the 87 validation transcripts before or after; a new occurrence means the
   classifier is meeting a threading scheme this corpus does not contain.
6. **Memory ceiling for the branch cache is now bounded** at ~35 MB
   (`_BRANCH_CACHE_MAX_MAPPED_SEQS = 200_000`) rather than ~558 MB. If API pods
   were sized against the old worst case, they can be revisited — but nothing
   needs to change for this deploy.
