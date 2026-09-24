# Adversarial review — fix/telemetry-repo-attribution

- Date: 2026-09-24
- Status: **passed** (every blocker and major was reproduced and fixed with a
  regression test; two minors fixed as well; nothing unfixed above minor)
- Reviewers: **Codex CLI** (`codex exec --sandbox read-only`, codex-cli
  0.155.1, diff inlined in the prompt) and an independent **Claude Opus 5
  subagent** (fresh context, cold read, read-only, confirmed its blockers by
  running the generated SQL against Postgres). The workflow's resolver agent
  died on a usage limit after writing two partial fixes; resolution was
  finished by the orchestrating session, which kept those two fixes, reproduced
  every remaining finding, and ran the DB-gated suites against a Timescale
  container.
- Scope: 4 commits vs `origin/main` — backend repo attribution for telemetry
  sessions. `parse_github_repo_url` host check, widened
  `derive_repo_from_cwd`, a new `file_paths` fallback (modal repo of touched
  files), telemetry migration 016 widening the `repo_source` CHECKs, and
  `scripts/backfill_telemetry_repo_attribution.py`.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | Ingest stamps `repo_source='cwd_heuristic'` even when the cwd derives no name, so the row ranks 2 and the rank-1 `file_paths` fallback never fires — the headline fix was dead code for the population it targets | BLOCKER | BLOCKER | **CONFIRMED** (Opus reproduced against Postgres with the generated SQL) | **Fixed** twice over: `_repo_rank_sql` ranks any nameless row 0, and step 5 no longer writes a source without a name (`incoming_rank = 0` when no name). DB test: `test_nameless_cwd_does_not_lock_out_file_paths_fallback` (two batches, `/home/dev/code` then a touch under `~/code/neura-frontend`, asserts `file_paths` lands) |
| 2 | Backfill `_decide` applies the cwd rule unconditionally, overwriting `mcp` and legacy (pre-009) attributions with directory-name guesses and keeping the old owner | MAJOR | BLOCKER | **CONFIRMED** (Opus: three correct rows rewritten, dry-run reported them as zero recoveries) | **Fixed** — `_decide` is rank-gated with ingest's precedence. Stored `mcp`, `git_remote` and legacy rows are `protected`; only bogus, empty, or script-produced (`cwd_heuristic` / `file_paths`) values are re-derived. The report gains a "replaced a different repo" column so a dry run can never read as harmless. Tests: `test_mcp_attribution_survives_a_cwd_candidate`, `test_legacy_null_source_row_is_protected`, `test_git_remote_is_never_overwritten` |
| 3 | `repo_locator_from_path` not widened: `~/code/.responsive-worktrees/<wt>/…` yields repo `.responsive-worktrees`, which `file_paths` then stamps; sibling `<repo>-worktrees` paths yield nothing | — | MAJOR | **CONFIRMED** | **Fixed** — tool-private roots return no prefix match (caller relativises against cwd); `<repo>-worktrees/<branch>/<tail>` returns `(repo, tail)`; `modal_repo` and the backfill's touch query ignore dot-prefixed names so already-stored bogus keys cannot be re-promoted. Tests: `TestRepoLocatorMatchesCwdRules`, `test_dot_prefixed_tool_dirs_are_never_a_repo` |
| 4 | Backfill `_flush` catches per-row errors inside one transaction without savepoints; the first failure aborts the batch, the commit rolls back, and `written` still counts the lost rows | MAJOR | MAJOR | **CONFIRMED** | **Fixed** — each session is written under its own savepoint (nested `conn.transaction()`); counters are added only after the batch commits; `--apply` refuses to start unless 016's constraint admits `file_paths`. Verified end to end: downgrade to 015 → `--apply` exits with the migration message |
| 5 | Relative git remotes (`../neura-frontend`, `repos/project.git`) still parse as `owner/repo` and mint `git_remote` (rank 3) with owner `..` | MAJOR | MAJOR | **CONFIRMED** | **Fixed** — the bare-slug branch is removed from `parse_github_repo_url`; the MCP `repo` field goes through a new `parse_github_repo_slug` with an alphanumeric-led shape check. The backfill treats `..`/non-owner-shaped owners as bogus. Tests: `TestRelativeRemotesRejected`, `test_relative_remote_owner_is_bogus` |
| 6 | Migration 016 swaps CHECK constraints with no `lock_timeout` and a validating `ADD CONSTRAINT`, at boot under `timeout 90` on continuously written tables | MINOR | MAJOR | **CONFIRMED** | **Fixed** — `SET lock_timeout = '5s'` / `statement_timeout = '60s'` around the DDL (014's pattern), constraints added `NOT VALID` then `VALIDATE`d. Upgrade → downgrade → upgrade round-trip verified; both constraints end `convalidated = t` |
| 7 | Backfill rewrites `telemetry_sessions` only: `telemetry_fact_events.repo_name` (and the CAGGs over it) and the `telemetry_session_repos` primary row stay stale, so `/agg/*`, `?repo_key=` and the sessions list disagree | MAJOR | MAJOR | **CONFIRMED** | **Fixed** — each written session also re-points its `primary` fan-out row (shared `sync_primary_session_repo_sql`, also used by ingest) and re-stamps its fact rows' `repo_name` (`--no-sync-facts` to skip). The script prints the CAGG refresh calls to run afterwards. Verified end to end: bogus `home/dev` session → primary row and fact row both become `platform` |
| 8 | A rank upgrade replaces `repo_name`/`repo_source` but keeps the previous repo's owner (`alice/project-b`) — ingest UPDATE, upsert `ON CONFLICT`, and backfill | MAJOR | MINOR | **CONFIRMED** | **Fixed** — `(owner, name, source)` move as one tuple everywhere: a winning attribution writes its own owner (NULL included); an owner is only filled in for the same name. DB test: `test_rank_upgrade_replaces_owner_and_primary_fanout`; unit: `test_new_name_never_inherits_previous_owner` |
| 9 | `modal_repo` counts by name only, pooling `alice/api` and `bob/api` so they out-vote a repo touched more often | MINOR | — | **CONFIRMED** | **Fixed** — mode over `(owner, name)`; ownerless observations fold in only when exactly one owner was seen. Tests: `TestModalRepoIdentity` |

## Found during resolution

| # | Finding | Resolution |
|---|---------|------------|
| R1 | `sync_primary_session_repo` was first added to the session repository, but `append_events` runs on the event repository — every ingest batch with a repo change raised `AttributeError` | Caught by the DB-gated suite (10 failures). Moved to module-level `_sync_primary_session_repo_on_cursor`, savepoint-guarded |
| R2 | A backfill run without `--deep` cleared `file_paths` attributions an earlier `--deep` run had recovered (no touch facts ⇒ "unrecoverable") | Stored `file_paths` values are replaced by a better candidate but never cleared for want of evidence. `cwd_heuristic` still is, because its input (the cwd column) is always present. Tests: `test_file_paths_is_not_cleared_for_want_of_evidence`; end to end: `--deep --apply` then plain `--apply` writes 0 |

## Rejected

None.

## Follow-ups

- Ingest does not re-stamp earlier fact rows when a session's repo is upgraded
  mid-session (pre-existing behaviour, not introduced here). The backfill's fact
  sync covers the historical population; a periodic sweep would cover the tail.
- `telemetry_fact_knowledge_touch.extras.repo_name` rows written before this
  change can still carry `.responsive-worktrees`; they are ignored by every
  reader of repo identity added here but are not rewritten.
- The daemon's cwd-context upload is a stub and no `/api/telemetry/cwd-context`
  route exists (see abhirupghosh/code-telemetry `internal/uploader`); authoritative
  git identity for worktrees needs both halves.
- `scripts/refresh_telemetry_caggs.py` hard-codes `ssl="require"` for non-local
  hosts and cannot run against the internal Railway host.

## Residual risks

- `file_paths` is a heuristic: a session that mostly read another repo's files
  is attributed to that repo. It ranks below every launch-derived signal and is
  only written into an empty slot, which bounds the damage.
- The backfill's per-session fact re-stamp touches every fact row of a written
  session; on the largest sessions (~30k events) that is a sizeable UPDATE.
  It runs under the session's savepoint and is indexed on
  `(session_id, occurred_at)`.

## Gates

- `uv run ruff check src tests` / `ruff format --check src tests`: clean.
- `uv run pytest tests --no-cov --deselect tests/test_gitnexus_integration.py`
  with `TELEMETRY_TEST_DATABASE_URL` pointed at a migrated
  `timescale/timescaledb:latest-pg16`: **4726 passed, 277 skipped**. Telemetry
  subset: 867 passed, 0 skipped (DB-gated tests ran).
- Migration 016 upgrade / downgrade / upgrade on the same container.
- Backfill run end to end on seeded rows for every scenario above: dry run,
  `--apply`, second `--apply` writes 0; missing-016 refusal.

## DEPLOY NOTES

1. Merge; the boot-time `alembic -c alembic_telemetry.ini upgrade head` applies
   016 (bounded by a 5s lock timeout — if it times out, the next boot retries).
2. Dry run in the API container, then apply:
   `python scripts/backfill_telemetry_repo_attribution.py --deep` → review the
   per-rule table, especially the "replaced" column → `--apply --deep`.
   `TELEMETRY_DATABASE_URL` must carry `?sslmode=disable` for the internal host.
3. Run the five `CALL refresh_continuous_aggregate(...)` statements the script
   prints.
