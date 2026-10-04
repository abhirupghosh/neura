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

## Entries

<!-- New entries go below this line. Keep newest at the top. -->

### BUG-010: L1 session-text runs could outlive their arq timeout
- **Date**: 2026-10-04
- **Commit**: 0440fd44, and the `fix(review)` commit after 0e24aa80
- **File(s)**: `src/neura/telemetry/session_text_derivation.py`
- **Root cause**: Round 1: one session was projected in a single long transaction. Round 3: the wall-clock budget was checked only between 50-session batches, and `_project_one` read every page without looking at the clock. A rule bump (stale sweep from seq -1) or first enablement could run one batch past the 1800 s arq timeout, and a cancelled run skips `put_state`, root refresh and the completion log.
- **Fix**: Page-bounded transactions (round 1). A `deadline` now goes into `project_session_batch` / `_project_one`, which check it before each session and before each page after the first. A session that is cut short keeps its `projection incomplete` state row and resumes from its own watermark.
- **Lesson**: A time budget has to be checked at the smallest unit of work that can take a long time, not at the outermost loop. If code yields to a cancellable scheduler, it must leave resumable state after every unit.
- **Triggered by**: ce-code-review rounds 1 and 3 (reliability, kieran-python)
- **Tags**: telemetry, arq, budget, transactions, resumability
- **Issue**: none recorded (S1 session-search slice)

### BUG-009: Prompts the L1 projection dropped (workflow briefs, mid-turn queued prompts)
- **Date**: 2026-10-04
- **Commit**: 0440fd44, and the `fix(review)` commit after 0e24aa80
- **File(s)**: `src/neura/telemetry/session_text.py`, `src/neura/telemetry/session_text_derivation.py`
- **Root cause**: The human-prompt rule (reused from productivity) drops harness envelopes, and that silently swallowed `[Workflow harness …]` briefs. Separately, Claude Code stores a prompt typed while a turn is running only as an `attachment` line (`queued_command`, `commandMode=prompt`, `origin.kind=human`). That line has no `user` copy, and `attachment` was not in `TEXT_EVENT_TYPES`. Also, the SQL prefilter (`_EVENTS_SQL`) and the copy/child rules sit outside the module that `extraction_fingerprint` hashes, so editing them would not have failed the version pin.
- **Fix**: Workflow briefs are kept as `parent_agent`. `attachment` is selected only when it is a `queued_command` and is stored as `human` after the harness and slash checks. A second pinned test fingerprints `_EVENTS_SQL`, `_CODEX_COPY_TYPES`, `_CHILD_KINDS` and `TextSession`. `EXTRACTION_VERSION` moved to 3.
- **Lesson**: When a projection keeps "human prompts", check real transcripts for every line type that carries a person's words, not just `user` lines. Any rule that decides what is stored has to be inside the versioned fingerprint, including the SQL prefilter.
- **Triggered by**: ce-code-review rounds 1 and 3 (correctness, testing, maintainability)
- **Tags**: telemetry, l1, claude-code, transcripts, rule-version
- **Issue**: none recorded (S1 session-search slice)

### BUG-008: L1 redaction let common credential shapes through
- **Date**: 2026-10-04
- **Commit**: 0440fd44, 0e24aa80, and the `fix(review)` commit after them
- **File(s)**: `src/neura/telemetry/redaction.py`
- **Root cause**: Each rule was written for one canonical form, and real transcripts use many forms:
  - URL userinfo containing `@ / #` in the password, or only a token with no `:`
  - unquoted or letters-only assignment values, placeholder exemptions that matched real values, and `config["password"] = …` subscript assignments
  - markdown-labelled values (`**Password:** x`, where the `**` was read as a placeholder)
  - a bare 64-hex token pasted with no credential word
  - Daytona, Stripe-webhook, Google OAuth and Infisical token shapes

  Two regexes for "is this a call or subscript" (`.*\)` followed by a closing-punctuation class) were quadratic: `f[` followed by 30,000 `]` took 4.8 s inside the shared worker. The cookie rule's bare `-b` also fired on `git checkout -b`.
- **Fix**: Added rules or widened the existing ones for each shape. Replaced the regexes with a linear `_is_call_or_subscript`. `-b` now counts only after `curl` on the same line. The timing test now checks how time scales with input size instead of a 0.2 s wall-clock limit. `REDACTION_VERSION` moved to 4.
- **Lesson**: Test redaction with the forms agents actually print (markdown, subscripts, git remotes), not just `NAME=value`. Prove every new regex is linear with a test that doubles the input size, and make the redactor's false-positive guards (branch flags, digests, usernames) as explicit as its positive cases.
- **Triggered by**: ce-code-review rounds 1-3 (security, performance, adversarial, ce-learnings-researcher)
- **Tags**: telemetry, redaction, secrets, regex, redos, false-positives
- **Issue**: none recorded (S1 session-search slice)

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
