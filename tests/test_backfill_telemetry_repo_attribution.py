"""Decision logic of ``scripts/backfill_telemetry_repo_attribution.py``.

The backfill must apply the same precedence ingest does: it only writes a
candidate that strictly out-ranks what is stored, never overwrites ``mcp``
or legacy attributions, and never pairs a new repo name with the previous
repo's owner (adversarial review 2026-09-24).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_telemetry_repo_attribution.py"
_spec = importlib.util.spec_from_file_location("backfill_telemetry_repo_attribution", _SCRIPT)
assert _spec and _spec.loader
backfill = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = backfill
_spec.loader.exec_module(backfill)


class _FakeConn:
    """Answers the knowledge-touch lookup with canned rows."""

    def __init__(self, touches: list[tuple[str | None, str, int]] | None = None) -> None:
        self.touches = touches or []
        self.touch_lookups = 0

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        if "telemetry_fact_knowledge_touch" in sql:
            self.touch_lookups += 1
            return [{"repo_owner": o, "repo_name": n, "n": c} for o, n, c in self.touches]
        return []


def _row(**kw: Any) -> dict[str, Any]:
    base = {
        "session_id": "00000000-0000-0000-0000-000000000001",
        "user_id": "u",
        "tool": "claude",
        "cwd": None,
        "branch": None,
        "repo_owner": None,
        "repo_name": None,
        "repo_source": None,
    }
    base.update(kw)
    return base


async def _decide(row: dict[str, Any], conn: _FakeConn | None = None) -> Any:
    return await backfill._decide(conn or _FakeConn(), row, deep=False, max_events=10)


@pytest.mark.asyncio
async def test_mcp_attribution_survives_a_cwd_candidate() -> None:
    row = _row(
        cwd="/tmp/review-copy",
        repo_owner="abhirupghosh",
        repo_name="neura",
        repo_source="mcp",
    )
    d = await _decide(row)
    assert d.rule == "protected"
    assert (d.owner, d.repo, d.source) == ("abhirupghosh", "neura", "mcp")
    assert backfill._is_noop(row, d)


@pytest.mark.asyncio
async def test_legacy_null_source_row_is_protected() -> None:
    row = _row(
        cwd="/home/dev/pr-412-check",
        repo_owner="abhirupghosh",
        repo_name="neura-frontend",
        repo_source=None,
    )
    d = await _decide(row)
    assert d.rule == "protected"
    assert d.repo == "neura-frontend"


@pytest.mark.asyncio
async def test_mcp_survives_a_file_paths_candidate_without_lookup() -> None:
    conn = _FakeConn([("abhirupghosh", "other", 50)])
    row = _row(repo_owner="abhirupghosh", repo_name="neura", repo_source="mcp")
    d = await _decide(row, conn)
    assert d.rule == "protected"
    assert conn.touch_lookups == 0


@pytest.mark.asyncio
async def test_bogus_home_pair_is_rederived() -> None:
    row = _row(
        cwd="/home/sam/platform-worktrees/acme-gmail",
        repo_owner="home",
        repo_name="dev",
        repo_source="git_remote",
    )
    d = await _decide(row)
    assert (d.rule, d.owner, d.repo, d.source) == ("cwd", None, "platform", "cwd_heuristic")
    assert d.branch == "acme-gmail"
    assert d.reset_home


@pytest.mark.asyncio
async def test_relative_remote_owner_is_bogus() -> None:
    row = _row(repo_owner="..", repo_name="neura-frontend", repo_source="git_remote")
    d = await _decide(row)
    assert d.rule == "unrecoverable"
    assert (d.owner, d.repo, d.source) == (None, None, None)


@pytest.mark.asyncio
async def test_stale_cwd_heuristic_key_is_cleared() -> None:
    # Old derivation minted ``code`` for the clone root; the fixed one does not.
    row = _row(cwd="/home/dev/code", repo_name="code", repo_source="cwd_heuristic")
    d = await _decide(row)
    assert d.rule == "unrecoverable"
    assert d.repo is None and d.source is None


@pytest.mark.asyncio
async def test_new_name_never_inherits_previous_owner() -> None:
    row = _row(
        cwd="/home/sam/platform-worktrees/x",
        repo_owner="abhirupghosh",
        repo_name="neura",
        repo_source="file_paths",
    )
    d = await _decide(row)
    assert (d.owner, d.repo) == (None, "platform")


@pytest.mark.asyncio
async def test_same_name_keeps_owner() -> None:
    row = _row(
        cwd="/home/abhirup/code/neura",
        repo_owner="abhirupghosh",
        repo_name="neura",
        repo_source="cwd_heuristic",
    )
    d = await _decide(row)
    assert (d.owner, d.repo, d.source) == ("abhirupghosh", "neura", "cwd_heuristic")
    assert backfill._is_noop(row, d)


@pytest.mark.asyncio
async def test_file_paths_fills_a_nameless_row_and_ignores_tool_dirs() -> None:
    conn = _PathConn(
        [
            ("/home/dev/code/neura-frontend/app/page.tsx", None, "neura-frontend", 3),
            ("/home/dev/code/.responsive-worktrees/x/app/page.tsx", None, None, 9),
        ]
    )
    row = _row(cwd="/home/dev/code", repo_source="cwd_heuristic")
    d = await backfill._decide(conn, row, deep=False, max_events=10)
    assert (d.rule, d.repo, d.source) == ("file_paths", "neura-frontend", "file_paths")


@pytest.mark.asyncio
async def test_git_remote_is_never_overwritten() -> None:
    row = _row(
        cwd="/home/abhirup/code/elsewhere",
        repo_owner="abhirupghosh",
        repo_name="neura",
        repo_source="git_remote",
    )
    d = await _decide(row)
    assert d.rule == "protected"
    assert d.repo == "neura"


@pytest.mark.asyncio
async def test_file_paths_is_not_cleared_for_want_of_evidence() -> None:
    # Recovered by an earlier ``--deep`` run; this run has no touch facts.
    row = _row(cwd="/home/dev/code", repo_name="neura-frontend", repo_source="file_paths")
    d = await _decide(row, _FakeConn([]))
    assert d.rule == "protected"
    assert backfill._is_noop(row, d)


@pytest.mark.asyncio
async def test_file_paths_is_replaced_by_a_cwd_candidate() -> None:
    row = _row(
        cwd="/home/sam/platform-worktrees/x",
        repo_name="neura-frontend",
        repo_source="file_paths",
    )
    d = await _decide(row)
    assert (d.rule, d.repo, d.source) == ("cwd", "platform", "cwd_heuristic")


class _PathConn:
    """Answers the touch lookup with ``(path_abs, stored_owner, stored_name, n)``."""

    def __init__(self, rows: list[tuple[str, str | None, str | None, int]]) -> None:
        self.rows = rows

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        if "telemetry_fact_knowledge_touch" in sql:
            return [
                {"path_abs": p, "repo_owner": o, "repo_name": n, "n": c} for p, o, n, c in self.rows
            ]
        return []


@pytest.mark.asyncio
async def test_touch_repos_are_recomputed_from_the_path_not_the_stored_name() -> None:
    # Old ingest stored ``platform-worktrees`` / ``worksheets`` as repo keys.
    conn = _PathConn(
        [
            ("/home/dev/code/platform-worktrees/br/src/a.py", None, "platform-worktrees", 5),
            ("/home/dev/code/worksheets/tmp/notes.md", None, "worksheets", 9),
            ("/home/dev/code/neura-frontend/app/page.tsx", None, "neura-frontend", 3),
        ]
    )
    row = _row(cwd="/home/dev/code", repo_name="code", repo_source="cwd_heuristic")
    d = await backfill._decide(conn, row, deep=False, max_events=10)
    assert (d.rule, d.repo) == ("file_paths", "platform")


@pytest.mark.asyncio
async def test_cwd_name_from_a_later_batch_is_kept() -> None:
    # ``cwd`` keeps the first batch's value; the name came from a later one.
    row = _row(cwd="/home/sam", repo_name="platform", repo_source="cwd_heuristic")
    d = await _decide(row)
    assert d.rule == "protected"
    assert backfill._is_noop(row, d)


@pytest.mark.parametrize(
    ("name", "cwd", "junk"),
    [
        ("code", "/home/dev/code", True),
        (".responsive-worktrees", "/home/dev/code/.responsive-worktrees/x", True),
        ("code", "/home/dev/data/code", True),
        ("authz-d", "/home/a/repos/org/platform/.claude/worktrees/authz-d", True),
        ("platform", "/home/sam", False),
        # A username that equals a repo name is not evidence (Codex review).
        ("platform", "/home/platform", False),
        ("platform", "/home/platform/tmp/other", False),
    ],
)
def test_is_junk_cwd_name(name: str, cwd: str, junk: bool) -> None:
    assert backfill._is_junk_cwd_name(name, cwd) is junk


@pytest.mark.asyncio
async def test_username_equal_to_repo_is_preserved() -> None:
    row = _row(cwd="/home/platform", repo_name="platform", repo_source="cwd_heuristic")
    d = await _decide(row)
    assert d.rule == "protected"
    assert backfill._is_noop(row, d)


# ---------------------------------------------------------------- jev (migration 028)


@pytest.mark.asyncio
async def test_jev_is_replaced_by_a_cwd_candidate() -> None:
    row = _row(
        cwd="/home/sam/platform-worktrees/x",
        repo_owner="abhirupghosh",
        repo_name="neura-frontend",
        repo_source="jev",
    )
    d = await _decide(row)
    assert (d.rule, d.repo, d.source) == ("cwd", "platform", "cwd_heuristic")


@pytest.mark.asyncio
async def test_jev_is_replaced_by_touched_paths() -> None:
    conn = _PathConn([("/home/dev/code/neura-frontend/app/page.tsx", None, None, 3)])
    row = _row(cwd="/home/dev/code", repo_name="guessed", repo_source="jev")
    d = await backfill._decide(conn, row, deep=False, max_events=10)
    assert (d.rule, d.repo, d.source) == ("file_paths", "neura-frontend", "file_paths")


@pytest.mark.asyncio
async def test_jev_is_kept_when_nothing_is_derived() -> None:
    row = _row(cwd="/home/dev/code", repo_name="neura", repo_source="jev")
    d = await _decide(row, _FakeConn([]))
    assert d.rule == "protected" and backfill._is_noop(row, d)
