# Adversarial review — fix/repo-backfill-evidence

- Date: 2026-09-24
- Status: **passed** (both findings reproduced by construction and fixed with
  regression tests)
- Reviewer: **Codex CLI** (`codex exec --sandbox read-only`, diff inlined in the
  prompt; its shell sandbox failed, so it reviewed the diff text only). Every
  finding was re-verified locally before acting. A second cold reader was not
  run: this is a small follow-up to #389, whose full two-reviewer record is
  `docs/reviews/2026-09-24-fix-telemetry-repo-attribution-adversarial.md`.
- Scope: follow-up to #389, driven by a **production dry run** of
  `scripts/backfill_telemetry_repo_attribution.py --deep` over 51,083
  candidate sessions and a read-only per-transition breakdown of it, which
  showed the backfill would still write wrong repos:
  - `file_paths` trusted `telemetry_fact_knowledge_touch.extras->>'repo_name'`
    computed by the *old* locator — sessions became `neura-worktrees`
    (129), `worksheets` (87), `neura-frontend-worktrees` (31).
  - a stored `cwd_heuristic` name was cleared whenever no candidate existed,
    though it can come from a later batch's cwd than the one
    `telemetry_sessions.cwd` keeps.

## Consensus table

| # | Finding | Codex | Verdict | Resolution |
|---|---------|-------|---------|------------|
| 1 | The container deny-list rejects legitimate repos: `~/code/scratch/src/main.py` loses its locator, and `modal_repo([("my-org", "scratch")])` drops an owner-qualified identity | MAJOR | **CONFIRMED** | **Fixed** — the locator refuses only `CLONE_ROOT_CONTAINERS` (`code`, `worksheets`, `worktrees`, the names observed as non-repos on the team boxes); `modal_repo` drops a container name only when it is **ownerless**. Test: `test_real_repos_with_container_like_names_survive` |
| 2 | "Name is a segment of the session's cwd" is not proof of junk: cwd `/home/platform` + a correct later-batch name `platform` would be cleared | MAJOR | **CONFIRMED** | **Fixed** — `_is_junk_cwd_name` now matches exactly what the old fallback produced: the cwd's **last** segment, never a bare homedir; or a dot directory. Tests: `test_username_equal_to_repo_is_preserved`, extended `test_is_junk_cwd_name` |

## Rejected

None.

## Gates

- `ruff check` / `ruff format --check`: clean.
- Telemetry test files: 795 passed (non-DB). Full suite with a migrated
  `timescale/timescaledb:latest-pg16`: 4733 passed, 277 skipped (before the
  Codex fixes; the Codex fixes only touch pure functions covered by the non-DB
  run).
- Production read-only breakdown re-run with this branch's code overlaid (no
  writes) — see the PR description for the transition table.

## DEPLOY NOTES

Merge, then in the API container: dry run with `--deep`, check the
"replaced a different repo" column, then `--apply --deep`, then the five
`CALL refresh_continuous_aggregate(...)` statements the script prints.
