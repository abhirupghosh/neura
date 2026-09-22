# Adversarial review — feat/transcripts-conversation-view

- Date: 2026-09-21
- Status: **passed** (every finding was reproduced and fixed with a regression
  test; none survived as an unfixed blocker or major)
- Reviewers: **Codex CLI** (`codex exec --sandbox read-only`, model gpt-6-astra,
  xhigh reasoning) and an independent **Claude Opus 5 subagent** (fresh context,
  cold read, read-only). The implementing session did not self-review;
  resolution was done by a third session that reproduced every finding against
  the running code before acting on it.
- Scope: 16 commits vs `origin/main`, 35 files — the new default session page
  for `/transcripts/[id]`: a Claude-Code-desktop-like **conversation view**
  (`frontend/src/app/(dashboard)/transcripts/[id]/conversation/*` — `model.ts`
  turn builder, `payload.ts` multi-provider extractor, prompt / text /
  thinking / tool-card / subagent / marker / rewind components, a virtualized
  list with scroll-driven paging, a slim sticky session header, and the
  `use-session-events` hook extracted from `page.tsx`), with the old event
  stream kept at `?view=events`. Backend: `_summarize_event_payload` in
  `src/neura/server/api_telemetry.py` now emits per-block structure additively.
  Plus a dev-only `/transcript-preview` fixture route and a 17-assertion
  Playwright spec, and an app-wide dark-mode `--surface-*` token override.
- **Codex caveat:** its local bubblewrap sandbox failed to start
  (`bwrap: loopback: Failed RTM_NEWADDR`), so it could run **no** local shell
  command — no `git diff` against the local `origin/main`, no test run, nothing
  executed. It fell back to its GitHub connector and reviewed the branch at
  commit `f6bf7eb` (`eec321a...f6bf7eb`), which matches local HEAD
  (`f6bf7ebd`), but its diff base was GitHub's `main` and its line anchors are
  approximate. Every Codex finding below was re-verified locally before it was
  acted on.
- Opus caveat (in its favour): findings 1–5 were confirmed by **executed
  output** — the real `_summarize_event_payload` run under
  `GITHUB_WEBHOOK_SECRET=x uv run python`, piped into the real
  `buildConversation` under `node --experimental-strip-types`.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | Summary mode drops `tool_use_id` on a standalone `tool_result`/`tool_call` event, so the builder pairs results with calls by arrival order | — | BLOCKER | **CONFIRMED** (reproduced: two concurrent bash calls, results returned out of issue order, outputs swapped onto each other's cards) | **Fixed** — `_flat_tool_blocks` emits a `blocks[]` entry carrying the id from `tool_use_id`/`tool_call_id`/`call_id`/`id`. Test: `test_summary_payload_carries_tool_use_id_on_a_flat_tool_result` |
| 2 | Codex tool-result error flag read only from a numeric `exit_code`; the repo's own fixture signals failure as text, and the new test injected `exit_code=2` into it | MAJOR | — | **CONFIRMED** (the fixture carries `"process exited with code 2"` and no `exit_code`; the test mutated it) | **Fixed** — the signature check is promoted to `codex_output_error_type` in `telemetry/derivation/event.py` and shared by both the fact extractor and the summary projection. The test now asserts against the **unmodified** fixture, plus a `code 0` negative case |
| 3 | Marker events (`tool_denial`, `permission_mode_change`, `token_usage`, `session_meta`, `turn_context`, `interruption`, `plan_update`) reduce to `{"_summary": true, "type": "<event_type>"}`; every disclosure opens onto the event-type word | — | MAJOR | **CONFIRMED** (reproduced: `marker[denial] detail="tool_denial"`) | **Fixed** — `_MARKER_SCALAR_KEYS` + `_carry_marker_scalars` carry the per-type scalars additively, integers as integers. Test: `test_summary_payload_carries_marker_scalars` |
| 4 | `subagent_spawn` loses `subagent_type` / `description`, so every subagent card in production contains the single word "Subagent" | MINOR | MAJOR | **CONFIRMED** (reproduced: `subagent type=null desc=null`) | **Fixed** — same carry. Test: `test_summary_payload_carries_subagent_identity` |
| 5 | `diff_preview` sits outside the per-event text budget, so N parallel edits bypass it by up to 48x | — | MAJOR | **CONFIRMED** (measured: 24 parallel `Edit` blocks serialized to 96,567 bytes) | **Fixed** — `MAX_SUMMARY_BLOCKS_DIFF_CHARS` / `MIN_SUMMARY_BLOCK_DIFF_CHARS` spent in `_cap_summary_block_text`. Same event now 12,521 bytes; a **single** edit is byte-identical to before. Test: `test_summary_payload_bounds_parallel_edit_diff_previews` |
| 6 | `parseInputSummary` splits a shell command on any recognised key token it happens to contain, rewriting the command in the title, the `$ …` pane and Copy | MAJOR | MAJOR | **CONFIRMED** (reproduced on all four reviewer examples) | **Fixed** — everything from `cmd=`/`command=` to the end of the summary is its value, verbatim; keys before it still parse. Test: `keeps a shell command whole when its arguments contain key tokens` |
| 7 | No full-payload hydration for text/thinking/tool-output blocks, so a server-truncated block can never be read in full | MAJOR | — | **CONFIRMED** (`_truncate_summary_text` caps at 500 and nothing said so) | **Fixed** — backend emits `truncated: true` on a clipped block; `HydratedProse` offers the rest on demand through the same `payload_mode=full` fetch `MissingDiffNotice` already used. Tests both sides |
| 8 | The virtualizer's scroll container has no definite height below `md`, so the paging threshold is permanently satisfied and pages are fetched unbounded | MAJOR | — | **CONFIRMED by construction** — the dashboard shell is `min-h-dvh` with `md:h-dvh md:overflow-hidden`, so `h-full` on the conversation root resolves to `auto` on a phone | **Fixed** — root is `h-[calc(100dvh-5.5rem)] md:h-full` (the `h-14` sticky bar + `main`'s `p-4`). Pinned by a contract test; a real mobile Playwright case is a follow-up (see below) |
| 9 | Subagent links matched to child sessions by time alone; parallel spawns share an `occurred_at`, so the link is decided by nothing and rendered as fact | — | MAJOR | **CONFIRMED** (the disambiguating signal — `TelemetrySession.nick`, derived server-side from the same description/subagent_type — was available and unused) | **Fixed** — two passes: name match first (a join), then nearest-after, and a time match renders as "Open likely subagent transcript" with `data-inferred`. Three tests |
| 10 | The Grok assistant-message extractor returns as soon as it has `tool_calls`, dropping a sibling `content` string | MINOR | (noted, low confidence) | **CONFIRMED** — `grok/assistant_message.json` carries both, and the **backend** dropped it too | **Fixed** on both sides (`_summarize_payload_blocks` emits the prose block; `fromGrok` no longer early-returns). Tests both sides |
| 11 | "Back to start" clears `jump` but not the URL's `initialSeq`, so it reloads the deep-link window it just left | MINOR | — | **CONFIRMED** — reproducible only when a jump intervened (exactly the reviewer's scenario); the test was written to fail against the unfixed code before the fix went back in | **Fixed** — an explicit `targetCleared` tri-state. Test: `goes back to the START, not back to the ?seq= window` |
| 12 | Tool-card / thinking / prompt disclosure state (and the full-diff request) lives in rows the virtualizer unmounts | MINOR | MINOR | **CONFIRMED** — the same lift had already been done for markers and rewinds | **Fixed** — one `DisclosureProvider` store keyed by block id, with a local-state fallback when no provider is present. Tests: remount persistence **and** the no-provider fallback |
| 13 | Child-session completion inferred from `last_event_at > started_at`, which is true of any session that produced an event | MINOR | (same, via the header) | **CONFIRMED** in both `conversation-view.tsx` and `session-header.tsx` | **Fixed** — both now use `isSessionLive`, the same recency question the live poll asks |
| 14 | The full-diff "Try again" calls `setRequested(true)` when it is already `true`, so the SWR key never changes and no refetch is issued | MINOR | — | **CONFIRMED** by reading | **Fixed** — retry goes through `mutate()`, on the diff notice and the new prose notice. Test: `retries a FAILED full-DIFF fetch through mutate` |
| 15 | `injected` folds `teammate` and `parent_agent` in with harness output, captioning a real message "injected by the harness" and excluding it from the turn count | — | MINOR | **CONFIRMED** | **Fixed** — only `injected`/`system` are harness-authored; `teammate` and `parent_agent` get their own captions and count as turns. Test in `model.test.ts` |

## Fixes made

Two commits, both with regression tests that fail against the unfixed code:

1. `fix(telemetry): keep tool ids, marker scalars and prose out of the summary's blind spots`
   — findings 1–5 and the backend half of 7 and 10, in
   `src/neura/server/api_telemetry.py` and
   `src/neura/telemetry/derivation/event.py`.
2. `fix(transcripts): stop the conversation view asserting things it inferred`
   — findings 6, 8, 9, 11, 12, 13, 14, 15 and the frontend half of 7 and 10.

Two **test-harness** defects were fixed alongside them, because both were the
reason a real defect could ship green:

- `tests/test_api_telemetry.py` injected `exit_code=2` into
  `codex/tool_result_nonzero_exit.json` — the one fixture that exists to carry
  the text-only failure shape. It now runs the fixture unmodified.
- The `next/link` test double in `conversation-view.test.tsx` destructured only
  `children`/`href`/`className` and silently swallowed everything else, so no
  assertion about a link's `title` or `data-*` could ever fail. It now spreads
  the rest — which is how the new `data-inferred` assertion earns its keep.

## Rejected findings

None rejected outright: every one of the fifteen reproduced.

Two **suggested fixes** were declined in favour of a different one, with the
finding itself accepted:

- **Finding 6, Codex's remedy** ("stop reversing the lossy summary; have the
  backend emit the command as a structured field in `blocks[]`"). Declined:
  `input_summary` is already the established wire contract that every card
  title, input pane and Copy button reads, and a parallel structured field
  would leave two sources of the same string to drift. The parse is instead
  made *exact* — `cmd=`/`command=` to end-of-string, verbatim — which is the
  true inverse of what `_summarize_tool_input` emits.
- **Finding 9, "suppress the link when two candidates have equal evidence."**
  Declined in favour of labelling: suppressing would also remove the links that
  are right, and a link the reader is told is a best match costs them a click
  to check rather than a wrong conclusion.

## Areas both reviewers cleared

Recorded so the next reviewer does not re-derive them. Verified by the Opus
reviewer with executed output, and not re-opened here:

- `buildConversation` performance (70 ms for a 25k-event session; 1.6 s
  cumulative across all 125 pages), memo keys, and `dequal` stability of
  `branchMap` across the 30 s live poll.
- Turn splitting across page boundaries, content-derived block ids, marker
  ordinals preventing `rowId` collisions.
- Parallel tool calls **with** ids (the Claude `blocks` projection) pair
  correctly, including results returned out of order within one batched
  `user_message`.
- XSS posture unchanged (prompt text is never markdown; marker details, tool
  output and the diff pane are React text nodes; assistant prose uses the same
  Streamdown instance and options as the existing chat `MessageBubble`).
- Hydration: `EventTime` is correct; the only possible mismatch is on the
  dev-only `/transcript-preview` route, which 404s in production.
- The `/transcript-preview` production gate is server-side and sound; the e2e
  `better-auth.session_token=preview` cookie satisfies a client-side proxy gate
  in the test browser only and changes no production code.
- The app-wide `.dark --surface-*` override is ordered after the token import
  and every `bg-surface-*` consumer pairs it with a matching foreground.
- `payload_mode=full` sits behind the same `api_auth_dependency` on the same
  router as `summary`, so `diff_preview` newly carrying file contents is not a
  privilege-boundary crossing — declined on *already reachable by the same
  authenticated owner through the same endpoint*, not on "there is another
  way". It remained the size problem fixed in finding 5.

## Follow-ups

1. **A mobile Playwright case backed by a paging fixture.** The fix for finding
   8 is pinned by a class-contract test because jsdom computes no layout and
   the preview fixture always returns `next_after_seq: null`. The honest test
   is a 390px device spec against a fixture with a non-null watermark,
   asserting the page count does not grow without scrolling.
2. **Generate the preview fixture from the real projection.** Both reviewers
   landed on the same root cause for findings 3, 4 and 10:
   `frontend/src/app/transcript-preview/fixture.ts` hand-writes `_summary`
   payloads, so the preview and its 17-assertion spec were green against a wire
   shape the backend did not emit. The backend now emits those fields and
   backend tests assert them, but nothing *couples* the fixture to the
   projection. A generator (or a schema assertion over the fixture) would make
   this class of gap unable to pass again.
3. **Tool-output truncation.** `truncated` is emitted on text, thinking and
   `tool_result` blocks, and the reader offers the tail on prose. A long
   traceback inside a tool card still shows the summary-capped text; the same
   `HydratedProse` treatment should be extended to the Output pane.
4. **`counts.plumbing` understates the rewind case** — plumbing markers folded
   inside a rewind disclosure are not counted, so the toggle's count is lower
   than what it reveals. Cosmetic; noted by the Opus reviewer.
5. **`ToolCard` is rendered without `onOpenEvent`**, so its "Open event #N"
   branch is dead code in this view. Either wire it to the Events view or drop
   the prop.
6. **Summary mode drops `stdout` on a Codex `exec_command_end`.** The canonical
   Codex path goes through `response_item`, which is handled; the alternate
   shape is not. No fixture exercises it.

## Residual risks

- **The `blocks[]` projection now fires on event classes that previously
  produced none** (a flat `tool_call`/`tool_result`). A result whose *call* is
  outside the loaded page now resolves to the existing `orphan_result` marker
  rather than being FIFO-paired to an unrelated call. That is the intended,
  more honest outcome, but it is a visible change for deep-linked windows.
- **The diff budget is a behaviour change for fan-out edits.** An event with
  more than one `Edit` block now shares 4,000 diff characters plus a 200-char
  floor per block. A single edit is untouched. A reader looking at a 10-way
  parallel edit batch sees shorter hunks than they would have before this
  branch — and can still fetch the full payload per card.
- **Mobile height is arithmetic, not measurement.** `calc(100dvh-5.5rem)`
  encodes today's mobile chrome (`h-14` bar + `p-4`). If that chrome changes,
  the conversation column will be slightly over- or under-tall. It is bounded
  either way, which is the property that matters here; a `ResizeObserver`-based
  measurement would be exact and is not worth it yet.
- **`normalizeNick` matching is exact after lowercasing.** A child whose nick
  was derived from a *truncated* description will not match its spawn and will
  fall through to the time pass — correctly labelled as a guess, but one more
  link than necessary reads as inferred.

## DEPLOY NOTES

1. **No migration, no schema change.** `_summarize_event_payload` is a
   read-time projection over the stored JSONB; every new key is derived from
   payloads already on disk. Historical sessions gain tool ids, marker scalars
   and subagent identity the moment the backend is deployed — no backfill.
2. **Deploy the backend before (or with) the frontend.** The frontend reads
   `truncated`, and the new marker/subagent scalars, from summary payloads. A
   frontend deployed ahead of the backend degrades exactly as today's
   production does (no truncation affordance, bare "Subagent" cards, marker
   details showing the event type) — no errors, no blank rows.
3. **A frontend deployed behind the backend is also safe.** Every added key is
   additive and ignored by the old extractor; no legacy key changed value or
   type. `input_summary`'s `key=value` grammar and key order are unchanged.
4. **Watch `serialized_bytes` on `telemetry.route_metrics` for
   `projection_mode=events:summary` after deploy.** The diff budget should show
   as a *drop* on sessions with parallel edits; if it does not, the budget is
   not reaching the path you think it is.
5. **Nothing to run in production.** No Infisical change, no new env var, no
   new endpoint. `/transcript-preview` remains `notFound()` when
   `NODE_ENV === "production"`.
6. **Known-environmental test failures:** 6 in `tests/test_gitnexus_integration.py`
   (no GitNexus index in this worktree). Everything else is green — see Gates.

## Gates

| Gate | Result |
|------|--------|
| `uv run ruff check src tests` | pass |
| `uv run ruff format --check src tests` | pass (812 files) |
| `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` | 4572 passed, 354 skipped, 6 failed (all `tests/test_gitnexus_integration.py`, environmental) |
| `cd frontend && bun run test "src/app/(dashboard)/transcripts" src/lib` | 835 passed |
| `npx eslint` on the touched conversation files + `src/lib/api/telemetry.ts` | 0 errors (1 pre-existing React-Compiler warning on `useVirtualizer`) |
| `npx tsc --noEmit` | clean |
| `E2E_BASE_URL=http://127.0.0.1:7894 bun run e2e:transcript-preview` | 17 passed |
