# Adversarial review — feat/telemetry-git-context

- Date: 2026-09-24
- Status: **passed**. Every major from both reviewers was confirmed and fixed
  with a regression test. The minors were fixed too, except one part of the
  sweep-concurrency finding, which is listed under follow-ups. No blocker or
  major is left unfixed.
- Reviewers:
  - **Codex CLI** (`codex exec --sandbox read-only`, diff inlined). It ran
    (exit 0), but its own shell sandbox did not start, so it could not read
    surrounding files or run tests. Its findings come from the diff alone.
  - An independent **Claude Opus subagent** (fresh context, cold read). It
    reproduced its lock-out, NUL-byte and undated-resend findings against a
    migrated TimescaleDB, and its userinfo findings by calling `parse_remote`.
  - The resolver checked every finding against the code and added a
    regression test for each one, then hit a usage limit before committing.
    The orchestrating session re-ran every gate below on a fresh
    `timescale/timescaledb:latest-pg16` container and committed.
- Scope: 6 commits vs `origin/main`.
  - Telemetry migration 017: the `telemetry_git_contexts` table, and the
    `repo_source` CHECKs now admit `git_context`.
  - `POST /api/telemetry/git-context`.
  - Git-context attribution at ingest: cwd matches at rank 3, touched-path
    matches at the `file_paths` rank 1.
  - A background re-attribution sweep on upsert.
  - Contract doc `docs/telemetry-ingest.md` §4.1.
- Two choices were made before this review and were not re-opened:
  `git_context` (rank 3) may replace `mcp` (rank 2), and touched-path matches
  are written at rank 1 and only fill empty or `file_paths` slots. Findings
  about how they were *implemented* were in scope, and #6 and #8 are two of
  those.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | Migration 017 did DROP CONSTRAINT, ADD … NOT VALID and VALIDATE in one transaction. The ACCESS EXCLUSIVE lock from the DROP is held until commit, so it covered the VALIDATE scan: the NOT VALID/VALIDATE split protected nothing. | MAJOR | — (Opus called the pattern OK, "same as 016") | **CONFIRMED**. In Postgres a table lock is held until the transaction ends, and `lock_timeout` only limits the wait to acquire it. | **Fixed.** The swaps are catalog-only `NOT VALID` inside the migration transaction. `VALIDATE` runs afterwards in `op.get_context().autocommit_block()`, holding only SHARE UPDATE EXCLUSIVE, with a 25 s budget per statement. It is non-fatal: a timeout logs "left NOT VALID", and the CHECK is still enforced for new rows. Because the DDL now commits before `alembic_version` is stamped, `upgrade()` was also made idempotent (`if_not_exists`, `DROP CONSTRAINT IF EXISTS`). Tests: `test_upgrade_is_rerunnable_after_a_partial_apply` (stamp 016, then upgrade head again), and the downgrade/upgrade round trip asserts `convalidated = t`. |
| 2 | `captured_at` was not advanced on a same-triple re-send. A delayed, older observation of another remote could then pass the timestamp gate and roll the root back. An undated entry always won, and wiped the stored `captured_at`. | MAJOR | MINOR | **CONFIRMED** (Opus reproduced the undated case) | **Fixed.** The `DO UPDATE` gate is now: a strictly newer dated entry always writes, even with the same triple, so `captured_at` works as a watermark. An entry with the same date writes only if the triple changed. An undated entry never replaces a dated row. The response still counts watermark-only writes as `unchanged`, via a `triple_changed` column computed against the `prev` CTE. Tests: `test_same_triple_resend_advances_the_watermark` (A@10, A@12, then B@11 is refused), `test_undated_entry_never_replaces_a_dated_row`. |
| 3 | Some values pass Pydantic but cannot be stored, and they share one multi-row INSERT with their siblings: a NUL character, `resolver_version` above int4, or a long incompressible `root_path` that exceeds the B-tree entry limit of the `(user_id, hostname, root_path)` unique index. One bad entry fails the whole batch with a 5xx, and the daemon retries it forever. | MAJOR | MINOR (NUL) | **CONFIRMED** (Opus reproduced NUL → `CharacterNotInRepertoireError`. The resolver reproduced the index limit with psql: "index row size exceeds btree … maximum", with a hint to use an MD5 index) | **Fixed.** Any NUL in a text field makes that entry `rejected`, and a NUL in `hostname` returns 422. `resolver_version` is `Field(ge=0, le=2**31-1)`. Uniqueness is now a unique index on `(user_id, hostname, md5(root_path))`, and the upsert uses `ON CONFLICT (user_id, hostname, md5(root_path))`. The `DO UPDATE` re-checks `root_path = EXCLUDED.root_path`, so a digest collision does nothing instead of writing another root's row. Tests: `TestDatabaseUnstorableValues` (NUL in each of 6 fields, three out-of-range versions, int4 max accepted, NUL hostname returns 422), `test_long_incompressible_root_is_stored` (a ~4 KB random root plus a sibling), `test_unique_key_is_a_root_digest`. |
| 4 | Race: if ingest promotes a session to `git_context` before the sweep runs, the sweep skips it (rank is already 3), so `telemetry_fact_events.repo_name` from earlier batches stays wrong permanently. | MAJOR | — | **CONFIRMED** by reasoning, then pinned with a test | **Fixed.** When ingest moves a session onto a git-context answer (cwd match at rank 3, a corrected nested root, or a git-verified touched path) and earlier batches exist (`next_seq > 0`), it re-stamps that session's earlier facts. This is best-effort, under a savepoint, and never fails the batch. Test: `test_promotion_by_ingest_restamps_earlier_facts`, which also checks the scheduled sweep then finds nothing to do and settles the root. |
| 5 | Per-session sweep work was unbounded. The statement timeout covered only one scan; each session's full grouped touch history was read untimed; `attribute_from_contexts` expanded every count into `count` Python tuples on the API event loop. | MAJOR | — | **CONFIRMED** (`[(owner, name)] * count`) | **Fixed.** `weighted_modal_repo` takes `(owner, name, count)` and never expands counts, and `modal_repo` now delegates to it. Touched paths are read in chunks of 100 sessions, capped at the 1000 most-touched distinct paths per session, under a 10 s statement timeout per chunk. Root matching uses `RootIndex`, which walks up the path's parent directories (O(depth)) instead of scanning up to 5000 roots per path. The decide loop also yields to the event loop every 50 sessions. Tests: `test_huge_counts_are_weighted_not_expanded` (weights of 10⁹), `TestRootIndex` (matches the linear longest-prefix scan on 12 edge-case paths), `TestWeightedModal`. |
| 6 | The documented recovery for sessions beyond the cap does not work for sessions already holding a `file_paths` guess: ingest's touched-context path required `session_repo is None`, so it never replaced a rank-1 slot. | MAJOR | noted as a sweep/ingest behaviour difference | **CONFIRMED** | **Fixed**, within the decided rule "only fill empty/file_paths slots". Ingest now replaces an empty slot, or a `file_paths` value that **no stored root vouches for** (a mis-read clone prefix). A `file_paths` value that already names one of the host's roots is git-verified and is not replaced by each batch's own modal repo. Without that rule, consecutive batches could flip the value back and forth; the sweep uses the same rule so repeated sweeps converge. Tests: `test_touched_root_replaces_a_clone_prefix_guess`, `test_verified_file_paths_is_not_flipped_by_a_later_batch`. |
| 7 | The session cap did not keep the newest sessions overall: cwd candidates were appended before touched-path candidates and the list was truncated without re-sorting. | MINOR | — | **CONFIRMED** | **Fixed.** Both scans return `last_event_at`, and the de-duplicated union is sorted newest first (NULLs last) before truncating. Test: `test_cap_keeps_the_newest_across_both_scans`. |
| 8 | Nested-root lock-out: a cwd that matched a shorter parent root was written as `git_context` rank 3. Both the sweep (`rank < 3`) and ingest then skipped it, so a submodule or worktree root uploaded later could never correct it. | — | MAJOR | **CONFIRMED** (Opus reproduced it against a migrated DB) | **Fixed** in the sweep and at ingest. The sweep's cwd scan finds the longest of *all* the host's roots containing the cwd (`CROSS JOIN LATERAL … ORDER BY length DESC LIMIT 1`). A session is a candidate when that root is being swept, is named, and either the stored rank is < 3 or the stored value is a `git_context` naming a different repo. `_APPLY_SQL` re-checks the same condition under the row lock. Ingest loads roots for `git_context` sessions too, and a separate `5-corr` step corrects the value. `git_remote` is never replaced. Tests: `TestNestedRootUploadedLater` (sweep correction, ingest correction, and a parent root uploaded later never overriding the nested one). |
| 9 | The documented recovery path for sessions the sweep does not reach did not exist. A commit-only re-send triggered no sweep, and nothing retried sessions past the 2000 cap, rows that hit the 2 s lock timeout, or a sweep lost to a deploy or restart. | (related to #6) | MAJOR | **CONFIRMED** | **Fixed.** Added `telemetry_git_contexts.reattribution_pending`. It is set when a named root is inserted or its identity moves, and cleared only when a sweep finishes that root uncapped, with no failures and no timed-out scans. The clear is keyed on the `updated_at` the sweep read, so a concurrent identity move keeps the flag set. Every upload, including an identical re-send, returns all of the host's pending named roots to sweep. Tests: `test_capped_sweep_is_resumed_by_the_next_upload` (cap 2 of 3, then an identical re-send finishes the third and settles the root), plus updated `TestUpsert` expectations. |
| 10 | Sweeps were not de-duplicated or concurrency-bounded, each holding a connection from the 10-connection telemetry pool. The cwd scan had no timeout, and stored roots per host were unbounded. | — | MINOR | **CONFIRMED** | **Mostly fixed.** There is one sweep in flight per (user, host) in each process: roots from later uploads are queued and drained by the sweep already running. At most `MAX_CONCURRENT_GIT_CONTEXT_SWEEPS = 2` run at once per process. The cwd scan has a 10 s statement timeout. New roots beyond 5000 per (user, host) are counted `rejected`; updates to stored roots always go through. Tests: `TestSweepScheduling` (coalescing and the process-wide cap), `test_new_roots_past_the_host_cap_are_rejected`, `test_roots_refused_by_the_host_cap_count_as_rejected`. **Not fixed (follow-up):** a sweep chunk still holds up to 100 session row locks while live ingest's `FOR UPDATE` has no `lock_timeout`. |
| 11 | `strip_userinfo` missed credentials: a password containing an unencoded `#`, `?` or `/` (urlsplit ends the netloc early); an scp user part containing `:`; tokens in the query string. | — | MINOR | **CONFIRMED** (Opus reproduced all three via `parse_remote`) | **Fixed.** It now works on the raw string. For a `scheme://` URL, everything up to the last `@` is dropped, along with any query or fragment. For the scp form, the user part is everything before the last `@` that comes before the first `/`, and a bare `git@` is kept. Tests: 8 new `test_strip_userinfo` cases (3 password shapes, the scp token, query token, fragment, and a local path containing `@`). |
| 12 | A NUL in any string field fails the whole upsert with a 500, which becomes a poison batch. | (merged into #3) | MINOR | **CONFIRMED** | Fixed with #3. |

## Found during resolution

| # | Finding | Resolution |
|---|---------|------------|
| R1 | Another form of #8: when a root's remote identity moved, the sweep was scheduled, but every session already at `git_context` under the old identity was skipped (rank 3), so the rename never reached them. | Fixed by the same candidate rule: a `git_context` whose longest root now names a different repo is a candidate. Covered by the #8 tests. |
| R2 | Allowing `git_context` to replace `git_context` added a race. A sweep deciding from roots read before a nested root arrived could overwrite a fresher correction that ingest had just written. | `_APPLY_SQL` is a compare-and-swap: it writes only if `(repo_owner, repo_name, repo_source)` is still what the candidate read saw, otherwise it counts `lost_rank`. Test: `test_row_rewritten_since_the_candidate_read_is_not_overwritten`. |
| R3 | The fix for #1 created a new deploy hazard. VALIDATE after commit means the DDL is committed before `alembic_version` is stamped, so a boot killed by `timeout 90` during validation would leave 017 applied at version 016, and the next boot would fail on `CREATE TABLE`. | `upgrade()` is idempotent, and the VALIDATE budget is 25 s per statement so both fit inside the boot budget. Test: `test_upgrade_is_rerunnable_after_a_partial_apply`. |

## Rejected

None. Every finding reproduced or was confirmed by reasoning against the code.

## Follow-ups

- **Sweep lock holding (#10, remainder).** `_apply_chunk` commits every 100
  sessions, and each session's fact re-stamp runs inside that transaction.
  Live ingest's `SELECT … FOR UPDATE` has no `lock_timeout`, so a batch for
  one of those sessions waits for the whole chunk. Consider committing per
  session, or giving ingest a lock timeout with a retry.
- **A host that never uploads again.** Pending roots are resumed by that
  host's next upload. A daemon that uploads once and never again leaves its
  pending roots unswept. `scripts/backfill_telemetry_repo_attribution.py`
  does not read `telemetry_git_contexts`. A periodic arq job that drains
  `reattribution_pending` (or git-context awareness in the backfill) would
  close this.
- **A nameless nested root uploaded later** (for example a GitLab submodule
  inside a GitHub clone) does not *clear* a parent `git_context`. The contract
  says such a session "falls through to the older rules", but nothing
  un-attributes a session today.
- **Branch on correction.** The sweep's write and the ingest `5-corr` step use
  `COALESCE(branch, …)`, so a session corrected from a parent root to a nested
  one keeps the branch it had.
- **Single-flight is per process.** With several API workers, sweeps for one
  host can overlap across processes. The compare-and-swap and the lock
  timeouts keep them correct, and the pending flag keeps them complete, but
  they can duplicate work.
- **Not re-stamped by the sweep:** `telemetry_fact_sessions` and
  `telemetry_fact_file_access` `repo_name` (the backfill script behaves the
  same way). Continuous aggregates are not refreshed by the sweep.
- **Symlinked cwd.** A vendor that records a logical cwd through a symlinked
  `~/code` never matches the physical toplevel `git rev-parse` returns
  (Opus note; Claude and Codex appear to use `getcwd`).

## Residual risks

- Ingest now reads the host's roots on every batch of a `git_context` session
  as well as lower-ranked ones. It is one indexed query (`ix_telemetry_git_contexts_host`,
  at most 5000 rows) per batch.
- Ingest's earlier-fact re-stamp is one `UPDATE` per promotion inside the
  ingest transaction. On the largest sessions (about 30k facts) it holds that
  session's lock noticeably longer, once.
- The touched-path modal is taken over each session's 1000 most-touched
  distinct paths. A session whose deciding evidence is spread over more
  distinct paths than that can get a different modal repo than a full scan
  would give.
- An md5 collision between two roots of the same user on the same host makes
  the second root a silent no-op. It can only happen within one user's own
  data.
- The per-host root cap is checked, then written; two concurrent requests can
  exceed it by at most one batch.

## Gates

Run on the final tree, against a freshly created
`timescale/timescaledb:latest-pg16` container on port 55437, migrated with
`alembic -c alembic_telemetry.ini upgrade head`, with
`TELEMETRY_TEST_DATABASE_URL` set to that container. The container was removed
afterwards.

- `uv run ruff check src tests`: clean.
- `uv run ruff format --check src tests`: clean.
- `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q --deselect tests/test_gitnexus_integration.py`:
  **4883 passed, 277 skipped, 53 deselected** (re-run by the orchestrating
  session on a fresh container after the resolver agent hit a usage limit
  before committing; the resolver's own unverified figure was 4933).
- Git-context subset (`test_telemetry_git_context.py`,
  `test_api_telemetry_git_context.py`, `test_telemetry_git_context_repo.py`):
  **145 passed**. The DB-gated tests ran; none skipped.
- Migration 017: upgrade, downgrade to 016, upgrade, then stamp 016 and
  upgrade again (partial-apply re-run). Both CHECKs end with
  `convalidated = t`.

## DEPLOY NOTES

1. **Migration 017 runs at boot** through `alembic -c alembic_telemetry.ini upgrade head`.
   The table, the md5 unique index and the `NOT VALID` CHECK swaps commit in
   one transaction with a 5 s lock timeout; on a timeout the next boot
   retries. Then each CHECK is validated separately with a 25 s budget.
   - If the log shows `telemetry migration 017: … left NOT VALID`, finish it
     out of band (neither statement blocks ingest writes):
     `ALTER TABLE telemetry_sessions VALIDATE CONSTRAINT ck_telemetry_sessions_repo_source;`
     then
     `ALTER TABLE telemetry_session_repos VALIDATE CONSTRAINT ck_session_repos_source;`
   - A boot killed mid-validation is safe: 017 re-runs on the next boot.
2. **Nothing needs backfilling for the table itself.** Git contexts start
   arriving when a daemon build with git-context upload ships (daemons on the
   old build get 404s and disable the feature, per the contract). Sessions are
   re-attributed by the background sweep, which resumes on each upload.
3. **Watch** `telemetry.git_context.reattributed`,
   `reattribution_capped`, `reattribution_incomplete`, `*_scan_skipped`,
   `root_cap_reached` and `restamp_prior_facts_failed`. A root that stays
   pending is visible with
   `SELECT user_id, hostname, root_path FROM telemetry_git_contexts WHERE reattribution_pending;`
4. **Refresh continuous aggregates** (the five `CALL refresh_continuous_aggregate(...)`
   statements the backfill script prints) after the first large wave of
   re-attributions, if `/agg/*` repo breakdowns need to reflect it at once.
5. **Rollback.** Rolling back the code needs no schema rollback (017 only
   expands). `downgrade 016` fails loudly once `git_context` rows exist, as
   documented.
