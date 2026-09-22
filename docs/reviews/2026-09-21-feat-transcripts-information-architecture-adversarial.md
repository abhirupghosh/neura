# Adversarial review — feat/transcripts-information-architecture

- Date: 2026-09-21
- Status: **passed with fixes** (both reviewers ran to completion)
- Reviewers: **Codex CLI** (`codex exec`, model gpt-6-astra, xhigh reasoning,
  cold read) and an independent **Claude Opus 5** reviewer (fresh context, cold
  read, read-only in the worktree). The implementing session did not
  self-review. Resolution was done by a third session that reproduced every
  finding before acting on it.
- Scope: 12 commits vs `origin/main` (`eec321a9..ddd9a4d9`), 51 files — the
  transcripts information architecture:
  - `/transcripts` becomes a grouped Recent-sessions list (Today / Yesterday /
    This week / Earlier) with a facet rail (repo with counts and a "Not linked"
    disclosure, Person locked to You, tool, signals, date window);
  - a new session-row anatomy — title from the first human prompt, tool badge,
    outcome pill, time-first meta line, harness / issue / blocked chips — with
    subagent runs folded under their parent, capped at five inline plus
    "Show N more";
  - additive rollup fields on `GET /api/telemetry/sessions` (turn count,
    duration, derived outcome, errors, child count, issue ref) and the
    `roll_up_children` / `since` / `has_errors` / `has_issue_ref` filters in
    `api_telemetry.py` + `telemetry_repo.py`;
  - the `/repos/<owner>/<name>` Transcripts tab `repo_key` fix and the 3D graph
    demotion; the sidebar rename;
  - analytics presets that stop implying org-wide data to non-admins
    (`ScopeNote` / `ScopeChip` via `can_read_org`), axis ticks scaling to B,
    self-aware user labels;
  - a dev-only `/transcripts-ia-fixture` route and a Playwright spec with
    fold-budget assertions.

  No migrations. Frontend-only apart from the additive telemetry fields — and,
  after this review, one additive change to the *summary* session projection
  (see finding 7).
- Codex caveat: its local shell sandbox failed at startup (`bwrap: loopback:
  Failed RTM_NEWADDR: Operation not permitted`), so it could not run git, read
  the working tree, or execute anything. It reviewed the branch on GitHub at
  `eec321a9...ddd9a4d9` through its GitHub MCP instead. The reviewing session
  verified the local worktree HEAD is `ddd9a4d9` with exactly those 12 commits,
  so the reviewed tree matches — but **no test suite, no browser and no
  database were run by Codex**, and its line numbers are as reported.
- Both reviewers looked for and explicitly cleared authorization bypass and SQL
  injection: every query stays user-scoped and parameterized.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | The new fact-table stand-in in `tests/test_telemetry_repo.py` creates `telemetry_fact_sessions` with `CREATE TABLE IF NOT EXISTS` and a reduced column set, then drops it unconditionally — so against a migrated database the insert violates NOT NULL and teardown drops Alembic's real table | MAJOR | — | **CONFIRMED** — reproduced end to end against a local Postgres carrying migration 004's shape: `NotNullViolationError` on `user_id`, and `to_regclass` NULL afterwards | **Fixed** — `edbeb38e` |
| 2 | `has_errors` is derived from hook blocks / tool denials / stuck loops only, so the "Has errors" facet under-reports sessions whose failures are `error_type='tool_error'` | MAJOR | — | **CONFIRMED as a naming defect, rejected as a predicate change** — widening it would fire on a `Grep` that matched nothing | **Fixed differently** — the toggle now says what it counts (`faa32e04`); a curated tool-failure counter is follow-up 1 |
| 3 | `list_repos_for_user` computes `root_session_count` with an unmirrored parent probe while the list mirrors the selected repo onto its probe, so the rail's count and the list's rows disagree for cross-repo parent/child pairs | MINOR | MAJOR | **CONFIRMED, severity taken as major** — `__none__` is the common case, not an edge: a subagent with no recoverable cwd lands there under a parent that has a repo, so the rail says 0 and the list renders every one of them | **Fixed** — `476ce041` |
| 4 | The fold-budget assertion uses `foldY = listBox.y + 800` instead of the 800px viewport bottom, granting the list an extra viewport of slack | MINOR | — | **CONFIRMED** — measured: the list starts at y=193 and the Yesterday heading ends at y=972, inside `listTop+800 = 993` and 172px below the real fold | **Fixed** — `b4cf3941` |
| 5 | Harness-envelope stripping treats any short leading `[…]` as harness metadata, mangling ordinary prompt text and Markdown links and hanging a false harness chip on the row | MINOR | — | **CONFIRMED** — `[P0] Fix login` → "Fix login" + harness chip; `[README](https://…) explains this` loses its link label | **Fixed** — `cb73444e` |
| 6 | Outcome is rendered as a row pill and described as a facet, but no outcome filter exists anywhere in state, controls, the hook or the query params | MINOR | — | **NOT A DEFECT** — nothing in the rail's copy, state or scope description mentions outcome; see *Rejected* | **Rejected**; the enhancement is follow-up 2 |
| 7 | `sessionRepoLabel`'s canonical rung reads `repo_matched` / `repo_full_name`, but every surface that renders the row fetches `view=summary` and the summary projection carries neither — so the list prints "Not linked · …" beside a rail that names the same repo as linked | — | MAJOR | **CONFIRMED** — `_SESSION_SUMMARY_COLUMNS`, `SessionSummaryRow` and `_row_to_session_summary` all omit them, and `tests/test_api_telemetry.py` pinned their absence as the expected key set | **Fixed** — `2722de76` |
| 8 | The cwd rung requires `repo_owner && repo_name` together, so the ingest-derived `repo_name` is discarded whenever `repo_owner` is NULL and the label falls through to the cwd basename — which for a worktree is the branch directory | — | MINOR | **CONFIRMED** | **Fixed** — `2722de76` |
| 9 | The "Not linked" disclosure prints a count of *repos* in the same fixed numeric column every linked row uses for a count of *sessions*, with no `title` to disambiguate | — | MINOR | **CONFIRMED** | **Fixed** — `faa32e04` |

## Areas both reviewers cleared

No cross-user leak through the roll-up (`_roll_up_children_clause` and
`_CHILD_COUNT_LATERAL` both scope on `user_id`, and
`uq_telemetry_sessions_user_tool_external` makes a client-chosen
`parent_external_id` collision impossible within a user); no injection (`since`
/ `has_errors` / `has_issue_ref` / `repo_key` are bound parameters, `view` is a
`Literal`, and the argument ordering in `list_repos_for_user` is correct); index
coverage is real and the joins are co-located on the Timescale pool, with no
N+1; the orphan / filtered-parent reasoning in the roll-up probe; DST and
future-timestamp handling in the date bucketing; SWR staleness guarded twice
plus "Show N more" surviving revalidation; the sidebar rename breaking no
selector; `formatMetricLabel`'s new B tier; the fixture route's
`NODE_ENV === "production"` → `notFound()` gate; the `/repos/<owner>/<name>`
`repo_key` fix; and the `ScopeNote` / `presetLabel` / `UserPill` admin paths.

## Fixes made

1. **`edbeb38e` — the fact-table stand-in no longer drops the migrated table.**
   The stand-in carries migration 004's three NOT NULL-without-default columns
   (`user_id`, `provider`, `started_at`) so one `_fact()` INSERT satisfies both
   it and Alembic's table; create/drop moved into `_fact_sessions_stub`, which
   drops only a table it created. `TestFactSessionsStubMatchesTheMigratedTable`
   is the drift guard and needs no DSN: it parses migration 004 for its required
   columns, asserts the stand-in and the INSERT name all of them, and drives the
   helper against a recording pool for both the pre-existing and the fresh case.
2. **`476ce041` — the repo rollup counts roots per repo.**
   `_roll_up_children_clause` grows `repo_key_sql`, the same repo mirror
   expressed as a correlated SQL expression rather than a bound literal, for the
   caller that evaluates the predicate once per repo instead of once per
   request. NULL means the `__none__` bucket, so the mirror is a `CASE`. It is a
   module-internal column reference, never caller input, and combining it with
   the bound `repo_name` form raises. Both union halves and the
   no-`telemetry_session_repos` fallback use it.
3. **`2722de76` — the row stops calling a linked repo "Not linked".**
   `SessionSummaryRow` declares the canonical-match trio, the per-request
   registry index now enriches both projections *and* the message-search hits,
   and `sessionRepoLabel` gains a bare-`repo_name` rung between the owner/name
   pair and the cwd basename.
4. **`cb73444e` — harness frames are matched by wording.** A leading bracket now
   has to name a relay (harness / relay / relayed / forwarded / orchestrator /
   workflow / subagent / system-reminder), and a `](` immediately after
   disqualifies it as Markdown. The 120-char bound and the two-frame cap are
   unchanged.
5. **`faa32e04` — two honest numbers in the rail.** The "Not linked" summary
   sums the same `repoFacetCount` the rows above it print and names both
   populations on hover; the error toggle reads "Blocked or stuck" and carries
   its definition in a tooltip.
6. **`b4cf3941` — the fold budget is measured against the viewport.** See
   finding 4 and *Residual risks*.

Every fix carries a regression test that fails without it. Findings 1 and 3 were
additionally checked the hard way: both new tests were run against the unfixed
`telemetry_repo.py` (via `git stash`) and both fail there.

## Verified during resolution

- **Finding 1, reproduced and then fixed against a real database.** A scratch
  Postgres was given migration 004's shape for `telemetry_fact_sessions`;
  before the fix the rollup class failed on insert and left `to_regclass` NULL,
  after it the eight tests pass and the table survives. The module's DSN-less
  path (bare Postgres, stand-in created and dropped) still passes too.
- **Finding 3, replayed.** A parent in `neura` with one child in `worktrees` and
  one child with no repo: `root_session_count` for `worktrees` and for
  `__none__` now equals the row count the list returns for the same key, and
  `neura` still folds its in-repo child away. The generated SQL was dumped and
  read for both union halves and the fallback.
- **Finding 4, measured.** The fixture was driven at 1280×800 through
  Playwright: `listTop=193`, family 258px (of a 260px budget), Yesterday heading
  at y=946.5–972 expanded and 688.5–714 collapsed, exactly two non-family rows
  surviving below the open family above y=800. The new assertions are written
  from those measurements.
- **Finding 5, exercised across the corpus of shapes** — the two harness
  wordings the relay actually emits, a priority tag, a Markdown link, a
  three-frame stack and a 130-char bracket.
- **Gates.** `ruff check` / `ruff format --check` clean; `pytest tests` →
  4577 passed, 361 skipped, 6 failed (all `tests/test_gitnexus_integration.py`,
  environmental); `bun run test "src/app/(dashboard)/transcripts" src/lib` →
  46 files / 802 tests green; `tsc --noEmit` clean; `eslint` clean on every
  touched file; the four Playwright specs in `e2e/transcripts-ia.spec.ts` green
  against a local dev server.

## Rejected

**Finding 6 — "the advertised outcome filter does not exist."** The premise is
not in the code. `session-facets.tsx` contains no occurrence of "outcome" in any
form — not in `SessionFacetValue`, not in the rail's section titles, not in the
scope description, not in any tooltip. The rail advertises Repo, Person, Tool,
Signals (blocked-or-stuck, issue/PR link, show subagent runs) and Date, and
filters on exactly those. `OutcomePill` is row metadata in the same class as the
duration and the turn count: descriptive, never promised as a control. There is
no divergence between what the UI offers and what it can do, so there is nothing
to fix. Wiring an outcome filter is a real feature request and is recorded as
follow-up 2 — but the honest reason for not doing it here is scope, not repair.

**Finding 2, in the form it was filed.** The under-report is real in a literal
reading of the old "Has errors" label, and that half is fixed. The proposed
remedy — folding `error_type='tool_error'` into the predicate — is rejected on
its own merits, not deferred. `tool_error` is stamped on any tool result that
came back an error: a `Grep` that matched nothing, a `Read` of a path that does
not exist yet, a test run that failed on purpose. A facet built on it would
select very nearly every session and filter nothing. The row's own chip already
says "N blocked" / "stuck loop"; the rail now says the same thing, so the two
surfaces agree and neither over-claims. A *curated* tool-failure signal is worth
having and is follow-up 1, where it belongs: behind a maintained counter with a
definition, not behind `is_error`.

## Follow-ups

1. **A curated tool-failure signal on `telemetry_fact_sessions`.** Finding 2's
   real content. It needs a counter maintained by the derivation writer (so the
   list can filter on it without an `EXISTS` over the fact-event hypertable), a
   definition that excludes benign non-zero exits and empty search results, a
   migration and a backfill. Then the rail can carry a second signal beside
   "Blocked or stuck" that means "this session hit failures it did not
   recover from".
2. **An optional outcome filter, end to end.** Facet state → `useTelemetrySessions`
   → query param → repo predicate, with pagination reset and — the part that
   makes it more than a one-liner — parent roll-up eligibility: mirroring
   outcome onto the parent probe the way `since` / `has_errors` /
   `has_issue_ref` already are, or a stuck child under a completed parent
   disappears from the product.
3. **The "Yesterday header above the fold" criterion needs restating or more
   density.** With the fixture's six-row Today, expanding one family puts the
   next bucket's header at y=946 in an 800px viewport. The disclosure's own cost
   is inside budget (258 of 260px) — the header is below the fold because of how
   much Today there is, which no cap can fix. Either the criterion becomes "the
   disclosure costs no more than one family budget" (what the spec now asserts)
   or the row/bucket density has to come down further.
4. **`_list_for_user_scalar`'s roll-up probe.** The degraded path taken when
   `telemetry_session_repos` is missing was not part of this review's findings
   and is unchanged, but it is the one remaining place where a roll-up predicate
   is built by hand rather than through `_roll_up_children_clause`. Worth
   collapsing the next time that function is touched.

## Residual risks

- **The summary projection is no longer the cheapest possible payload.** It
  gained three fields and a registry-index lookup per request. The index is
  built once per request, is cached in Redis with an in-process LRU fallback,
  and `build_registry_index` never raises — an absent GitHub App, a Redis
  outage or a GitHub error all collapse to an empty index and every row simply
  resolves `matched=false`. So the failure mode is the *old* behaviour, not an
  error. `test_summary_view_reduces_serialized_session_bytes` still passes, so
  summary is still materially smaller than full.
- **`root_session_count` will move for some repos on deploy.** That is the
  point of finding 3's fix, but it means a repo that displayed 0 may display a
  non-zero number after this ships, and `/repos/<owner>/<name>` headers change
  with it. No stored value changes; the number is computed per request.
- **Nothing here was run against production telemetry data.** The repo rollup
  fix was verified against a scratch Postgres seeded by hand. The shapes it
  turns on — a subagent in a sibling worktree directory, a subagent with no
  recoverable cwd — are documented in `derive_repo_from_cwd`, not measured in
  prod.
- **The fixture is not production chrome.** The Playwright spec now measures
  against the real viewport, which removes the old slack, but the fixture still
  stacks a gallery caption and note above the list that `/transcripts` does not.
  That makes the spec's absolute positions slightly *pessimistic*, which is the
  safe direction, but it is not a pixel-accurate stand-in for the real page.
- **The harness allowlist is a list.** A relay wording nobody has seen yet will
  not be stripped, and the row will show its envelope. That is the deliberate
  trade against mangling ordinary prompts; adding a wording is a one-word edit
  to `HARNESS_FRAME`.

## DEPLOY NOTES

**No migrations. No operator action is required before or after merging.**

The two things to know:

1. **Backend and frontend should ship together.** The list's repo label now
   depends on `repo_full_name` / `repo_matched` being present on the *summary*
   projection. Frontend ahead of backend degrades to the pre-fix behaviour for
   one deploy window — rows show `<repo_name>` (the new rung) rather than the
   canonical `owner/repo`, never a crash. Backend ahead of frontend is inert:
   three extra JSON keys nobody reads.

2. **Expect repo counts to change, and the facet label with them.** After
   deploy, `root_session_count` counts a subagent whose parent lives in another
   repo as a top-level row *in the child's repo*, so counts for
   "Unattributed" and for worktree-derived repo keys will rise from 0 to match
   the list. The "Has errors" toggle now reads "Blocked or stuck"; the
   `has_errors` query parameter and its predicate are unchanged, so any saved
   link or bookmark keeps working.

If the rail's numbers are queried after deploy, this is the check that the count
and the list agree for a given key:

```bash
# Same key, both surfaces. root_session_count must equal the row count.
curl -s "$API/api/telemetry/repos" | jq '.repos[] | select(.repo_key=="__none__")'
curl -s "$API/api/telemetry/sessions?repo_key=__none__&roll_up_children=true&limit=200" \
  | jq '.sessions | length'
```
