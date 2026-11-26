# Bug Journal

A living document where agents log bugs they encounter and fix. Each entry captures the root cause, the fix, the reviewer comment that triggered it (if any), and — critically — the lesson learned so future agents avoid repeating the same mistakes.

This file is a local cache. The source of truth is the GitHub Issue on `abhirupghosh/neura` (bug entries are added as comments on the relevant issue). Read this file at the start of any implementation task. When you fix a bug, run `/log-bug` to log it to both the GitHub Issue and this journal.

---

## Entry Format

```
### BUG-<NNN>: <one-line summary>
- **Date**: YYYY-MM-DD
- **Commit**: <short hash>
- **File(s)**: <affected files>
- **Root cause**: <what actually went wrong>
- **Fix**: <what was changed>
- **Lesson**: <what to do differently next time>
- **Triggered by**: <reviewer name + comment summary, or "self-discovered">
- **Tags**: <e.g., async, pydantic, sqlalchemy, testing, imports>
- **Issue**: `owner/repo#number`
```

---

## Recurring Patterns

Rules codified because three or more logged bugs share the root cause. Check
new work against them before review does.

### Redact before you transform (BUG-012, 013, 015, 016, 017, 018, 023)

Every leak in the transcript and digest work came from text losing the context
a redaction rule needs *before* redaction ran: a cut (preview clipping, a
validator's middle-clip, a fixed-length ingest preview), a join (collapsed
whitespace, glued blocks), or a serialisation (flattened JSON, box-drawn
tables). The rule:

- Redact the original text, on its original line structure, before anything
  can cut, join, collapse, serialise or clip it — validators and SQL `left()`
  included.
- Text that was already cut raw (stored previews) loses its trailing partial
  token before it is redacted (`redacted_cut.drop_partial_token`), wherever it
  is read.
- Legacy rows may already have lost structure: read-time redaction assumes the
  weakest shape.
- A field stored raw next to a redacted copy of itself (a digest's top-level
  `repo_owner` / `repo_name` / `branch` beside `artifacts`) is redacted on the
  way out by the *same* helper that made the copy, inside the reader that
  claims to return redacted rows — never by a second copy of the rule in a
  route (BUG-023, BUG-024).

### Decide whether a failure is the item's or its dependency's (BUG-017, 018, 019, 020)

A queue that blames every failure on the item it was processing turns one
dependency outage into a backlog of give-ups; one that blames every failure on
the dependency lets a single poisoned item stop every run. The rule:

- A failure that names the dependency (auth, account, model refused) stops
  the run and charges nobody.
- An ambiguous failure (retries exhausted, a timeout, a uniform rejection) is
  decided from evidence across the batch, after the whole batch settles: the
  dependency's only when nothing else got through and several failed the same
  way; otherwise the item's.
- Even the dependency's failures must move the items back (without counting
  an attempt), so the same items cannot hold the front of the queue. An
  outage deferral is capped (past the cap it counts as an attempt); a
  capacity refusal (429) is never an attempt and never capped, so it keeps
  its own counter and always moves the item back, doubling to a ceiling.
  Two kinds of deferral never share one counter: the uncapped kind would use
  up the capped kind's allowance, and past the cap would stop moving at all.
- Spend is reserved when committed and settled per call, whatever the outcome.

### Classify every failure at an HTTP edge (BUG-022, 023, 024, 025)

Four review rounds in a row on the digest export found the same defect class:
an exception nobody classified reached the client as a bare 500, a client
mistake surfaced as a server error, or a value the server built went back
through a validator that blames the client. The rule, for every route an
unattended client consumes:

- Validate shape before parsing, and do the same arithmetic (rewinds, time
  zone conversions) the code will later do with the value, so a bad input is
  a 400 up front, never a 500 halfway through. Include `RecursionError` from
  any parser of client or stored JSON.
- Treat a present-but-empty parameter as absent at the edge.
- Map pool exhaustion, connection loss, `OSError`, timeouts (via the shared
  `_is_query_canceled`, which walks the cause chain) and SQLSTATE class 53 to
  a retryable 503 with a machine-readable signal (a stable header plus
  `Retry-After`), never only a `detail` string a client would have to match.
- An item the feed cannot serve is a loud, non-transient 503 naming it,
  carrying a code that says "page an operator", never a skip.
- Never send a server-built value back through a client-facing validator:
  pass the decoded value, and make every value the server hands out one it
  accepts back.

### The epoch-0 placeholder means "unknown", never 1970 (BUG-007, 017, 031)

The code-telemetry daemon stamps a line with no timestamp (and no timestamped
neighbour in its upload chunk) with `1970-01-01T00:00:00Z`. Most Claude
sessions carry a few; every Grok history line is one. Three times a reader or
writer treated it as a real time: fork candidates keyed on `started_at`
(BUG-007), idleness read `last_event_at` (BUG-017), and ingest made it the
session start, which then fed a 56-year duration (BUG-031). The rule:

- Test with `neura.telemetry.timestamps.is_real_time` (SQL:
  `PLACEHOLDER_FLOOR_SQL`) before any `min` / `max` / `LEAST` / `GREATEST`,
  ordering or duration over `occurred_at`, `started_at` or `last_event_at`.
- Never persist the placeholder as a fact: store `NULL` (unknown) or, where a
  column is NOT NULL, the placeholder plus no derived value from it, and let
  the first real time replace it.
- APIs report it as `null`.

## Entries

<!-- New entries go below this line. Keep newest at the top. -->

### BUG-047: The transcripts Person filter listed signups that never uploaded a session
- **Date**: 2026-11-26
- **Commit**: 11c10ed5 (`fix/transcript-person-filter`)
- **File(s)**: `src/neura/server/api_telemetry.py`, `src/neura/db/repositories/telemetry_repo.py`, `frontend/src/lib/api/telemetry.ts`, `tests/test_api_telemetry.py`
- **Root cause**: `GET /api/telemetry/team` returned every active `users` row. First login inserts that row from the Better Auth name and never updates it. End-to-end runs sign up against production auth, so the facet filled with repeated names (35 accounts named Audit, plus the Codex E2E display names) that own zero sessions. The leads owner menu already drops those mailboxes. This list did not.
- **Fix**: Intersect active profiles with `SELECT DISTINCT user_id` from `telemetry_sessions`. A failed lookup stays 503. The unused accounts stay in the database.
- **Lesson**: A team-readable transcript list is not a roster of every `users` row. Filter the Person facet by session ownership. Do not treat a repeated label as a React key collision when the key is `user_id`.
- **Triggered by**: Abhirup, on the transcripts Person filter (Everyone, then a wall of Audit).
- **Tags**: transcripts, telemetry, users, facet
- **Issue**: No linked issue

### BUG-046: A review finding paints past the issues card
- **Date**: 2026-11-26
- **Commit**: e1d0f201 (`fix/review-finding-overflow`)
- **File(s)**: `frontend/src/components/reviews/finding-report.tsx`, `frontend/src/components/reviews/markdown.tsx`, `frontend/src/components/reviews/overview-tab.tsx`, `frontend/src/components/reviews/review-pr-view.tsx`
- **Root cause**: The finding title is an `inline-flex`. Its `truncate` child never gets a bounded width, so the flex item's min-content is the whole title and the heading paints past the issues card. The card is `overflow-hidden`, and the page column does not scroll sideways, so the end of the title is cut off at the window. Evidence quotes and the suggested change use `overflow-x-auto` on a `pre`, which keeps the long line one row and reads as the same clip. Measured on production at 1280px: the title box was 475px inside a 430px heading and reached x=1284, and the self-check quote was 780px inside a 415px scroller.
- **Fix**: The title is a block flex with `min-w-0 flex-1 truncate`, so it ellipsizes inside the heading. Code excerpts, suggestions, and evidence quotes wrap (`whitespace-pre-wrap break-all`) instead of scrolling sideways. Claim lines, paths, and review markdown break long tokens. The issues grid and the detail cell are `min-w-0 max-w-full`, and the detail cell clips anything that still escapes.
- **Lesson**: `truncate` inside `inline-flex` does not truncate. The flex item's min-content is the full string, and `min-w-0` on an ancestor does not shrink an inline-flex child. Give the text a block flex parent with `min-w-0` and `max-w-full`. A `pre` with `overflow-x-auto` still looks clipped when the scrollbar sits on the window edge. Wrap review quotes. Do not treat `scrollWidth === clientWidth` on the document as proof the card is clean. The card can clip paint while the page itself does not scroll.
- **Triggered by**: Abhirup, on https://neura.abhirupghosh.com/reviews/abhirupghosh/neura-frontend/662 (the poster-token finding cut off at the right edge).
- **Tags**: reviews, layout, overflow, css
- **Issue**: No linked issue

### BUG-045: A wide review diagram is clipped at the card edge
- **Date**: 2026-11-26
- **Commit**: 151cb531 (`feat/pr-session-collapse`)
- **File(s)**: `frontend/src/components/reviews/narrative-panels.tsx`
- **Root cause**: `layoutDiagram` paints nodes at a fixed pixel width (a four-column diagram is 1184px). The panel wrapped that canvas in `overflow-x-auto`. On the review page the column is about 720px, and an overlay scrollbar does not show, so the last node is cut off flush with the card. The page itself does not scroll sideways because the clip is inside the card.
- **Fix**: The canvas is absolutely positioned inside a container-query frame and scaled with `min(1, 100cqw / var(--diagram-w))`. A spacer reserves the scaled height. A diagram narrower than the column stays at scale 1. Layout coordinates are unchanged.
- **Lesson**: A fixed-pixel drawing inside `overflow-x-auto` still looks clipped when the scrollbar is an overlay. Scale it to the column, keep the wide box out of flow (`overflow: hidden` on the frame) so an ancestor with `overflow-y: auto` does not grow the page, and never scale above 1.
- **Triggered by**: Abhirup, on https://neura.abhirupghosh.com/reviews/abhirupghosh/platform/3410 (the "Field changes trigger" node read "Field cha").
- **Tags**: reviews, diagram, layout, overflow, css
- **Issue**: No linked issue

### BUG-043: Every backfill run and watcher restart re-sent begin for every native session on disk, paced to about 2/s by the begin sub-limit
- **Date**: 2026-10-12
- **Commit**: see `feat/native-session-upload-ledger`
- **File(s)**: `src/neura/sessions/ledger.py`, `src/neura/sessions/publication.py`, `src/neura/sessions/capture.py`, `src/neura/sessions/client.py`, `src/neura/sessions/cli.py`, `src/neura/sessions/service.py`, `src/neura/sessions/repository.py`, `src/neura/server/api_employee_sessions.py`, `src/neura/server/api_auth.py`, `src/neura/config.py`, `docs/projects/034-employee-native-session-handoff/spec.md`, `docs/runbooks/native-session-v2-release.md`
- **Root cause**: the CLI's "already uploaded" memory (the acknowledged fingerprint set and the watch-mode signature cache in `capture.py`) lived only in the process. Each `neura sessions backfill` and each restart of `sync --watch` (the code-telemetry daemon restarts it) therefore sent `POST /v2/uploads` for every session on disk (about 1000 per machine) only to be told `exists`, and the per-employee `begin` sub-limit added in BUG-038 (120/60 s) paced that rescan to about 2 a second.
- **Fix**: a private persistent upload ledger (`~/.neura/native-uploads/ledger.json`, dir 0700, file 0600, never opened through a symlink, atomic merge-on-write under a lock, bounded, corrupt or untrusted file ignored) keyed by the same capture fingerprint, scoped by API origin and a one-way token digest, seeds the acknowledged set at startup; and a new owner-scoped, wire-2-only `POST /v2/uploads/exists` (up to 500 owner-bound IDs, one indexed query, own 30/60 s sub-limit) answers in batches for captures the ledger does not know, before any `begin`. An old server without the route falls back to `begin` silently. `--rescan` / `--no-ledger` override. Measured on 40 already-uploaded synthetic sessions: 40 `begin` calls per run before, 0 requests with the ledger, 0 `begin` and 3 existence calls with the ledger lost.
- **Lesson**: an idempotency answer the server gives for free ("exists") is not free when the client forgets it on every restart: a client that dedupes against server state needs that memory to be durable, keyed exactly like the in-memory key (so it can only cause extra checks, never a skip), scoped to the server and identity that confirmed it. And when a per-call rate limit makes a bulk rescan slow, add a batch read before raising the limit.
- **Triggered by**: production observation of backfill and watcher restarts re-checking every session (brief, 2026-10-12).
- **Tags**: sessions, cli, native-sessions, rate-limiting, idempotency, local-state, ledger, batch-api
- **Issue**: No linked issue
- **Follow-up (2026-10-12, adversarial review before the PR)**: (ADV-1, P2, reproduced) `--rescan` started from an empty in-memory set but its write merged into the stored scope, so a rescan that failed part-way kept the old claims for every session it did not re-confirm and the next normal run skipped them forever with no request: `--rescan` now clears the scope on disk at open (owner ID kept). (ADV-2, P2, reproduced) a watcher wrote back every entry it was seeded with, so deleting the file under it was undone, and its pending set grew without bound: only this process's new confirmations are written, then dropped from memory. (ADV-3) a failing disk cost a lock, a full read and a warning per entry: writes back off 15 s doubling to 5 minutes, one warning per streak. (ADV-4) a deferred capture whose second capture failed counted as skipped, so a one-shot backfill could exit 0 with nothing uploaded: it is now a failed upload. (ADV-5) one transient failure of the first poll's check disabled it for the watcher's life and the first 32 alone judged the hit rate: only an old server or an unexpected owner retires it, other failures pause it until the next poll, and checking stops below a quarter held overall. Lesson: a cache that is written by merging must be cleared by the same writer before a "start over", or the reset is only in memory; and a process must write back what it learned, never what it was told at startup.

### BUG-042: A Codex rollout whose first session_meta Codex cannot decode let a copied meta become canonical (unlabelled dynamic tools, followed history_base)
- **Date**: 2026-10-12
- **Commit**: see `fix/native-session-codex-dynamic-tools-attachments` (PR #454, follow-up to BUG-041)
- **File(s)**: `src/neura/sessions/security.py`, `src/neura/sessions/providers.py`, `src/neura/sessions/models.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: admission assumed row 0 is the rollout's own `session_meta` and that `dynamic_tools` come from the first meta that sets the key. Codex 0.161 decodes every line strictly and silently skips one that fails (`load_rollout_items`, `read_session_meta_line`), so the first *decodable* meta is canonical. `codex_dynamic_tool_count` accepted shapes Codex rejects (namespace without description, missing name/description/inputSchema, mixed canonical/legacy), and nothing checked the rest of `SessionMeta`. With row 0 malformed, the real `codex app-server` forked with a copied meta's cwd and restored its tools while we counted zero (no DYNAMIC TOOLS label), or followed a copied meta's `history_base` (external history accepted). Secondary: the embedded app server relied on `-c approvals_reviewer` incidentally excluding the daemon, the TUI-served `codex_tui` namespace was carried, and default-namespace names Codex registers after dynamic tools (`exec`, `wait`, `tool_search`, `web_search`) were not refused.
- **Fix**: `security.codex_session_meta` checks every `session_meta` (row 0 and copies) against Codex's `SessionMetaLine` decode, including the strict dynamic-tools schema (`unsupported_schema`); `history_base` refused in any meta (`external_history`); `codex_tui` namespace refused (`unsafe_state`; `codex_app` is the desktop app's namespace, served by nothing on the recipient, and stays carried: refusing it would have refused 224 more local sessions); reserved default-namespace names refused (`unsupported_schema`); `--no-daemon` added to `CODEX_RECIPIENT_POLICY` and accepted (dropped, re-injected) by the launcher. The reviewer's real-binary probe now refuses both scenarios.
- **Lesson**: "the first record of kind X is canonical" is only true for the records the provider can *parse*. When a provider skips undecodable lines, validate every record of that kind against the provider's exact decoder (stricter is a refusal, laxer is a bypass), or the attacker picks which copy the provider sees. And pin an important runtime mode with its explicit flag, not with an option that happens to imply it.
- **Triggered by**: adversarial review of PR #454 (F1 P2 confirmed with codex 0.161; F2, F3 P3).
- **Tags**: sessions, codex, dynamic-tools, session-meta, parser-differential, launcher
- **Issue**: No linked issue

### BUG-041: Codex sessions with client dynamic tools, MCP result attachments or MCP resource origins could never be handed off (missing_dependency)
- **Date**: 2026-10-12
- **Commit**: e2a28963 (`fix/native-session-codex-dynamic-tools-attachments`)
- **File(s)**: `src/neura/sessions/providers.py`, `src/neura/sessions/security.py`, `src/neura/sessions/models.py`, `src/neura/sessions/capture.py`, `src/neura/sessions/wire.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: `_no_dependencies` walked every Codex record and refused any non-empty key in a fixed deny list wherever it appeared. `session_meta.dynamic_tools` (tools the source's own client registered), `compacted.mcp_resource_origins` and an `attachments` key anywhere (in practice inside an MCP server's `structuredContent`, for example a mail connector's attachment metadata) all failed the whole session at the client and at server finalize. On one machine that was 259 of 6,432 rollouts; in Codex 0.161 none of them is followed on fork: dynamic tools are re-registered and every call fails in the embedded TUI, MCP results are opaque server output, resource origins only authorize a widget read through the recipient's own app connection.
- **Fix**: carried and labelled (founder decision 2026-10-12). Counts live in `metadata.source_only_dependencies` (wire 2 only), counted by `CodexSourceOnlyCollector` during the security pass at capture, client and server; the provider check requires them exactly and keeps `missing_dependency` for an undeclared one. The whole MCP tool result is no longer walked for references (it still passes the security scan); call arguments and every other position keep the rule. Dynamic tool specs are not walked (input schemas name arbitrary properties). `history_base` stays refused, with its own code `external_history`. DYNAMIC TOOLS / ATTACHMENTS / MCP RESOURCES labels on every surface. Verified with the real `codex` 0.161 in an isolated home: the fork loads and records the restored tools. Locally 241 more rollouts admit; 9 remain refused for `file_id` in MCP call arguments, 7 for `history_base`.
- **Lesson**: A key-name deny list applied to a whole record cannot tell a reference from data that merely uses the same word: check where the provider actually reads the key (its struct and its resume path) and scope the rule to that position. Survey real stores by key path and type only before deciding; the brief said "files attached to MCP results", the data said "a mail server's attachment metadata", which changes the label. When a provider restores state with `find_map` over every record, a copied record counts too.
- **Triggered by**: founder decision 2026-10-12 after measuring one machine (225 sessions with `dynamic_tools`, 59 with `attachments`, 1 with `mcp_resource_origins`).
- **Tags**: sessions, codex, dynamic-tools, mcp, dependencies, labels, wire-compat
- **Issue**: No linked issue

### BUG-040: Native-session pull/continue refused nearly every repository as unsafe_state because Git LFS configures a filter driver
- **Date**: 2026-10-12
- **Commit**: 88b50db8 (`fix/native-session-worktree-git-filters`)
- **File(s)**: `src/neura/sessions/workspace.py`, `src/neura/sessions/security.py`, `src/neura/sessions/cli.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: `prepare_worktree` refused whenever `git config --get-regexp '^filter\..*\.(smudge|process|required)$'` returned anything, to stop the exact-SHA checkout running a filter program chosen by the commit's `.gitattributes`. Git LFS writes `filter.lfs.*` into repository config on many machines (and into global config, which `_git` already ignores), so the refusal hit ordinary repositories, under `unsafe_state`, whose message blames the native state rather than the recipient's own Git config.
- **Fix**: every filter driver Git can see is overridden for the `worktree add` only: empty `smudge`/`process`/`clean` (Git runs nothing for an empty command) and `required=false` (otherwise the skipped filter fails the checkout), plus `GIT_LFS_SKIP_SMUDGE=1`. Overrides go through `GIT_CONFIG_COUNT`/`KEY_n`/`VALUE_n`, because `-c filter.a=b.smudge=` is parsed as key `filter.a`; they are read back through Git before use, and a Git that ignores them (older than 2.31) refuses with the new `unsafe_git_filters`. Pull/continue show a `GIT FILTERS` label counting files checked out unfiltered. Hooks stay off via `core.hooksPath=/dev/null` (`worktree add` does run `post-checkout`). Review follow-up: the worktree is registered with `--no-checkout` (no hook, no files), drivers are enumerated and read back from it, and it is populated there with `reset --hard`; empty driver names are covered, a `filter.*` key naming no driver refuses, Git 2.41+ also sets `GIT_ATTR_SOURCE` to the empty tree (raw checkout, `GIT ATTRIBUTES` label), and a failure after registration removes the worktree.
- **Lesson**: When closing an execution vector, neutralize the vector rather than refusing every input that has the configuration that enables it, and verify the neutralization took effect (read it back) instead of trusting that the override syntax was parsed. A refusal must carry a code that names what the user can fix; reusing a generic "unsafe" code sends them to the wrong place. Read the configuration back from the same place, with the same environment, as the process you are protecting: the first version enumerated from the main checkout while the checkout ran as the linked worktree, so `includeIf "gitdir:**/.git/worktrees/**"` drivers were never seen, and its key regex required a non-empty driver name, so `[filter ""]` ran (adversarial review, PR #451).
- **Triggered by**: self-discovered, resuming a real session 2026-10-12.
- **Tags**: sessions, git, git-lfs, filters, hooks, worktree, error-codes
- **Issue**: No linked issue

### BUG-039: Every Claude session that wrote auto-memory was rejected as unsafe_state, and in-workspace rewind paths could address the source's checkout on the recipient's machine
- **Date**: 2026-10-12
- **Commit**: 48ec8133 (`fix/native-session-claude-out-of-root-paths`)
- **File(s)**: `src/neura/sessions/security.py`, `src/neura/sessions/providers.py`, `src/neura/sessions/models.py`, `src/neura/sessions/capture.py`, `src/neura/sessions/wire.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: Path containment (`ProviderSessionCheck._claude_paths`) treated "outside the recorded cwd" as "unsafe" and rejected the whole session. Claude Code tracks every file a session edits, including its own auto-memory files under the provider home (`~/.claude/projects/<encoded-cwd>/memory/*.md`), `/tmp` and sibling repositories, so a real session (17 memory entries) could never upload. The same check let absolute paths under the source cwd through unchanged and kept the source's `realParentDir`; Claude only re-relativizes absolute paths under the NEW cwd, so on the recipient those entries addressed the source's checkout location, and every source `realParentDir` made rewind refuse in-workspace files.
- **Fix**: admission classifies each tracked/worktree path (`classify_claude_path`: workspace, provider home, other) and counts distinct outside paths into `metadata.out_of_workspace_file_history` (wire 2 only, bound at capture from the native store, recomputed by client and server like `tool_grants`); malformed paths still fail closed. Import rewrites the restored transcripts: workspace paths relative, provider-home paths remapped under the isolated home, others removed (delta records dropped), every kept `realParentDir` derived from the recipient target. A `FILE HISTORY` label shows on every surface.
- **Lesson**: A containment rule that rejects input the provider routinely writes is a denial of service, not a safety property; enforce the invariant where the risk is (what rewind can write on the recipient) and rewrite there. When a provider stores paths, read how it resolves them on resume before deciding which ones are safe: "inside the source cwd" was not the same as "inside the recipient workspace". A rewrite prefilter on raw bytes must also catch JSON `\u` escapes.
- **Triggered by**: verified on a real session, 2026-10-12 (whole-session `unsafe_state` from auto-memory file-history entries).
- **Tags**: sessions, claude-code, file-history, rewind, path-containment, import
- **Issue**: No linked issue
- **Follow-up (2026-10-12, adversarial review of #450)**: (1) Every path under the declared source home was remapped into the isolated home, so a malicious source could track `<home>/.credentials.json`, `settings.json` or `CLAUDE.md` with `backupFileName: null` and a recipient rewind would delete them there: only auto-memory (`projects/<one segment>/memory/**`) is now `provider_home`; every other home path is `other` (dropped), the same classification at capture, client and server, and the label names the subtree. (2) A worktree key equal to the source cwd or home was remapped to the ROOT of the workspace or isolated home: every worktree key (records and subagent `.meta.json`) is now removed, since worktrees are never transferred and without the key Claude uses the recipient workspace; outside values count as `other`. (3) `_load_json` admitted `1e400` (parses to inf), the rewrite's `allow_nan=False` dump then raised `ValueError`, mapped to the misleading `invalid_workspace`, and the half-written isolated home stayed: admission now refuses non-finite floats, rewrite failures are `unsupported_schema` (`payload_too_large` past the 16 MiB per-record cap), and a failed `_restore` removes the destination it created exclusively. Lesson: a remap that widens what rewind may delete must name the exact subtree that motivated it, never a whole root; and a parse hook for `NaN`/`Infinity` constants does not catch an out-of-range literal, which Python turns into inf silently.

### BUG-038: About 40% of a native-session backfill reported upload_failed: the shared 100/min limiter throttled it and the CLI gave up in 3 s
- **Date**: 2026-10-11
- **File(s)**: `src/neura/server/api_auth.py`, `src/neura/server/api_employee_sessions.py`, `src/neura/config.py`, `src/neura/sessions/{client,publication,cli,repository}.py`, `tests/test_employee_sessions_rate_limit.py`, `tests/test_native_session_throttle.py`, `tests/test_native_session_object_transport.py`, `tests/test_employee_sessions_integration.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: (1) The employee-sessions router depended on the shared per-token `rate_limit_dependency` (100/60 s). One object-transport upload is 2N + 3 calls or more, a backfill publishes sessions back to back, and the same personal token also uploads telemetry, so the bucket emptied. (2) The CLI mapped every 429 to `retryable_request` and `_retrying` slept 1 s and 2 s, so a call gave up about 3 s into a 60 s window; the begin call was retried only by the publisher's whole-upload loop (also 1 s, 2 s) and list/show calls not at all. (3) The same mapping made `upload_quota_exceeded` (also a 429) retryable, so the publisher re-sent it twice. (4) The limiter's 429 carried no `Retry-After`. From the #448 review: a watcher dropped every UploadFailedNotice code, and each resume of a pending upload pushed its expiry to now + 24 h forever, so an upload that never completes never freed its quota slot.
- **Fix**: A dedicated per-employee limiter for every `/api/employee/sessions` route (v1 and v2), sized by `EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE` (default 1200/60 s), with auth unchanged; its 429 says `detail.code = rate_limited`. Every API limiter's 429 now carries `Retry-After` (whole seconds until the sliding window frees a slot; same detail, same admission). The CLI rides out a limiter 429 inside `_request` for any call (it was refused before a handler ran): Retry-After (min 1 s, plus up to 1 s jitter) or equal-jitter exponential backoff, at most 60 s per wait, 180 s of waits per call, 600 s per upload or pull; then it is marked `throttle_exhausted` and nothing above retries it. `upload_quota_exceeded` is never retried within a run. A watcher prints `upload_failed summary: <code>=<n> ...` at most every 5 minutes, at most 8 codes. A resume extends expiry to `LEAST(now + TTL, created_at + 3 days)` and never shortens it.
- **Lesson**: A per-token limiter shared by unrelated clients of one token is sized for none of them: give a bulk protocol its own bucket. A client's retry budget must be measured in the server's window, not in attempts (3 attempts over 3 s cannot outlast a 60 s window), and a 429 has two meanings here (rate limit vs quota) that must be told apart by a constant code before any retry. Layered retries multiply: mark an error whose wait is spent so outer layers do not repeat it. Any "refresh TTL on touch" needs an absolute ceiling.
- **Triggered by**: Production observation 2026-10-11 after #448 (174 snapshots finalized in 10 min, many 429 "Rate limit exceeded"), plus two low findings from the #448 adversarial review (watch mode drops failure codes; resumed uploads never expire).
- **Tags**: rate-limiting, retry-after, backoff, jitter, 429, quota, native-sessions, cli, watch, ttl, postgres
- **Issue**: No linked issue (production observation on the #448 deploy)
- **Follow-up (2026-10-12, adversarial review of #449)**: The larger bucket made the server-side cost of single calls matter. (P2a) `complete` checked `index not in upload.verified` without a lock and then streamed and decrypted the whole object on the event loop, so about 1200 concurrent completes of one staged 64 MiB object meant about 75 GiB of egress and decrypt in one process: completes now take a per-(upload, index) lock and re-read the upload under it, verify at most 4 objects at once per process, and decrypt and hash on 2 dedicated threads. (P2b) `begin` parsed up to 4 MiB of JSON and validated up to 2048 refs on the event loop: both now run on worker threads behind the v1 semaphore, and `begin`/`complete` get per-employee sub-limits (120 and 600 per 60 s). (P3) Each publisher attempt re-opened the 600 s throttle budget (about 30 minutes per session for a watcher): one `ThrottleBudget` now spans all attempts, and finalize checks its deadline before every poll and every throttled wait. (P3) A resume within an hour of the 3-day ceiling now expires the upload and starts fresh. Also: an unsafe native-root parent fails as `unsafe_native_root_parent` (the CLI names the directory) instead of the misleading `unsafe_path`. Lesson: raising a rate limit moves the bottleneck to per-call server cost; make expensive calls idempotent under a lock and bounded per process before raising the bucket.

### BUG-037: A stopped parallelism refresh could not be resumed, and a later-day resume captured post-repair values as the pre-image
- **Date**: 2026-10-11
- **Commit**: 25417c0b (`fix/telemetry-session-search-branch-and-start`)
- **File(s)**: `src/neura/telemetry/session_start_repair.py`, `scripts/repair_session_start_times.py`, `tests/test_telemetry_repo.py`, `tests/test_telemetry_session_start_and_branch.py`, `docs/telemetry-analytics.md`
- **Root cause**: `--refresh-parallelism` took its day range from what the current run repaired and deleted the `1970-01-01` rows before recomputing. If the recompute stopped, a re-run repaired 0 rows, so it had no range, printed no hint and ran no refresh, while the 1970 rows were already gone. The pre-image prefix was the current UTC day, so a resume on a later day opened a new pre-image whose rows were already repaired. The printed manual hint also passed the last repaired day as `backfill_fact_parallelism.py --until`, which is exclusive, so it skipped that day.
- **Fix**: the pre-image prefix is the earliest existing `telemetry_start_repair_preimage_<yyyymmdd>` (or `--preimage-prefix`); the repaired range is read back from the pre-image (`repaired_range`), so it survives every run; the range and both commands are printed before the refresh starts; the recompute runs first and the 1970 delete last; `--refresh-parallelism --since D --until D` runs the refresh alone; the manual hint uses `--until <last day + 1>`.
- **Lesson**: A multi-step data repair must persist what it needs to resume each step, not derive it from the current run's work: the second run of an idempotent first step does nothing, so anything computed from it is empty. Destructive cleanup goes after the recompute it depends on. Check the inclusive or exclusive bound of every command you print for a human to run.
- **Triggered by**: focused adversarial re-review of PR #447 (P3 x2), 2026-10-11.
- **Tags**: telemetry, repair, parallelism, data-migration, resumability
- **Issue**: No linked issue (abhirupghosh/neura#447 review)

### BUG-036: Coverage with a repo and a branch facet applied the repo predicate twice and no branch predicate
- **Date**: 2026-10-11
- **Commit**: 25417c0b (`fix/telemetry-session-search-branch-and-start`)
- **File(s)**: `src/neura/db/repositories/telemetry_session_text_repo.py`, `tests/test_telemetry_session_text_search.py`, `tests/test_telemetry_session_start_and_branch.py`
- **Root cause**: `_coverage_statement` unpacked the branch facet into `clause, clause_args`, then the repo facet reassigned the same names, so with both facets set the WHERE appended the repo predicate a second time in the branch's place. The arguments still lined up, so no SQL error: the stale and pending counts silently covered every session of the repo on any branch. The coverage branch definition also lacked the ranking's own-copy arm (`telemetry_session_text.branch`).
- **Fix**: distinct names (`repo_clause` / `branch_clause`); coverage adds the own-copy arm as a primary-key probe for sessions that are otherwise off the branch and pending under the current rules; the remaining differences from the ranking are documented in `_coverage_branch` and runbook 9.9.
- **Lesson**: Never reuse a generic tuple name (`clause, clause_args`) for two facets in one builder: a later facet silently replaces an earlier one and the placeholders still balance. Test every pair of facets together, asserting each predicate appears once.
- **Triggered by**: focused adversarial re-review of PR #447 (P2, confirmed), 2026-10-11.
- **Tags**: telemetry, search, coverage, facet, sql-builder
- **Issue**: No linked issue (abhirupghosh/neura#447 review)

### BUG-035: A healed session could still show its rollup's 56-year duration, and the stored-row repair was fragile
- **Date**: 2026-10-11
- **Commit**: 07f652d8 (`fix/telemetry-session-search-branch-and-start`)
- **File(s)**: `src/neura/server/api_telemetry.py`, `src/neura/db/repositories/telemetry_repo.py`, `src/neura/telemetry/session_start_repair.py`, `scripts/repair_session_start_times.py`, `scripts/backfill_fact_sessions.py`, `tests/test_telemetry_repo.py`, `tests/test_telemetry_session_start_and_branch.py`
- **Root cause**: BUG-031's API masked `duration_sec` on the *session's* `started_at`, but the session row and its `telemetry_fact_sessions` rollup heal separately. Between repair pass 1 and pass 2, after a failed pass 2, and after ingest healed the session row on a dedup-only re-sent batch (no fact derived, so `_update_session_shape` never ran), the session start was real while the rollup kept the epoch start and the ~56-year duration, which the API then served. The repair script wrote without confirmation or a pre-image, gave up on the first lock or statement timeout, held `telemetry_sessions` row locks while it scanned events, re-"updated" settled rollup rows on every run, and `backfill_fact_sessions.py` still took `min(occurred_at)` (the placeholder) as a start.
- **Fix**: reads select `f.started_at AS fact_started_at`; `_rollup_duration` reports a duration only when both starts are real and it fits the session's span plus an hour. `_heal_fact_session_start` carries a healed session start onto a placeholder rollup row on any batch that derives no facts. Repair: dry run by default, `--apply`/`--yes`, target printed, pre-image tables, timeout batch halving with logged cursor, `--pass`/`--start-after` resume hint on any other error, read and write in separate short transactions, settled rows skipped, min/max of repaired starts printed, `--refresh-parallelism`. Backfill: first real start or none.
- **Lesson**: When a fix masks a derived value, judge it by the inputs it was derived from (the rollup's own start), not by a sibling column that heals on a different path. A data repair that runs against production needs, before its first write: a dry run default, the target printed, a pre-image, a resume cursor, and a re-run that reports 0.
- **Triggered by**: adversarial and data-migrations reviews of PR #447 (2026-10-11).
- **Tags**: telemetry, fact-sessions, timestamps, repair, backfill, api, data-migration
- **Issue**: No linked issue (abhirupghosh/neura#447 review)

### BUG-034: The branch facet fix lost the PR pattern: a session that switched branches was only found by its first one
- **Date**: 2026-10-11
- **Commit**: 12581329 (`fix/telemetry-session-search-branch-and-start`)
- **File(s)**: `src/neura/db/repositories/telemetry_session_text_repo.py`, `tests/test_telemetry_session_text_search.py`, `tests/test_telemetry_session_start_and_branch.py`
- **Root cause**: BUG-032 matched units on the session record's `branch`, but `telemetry_sessions.branch` is first-write-wins (`TelemetrySessionRepository.upsert` only fills it while NULL). A session opened on `staging` that then ran `git checkout -b fix/x` keeps `staging` forever, so `branch=fix/x` no longer found it (the regression test even asserted it was not found by the unit's own branch). The facet also used uncorrelated `IN (SELECT ...)` under `OR`, which is never a semi-join and degrades to a per-row rescan once its hashed subplan outgrows `hash_mem`.
- **Fix**: a unit is on the branch when its own copy, its session's or root's record branch, or a `telemetry_session_branches` row (every branch the session was on, migration 019) names it. The session set is built once and the ranking unions three capped semi-join scans; coverage hash-joins the same set; digests probe the root per digest. Correlated `EXISTS` per GIN match was measured first and rejected: 3 to 5 s for a rare branch under a common term on 1M units, against about 0.2 s.
- **Lesson**: Before narrowing a facet to a "canonical" column, check that column's write rule: a first-write-wins column is a snapshot of the start, not the state. And measure a facet rewrite on a seeded corpus with both a rare and a common value: the plan that is safe for the common value can be ten times slower for the rare one.
- **Triggered by**: adversarial review of PR #447 (P2), 2026-10-11.
- **Tags**: telemetry, search, transcripts, branch, facet, query-plan
- **Issue**: No linked issue (abhirupghosh/neura#447 review)

### BUG-033: The transcript search branch facet judged units by a stale per-unit copy, not the branch the hit shows
- **Date**: 2026-10-11
- **Commit**: 2aa7c697 (`fix/telemetry-session-search-branch-and-start`)
- **File(s)**: `src/neura/db/repositories/telemetry_session_text_repo.py`, `tests/test_telemetry_session_text_search.py`, `tests/test_telemetry_session_start_and_branch.py`
- **Root cause**: `GET /sessions/search?branch=` (and MCP `search_transcripts`) filtered units on `telemetry_session_text.branch` (`_family_search_sql`, `t.branch = %s`), while every hit is labelled with the family root's `telemetry_sessions.branch` and the digest facet and coverage count already filter on the record. The unit copy is the event's own git branch where it named one, else the session's branch as it was when the unit was projected (NULL before the session had one: Codex / Grok lines name none, git-context fills the record later), and `_REFRESH_SESSION_COLUMNS_SQL` never refreshes it. The reported case (session 3fb0c73b, `branch=abhirupghosh/issue-861`, 0 hits) did not reproduce on 2026-10-11 against production: the exact URL returned the hit on every retry and 78 sampled families showed no miss; the same session's unfiltered query once answered `body_scan: "timed_out"` with 0 hits, the most likely explanation of the observation.
- **Fix**: `_branch_facet`: a unit (or a coverage row) is in when its own session's or its family root's `telemetry_sessions.branch` is the value (two uncorrelated hashed subqueries), so the units, the digests, the coverage and the hit label all read the same column.
- **Lesson**: A facet must test the same column the result is labelled with. A denormalised copy taken at projection time is a snapshot, not the value: if it is never refreshed, filter on the source. And when a "0 hits" report does not reproduce, check `body_scan` before trusting `hits=[]`: a timed-out or busy search also answers with no hits.
- **Triggered by**: coordinator report against https://api.neura.abhirupghosh.com (2026-10-11).
- **Tags**: telemetry, search, transcripts, branch, facet, denormalisation
- **Issue**: No linked issue (production observation relayed by the coordinator)

### BUG-032: Claude sessions started in 1970, with 56-year durations, and the session read dropped its rollup
- **Date**: 2026-10-11
- **Commit**: 83031e00 (`fix/telemetry-session-search-branch-and-start`)
- **File(s)**: `src/neura/server/api_telemetry.py`, `src/neura/db/repositories/telemetry_repo.py`, `src/neura/telemetry/timestamps.py`, `src/neura/telemetry/session_start_repair.py`, `scripts/repair_session_start_times.py`, `tests/test_telemetry_session_start_and_branch.py`, `tests/test_telemetry_repo.py`
- **Root cause**: The code-telemetry daemon (`internal/parser/parser.go` `finalizeEvents`, pinned 27280547) carries timestamps only within one upload chunk and stamps a chunk with no timestamped line with the unix epoch. Claude writes untimestamped `mode` / `permission-mode` / `atis-latch` / `bridge-session` / `file-history-snapshot` lines before the first prompt (and `last-prompt` / `ai-title` later), so the first chunk of a live session is often all placeholders. Ingest took `min(occurred_at)` over the batch as `started_at` (`upload_events`), the session upsert kept `LEAST` forever, and `_update_session_shape` copied that start onto the insert-only `telemetry_fact_sessions.started_at`, so `duration_sec` came out near 1.79e9. Separately, `TelemetrySessionRepository.get` read the bare row, so `GET /sessions/{id}` answered `null` for `turn_count` / `tool_call_count` / `duration_sec` (and `child_count = 0`) for every session, Codex included.
- **Fix**: `neura.telemetry.timestamps` (anything at or before 1970-01-02 is "unknown"); ingest leaves placeholders out of the start; the upsert drops an incoming placeholder and heals a stored one from the session's earliest real stored event; the rollup takes the first real start and measures no duration from a placeholder; `SessionRow` / `SessionSummaryRow` report a placeholder time as `null` and no duration without a real start; `get` joins the rollup and child count like the list reads. Stored rows: `scripts/repair_session_start_times.py` (two idempotent batched passes, run once after deploy; docs/telemetry-analytics.md 9.9). The daemon still sends the placeholder; the server is hardened instead.
- **Lesson**: BUG-007 and BUG-017 already knew the epoch-0 placeholder and fixed their own readers; the writer that turned it into a stored fact was left alone. When a sentinel value is discovered, fix it where it is first persisted (and every `min` / `LEAST` over it), not only in the readers that tripped on it. A single-row read must project the same derived columns as the list row it opens, or the detail view silently loses them.
- **Triggered by**: coordinator report against https://api.neura.abhirupghosh.com (2026-10-11), session 3fb0c73b.
- **Tags**: telemetry, ingest, timestamps, epoch, daemon, fact-sessions, api, backfill
- **Issue**: No linked issue (production observation relayed by the coordinator)
### BUG-031: Every native-session v2 artifact `complete` 503'd in production, and each CLI retry burned one of 16 upload slots
- **Date**: 2026-10-11
- **File(s)**: `src/neura/storage/s3.py`, `src/neura/sessions/{service,repository,streaming,client,publication,cli}.py`, `tests/test_storage_s3.py`, `tests/test_native_session_object_transport.py`, `tests/test_employee_sessions_integration.py`, `tests/test_session_capture_health.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: (1) `S3Storage.iter_object` did `async with response["Body"] as stream: await stream.read(chunk_size)`. aiobotocore 2.25.1's `StreamingBody.__aenter__` returns the wrapped aiohttp `ClientResponse`, whose `read()` takes no size, so every read raised `TypeError`. The unit tests used a hand-rolled body whose `__aenter__` returned itself, so they could not see it. (2) Artifact verification turned every non-NoSuchKey exception into 503 `object_storage_unavailable` without a log line, so production showed only 142x503. (3) `begin_upload` resumed only `finalizing` uploads; a retry of a snapshot whose upload was still `pending` opened a new upload, and after 16 retries per owner every begin was 429 `upload_quota_exceeded`. (4) The CLI printed `upload_failed: rejected or unavailable` with no code.
- **Fix**: Read from the `StreamingBody` itself (`async with body: await body.read(n)`) in `iter_object`, `download` and `get_range` (the last two worked by accident through `ClientResponse.read()` but skipped the Content-Length check). Regression tests run the real `aiobotocore.response.StreamingBody` over a real aiohttp `ClientResponse` from an in-process server (4 failed on origin/main with the production TypeError). Storage failures while verifying or finalizing log `error=<type> s3_code=<code>` only. `begin_upload` resumes the owner's live pending upload of the same snapshot and manifest under the advisory lock (same ID, unwrapped stored key, refreshed TTL, not counted against the cap); an unwrappable stored key expires that upload and starts fresh. The client keeps the server's constant `detail.code` and the CLI prints `upload_failed (<code>)`.
- **Lesson**: Never mock the library seam you are testing: a fake `__aenter__` that returns `self` encodes the assumption that broke. Wrap the real library object (here `StreamingBody`) around a real transport object, and run it before trusting the mock-based suite. A catch-all that maps exceptions to a retryable code must log the exception type, or an outage of our own making looks like the dependency's. A "resume" path must cover every non-terminal state a retry can meet, or each retry consumes a quota slot.
- **Triggered by**: Production incident 2026-10-11 20:14-20:17 UTC (48 pending uploads, 0 verified artifacts, 142x503 on complete), reproduced in the production API container.
- **Tags**: s3, aiobotocore, aiohttp, streaming-body, mocks, logging, quota, resume, native-sessions, cli
- **Issue**: No linked issue (production incident on the #444 deploy at 269cbe9c)

### BUG-030: Merged native-session branches could stall a session's uploads, pin storage, or hide a high-risk tool grant
- **Date**: 2026-10-10
- **File(s)**: `src/neura/sessions/{client,cli,capture,models,providers,repository,service,wire}.py`, `tests/test_session_capture_cache.py`, `tests/test_native_session_streaming_finalize.py`, `tests/test_employee_sessions_integration.py`, `tests/test_session_models.py`, `tests/test_session_capture_zstd.py`, `tests/test_codex_launcher.py`, `tests/test_session_providers.py`
- **Root cause**: Three branches built in parallel were each correct alone. Together: (1) the BUG-029 dedupe lookup read every record of a session on every new no-repository capture and failed the session for good past 2000 records; (2) key holds (BUG-028) had no age bound, a resumed hold lost its protection on the next routine release, and a hold the API's own key could not unwrap was resumed forever; (3) the tool-grant summary kept the 16 lexicographically smallest grants, so `*`-prefixed padding hid `Bash(...)`, and key-shaped grant NAMES reached plaintext metadata; (4) `capture.py` imported `zstandard` at module top, so a bundle missing the wheel crash-looped the watcher with no counters line; (5) a long CODEX_HOME made the launcher argv exceed the plan bound and raised a raw ValidationError; (6) a missing real `codex` behind the launcher read as `unsupported_schema`.
- **Fix**: Lookup requires the wire stamp, stops at the newest no-repository record and uploads past 20 pages; key holds end 14 days after expiry, a resumed hold gets a fresh upload TTL, and `begin_upload` drops a hold its key cannot unwrap; grants are retained and labeled by risk tier (built-in high-risk, then MCP/wildcard/unrecognized, then the rest) and key-shaped names become `<unrecognized grant>`; lazy `zstandard` import (missing_dependency gap) and capability lookup inside the poll's try; plan ValueError maps to `invalid_workspace`; launcher refusal maps to `launch_failed`.
- **Lesson**: When parallel branches meet, review the seams, not the branches: a lookup cost that is fine for one capture is a stall for a session that captures every poll, and a retention exemption needs both an age bound and a check that the condition it waits for can still happen. A bounded summary of attacker-influenced input must rank by risk, never by an order the attacker controls.
- **Triggered by**: Round-two correctness, security and reliability reviews of abhirupghosh/neura#444 (merged diff 516edd76..HEAD).
- **Tags**: sessions, merge, dedupe, cleanup, key-hold, tool-grants, zstd, launcher
- **Issue**: No linked issue (review feedback on draft PR abhirupghosh/neura#444)

### BUG-029: A deleted checkout made backfill re-upload a Git-bound session without its binding
- **Date**: 2026-10-10
- **File(s)**: `src/neura/sessions/{client,cli}.py`, `tests/test_session_capture_cache.py`, `docs/projects/034-employee-native-session-handoff/spec.md`
- **Root cause**: BUG-027's guard (keep an acknowledged Git-bound record when only its checkout disappeared) lives in the in-memory watch cache. `backfill`/`publish` (and a restarted watcher) start with no memory, so the same native files were classified as `workspace: none`, got a different snapshot identity, and uploaded as a second snapshot of the same session that had lost its binding.
- **Fix**: Before uploading any no-repository capture, list metadata for the same provider and external session ID and recompute each Git-bound record's owner-bound identity from that record's metadata plus this capture's artifacts (v2 path/sha256/size, v1 bytes under the inline cap). A reproduced `snapshot_id` proves byte-identical content: skip as `already_captured_with_repository` and acknowledge it. Grown history still uploads as `workspace: none` (never under the earlier binding). A failed or unbounded lookup fails the session instead of risking the duplicate.
- **Lesson**: A dedupe that only exists in a process cache is not a dedupe for one-shot commands; prove "already stored" against the server's identity, recomputed locally, so no new endpoint and no trust in loose metadata are needed.
- **Triggered by**: Deferred review item on abhirupghosh/neura#444: "Duplicate upload when a checkout is deleted".
- **Tags**: sessions, capture, backfill, dedupe, identity, git
- **Issue**: No linked issue (review feedback on abhirupghosh/neura#444)

### BUG-028: Records with new optional fields broke deployed v1 CLIs, and a missing worker key would have let cleanup delete verified uploads
- **Date**: 2026-10-10
- **Commit**: feat/native-session-compat-readiness (stacked on 516edd76)
- **File(s)**: `src/neura/sessions/wire.py`, `src/neura/sessions/repository.py`, `src/neura/sessions/service.py`, `src/neura/server/api_employee_sessions.py`, `src/neura/sessions/mcp.py`, `src/neura/sessions/client.py`, `src/neura/sessions/readiness.py`
- **Root cause**: (1) `workspace`/`permission_mode` were "omitted when unset" so stored identities stayed stable, but the server still sent them whenever set, and the CLI deployed at 25a76608 forbids unknown fields and requires a Git binding: one such record in a list page failed the old CLI's whole listing; the new CLI met an old server's missing `/v2` route as "session unavailable". (2) A worker without the root key released finalize claims with the generic `finalize_unavailable`, which cleanup treats like any expired upload, so fully verified ciphertext would be deleted after 25 h; nothing reported the missing key until the first finalize job.
- **Fix**: `Neura-Session-Wire: 2` request header from the new CLI and MCP bridge; wire-1 listings filter in SQL on one shared field list (`WIRE2_METADATA_FIELDS`), by-ID reads answer 409 `client_upgrade_required`/`transport_upgrade_required` before any audit row, a boundary guard refuses anything that slips through; every employee-session response is stamped so the new CLI reports `server_upgrade_required`. Key failures release with `encryption_unavailable`, which cleanup keeps (until the same snapshot exists elsewhere) and the owner can resume past expiry. Non-fatal startup readiness (one error event + `/health` component) on API and worker.
- **Lesson**: "Omitted when unset" protects stored identities, not old readers: any new optional wire field needs negotiation (or a capability probe) before the server may send it, plus a frozen copy of the deployed client's models as a test oracle. A SQL guard written as `NOT (a AND col = 'x')` silently drops every row where `col` is NULL; use `IS NOT DISTINCT FROM` (the real-Postgres integration test caught this, the in-memory fake did not).
- **Triggered by**: Coordinator review of #444 (wire compatibility / deploy order, worker readiness for finalize).
- **Tags**: wire-compat, pydantic, extra-forbid, deploy-order, sql-null, cleanup, readiness, native-sessions
- **Issue**: none (draft PR abhirupghosh/neura#444)

### BUG-027: No-repo classification swallowed Git refusals, and a trailing default could hide a recorded bypass mode
- **Date**: 2026-10-10
- **Commit**: a4cacb2f
- **File(s)**: `src/neura/sessions/{capture,security,providers,models,cli}.py`, `tests/test_session_{capture,capture_cache,providers,security,models}.py`, `tests/test_employee_session_cli.py`
- **Root cause**: The first cut of the founder's "no usable Git binding uploads as workspace none" mapped every failure of `git rev-parse --show-toplevel` (Git missing, a timeout, dubious ownership) to `not_a_repository`, so real repositories could upload without their binding. The bound Claude `permission_mode` was only the newest recorded value, and a null binding was accepted whenever that newest value was default/plan, so an earlier `bypassPermissions` could hide behind a trailing `default`; binding default/plan also changed the identity of sessions already uploaded. Crafted snapshots could set the recorded cwd to `/` (or with `..`), making Claude path containment a no-op, and `allowedTools` was carried at any position. Codex rollouts with copied (fork/subagent) `session_meta` rows were rejected, and argument mistakes surfaced only after the audited pull and the confirmation prompt.
- **Fix**: Classify only Git's own untranslated "not a git repository" (LC_ALL=C) as not_a_repository; everything else stays `git_failed`. Bind `permission_mode` only when the main transcript recorded a mode beyond default/plan, and then require it to equal the newest one. Validate recorded cwds (absolute, not `/`, no `.`/`..`). Carry only exact `permissionMode`, and `allowedTools` only in `command_permissions` attachments or Skill results. Later `session_meta` rows are inert copies, as in Codex. `exclude_if` instead of a wrap serializer keeps the OpenAPI schema typed, with a golden identity test against c6cd6ad7. Destination arguments are checked before any pull; an empty scratch directory created for a failed restore is removed. A watching capture keeps an acknowledged Git-bound record when only the checkout disappeared.
- **Lesson**: When a decision turns a failure into an allowed state, classify on the provider's explicit answer, never on "any error", and make the shown value a binding the trust boundary re-checks over the whole history, not just the last record.
- **Triggered by**: Two independent reviewer subagents (correctness and security) on the native-session founder-decision commit: "_no_repository turns every Git failure into not_a_repository" and "legacy null binding hides bypassPermissions".
- **Tags**: sessions, capture, git, permissions, codex, claude, trust-boundary
- **Issue**: No linked issue (review feedback on abhirupghosh/neura#444)

### BUG-026: Competing Alembic heads and a subshell exit hid missing ledger tables
- **Date**: 2026-10-07
- **File(s)**: `Dockerfile`, `src/neura/db/migrations/versions/082_merge_native_sessions_deployment_plane.py`
- **Root cause**: Independently merged native-session and deployment-plane revisions left two heads. `upgrade head` failed, but `exit 1` in a parenthesized error-handler subshell did not terminate the outer startup shell; Uvicorn still served health checks with the schema at revision 079.
- **Fix**: A no-op merge revision joins both branches without rewriting them. Brace-group migration error handlers exit the outer shell before Uvicorn on main or telemetry failure.
- **Lesson**: Enforce a single Alembic head and execute the actual container command with failing/timeout stubs. Validate both branch upgrade paths on disposable local databases; HTTP health alone does not prove schema readiness.
- **Triggered by**: self-discovered during authenticated read-only ledger verification
- **Tags**: alembic, migrations, shell, startup, fail-closed
- **Issue**: Not supplied; tracked in the repair PR.

### BUG-025: The digest export's errors were distinguishable only by `detail` wording, a crafted cursor could rewind to one the server rejects, and its horizon SQL was untested in CI
- **Date**: 2026-10-04
- **Commit**: `fix(review): S4 round-4` (`feat/transcripts-digest-export`)
- **File(s)**: `src/neura/server/{api_telemetry_export,links}.py`, `src/neura/workbench/workbench_mcp.py`, `src/neura/db/repositories/telemetry_session_digest_repo.py`, `src/neura/db/migrations_telemetry/versions/027_digest_export_feed.py`, `docs/telemetry-analytics.md`, `tests/test_{api_telemetry_export,telemetry_session_digest_repo}.py`, `tests/fixtures/telemetry/digest_export_schema.json`
- **Root cause**: Every 503 (unconfigured, DB down, timeout, schema behind, owner lookup, one unservable row) was the same status with no header, so the unattended collector could tell a permanent stop from a transient one only by string-matching `detail`, and nothing sent `Retry-After`. `decode_cursor` checked the cursor's UTC conversion and its rewind subtraction separately but not the rewound instant's UTC conversion, so a positive offset near year 1 was accepted and rewound to a cursor it then rejected. A cursor nested past the recursion limit raised `RecursionError` (500), and so did deeply nested stored JSON in the export scrub (a bare 500 not naming the root). The route detected statement timeouts by top-level SQLSTATE instead of the shared cause-chain helper. The fake export connection applied `<= horizon` from the bound args without reading the SQL, so the horizon predicate could be flipped or dropped with CI green. The transcript URL rule was copied between the export and the workbench MCP. The external response schema reused the dashboard's digest models with no snapshot. The docs said `rewind_cursor` "covers" an unbounded `COMMIT` stall and called re-reads "always safe" without requiring a single-flight collector.
- **Fix**: `X-Neura-Export-Error` on every error the route raises (`invalid_cursor`, `unauthorized`, `rate_limited`, `not_configured`, `unavailable`, `row_unservable`) with `Retry-After: 60` on the retryable two, built by one `export_error` helper over an `ERROR_CODES` table, documented as a table in §9.4 and pinned per case. `decode_cursor` probes `(t - SETTLE_SECONDS).astimezone(UTC)` for non-nil roots (a nil-root rewind cursor is never rewound again, so it only needs to bind) and catches `RecursionError`; `_scrub_export_rows` maps `RecursionError` to `UnservableDigestError`. `_is_query_canceled` replaces the raw SQLSTATE check. The fake connection asserts each read's horizon predicate and `_export_sql` is pinned for both keyset modes (mutation-checked). `neura.server.links.transcript_page_url` is the one URL rule. A checked-in OpenAPI snapshot of the export schemas, resolved through `$ref`. A test that failed auth never spends the shared rate-limit bucket. Docs reworded: the rewind widens the margin by one window; a periodic re-read is the backstop; runs must be single-flight.
- **Lesson**: An unattended client needs a machine-readable error class and a retry hint on every non-2xx, not prose. A validator must accept exactly what the server will later hand out from it; prove it with an accept-then-rewind-then-accept test. A fake must refuse SQL whose semantics it does not implement. Do not say a mitigation "covers" an unbounded case.
- **Triggered by**: ce-code-review S4 round 4 (testing, api-contract, ce-agent-native-reviewer, maintainability, correctness, kieran-python, security, adversarial, ce-learnings-researcher).
- **Tags**: telemetry, export, api-contract, errors, retry-after, cursor, recursion, testing, docs
- **Issue**: none

### BUG-024: The digest export 400'd an empty `since=`, 500'd on out-of-range cursors and a full connection table, and walked its rewind cursor backwards on quiet runs
- **Date**: 2026-10-04
- **Commit**: `fix(review): S4 round-3` (`feat/transcripts-digest-export`)
- **File(s)**: `src/neura/server/api_telemetry_export.py`, `src/neura/db/repositories/telemetry_session_digest_repo.py`, `src/neura/telemetry/session_digest_derivation.py`, `docs/telemetry-analytics.md`, `tests/test_{api_telemetry_export,telemetry_session_digest_repo}.py`
- **Root cause**: `since=` (empty) was falsy for the decode but echoed back as `next_cursor`, then `rewind_cursor` (which guarded only `None`) decoded `""` and raised a 400 *after* the read, on exactly the request the §9.4 first-run curl sends. `rewind_cursor` took a cursor string and pushed server-built values back through the client-facing 400 validator; on an empty page it rewound from `since`, which under the documented protocol is already a rewind cursor, so every quiet run moved the resume point back another 300 s. `decode_cursor` accepted instants near `datetime`'s limits that overflow when rewound or converted to UTC (500). `asyncpg.TooManyConnectionsError` is SQLSTATE class 53, not a connection error, so a full connection table was a 500 instead of the retryable 503. The route kept a byte-for-byte copy of the digest job's identifier redaction, and `ExportPage` claimed fully-redacted items while the repository left those columns raw. `TELEMETRY_EXPORT_TOKEN_HASH` was re-parsed per request before rate limiting, so a malformed entry let unauthenticated probes write one warning each. The documented `openssl rand -hex 32` token is itself 64 hex characters, so pasted as its own hash it passes the malformed-hash guard silently. The fake connection discarded the horizon query's args, so dropping the settle window passed CI, and no test ran real `export_page` row shapes through the route.
- **Fix**: `since = since or None` at the top of the route. `rewind_cursor` takes the decoded `(changed_at, root)` — the last item's, or the request's decoded `after` on an empty page — and returns a nil-root position unchanged. `decode_cursor` probes `astimezone(UTC)` and the rewind subtraction and maps `OverflowError` to 400. `_is_db_unavailable` includes `asyncpg.InsufficientResourcesError`. `session_digest_derivation.redact_identifier` (an alias of `_structural`, so `input_fingerprint` does not move) is applied to the raw identifier columns inside `_scrub_export_rows` (off-loop) and the route's copy is gone. `configured_token_hashes` is `lru_cache`d on the raw string (tuple result); the docs mint `nte_`-prefixed base64url tokens, and an `nte_` entry in the hash setting logs `telemetry_export.plaintext_token_in_hash_setting`. Tests: `?since=` on empty and non-empty pages, three overflow cursors, repeated empty pages from a rewind cursor, `TooManyConnectionsError` 503, warning-once, the recipe pinned in the docs, the horizon's bound settle seconds, repository identifier redaction, and the real repository over the fake connection with rows built from `_EXPORT_COLUMNS`, served through the route.
- **Lesson**: Normalise "present but empty" query parameters to absent at the edge, before any branch reads them twice. Never round-trip a value the server built through a parser that blames the client; pass the decoded value. A resume point derived from the request must be idempotent when nothing changed. Validate a parsed timestamp by doing the arithmetic the code will do with it. A fake that ignores a statement's args cannot test the value those args carry. When dedup collides with a source-hash pin, alias the pinned definition instead of renaming it.
- **Triggered by**: ce-code-review S4 round 3 (api-contract, correctness, adversarial, kieran-python, maintainability, reliability, testing, project-standards, ce-learnings-researcher).
- **Tags**: telemetry, export, cursor, pagination, asyncpg, redaction, auth, logging, testing
- **Issue**: none

### BUG-023: The digest export shipped raw repo/branch identifiers, served or skipped unservable rows, re-scrubbed on the event loop, and left the rewind cursor to the client
- **Date**: 2026-10-04
- **Commit**: d8e2261a (`feat/transcripts-digest-export`)
- **File(s)**: `src/neura/server/api_telemetry_export.py`, `src/neura/db/repositories/telemetry_session_digest_repo.py`, `src/neura/db/connection.py`, `docs/telemetry-analytics.md`, `tests/test_{api_telemetry_export,telemetry_session_digest_repo}.py`, `tests/db/test_base_transaction.py`
- **Root cause**: The digest's top-level `repo_owner` / `repo_name` / `branch` are stored as the session captured them, while `artifacts` holds structurally redacted copies; the export served the raw columns, so a token in a branch name reached the external knowledge base. A digest that would not decode, re-scrub or validate surfaced as a bare 500 (and an earlier draft would have skipped it, moving the collector's cursor past the family for good). `export_page` decoded and re-scrubbed every merged row (including the `limit + 1` lookahead) on the event loop, and after a redaction-version bump that is a page of CPU-bound regex. The docs told the collector to rewind one settle window itself, but the cursor is opaque, so it could not. `PoolNotConnectedError` required its message positionally, so `pickle` / `copy` of it failed.
- **Fix**: Structural redaction of the three identifier columns (and the derived `repo`) in the export; `UnservableDigestError` raised by the repository (arguments kept in `args` for pickling) and every validation failure mapped to a 503 naming the root, logged as `telemetry_export.row_unservable`; the merge sorts raw rows, slices to the page, then scrubs only that page's digests in `asyncio.to_thread`; the response carries a server-built `rewind_cursor`; `PoolNotConnectedError` takes its message as an optional parameter.
- **Lesson**: Audit every field an external feed serves, not just the ones a redaction pass already covers: a raw column beside its redacted copy is a leak. A feed that cannot serve an item must stop on it, loudly, never skip it. CPU-bound per-row work in an async request goes off-loop and only over the rows actually returned. Anything a client must compute from an opaque value, the server computes.
- **Triggered by**: ce-code-review S4 round 2.
- **Tags**: telemetry, export, redaction, pagination, asyncio, pickle, api-contract
- **Issue**: none

### BUG-022: The digest export's settle window assumed every write committed in time, the purge left no tombstones, and the feed's merge was untested in CI
- **Date**: 2026-10-04
- **Commit**: `fix(review): S4 round-1` (`feat/transcripts-digest-export`)
- **File(s)**: `src/neura/telemetry/session_text_derivation.py`, `src/neura/db/connection.py`, `src/neura/db/repositories/{base,telemetry_session_digest_repo}.py`, `src/neura/db/migrations_telemetry/versions/027_digest_export_feed.py`, `src/neura/server/api_telemetry_export.py`, `docs/telemetry-analytics.md`, `tests/test_{api_telemetry_export,telemetry_session_digest_repo,telemetry_migration_027,telemetry_digest_export_integration}.py`
- **Root cause**: The 300 s settle window was described as a guarantee that no digest or tombstone write could commit behind a handed-out cursor, but `bound_write_transaction` set only `lock_timeout` and `statement_timeout`, which do not cover idle time between statements or before `COMMIT`; a stalled writer could hold its stamped transaction open indefinitely. The substrate purge's `TRUNCATE … CASCADE` fires no row trigger, so purged (possibly leaked) digests stayed in the knowledge base forever. Both export reads selected `family_root_session_id::text AS family_root_session_id` and ordered by the bare name, which binds to the text output column, so Postgres sorted by collation and could not use the new `(stamp, root)` indexes. `export_page`'s merge, `limit + 1` reads and `has_more` had no test CI runs. A digest page served with null owners when `user_repo` was unwired, contradicting the module's own fail-the-page rule. A cursor whose `id` was a JSON number raised `AttributeError` (500). Pool-not-connected and connection errors escaped as 500 though the contract promised 503. The mount test inspected the router, not the app.
- **Fix**: `SET LOCAL idle_in_transaction_session_timeout = WRITE_IDLE_TIMEOUT` (60 s) in every bounded write, with a unit test pinning `SETTLE_SECONDS >= 1.5 x (2 statements x (statement + idle timeout))`, and the window reworded as a margin everywhere (the unbounded `COMMIT` named as the residual, with a re-read-one-window-back recommendation for the collector). 027 gains a `BEFORE TRUNCATE` statement trigger that tombstones every digest (verified against Timescale through the real `purge_substrate`). The export SQL orders and keysets on table-qualified uuid columns (EXPLAIN now shows an index-only scan with no sort). A fake-connection unit test walks the merge at limits 1-4 across interleaved digests, tombstones and a same-instant tie, and an integration test walks a real interleaved feed. `user_repo` missing with digests on the page is 503; cursor shape is validated before parsing; `PoolNotConnectedError` (a `RuntimeError` subclass) plus connection/OS errors map to 503. The mount test walks `create_app()`'s route dependency tree. Docs: owner details are a served-time snapshot; §9.6 rollback requires clearing the brain's pages, not just the cursor.
- **Lesson**: `statement_timeout` bounds statements, not transactions: any invariant that needs "this write is visible within N seconds of its stamp" must also bound idle-in-transaction time, and still call the `COMMIT` an unbounded remainder. A row-trigger change feed must also handle `TRUNCATE` with a statement trigger. When a query aliases a cast column to its own name, qualify the column in `ORDER BY`. A merge of two paged reads needs a no-DB test that walks page boundaries.
- **Triggered by**: ce-code-review S4 round 1 (reliability, adversarial, maintainability, correctness, kieran-python, testing, api-contract, data-migrations, ce-agent-native-reviewer, ce-learnings-researcher, security, project-standards).
- **Tags**: telemetry, export, postgres, timeouts, triggers, truncate, keyset-pagination, api-contract, testing
- **Issue**: none

### BUG-021: The digest export's backend copy named the external knowledge provider
- **Date**: 2026-10-04
- **Commit**: 5b7753b0 (`feat/transcripts-digest-export`)
- **File(s)**: `src/neura/server/api_telemetry_export.py`, `src/neura/db/migrations_telemetry/versions/027_digest_export_feed.py`, `src/neura/db/repositories/telemetry_session_digest_repo.py`, `src/neura/config.py`, `src/neura/main.py`
- **Root cause**: The export module, the migration 027 docstring, a config comment and a `main.py` comment named the external knowledge provider and its ingest host, which `tests/test_neura_interface_copy_guard.py` forbids anywhere under `src/neura`.
- **Fix**: Reworded to "knowledge base" / "knowledge-base collector"; the provider's name stays in `docs/` only.
- **Lesson**: Provider and host names belong in `docs/`, never in `src/neura` copy, docstrings or comments included; run the copy-guard test before committing new backend modules.
- **Triggered by**: self-discovered (`tests/test_neura_interface_copy_guard.py` failure).
- **Tags**: telemetry, copy-guard, export
- **Issue**: none

### BUG-020: A 429 shared the outage-deferral counter and stopped backing off past its cap; usage, midnight, digest coverage and dry-run gaps in the digest job
- **Date**: 2026-10-04
- **Commit**: d42457fb (round 4) and `fix(review): S3 round-5` (`feat/transcripts-session-digests`)
- **File(s)**: `src/neura/telemetry/{gateway_chat,session_digest_derivation,session_digest_rules}.py`, `src/neura/db/migrations_telemetry/versions/025_session_digests.py`, `src/neura/db/repositories/{telemetry_session_digest_repo,telemetry_session_text_repo}.py`, `src/neura/server/api_telemetry.py`, `src/neura/workbench/workbench_mcp.py`, `frontend/src/lib/api/telemetry.ts`, `frontend/src/app/(dashboard)/transcripts/_components/family-search-results.tsx`, `docs/runbooks/production-rollback.{md,html}`
- **Root cause**: Round 4: an answer with no usage block (or other field names, or zero prompt tokens) settled its reservation to 0, so unreported spend left the ledger. An exhausted 429 counted as an outage or as the family's failure, even though a 429 is the shared key's capacity. The token cap was checked only against today's ledger, so a backfill that crossed UTC midnight got a second allowance. Digests stored under an older redaction version were left out of search, but coverage still said `complete`. A dry run's family read timeout wrote a failure. Round 5: round 4's 429 fix reused `defer_family`, which bumps the shared `deferrals` counter and writes nothing once that counter reaches `MAX_DEFERRALS`. After about six 429 hours a family stopped moving back: it was eligible, sorted first and hit the 429 every hour, which stopped every run (BUG-019's stuck queue again). It also used up the outage deferrals, so a later outage charged it a real attempt. `_drive` checked the deadline before a batch's family reads, which can take minutes, so calls could start too late and be cancelled by arq mid-flight. The frontend dropped `stale_digests` and gave no reason for "Results may be incomplete". `missing_reason` said `pending` for families the job had given up on (`MAX_ATTEMPTS` with no activity since, or a member past the L1 retry cap), and the repository imported the job driver to read its exclusion rules.
- **Fix**: Round 4: unreported usage counts the answering attempt as maybe-billed. An exhausted 429 is a capacity deferral that stops the run. The cap bounds `max(today, run_tokens)`. `stale_digests` makes the scan `partial`. A dry run only counts a read timeout. Round 5: a `rate_limits` column (025, unshipped) and `defer_rate_limited` always write and double from `DEFER_BASE_MINUTES` to `MAX_RETRY_MINUTES` on their own counter, with no cap. `deferrals` and `MAX_DEFERRALS` now mean gateway outages only. `_process_batch` checks the deadline again after the reads and before reserving. The UI names re-redacting digests in the notice and in the empty state. `missing_reason` returns `failed` for both give-up cases, and the MCP tool says not to retry and points to `--retry-failed`. `EXCLUDED_CLASSES`, `STATE_LAST_RUN`, `MAX_ATTEMPTS` and the exclusion and human-prompt SQL predicates live in `session_digest_rules`, used by both the job and the repository. The rollback runbook got its changelog, `last_updated` and HTML twin.
- **Lesson**: A capped counter and an uncapped rule cannot share state. Once a fix exempts one failure kind from a cap, give it its own counter and write path, and test the path past the cap. A wall-clock budget check belongs right before the expensive, uncancellable step, not before the reads that come first. When the backend adds a coverage field, the client that renders coverage has to read it in the same change. An "it isn't ready yet" answer must check every way the job can give up for good.
- **Triggered by**: ce-code-review S3 rounds 4 and 5 (correctness, ce-learnings-researcher, kieran-python, kieran-typescript, testing, adversarial, maintainability, project-standards).
- **Tags**: telemetry, digests, reliability, llm, spend, rate-limit, mcp, frontend, docs
- **Issue**: none

### BUG-019: Retry exhaustion stopped every run as an outage, uniform 4xx and timeouts walked the backlog into give-up, and the candidate read was unbounded
- **Date**: 2026-10-04
- **Commit**: see `fix(review): S3 round-3` (`feat/transcripts-session-digests`)
- **File(s)**: `src/neura/telemetry/{gateway_chat,session_digest,session_digest_derivation,session_text_derivation,jev}.py`, `src/neura/db/migrations_telemetry/versions/{025_session_digests,026_session_digest_indexes}.py`, `src/neura/db/repositories/{telemetry_session_digest_repo,telemetry_session_text_repo}.py`, `src/neura/queue/jobs/session_digests.py`, `scripts/backfill_session_digests.py`, `src/neura/server/api_telemetry.py`, `src/neura/workbench/workbench_mcp.py`, `frontend/src/app/(dashboard)/transcripts/[id]/conversation/session-digest-panel.tsx`, `frontend/src/lib/api/telemetry.ts`
- **Root cause**: BUG-018's outage fix classified failures per call. Exhausted retries were always `gateway_unavailable`, so one family whose prompt kept drawing a 5xx was never recorded, never backed off, and stopped every hourly run from the front of the queue. A uniform 400 (unsupported parameter, no ZDR provider), a 402 and gateway-wide read timeouts were each recorded against every family, moving the backlog past `MAX_ATTEMPTS`. The candidate, catch-up and family reads had no statement timeout and depended on an index 026 may skip. The schemaless retry started a fresh round of attempts and httpx's scalar timeout did not bound an attempt's wall clock. Redaction upkeep only ran on the paid path. Head + tail unit loading joined the halves with no gap marker. Resumed families could outrank never-digested ones for the daily budget. `get_session_digest` advised an action no tool offers and guessed `disabled` from the API process's flag.
- **Fix**: Failures are held until the batch settles and classified there (`_resolve_failures`): 401/402/403/404 and auth/model types stop the run with nothing written; exhausted / lost / rejected are an outage only when no call in the batch was answered and two or more failed the same way (a 4xx only while nothing in the run was answered), and outage families are deferred (`deferrals`, doubling, capped by `MAX_DEFERRALS`) without an attempt; otherwise each is its family's failure. `GatewayChatError` carries `cause` and keyword-only billing fields. Reads run under `READ_STATEMENT_TIMEOUT` (status `read_timeout`) and the job checks the state-family index (status `index_missing`). Every attempt is wall-clock capped, connect/pool are bounded separately, and the schemaless retry gets the attempts left. `run_upkeep` runs while generation is off. The prompt marks the unloaded gap. Never-digested families sort first. The MCP tool reports `unknown_session` / `not_digestible` / `disabled` / `pending`, decided from data.
- **Lesson**: Whether a failure is the item's or the dependency's is a property of the batch, not of one call — decide after everything has settled, and make even the dependency's failures move the item back. A read on a job's hot path needs its own statement timeout and a precondition check for the index it cannot do without. Free maintenance must not hide behind the paid feature's kill switch.
- **Triggered by**: ce-code-review S3 round 3 (correctness, reliability, adversarial, kieran-python, performance, data-migrations, ce-agent-native-reviewer, api-contract, testing, maintainability, kieran-typescript, project-standards, ce-learnings-researcher).
- **Tags**: telemetry, digests, reliability, llm, spend, migrations, mcp, frontend
- **Issue**: none

### BUG-018: Migration 025 committed its tables ahead of its stamp, digests were clipped before redaction, and a gateway outage was blamed on every family
- **Date**: 2026-10-04
- **Commit**: see `fix(review): S3 round-2` (`feat/transcripts-session-digests`)
- **File(s)**: `src/neura/db/migrations_telemetry/versions/{025_session_digests,026_session_digest_indexes}.py`, `src/neura/telemetry/{session_digest,session_digest_derivation,gateway_chat}.py`, `src/neura/db/repositories/{telemetry_session_digest_repo,telemetry_session_text_repo}.py`, `src/neura/server/api_telemetry.py`, `src/neura/workbench/workbench_mcp.py`, `frontend/src/lib/api/telemetry.ts`, `frontend/src/app/(dashboard)/transcripts/_components/family-search-results.tsx`
- **Root cause**: BUG-017's fix moved the 024-table index builds into an `autocommit_block` at the end of 025. That block commits the migration transaction, so 025's tables committed while `alembic_version` still read 024. A 30-minute build cannot fit the container's `timeout 90`, so a killed or timed-out boot left the tables behind, and every later boot died on `DuplicateTable`. The digest validators collapsed whitespace and cut the middle out of long strings before redaction ran, so a token straddling the cut was stored as a fragment too short for its pattern (BUG-012/013/016 again). Every `_generate` exception was recorded against the family, so a revoked key or a bad model would exclude every family after about 31 hours of outage. The ledger charged 0 for retried 5xx and timed-out calls, and only after the whole batch returned. The prompt fingerprint covered the pure module, not the SQL that selects and pre-clips its input. Root and commit branches reached the prompt unredacted. The MCP tool hand-built a second digest shape that had already drifted from REST.
- **Fix**: The CONCURRENTLY builds moved to revision 026, which uses 014's bounded, non-fatal pattern (25 s statement / 5 s lock timeout, a valid index is skipped, INVALID leftovers are swept, a failed build is logged and skipped) and has a runbook (§7.4). `parse_digest` redacts the decoded JSON before validating it; hits from both passes are summed. `GatewayChatError.gateway_unavailable` (401/403/404, auth or model error types, exhausted retries) stops the run with status `gateway_unavailable` and records no attempt. New activity re-qualifies a family that gave up. The batch estimate is reserved before any call and each call settles it as it completes. Read/write timeouts are not retried. Attempts that may have been billed are charged at the estimate. `input_fingerprint()` covers the loaders and is pinned to `PROMPT_VERSION`. There is one shared `scrub_stored_digest`, and the re-scrub isolates each row. The MCP tool uses the REST projection and says when digests are disabled. Unit tests now cover the money paths without a database.
- **Lesson**: `autocommit_block()` commits everything before it, so never put it after DDL in the same revision: give CONCURRENTLY builds their own revision, bounded and non-fatal. Redact before any transform that can cut or join text, validators included. When a queue item fails, decide whether the failure belongs to the item or to its dependency before you charge the item. A spend cap must count spend when it is committed (reserve), not when it is confirmed.
- **Triggered by**: ce-code-review S3 round 2 (correctness, data-migrations, kieran-python, reliability, adversarial, maintainability, testing, api-contract, ce-learnings-researcher, ce-agent-native-reviewer, kieran-typescript, julik-frontend-races).
- **Tags**: telemetry, digests, migrations, alembic, redaction, llm, spend, reliability, mcp, frontend
- **Issue**: none

### BUG-017: Digest job scanned every headless family's units hourly, trusted epoch timestamps and raw-cut previews, and aborted on one failed write
- **Date**: 2026-10-04
- **Commit**: see `fix(review): S3 round-1` (`feat/transcripts-session-digests`)
- **File(s)**: `src/neura/telemetry/session_digest_derivation.py`, `src/neura/db/migrations_telemetry/versions/025_session_digests.py`, `src/neura/telemetry/gateway_chat.py`, `src/neura/telemetry/session_digest.py`, `src/neura/db/repositories/telemetry_session_digest_repo.py`, `scripts/backfill_session_digests.py`, `frontend/src/app/(dashboard)/transcripts/_components/digest-outcome.tsx`
- **Root cause**: The candidate query re-evaluates every family without a digest each hour, and its "holds a human prompt" probe scanned all of a family's L1 units — for the headless majority, nearly the whole table every run. Idleness read `telemetry_sessions.last_event_at`, which is the epoch placeholder for timestamp-less lines, so a live family looked idle. Agent-question previews are raw text cut at 160 chars at ingest and were redacted after the cut (BUG-012's lesson, missed again). A lock timeout on the digest write raised out of the batch and lost the run. A provider that rejects `response_format` failed every family. Families past the attempt cap had no way back. Re-scrub and read-time redaction skipped `artifacts`. The new 024-table indexes were built inside the DDL transaction, blocking projection writes. The outcome badge used `in`, which accepts prototype keys.
- **Fix**: A partial index on `telemetry_session_text (family_root_session_id) WHERE speaker = 'human'`; both 024-table indexes built `CONCURRENTLY` in an `autocommit_block`. Last activity is the later of `last_event_at` and the family's newest L1 unit. Previews at the cut length lose their trailing token run before redaction; paths and branches are structurally redacted before the prompt. Write failures (other than a dead connection) back the family off and the run continues. A 400/422 is retried once without the schema. `--retry-failed` on the backfill. Artifacts are structurally re-redacted. The run budget leaves room for a schema-rejected round. Own-key lookup for outcomes.
- **Lesson**: A per-run query over "everything not yet done" is a full scan once most of the corpus can never be done — give the never-eligible a one-lookup exit. Any field cut raw before storage needs the cut-token rule, wherever it is read. In a batch that spends money, one item's failure must cost that item, not the batch.
- **Triggered by**: ce-code-review S3 round 1 (performance, correctness, security, reliability, data-migrations, kieran-typescript lenses; run sequentially).
- **Tags**: telemetry, digests, performance, redaction, reliability, migrations, llm
- **Issue**: none

### BUG-016: Collapsed legacy subjects, PascalCase pairs and a strip-then-measure cut leaked; search coverage was corpus-wide and blind to unprojected text
- **Date**: 2026-10-04
- **Commit**: c92cc443 (`feat/transcripts-team-search`)
- **File(s)**: `src/neura/server/api_telemetry.py`, `src/neura/telemetry/payload_redaction.py`, `src/neura/telemetry/redacted_cut.py`, `src/neura/db/repositories/telemetry_session_text_repo.py`, `src/neura/workbench/workbench_mcp.py`, `frontend/src/app/(dashboard)/transcripts/_components/{family-search-results,session-search-panel}.tsx`
- **Root cause**: Context was again lost before redaction. Legacy subjects were whitespace-collapsed at ingest, so a 64-hex token pasted on its own line reached the store mid-line, where the contextual hex rule keeps it. Pair detection matched only lower-case `name`/`value`, so AWS `Name`/`Value`, `ParameterKey`/`ParameterValue` and `secretKey`/`secretValue` went through, and an SSM name like `/prod/db/password` was not read as `password`. The tail scan stripped a block before testing it against the cap, so a cut block with one leading newline looked uncut and kept a clipped token prefix. Embedded-JSON decode let `RecursionError` escape. Coverage was a single corpus-wide count of stale-rule sessions: it missed never-projected, failed, mid-rebuild sessions and text past each watermark, and a `scope=mine` search reported other users' backlog. Ranking scored every match before LIMIT, with no bound on concurrent searches over a shared 10-connection pool.
- **Fix**: Subjects lose every standalone 64-hex run at read time. Pairs match case-insensitively, with a shared prefix, a path name's last segment, and a secret-named `<prefix>Value`. Structured `Authorization` values lose short credentials. The tail cut is decided before stripping. JSON recursion falls back to text, and the ingest preview degrades to a marker. `SearchCoverage` counts stale and pending sessions in the search's own scope (cached per filter set), and `indexed_through` reports the watermark. Ranked candidates are capped (`capped`), and both searches share a semaphore under one request deadline. On the UI side, a failed later page keeps its results and gets an inline Retry, Retry on page 1 fetches once, and the in-session count says "so far" while a page is loading.
- **Lesson**: Stored text may already have lost the structure a rule depends on, so read-time redaction of legacy rows must assume the weakest shape. Match structural signals (key case, prefixes, path names) the way real tools emit them, not the way our fixtures spell them. A coverage claim must be scoped to the same filters as the results it qualifies, and it must count every way text can be missing, not only the one we just introduced.
- **Triggered by**: ce-code-review S2 round 5 (security, ce-learnings-researcher, correctness, reliability, data-migrations, adversarial, performance, api-contract, julik-frontend-races, kieran-python, maintainability, testing, project-standards).
- **Tags**: telemetry, redaction, security, search, transcripts, d2, scan-status, performance, frontend
- **Issue**: none

### BUG-015: Box-drawn tables, flattened JSON and glued tail blocks still leaked; search said "complete" over unscanned text
- **Date**: 2026-10-04
- **Commit**: a2bc686a (`feat/transcripts-team-search`)
- **File(s)**: `src/neura/telemetry/redaction.py`, `src/neura/telemetry/payload_redaction.py`, `src/neura/telemetry/redacted_cut.py`, `src/neura/db/repositories/telemetry_session_text_repo.py`, `src/neura/server/api_telemetry.py`, `src/neura/telemetry/chat_network.py`, `src/neura/workbench/workbench_mcp.py`, `frontend/src/app/(dashboard)/transcripts/_components/{session-search-panel,family-search-results}.tsx`
- **Root cause**: Three more places where context was lost before redaction. The table rule split cells only on ASCII `|`, so `railway variables` / `infisical secrets` box tables (short secrets, under the entropy floor) went through whole. Summary mode and the ingest preview `json.dumps`-ed a tool input before redacting it, and Codex `arguments` arrive as a JSON string, so `{"name": "DB_PASSWORD", "value": …}` lost the pairing key-aware redaction needs. The tail scan joined text blocks with a space before redacting, so a 64-hex token alone in its block landed mid-line, where the context-dependent hex rule keeps it; Codex `payload.content` arrays came back as raw JSON text. Separately, both searches said `complete` when they had not read everything: in-session at its batch / time bound with a resume cursor, cross-session while sessions waited for re-projection under a new rule version. The tsquery probe ran in the same round trip as the ranking, so `-wip` ranked the whole corpus until the timeout. Summary pages redacted an 8 KiB lookahead per clipped field, the same text several times.
- **Fix**: Box verticals are cell separators and border rows are delimiters (rows under a rule are only headers at a table's start; wrapped values are redacted to their end). Embedded JSON strings are decoded and walked with their key, and `redact_json_preview` gives summaries and the ingest preview a bounded key-aware form. The tail lateral returns capped text blocks; each is redacted alone and joined with `"\n\n"`, with the deadline checked between rows. `scan="partial"` (plus `stale_sessions`) is a distinct, typed value the API, MCP and UI treat as incomplete. The probe runs first and rejects queries with no indexable term. Redaction is memoised per event, the lookahead is 2.5 KiB, and a token straddling the window is read to its end.
- **Lesson**: "Redact before you flatten" also covers serialising (json.dumps, string_agg): judge every value with its key and its block boundary before turning it into one string. A search status is a claim about coverage. Any path that stops early or skips rows (cursor, batch cap, stale rows) must say so, and only a full read may say `complete`.
- **Triggered by**: ce-code-review S2 round 4 (security, adversarial, correctness, reliability, performance, api-contract, testing, kieran-python, agent-native).
- **Tags**: telemetry, redaction, security, search, transcripts, d2, scan-status, performance
- **Issue**: none

### BUG-014: /transcripts search window pinned by a re-click, stale pages across facet changes, a failed /team shown as one person
- **Date**: 2026-10-04
- **Commit**: 3e276079 (`feat/transcripts-team-search`)
- **File(s)**: `frontend/src/app/(dashboard)/transcripts/page.tsx`, `frontend/src/app/(dashboard)/transcripts/_components/{family-search-results,session-facets}.tsx`, `frontend/src/app/(dashboard)/transcripts/_components/speaker-labels.ts`
- **Root cause**: UI state was compared by value where it needed explicit intent. Re-clicking the active 30d pill minted a fresh timestamp, which read as a new pick and pinned search to 30 days. The family results page accumulator was not keyed to the request, so changing a facet could append page 2 of the old query to page 1 of the new one. A failed `/team` lookup fell back to a one-person list labelled "Everyone". The Filters badge counted list-only toggles that do nothing in search mode.
- **Fix**: The search window is an explicit "default" or "picked" choice, reset by Clear filters, and picks compare windows rather than timestamps. The page accumulator is keyed on the first page's request. A `/team` failure shows a retryable notice in the Person facet. Filters (N) and `isNarrowed` count a window only when one is set and skip inert toggles. One `SPEAKER_LABELS` record feeds both the cards and the facet.
- **Lesson**: Store user intent as intent ("picked") rather than inferring it from a derived value such as a timestamp. Key any client-side page accumulator to the exact request it belongs to. A failed lookup must look like a failure, never like a smaller real answer.
- **Triggered by**: ce-code-review S2 round 3.
- **Tags**: frontend, transcripts, search, state, pagination, error-states
- **Issue**: none

### BUG-013: Transcript redaction still lost to a diff prefix, structured headers, a raw-text cursor and raw-cut previews
- **Date**: 2026-10-04
- **Commit**: 1c9f93ea (`feat/transcripts-team-search`)
- **File(s)**: `src/neura/server/api_telemetry.py`, `src/neura/db/repositories/telemetry_session_text_repo.py`, `src/neura/telemetry/payload_redaction.py`, `src/neura/telemetry/redacted_cut.py`, `src/neura/workbench/workbench_mcp.py`
- **Root cause**: Same class as BUG-012, with context destroyed before redaction in new places. The summary diff preview glued `-` onto each removed line before redacting, and the assignment rule's name lookbehind rejects a name right after `-`, so an old `.env` value came back in clear. The in-session tail still filtered on raw text with `ILIKE`, so its resume cursor (and its redaction work) moved only when the raw text matched, which made the cursor an oracle for a guessed secret prefix. The payload walker judged a value only by its own key, so `{"Authorization": "Token …"}`, `{"name": "DB_PASSWORD", "value": …}` and maps under `api_keys` reached teammates whole. An oversized event's preview was cut raw at ingest. Up to 10 tail batches each got a fresh 5 s statement timeout.
- **Fix**: Each edit side is redacted before it is split and prefixed. The tail is paged by `seq` in fixed batches with no text predicate and matched only on redacted text, under one monotonic deadline that returns a resume cursor. The walker treats header-named keys (and HAR / env `name`/`value` pairs) as header lines or named assignments, and dict children inherit a secret-named parent. The ingest preview is redacted before its cut, and at read time a cut preview loses its trailing token. A single `redact_head` helper now owns redact-then-cut.
- **Lesson**: Any prefix, sibling key or parent key that carries the "this is a secret" signal has to reach the redactor along with the value. A search cursor is part of the response, so it must not depend on raw text either: progress has to be a function of position, never of a match.
- **Triggered by**: ce-code-review of S2, round 2 (correctness, security, adversarial, reliability, kieran-python).
- **Tags**: telemetry, redaction, security, search, transcripts, d2, oracle
- **Issue**: none

### BUG-012: Team-readable transcript reads leaked secrets through search hits, summaries, dict keys and stale L1 rows
- **Date**: 2026-10-04
- **Commit**: c4bdaf5b (`feat/transcripts-team-search`)
- **File(s)**: `src/neura/db/repositories/telemetry_session_text_repo.py`, `src/neura/server/api_telemetry.py`, `src/neura/telemetry/payload_redaction.py`, `src/neura/telemetry/redaction.py`, `src/neura/telemetry/chat_network.py`, `src/neura/workbench/workbench_mcp.py`
- **Root cause**: Every leak was redaction applied after something that destroys context. In-session tail search matched raw text by `ILIKE` and still returned a row when the needle sat inside redacted text, so any teammate could confirm a guessed token prefix one character at a time. Summary payloads and session subjects were cut (500 / 180 chars) before the redactor saw them, so a token straddling the cut was too short for its pattern. The payload walker redacted each string without its dict key (`{"password": x}`) and skipped `STRUCTURAL_KEYS` values entirely. L1 reads never checked `rule_version`, so rows written under r3 were served team-wide until re-projection. Redactor v4 lost `-b` / `--cookie` on backslash-continued curl lines. Read-time redaction ran on the event loop.
- **Fix**: Tail rows count only when the needle survives redaction, batches continue past dropped rows and a resume cursor keeps paging honest; summaries and previews redact a bounded lookahead before the cut, and stored cut subjects lose their last word; `redact_named_value` judges a value by its key, structural values keep shaped-secret rules; L1 reads join the state's `rule_version` and a stale watermark reads as unprojected; curl continuations are one logical line and `--cookie` counts anywhere; event / memory redaction runs in a thread and full-payload pages are clamped.
- **Lesson**: Redact first, then cut, window, match or summarise — never the other way round. A search over raw text is an oracle unless a hit is defined on the redacted text. Structured data needs its key as redaction context.
- **Triggered by**: ce-code-review of S2 (security, adversarial, correctness, performance, reliability).
- **Tags**: telemetry, redaction, security, search, transcripts, d2
- **Issue**: none

### BUG-011: Prompts typed while Claude was busy never reached L1, and the L1 keep/drop SQL was not fingerprinted
- **Date**: 2026-10-03
- **Commit**: c4bdaf5b (`feat/transcripts-team-search`); fixed independently on `feat/transcripts-session-text` in e873428a (merged here: the agent-driven gate on queued prompts is the parent's; EXTRACTION_VERSION 7)
- **File(s)**: `src/neura/telemetry/session_text.py`, `src/neura/telemetry/session_text_derivation.py`
- **Root cause**: Claude Code stores a prompt typed during a running turn only as an `attachment` line (`attachment.type = queued_command`, `origin.kind = human`); no `user` line exists. `TEXT_EVENT_TYPES` left out `attachment`, so the follow-up instructions of long orchestration sessions were missing from search. Separately, the SQL prefilter (`_EVENTS_SQL`) and the copy / child-kind rules lived in the derivation module, which `extraction_fingerprint()` does not hash, so editing them changed what new sessions stored without a version bump.
- **Fix**: `attachment` joins `TEXT_EVENT_TYPES`; the prefilter keeps only `queued_command` attachments and `_queued_prompt` emits a `human` unit for `commandMode = prompt` with a human (or, in older versions, absent) origin, dropping `peer` `<agent-message>` and task notifications. The prefilter (`TEXT_EVENT_FILTER_SQL`), `CODEX_COPY_TYPES` and `CHILD_KINDS` moved into `session_text.py`, under the fingerprint. `EXTRACTION_VERSION` 3.
- **Lesson**: Before deciding which transcript line types carry human text, grep real transcripts for every line type the daemon uploads, not just `user`/`assistant`. A rule-version pin only guards what it hashes: keep every keep/drop rule, SQL included, in the fingerprinted module.
- **Triggered by**: ce-code-review round 3 (correctness: "queued_command attachments never reach L1"; testing/maintainability: "RULE_VERSION fingerprint does not cover the SQL prefilter").
- **Tags**: telemetry, session-text, claude-code, extraction, rule-version
- **Issue**: none

### BUG-010: L1 projection transactions and the hourly budget were unbounded
- **Date**: 2026-10-03
- **Commit**: 0440fd44, then c4bdaf5b (`feat/transcripts-team-search`); fixed independently on `feat/transcripts-session-text` in e873428a (merged here, this branch's `deferred` count kept)
- **File(s)**: `src/neura/telemetry/session_text_derivation.py`
- **Root cause**: The first projection wrote a whole session in one transaction, holding the FK `FOR KEY SHARE` lock ingest's `FOR UPDATE` waits on (fixed in 0440fd44 with one bounded transaction per page). Round 3 found two leftovers: the wall-clock budget was checked only between 50-session batches, so one batch (a stale-rule sweep, or first enablement over full histories) could run past arq's 1800 s timeout and lose `put_state` / `refresh_family_roots`; and every page recounted `count(*)` / `sum(redaction_hits)` over all the session's rows inside that bounded transaction, quadratic across pages.
- **Fix**: `run_incremental` passes a deadline into `project_session_batch` / `_project_one`, checked before each session and each page; a stopped pass keeps `INCOMPLETE_ERROR` (resumable) and is reported as `partial` (fresh work) or `tail_deferred` (tail). `FINALIZE_RESERVE_SECONDS` pins the arq slack. Counts are recomputed only on the final page (and zeroed on reset). Unit rows are a `UnitRow` NamedTuple whose fields generate the column list and placeholders.
- **Lesson**: A budget checked at batch boundaries is not a budget; check it at the smallest unit of work that can be resumed. Never aggregate over a growing set inside a per-page transaction.
- **Triggered by**: ce-code-review rounds 1 and 3 (reliability, kieran-python).
- **Tags**: telemetry, session-text, postgres, locking, arq, budget
- **Issue**: none

### BUG-009: Workflow-harness briefs were dropped from L1
- **Date**: 2026-10-03
- **Commit**: 0440fd44
- **File(s)**: `src/neura/telemetry/session_text.py`
- **Root cause**: A workflow harness relays a script's brief as a user line starting `[Workflow harness`, in root and child transcripts. In a root session the human-prompt rule classed it as non-human and dropped it, so the task a workflow agent was given was not searchable.
- **Fix**: `is_workflow_brief` keeps it as `parent_agent` in any session, for Claude and Codex.
- **Lesson**: Text that is neither the human nor the assistant still has a speaker; decide attribution per envelope, not by "human or drop".
- **Triggered by**: ce-code-review round 1.
- **Tags**: telemetry, session-text, workflows, extraction
- **Issue**: none

### BUG-008: L1 redaction let credentials through in several common shapes
- **Date**: 2026-10-03
- **Commit**: 0440fd44, 0e24aa80, then c4bdaf5b on `feat/transcripts-team-search` (REDACTION_VERSION 4); fixed independently on `feat/transcripts-session-text` in e873428a, whose later rounds (a768e681 xoxc/xoxd and upper-case BEARER, bbd73ba1 / e3e34a94 IPv6, joined-URL and socket-path hosts, e44a60b5 whole-word hash words) were merged in at REDACTION_VERSION 9
- **File(s)**: `src/neura/telemetry/redaction.py`
- **Root cause**: Each rule was written for the canonical shape only. Round 1: URL userinfo stopped at the first `@`, letters-only / unquoted env values and placeholder prefixes (`my-…`, `$…`) were exempt. Round 2: hosts followed by punctuation, `*_KEY` / `PWD` / hyphenated names. Round 3: markdown labels (`**Password:** x`, where the unquoted value `**` matched the `\*+` placeholder), markdown table cells and seed-user tables, subscript assignments (`os.environ["X_SECRET"] = …`), plural names (`DB_CREDENTIALS`, `API_KEYS`), a bare 64-hex token pasted as a prompt, token-only URL userinfo (`https://<40hex>@github.com`), Daytona / Stripe webhook / Google OAuth / Infisical token shapes. Over-redaction: curl's `-b` cookie rule fired on `git checkout -b`. Performance: `_CALL_RE` / `_SUBSCRIPT_RE` (`(?:.*\))?[)\]…]*$`) were quadratic on runs of closers, and the timing test used an absolute 0.2 s bound that failed under coverage.
- **Fix**: Optional emphasis around the name and after the separator; a closing `]` after the name's quote; plural and spaced (`API key`) names as weak names with a count / pagination guard (`max_tokens`, `nextPageTokens`); a line-based table pass (row and header-column forms) requiring credential-shaped values; standalone hex redacted when alone on its line or in a short unit unless a hash word is near or it is a `sha256sum` listing; a token-only userinfo rule; new provider patterns; `-b` only on a line that runs `curl` (bisect over precomputed positions), unquoted values stop at whitespace; a linear `_is_call_or_subscript` helper; timing tests assert a doubling ratio.
- **Lesson**: Probe each redaction rule with how the text is actually written by agents (markdown bold, tables, code subscripts, plural env names, a bare paste), not just the canonical `NAME=value`. A placeholder exemption is a bypass if its pattern can match decoration. Assert linear time as a scaling ratio, never as a wall-clock bound.
- **Triggered by**: ce-code-review rounds 1-3 (security, adversarial, performance, testing, learnings-researcher citing the 2026-07-30 transcript audit).
- **Tags**: telemetry, redaction, security, regex, performance, session-text
- **Issue**: none

### BUG-007: Resumed/forked Claude copies with a rewritten sessionId still double-counted
- **Date**: 2026-09-25
- **Commit**: see PR (branch `fix/productivity-fork-session-rewrites`)
- **File(s)**: `src/neura/telemetry/productivity_derivation.py`
- **Root cause**: BUG-006's proof needed the copy to keep the parent's `sessionId`. Some copies (resume-as-new / `--fork-session`) rewrite `sessionId` to the new session's own id, so they look native. `--forked-only` also chose sessions by shared `started_at`, which fails once a session picks up an epoch-0 event (the original `c9488991` now has `started_at = 1970-01-01`).
- **Fix**: Prove copies by the same payload `uuid` at the same `occurred_at` in another UUID-named session of the same user, found by time overlap. Owner = the holder whose line carries its own `sessionId`, then earliest `created_at`/id. Peer events are read per peer via LATERAL on `(session_id, seq)` (the unconstrained version seq-scanned 14M rows). `--forked-only` now also selects sessions with duplicated prompt facts.
- **Lesson**: Don't prove a copy by a field the copier may rewrite (`sessionId`); use the line's own immutable identity (`uuid` + timestamp). Never pick candidates by `started_at`: one bad event moves it.
- **Triggered by**: coordinator report after the PR #396 rollout (duplicates went 99 → 68, not 0).
- **Tags**: telemetry, productivity, dedup, claude-code, forks, performance
- **Issue**: none

### BUG-006: Forked Claude transcripts double-counted productivity prompts
- **Date**: 2026-09-25
- **Commit**: see PR (branch `fix/productivity-forked-session-dups`)
- **File(s)**: `src/neura/telemetry/productivity_derivation.py`, `scripts/backfill_productivity.py`
- **Root cause**: Forking/branching a Claude Code conversation writes a new transcript file whose first lines are the parent's, copied verbatim (same `uuid`, same `sessionId` = the parent's external id). The daemon uploads it as its own telemetry session, and the productivity derivation derived each session in isolation, so every copied human prompt, agent question and active minute was counted in both sessions (99 of 7,649 prod prompt facts).
- **Fix**: `load_copied_event_ids` proves copies per batch (payload `sessionId` names another session of the same user whose events contain the same `uuid`) and excludes them from user lines, active minutes and questions. Incremental runs also re-derive fork candidates (same user/tool/`started_at`) when an original arrives late; `backfill_productivity.py --forked-only` repairs existing facts.
- **Lesson**: Transcript files are not disjoint: a session's raw events can include another session's history. Dedupe on the line's own identity (`uuid` + originating `sessionId`), never on the file it arrived in — and only where the copy is provable (subagent transcripts share the parent's `sessionId` but not its `uuid`s).
- **Triggered by**: user report with prod evidence (session 7b8948a5 vs 72641f75).
- **Tags**: telemetry, productivity, dedup, claude-code, forks
- **Issue**: none

### BUG-005: PR Lens creation instructions omitted evidence publication
- **Date**: 2026-09-07
- **Commit**: `4d165336` (PR #375)
- **File(s)**: `.claude/commands/push-pr.md`, `scripts/pr-lens/test_pre_pr.py`
- **Root cause**: The command referenced a body file without creating it or uploading the diagram; the CLI stub recorded only command names, hiding argument regressions.
- **Fix**: Write the body, attach the manifest-selected diagram, verify its uploaded URL, use one target for validation and creation, and assert complete CLI arguments.
- **Lesson**: Validate artifact creation, publication, and target selection together; test the arguments that connect each stage.
- **Triggered by**: Greptile CLI review `881848e1-2a26-4d4f-b2b6-6f0af66b5fb6` (4/5), plus independent target-consistency review.
- **Tags**: pr-lens, documentation, testing, developer-workflow
- **Issue**: `abhirupghosh/neura#376`


### BUG-004: preview-webhooks flaked on Railway's env-before-instances provisioning window
- **Date**: 2026-08-10
- **Commit**: (this PR)
- **File(s)**: `scripts/hookdeck_gateway.py`, `.github/workflows/preview-webhooks.yml`, `docs/runbooks/hookdeck-preview-webhooks.md`
- **Root cause**: Railway creates the preview *environment object* before the *service instances* inside it finish provisioning. `preview-upsert` mutations issued in that window (`serviceDomainCreate`, and one step later `variableUpsert`/`serviceInstanceRedeploy` against neura-worker) fail with `ServiceInstance not found` wrapped in a GraphQL `INTERNAL_SERVER_ERROR`, and `_railway()` turned every GraphQL error into `SystemExit` — bypassing the 20×30 s discovery retry loop that exists for exactly this window. Failed identically on 2026-08-08 and 2026-08-10 (PR #325); both healed on re-run within minutes.
- **Fix**: `RailwayNotReadyError` raised when *all* GraphQL error messages match the known not-ready markers (anything else, including mixed batches and malformed shapes, stays a fatal `SystemExit` with the full payload). The discovery loop and a new `_await_service_ready()` wrapper around the per-service dry-run gate both catch it and keep waiting; exhaustion now reports "service instance never became ready" instead of the false "No Railway preview environment found"; `main()` converts any escaped instance into a clean `SystemExit`. Job gains `timeout-minutes: 30`.
- **Lesson**: A retry loop only covers the failure modes routed through it — an error-to-fatal shortcut in a shared helper (`_railway`'s blanket `SystemExit`) silently exempts every later call site from the loop's patience. When an external platform has an eventual-consistency window, classify its "not ready yet" errors at the transport helper and let *every* caller opt into waiting, and make exhaustion messages name what was actually observed.
- **Triggered by**: self-discovered — `hookdeck-connection` failure on PR #325, plus two adversarial review agents who proved the first fix attempt left the neura-worker path uncovered and the exhaustion message wrong.
- **Tags**: ci, github-actions, railway, graphql, retries, eventual-consistency, webhooks, hookdeck
- **Issue**: none (project 028 has no ticket; spec is source of truth)

### BUG-003: Cloudflare 1010 blocked Hookdeck API calls from CI (Python-urllib User-Agent)
- **Date**: 2026-08-04
- **Commit**: 65cd076f (PR #307)
- **File(s)**: `scripts/hookdeck_preview_connection.py`, `.github/workflows/preview-webhooks.yml`
- **Root cause**: Cloudflare bot protection in front of `api.hookdeck.com` rejects requests carrying urllib's default `Python-urllib/3.x` User-Agent when they originate from GitHub Actions runner IPs (`HTTP 403`, Cloudflare error code 1010). Local testing with curl (normal UA, residential IP) passed, masking the failure until the first real CI run — PR #306's `closed` event.
- **Fix**: Send explicit `User-Agent: neura-preview-webhooks/1.0` and `Accept: application/json` headers on every request in the script; add a `workflow_dispatch` trigger so the lifecycle can be re-run from the Actions UI after such failures.
- **Lesson**: A stdlib-`urllib` script that passes local testing is NOT validated for CI — Cloudflare-fronted APIs commonly block the default Python UA from datacenter IPs. Always set an explicit User-Agent in scripts that call third-party APIs, and treat the first CI execution against the real API as a required validation step, not a formality.
- **Triggered by**: self-discovered — post-merge verification of the PR #306 workflow run (`gh run view` on the failed `closed` event).
- **Tags**: ci, github-actions, cloudflare, urllib, user-agent, webhooks, hookdeck
- **Issue**: none (project 028 has no ticket; spec is source of truth)

### BUG-002: Database views proxy requests returned 401
- **Date**: 2026-06-04
- **Commit**: 582180e
- **File(s)**: `src/neura/server/api_database_views.py`, `tests/test_api_database_views.py`
- **Root cause**: The database-view router was included without the shared `api_auth_dependency`. The Next.js proxy forwarded the service bearer token and signed `X-User-*` headers, but FastAPI never ran the auth dependency, so `request.state.user` stayed empty and database-view handlers returned `401 Not authenticated`.
- **Fix**: Add the standard API auth/rate-limit dependencies to `database_view_router` and cover the production-style signed proxy header path in API tests.
- **Lesson**: Any `/api` router that reads `request.state.user` must declare the auth dependency at router construction time; test-only user middleware can mask missing production auth wiring.
- **Triggered by**: User report: production `https://neura.abhirupghosh.com/api/proxy/database-views` returned HTTP 401.
- **Tags**: auth, proxy, fastapi, database-views, testing
- **Issue**: none

### BUG-001: Design-system catalog exhausted shared API rate limit
- **Date**: 2026-05-19
- **Commit**: 604da7f
- **File(s)**: `frontend/src/components/design-system/catalog/prototype-image.tsx`, `src/neura/server/api_auth.py`
- **Root cause**: The catalog mounted every component card and each card immediately called `usePrototypes`, creating a burst of per-card `/api/design-system/prototypes` requests. Those browser requests all arrived through the Next.js proxy with the same shared `API_AUTH_TOKEN`, so FastAPI counted them against one global 100/minute limiter bucket.
- **Fix**: Gate catalog prototype fetches behind viewport/interactions, and key verified proxied traffic by `request.state.user.id` instead of the shared service token.
- **Lesson**: Treat mounted list items as active work, not lazy work. When a browser proxy uses a service token, rate-limit by the verified end-user identity after auth populates it.
- **Triggered by**: User report: production `/api/proxy/design-system/components` returned HTTP 429 after deploying PR #150.
- **Tags**: frontend, rate-limiting, proxy, swr, design-system
- **Issue**: none (predates the GitHub Issues cutover)

### BUG-044: Weekly security fixes must include runtimes and nested tooling dependencies
- **Date**: 2026-10-24
- **Commit**: Security upgrade branch (final commit recorded on issue)
- **File(s)**: pyproject.toml, uv.lock, package manifests/locks, Dockerfiles, CI workflow
- **Root cause**: Locked packages and floating Node/Bun image tags retained versions affected by newly published security advisories. GitHub dependency alerts omitted some nested frontend tooling advisories.
- **Fix**: Upgrade affected weekly Python and frontend packages, refresh nested SDK/parser/network tooling, and pin Node/Bun across runtime images and CI. Preserve the existing React Hooks lint plugin version while updating Next's matching ESLint config, avoiding unrelated rule behavior changes.
- **Lesson**: Check live advisories against every lockfile and runtime, including developer tooling. Verify runtime images separately from application package upgrades.
- **Triggered by**: self-discovered during user-requested weekly CVE remediation
- **Tags**: security, dependencies, runtime, supply-chain
- **Issue**: abhirupghosh/neura#463

### Railway parser rejects BuildKit secret mounts
- Date: 2026-11-08
- Files: Dockerfile, .github/workflows/ci.yml, scripts/dockerfile-ci.py
- Root cause: GitHub Docker accepts RUN secret mounts, but Railway rejects every non-cache mount during its pre-build parser stage, even when ARG credentials are available.
- Fix: keep the canonical Railway Dockerfile mount-free and generate a CI-only copy adding ephemeral secrets to both builder dependency installs. Reject unsupported install drift.
- Lesson: a successful generic Docker build does not validate Railway's Dockerfile parser. Check platform build output and preserve separate credential delivery paths.
- Triggered by: production API and worker deployment failures after PR 472.
- Tags: railway, docker, build, credentials
- Issue: abhirupghosh/neura#473

### Standalone review worker omitted database-backed GitHub App bootstrap
- Date: 2026-11-08
- Files: src/neura/reviews/worker.py, railway.review-worker.toml
- Root cause: the standalone consumer never executes API bootstrap, which registers the encrypted GitHub App config repository. Production stores App signing credentials in the DB and has no env fallback, so standalone preparation/posting cannot authenticate.
- Fix: register the same database-backed getter before jobs can be claimed, validate credential resolution at startup, and clear it while closing the pool on setup/run failures. Add a dedicated no-port Railway worker config with DB, Redis, encryption-key and persistent-session prerequisites.
- Lesson: each process entry point must wire shared authentication and dependencies explicitly; API startup does not initialize a separate consumer process.
- Triggered by: dedicated reviewer production rollout, before first consumer activation.
- Tags: reviews, worker, startup, github-app, credentials, railway
- Issue: abhirupghosh/neura#475
