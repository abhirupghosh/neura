"""Integration tests for session -> PR / branch linkage (project 033, pipeline §1).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head (migration 019). ``github_prs`` lives in the
MAIN database in production; here a minimal copy is created in a throwaway
schema of the same database so :func:`fetch_pr_heads` runs its real SQL.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

import neura.telemetry.session_pr_derivation as spd
from neura.telemetry.session_pr_derivation import (
    STATE_BACKFILL_CURSOR,
    fetch_pr_heads,
    lookup_from_connection,
    run_backfill,
    run_incremental,
)

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
URL = "https://github.com/abhirupghosh/neura/pull"


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_state, "
            "telemetry_git_contexts CASCADE"
        )
        await c.execute(
            "DROP SCHEMA IF EXISTS maindb_033 CASCADE; CREATE SCHEMA maindb_033; "
            "CREATE TABLE maindb_033.github_prs (id serial primary key, project_id text, "
            "repo_full_name text not null, pr_number int not null, head_branch text, "
            "created_at timestamptz default now(), created_at_remote timestamptz, "
            "merged_at_remote timestamptz, closed_at_remote timestamptz, "
            "updated_at_remote timestamptz)"
        )
        yield c
    finally:
        await c.execute("DROP SCHEMA IF EXISTS maindb_033 CASCADE")
        await c.close()


@pytest_asyncio.fixture
async def main_conn(conn: asyncpg.Connection) -> AsyncIterator[asyncpg.Connection]:
    """A second connection whose search_path plays the main DB."""
    assert _DSN is not None
    c = await asyncpg.connect(
        _DSN.replace("postgresql+asyncpg://", "postgresql://", 1),
        server_settings={"search_path": "maindb_033"},
    )
    try:
        yield c
    finally:
        await c.close()


class _Seeder:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self.conn = conn
        self.seq: dict[str, int] = {}

    async def session(self, *, tool: str = "claude", last: datetime | None = None) -> str:
        sid = await self.conn.fetchval(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, repo_owner, repo_name, cwd) "
            "VALUES ('u1', $1, $2, $3, $4, 'abhirupghosh', 'neura', '/code/neura') "
            "RETURNING id::text",
            tool,
            f"ext-{uuid.uuid4()}",
            T0,
            last or T0 + timedelta(hours=1),
        )
        self.seq[sid] = 0
        return sid

    async def event(self, sid: str, typ: str, minute: int, payload: dict) -> None:
        self.seq[sid] += 1
        await self.conn.execute(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            "occurred_at) VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6)",
            sid,
            self.seq[sid],
            str(uuid.uuid4()),
            typ,
            json.dumps(payload),
            T0 + timedelta(minutes=minute),
        )


def _call(cid: str, command: str, branch: str) -> dict:
    return {
        "type": "assistant",
        "gitBranch": branch,
        "message": {
            "content": [
                {"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": command}}
            ]
        },
    }


def _result(cid: str, text: str, branch: str) -> dict:
    return {
        "type": "user",
        "gitBranch": branch,
        "message": {"content": [{"type": "tool_result", "tool_use_id": cid, "content": text}]},
    }


async def _seed_claude(seed: _Seeder) -> str:
    sid = await seed.session()
    await seed.event(
        sid,
        "user_message",
        0,
        {"type": "user", "gitBranch": "main", "message": {"content": "ship the fix"}},
    )
    await seed.event(
        sid, "assistant_message", 1, _call("toolu_t1", "git checkout -b feat/fix", "main")
    )
    await seed.event(sid, "user_message", 2, _result("toolu_t1", "Switched", "main"))
    await seed.event(
        sid, "assistant_message", 3, _call("toolu_t2", "gh pr create --fill", "feat/fix")
    )
    await seed.event(sid, "user_message", 4, _result("toolu_t2", f"{URL}/412\n", "feat/fix"))
    await seed.event(sid, "user_message", 5, _result("toolu_t3", f"see {URL}/99", "feat/fix"))
    return sid


async def _rows(conn: asyncpg.Connection, sid: str) -> tuple[list[tuple], list[tuple]]:
    prs = await conn.fetch(
        "SELECT repo_owner, repo_name, pr_number, source, confidence, evidence "
        "FROM telemetry_session_prs WHERE session_id = $1::uuid ORDER BY pr_number, source",
        sid,
    )
    branches = await conn.fetch(
        "SELECT branch, first_seq FROM telemetry_session_branches WHERE session_id = $1::uuid "
        "ORDER BY first_seq",
        sid,
    )
    return [tuple(r) for r in prs], [tuple(r) for r in branches]


async def test_backfill_links_urls_branches_and_heads_idempotently(conn, main_conn):
    seed = _Seeder(conn)
    sid = await _seed_claude(seed)
    await main_conn.execute(
        "INSERT INTO github_prs (repo_full_name, pr_number, head_branch, created_at_remote) "
        "VALUES ('abhirupghosh/neura', 412, 'feat/fix', $1), "
        "('abhirupghosh/neura', 1, 'main', $1)",
        T0,
    )
    lookup = lookup_from_connection(main_conn)

    first = await run_backfill(conn, lookup=lookup)
    assert first["status"] == "completed" and first["errors"] == 0
    prs, branches = await _rows(conn, sid)
    assert prs == [
        ("abhirupghosh", "neura", 99, "url", "medium", "tool_output"),
        ("abhirupghosh", "neura", 412, "branch", "medium", "head_branch=feat/fix"),
        ("abhirupghosh", "neura", 412, "url", "high", "gh_pr_create"),
    ]
    assert branches == [("main", 1), ("feat/fix", 2)]

    again = await run_backfill(conn, lookup=lookup)
    assert again["status"] == "completed"
    assert await _rows(conn, sid) == (prs, branches)
    assert (
        await conn.fetchval(
            "SELECT value_at FROM telemetry_productivity_state WHERE key = $1",
            STATE_BACKFILL_CURSOR,
        )
        is None
    )


async def test_incremental_relinks_a_pr_opened_after_derivation(conn, main_conn):
    seed = _Seeder(conn)
    now = await conn.fetchval("SELECT now()")
    sid = await seed.session(last=now)
    await seed.event(
        sid,
        "user_message",
        0,
        {"type": "user", "gitBranch": "feat/later", "message": {"content": "go"}},
    )
    lookup = lookup_from_connection(main_conn)
    await run_incremental(conn, lookup=lookup)
    assert (await _rows(conn, sid))[0] == []

    await main_conn.execute(
        "INSERT INTO github_prs (repo_full_name, pr_number, head_branch, created_at_remote) "
        "VALUES ('abhirupghosh/neura', 500, 'feat/later', $1)",
        now,
    )
    # Push the watermark past the session's events so only the relink pass sees it.
    await conn.execute(
        "UPDATE telemetry_productivity_state SET value_at = now() + interval '1 hour' "
        "WHERE key = 'session_prs.computed_through'"
    )
    stats = await run_incremental(conn, lookup=lookup, lookback_hours=0)
    assert stats["sessions"] == 0 and stats["relinked_sessions"] == 1
    assert (await _rows(conn, sid))[0] == [
        ("abhirupghosh", "neura", 500, "branch", "medium", "head_branch=feat/later")
    ]


async def test_backfill_resumes_from_saved_cursor(conn, monkeypatch):
    seed = _Seeder(conn)
    sids = sorted([await _seed_claude(seed) for _ in range(3)])
    real = spd.derive_session_batch
    calls = {"n": 0}

    async def flaky(c, ids, lookup=None):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("deploy")
        return await real(c, ids, lookup)

    monkeypatch.setattr(spd, "derive_session_batch", flaky)
    with pytest.raises(RuntimeError):
        await run_backfill(conn, batch_size=1)
    saved = json.loads(
        await conn.fetchval(
            "SELECT details::text FROM telemetry_productivity_state WHERE key = $1",
            STATE_BACKFILL_CURSOR,
        )
    )
    assert saved["after"] == sids[0] and saved["sessions"] == 1

    seen: list[list[str]] = []

    async def recording(c, ids, lookup=None):
        seen.append(list(ids))
        return await real(c, ids, lookup)

    monkeypatch.setattr(spd, "derive_session_batch", recording)
    stats = await run_backfill(conn, batch_size=1)
    assert stats["resumed"] is True and stats["sessions"] == 3
    assert seen == [[sids[1]], [sids[2]]]
    for sid in sids:
        assert len((await _rows(conn, sid))[0]) == 2


async def test_fetch_pr_heads_dedupes_project_fanout(main_conn):
    await main_conn.execute(
        "INSERT INTO github_prs (project_id, repo_full_name, pr_number, head_branch, "
        "created_at_remote, merged_at_remote) VALUES "
        "('p1', 'A/b', 7, 'feat/q', $1, $2), ('p2', 'A/b', 7, 'feat/q', $1, $2), "
        "(NULL, 'A/b', 8, 'other', $1, NULL)",
        T0,
        T0 + timedelta(days=1),
    )
    heads = await fetch_pr_heads(main_conn, [("a/b", "feat/q")])
    assert [(h.pr_number, h.head_branch, h.ended_at) for h in heads] == [
        (7, "feat/q", T0 + timedelta(days=1))
    ]


# ----------------------------------------------------------------- review regressions


async def _retry_ids(conn: asyncpg.Connection) -> list[str]:
    rows = await conn.fetch(
        "SELECT session_id::text AS id FROM telemetry_session_pr_retry ORDER BY 1"
    )
    return [r["id"] for r in rows]


async def test_failed_session_is_queued_and_retried_past_the_watermark(conn, monkeypatch):
    """Codex P2: failed sessions were counted as errors but never retried."""
    seed = _Seeder(conn)
    now = await conn.fetchval("SELECT now()")
    good, bad = await _seed_claude(seed), await _seed_claude(seed)
    real = spd._resolver

    def failing(window, roots):
        # Fail by session identity, not call order: the batch's iteration
        # order must not decide which session breaks.
        if window.session_id == bad:
            raise RuntimeError("boom")
        return real(window, roots)

    monkeypatch.setattr(spd, "_resolver", failing)
    first = await run_incremental(conn)
    assert first["errors"] == 1 and first["pending_retry"] == 1
    assert await _retry_ids(conn) == [bad]
    assert len((await _rows(conn, good))[0]) == 2 and (await _rows(conn, bad))[0] == []

    monkeypatch.setattr(spd, "_resolver", real)
    # Push the watermark past every event: only the retry queue brings `bad` back.
    await conn.execute(
        "UPDATE telemetry_productivity_state SET value_at = $2::timestamptz + interval '1 hour' "
        "WHERE key = $1",
        spd.STATE_COMPUTED_THROUGH,
        now,
    )
    second = await run_incremental(conn, lookback_hours=0)
    assert (second["errors"], second["retried_sessions"], second["sessions"]) == (0, 1, 1)
    assert second["pending_retry"] == 0 and await _retry_ids(conn) == []
    assert len((await _rows(conn, bad))[0]) == 2


async def test_backfill_completion_keeps_failures_queued(conn, main_conn):
    seed = _Seeder(conn)
    sid = await _seed_claude(seed)
    await main_conn.execute(
        "INSERT INTO github_prs (repo_full_name, pr_number, head_branch, created_at_remote) "
        "VALUES ('abhirupghosh/neura', 412, 'feat/fix', $1)",
        T0,
    )

    async def down(pairs):
        raise ConnectionError("main db down")

    stats = await run_backfill(conn, lookup=down)
    assert stats["errors"] == 1 and stats["pending_retry"] == 1
    assert await _retry_ids(conn) == [sid]
    cursor = await conn.fetchval(
        "SELECT count(*) FROM telemetry_productivity_state WHERE key = $1", STATE_BACKFILL_CURSOR
    )
    assert cursor == 0

    stats = await run_incremental(conn, lookup=lookup_from_connection(main_conn))
    assert stats["pending_retry"] == 0
    link = ("abhirupghosh", "neura", 412, "branch", "medium", "head_branch=feat/fix")
    assert link in (await _rows(conn, sid))[0]


async def test_failed_checkout_records_no_branch(conn):
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "assistant_message", 1, _call("toolu_f1", "git checkout -b feat/x", "m"))
    fatal = "fatal: a branch named 'feat/x' already exists"
    await seed.event(sid, "user_message", 2, _result("toolu_f1", fatal, "m"))
    await run_backfill(conn)
    assert (await _rows(conn, sid))[1] == [("m", 1)]


async def test_branch_created_in_another_repo_links_that_repo_only(conn, main_conn):
    """Codex P2: ``git -C <other repo> checkout -b`` linked the session repo's PR."""
    seed = _Seeder(conn)
    dev = await conn.fetchval(
        "INSERT INTO telemetry_devices (user_id, hostname) VALUES ('u1', 'lap') RETURNING id"
    )
    sid = await seed.session()
    await conn.execute("UPDATE telemetry_sessions SET device_id = $2 WHERE id = $1::uuid", sid, dev)
    other = await seed.session()
    cmd = "git -C /code/other checkout -b feat/fix"
    for s in (sid, other):
        await seed.event(s, "assistant_message", 1, _call("toolu_x1", cmd, "main"))
        await seed.event(s, "user_message", 2, _result("toolu_x1", "Switched", "main"))
    await conn.execute(
        "INSERT INTO telemetry_git_contexts (user_id, hostname, root_path, kind, repo_owner, "
        "repo_name) VALUES ('u1', 'lap', '/code/other', 'cwd', 'acme', 'other')"
    )
    await main_conn.execute(
        "INSERT INTO github_prs (repo_full_name, pr_number, head_branch, created_at_remote) "
        "VALUES ('abhirupghosh/neura', 412, 'feat/fix', $1), "
        "('acme/other', 7, 'feat/fix', $1)",
        T0,
    )
    await run_backfill(conn, lookup=lookup_from_connection(main_conn))
    # The host's root resolves /code/other -> acme/other: only acme/other#7 links.
    assert (await _rows(conn, sid))[0] == [
        ("acme", "other", 7, "branch", "medium", "head_branch=feat/fix")
    ]
    # No root for the other session's host: unresolved, links nothing.
    assert (await _rows(conn, other))[0] == []
    repo = await conn.fetchval(
        "SELECT repo_full_name FROM telemetry_session_branches WHERE session_id = $1::uuid "
        "AND branch = 'feat/fix'",
        other,
    )
    assert repo == ""


async def test_create_pr_tool_spellings_are_selected_and_graded_high(conn):
    """Codex P2: the SQL prefilter only selected ``create_pull_request`` calls."""
    seed = _Seeder(conn)
    sid = await seed.session()
    tool_use = {
        "type": "tool_use",
        "id": "toolu_mcp1",
        "name": "mcp__github__create_pr",
        "input": {"title": "t", "head": "feat/x"},
    }
    await seed.event(sid, "assistant_message", 1, {"message": {"content": [tool_use]}})
    out = json.dumps({"html_url": f"{URL}/412"})
    await seed.event(sid, "user_message", 2, _result("toolu_mcp1", out, "m"))
    await run_backfill(conn)
    assert (await _rows(conn, sid))[0] == [
        ("abhirupghosh", "neura", 412, "url", "high", "mcp_create_pull_request")
    ]


async def test_load_windows_is_ordered_by_session_id(conn):
    """Derivation order is deterministic: windows come back sorted by id."""
    seed = _Seeder(conn)
    sids = [await _seed_claude(seed) for _ in range(5)]
    windows = await spd.load_windows(conn, list(reversed(sids)))
    assert list(windows) == sorted(sids)


async def test_backfill_stores_commit_sightings_via_sql_candidate_filter(conn, main_conn):
    """The ``[branch sha]`` regex must select the event in SQL (Postgres ARE), not just Python."""
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(
        sid, "assistant_message", 1, _call("toolu_c1", "git commit -m 'fix it'", "feat/fix")
    )
    await seed.event(
        sid,
        "user_message",
        2,
        _result("toolu_c1", "[feat/fix 1a2b3c4d] fix it\n 1 file changed", "feat/fix"),
    )
    res = await run_backfill(conn, lookup=lookup_from_connection(main_conn))
    assert res["errors"] == 0
    rows = await conn.fetch(
        "SELECT short_sha, repo_full_name, branch FROM telemetry_session_commits "
        "WHERE session_id = $1::uuid",
        sid,
    )
    assert [tuple(r) for r in rows] == [("1a2b3c4d", "abhirupghosh/neura", "feat/fix")]
    await run_backfill(conn, lookup=lookup_from_connection(main_conn))
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_commits") == 1


async def test_dash_c_revert_call_is_loaded_and_paired(conn, main_conn):
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(
        sid, "assistant_message", 1, _call("toolu_r1", "git -C /code/neura revert abcdef0", "m")
    )
    await seed.event(sid, "user_message", 2, _result("toolu_r1", "[main 9f8e7d6] Revert x\n", "m"))
    assert (await run_backfill(conn, lookup=lookup_from_connection(main_conn)))["errors"] == 0
    assert (
        await conn.fetchval(
            "SELECT short_sha FROM telemetry_session_commits WHERE session_id = $1::uuid", sid
        )
        == "9f8e7d6"
    )


async def test_quoted_dash_c_commit_call_is_loaded(conn, main_conn):
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(
        sid, "assistant_message", 1, _call("toolu_q1", 'git -C "/code/neura" commit -m fix', "m")
    )
    await seed.event(sid, "user_message", 2, _result("toolu_q1", "[main 7a6b5c4] fix\n", "m"))
    await run_backfill(conn, lookup=lookup_from_connection(main_conn))
    assert (
        await conn.fetchval(
            "SELECT short_sha FROM telemetry_session_commits WHERE session_id = $1::uuid", sid
        )
        == "7a6b5c4"
    )
