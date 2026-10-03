"""Integration tests for the L1 session-text projection (telemetry migration 024).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head. Seeds raw sessions / events shaped like the
daemon's uploads for Claude, Codex and Grok, runs
:func:`run_backfill` / :func:`run_incremental` / :func:`project_session_batch`
and checks the rows: drops, dedup, family roots, redaction, epoch timestamps,
idempotent re-projection, retries.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

import neura.telemetry.session_text_derivation as std
from neura.telemetry.session_text_derivation import (
    REAL_START,
    STATE_BACKFILL_CURSOR,
    STATE_COMPUTED_THROUGH,
    project_session_batch,
    refresh_family_roots,
    run_backfill,
    run_incremental,
)

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    _DSN is None,
    reason="Set TELEMETRY_TEST_DATABASE_URL (Timescale, telemetry migrations at head).",
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
USER = "user-l1-1"
GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"


def m(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    assert _DSN is not None
    c = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await c.execute(
            "TRUNCATE telemetry_sessions, telemetry_devices, telemetry_productivity_state, "
            "telemetry_session_edges CASCADE"
        )
        yield c
    finally:
        await c.close()


class _Seeder:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self.conn = conn
        self.seq: dict[str, int] = {}

    async def session(
        self,
        *,
        tool: str = "claude",
        ext: str | None = None,
        kind: str | None = "human_root",
        parent: str | None = None,
        family: str | None = None,
        originator: str | None = None,
        started_at: datetime = T0,
        user: str = USER,
    ) -> str:
        ext = ext or str(uuid.uuid4())
        sid = await self.conn.fetchval(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
            "last_event_at, kind, parent_external_id, family_id, originator, repo_owner, "
            "repo_name, branch, cwd) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'abhirupghosh', "
            "'neura', 'main', '/code/neura') RETURNING id::text",
            user,
            tool,
            ext,
            started_at,
            T0 + timedelta(hours=1),
            kind,
            parent,
            family or ext,
            originator,
        )
        self.seq[sid] = 0
        return sid

    async def event(self, sid: str, typ: str, at: datetime, payload: dict) -> int:
        self.seq[sid] += 1
        await self.conn.execute(
            "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
            "occurred_at) VALUES ($1::uuid, $2, $3, $4, $5::jsonb, $6)",
            sid,
            self.seq[sid],
            str(uuid.uuid4()),
            typ,
            json.dumps(payload),
            at,
        )
        return self.seq[sid]


# ---------------------------------------------------------------- payloads


def c_user(text: Any, **extra: Any) -> dict:
    return {
        "type": "user",
        "userType": "external",
        "uuid": str(uuid.uuid4()),
        "message": {"role": "user", "content": text},
        **extra,
    }


def c_assistant(text: str, **extra: Any) -> dict:
    return {
        "type": "assistant",
        "uuid": str(uuid.uuid4()),
        "message": {"content": [{"type": "text", "text": text}]},
        **extra,
    }


def c_tool_use() -> dict:
    return {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]},
    }


def c_tool_result(text: str) -> dict:
    return {
        "type": "user",
        "userType": "external",
        "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": text}]},
        "toolUseResult": {"stdout": text},
    }


def x_line(kind: str, inner: dict) -> dict:
    return {"type": kind, "payload": inner}


def x_msg(role: str, text: str, item_id: str | None = None) -> dict:
    block = "output_text" if role == "assistant" else "input_text"
    inner: dict[str, Any] = {
        "type": "message",
        "role": role,
        "content": [{"type": block, "text": text}],
    }
    if item_id:
        inner["id"] = item_id
    return x_line("response_item", inner)


async def rows(conn: asyncpg.Connection, sid: str) -> list[asyncpg.Record]:
    return await conn.fetch(
        "SELECT seq, unit_index, speaker, text, occurred_at, family_root_session_id::text AS root, "
        "redaction_hits, branch, visibility FROM telemetry_session_text "
        "WHERE session_id = $1::uuid ORDER BY seq, unit_index",
        sid,
    )


async def state(conn: asyncpg.Connection, sid: str) -> asyncpg.Record:
    return await conn.fetchrow(
        "SELECT * FROM telemetry_session_text_state WHERE session_id = $1::uuid", sid
    )


# ---------------------------------------------------------------- tests


async def test_claude_family_drops_and_redaction(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    parent_ext = str(uuid.uuid4())
    parent = await seed.session(ext=parent_ext)
    child = await seed.session(ext="a1b2c3d4e5f6a7b8c", parent=parent_ext, family=parent_ext)

    await seed.event(parent, "user_message", m(0), c_user(f"Fix alembic; token {GHP}"))
    await seed.event(parent, "assistant_message", m(1), c_tool_use())
    await seed.event(parent, "user_message", m(2), c_tool_result("tool output alembic " * 50))
    await seed.event(parent, "user_message", m(3), c_user("<system-reminder>x</system-reminder>"))
    await seed.event(parent, "assistant_message", m(4), c_assistant("Root cause: stale head."))
    await seed.event(parent, "system_message", m(5), {"type": "system", "content": "compact"})
    await seed.event(
        child,
        "user_message",
        m(1),
        c_user("You are a reviewer. Check migrations.", isSidechain=True, agentId="a1b2"),
    )
    await seed.event(
        child, "assistant_message", m(2), c_assistant("No issues found.", isSidechain=True)
    )

    stats = await run_backfill(conn)
    assert stats["status"] == "completed" and stats["errors"] == 0

    got = await rows(conn, parent)
    assert [(r["seq"], r["speaker"]) for r in got] == [(1, "human"), (5, "assistant")]
    assert got[0]["text"] == "Fix alembic; token [REDACTED:github_token]"
    assert got[0]["redaction_hits"] == 1
    assert got[0]["visibility"] == "team"
    assert all(r["root"] == parent for r in got)

    kid = await rows(conn, child)
    assert [(r["speaker"], r["text"]) for r in kid] == [
        ("parent_agent", "You are a reviewer. Check migrations."),
        ("assistant", "No issues found."),
    ]
    assert all(r["root"] == parent for r in kid)
    st = await state(conn, child)
    assert st["root_complete"] is True
    assert st["projected_seq"] == 2 and st["units"] == 2

    # Full-text index answers over the redacted text only.
    hits = await conn.fetch(
        "SELECT session_id::text AS sid FROM telemetry_session_text "
        "WHERE tsv @@ websearch_to_tsquery('english', 'alembic')"
    )
    assert [h["sid"] for h in hits] == [parent]
    leaked = await conn.fetchval(
        "SELECT count(*) FROM telemetry_session_text WHERE text LIKE '%' || $1 || '%'", GHP
    )
    assert leaked == 0
    assert (await state(conn, parent))["redaction_hits"] == 1


async def test_idempotent_and_incremental(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("first prompt"))
    await seed.event(sid, "assistant_message", m(1), c_assistant("first answer"))
    await run_backfill(conn)
    before = await rows(conn, sid)
    projected_at = await conn.fetchval(
        "SELECT max(projected_at) FROM telemetry_session_text WHERE session_id = $1::uuid", sid
    )

    # Re-running reads nothing new and rewrites nothing.
    stats = await run_backfill(conn)
    assert stats["units"] == 0 and stats["rebuilt"] == 0
    assert await rows(conn, sid) == before
    assert (
        await conn.fetchval(
            "SELECT max(projected_at) FROM telemetry_session_text WHERE session_id = $1::uuid", sid
        )
        == projected_at
    )

    # New events: only those are projected, from the watermark.
    await seed.event(sid, "assistant_message", m(2), c_tool_use())
    await seed.event(sid, "user_message", m(3), c_user("second prompt"))
    stats = await run_incremental(conn)
    assert stats["status"] == "completed"
    assert stats["units"] == 1 and stats["rebuilt"] == 0
    got = await rows(conn, sid)
    assert [r["text"] for r in got] == ["first prompt", "first answer", "second prompt"]
    st = await state(conn, sid)
    assert st["projected_seq"] == 4 and st["units"] == 3
    assert (
        await conn.fetchval(
            "SELECT value_at FROM telemetry_productivity_state WHERE key = $1",
            STATE_COMPUTED_THROUGH,
        )
    ) is not None

    # A forced rebuild reproduces the same rows.
    await run_backfill(conn, rebuild=True)
    assert [(r["seq"], r["unit_index"], r["text"]) for r in await rows(conn, sid)] == [
        (r["seq"], r["unit_index"], r["text"]) for r in got
    ]


async def test_rule_version_change_rebuilds(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("prompt"))
    await run_backfill(conn)
    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    stats = await project_session_batch(conn, [sid])
    assert stats.rebuilt == 1
    assert (await state(conn, sid))["rule_version"] == "test-next"
    assert len(await rows(conn, sid)) == 1


async def test_codex_dedup_and_fork_replay(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    parent_ext = "01a0c5b5-0000-7000-8000-000000000001"
    parent = await seed.session(tool="codex", ext=parent_ext, originator="Codex Desktop")
    await seed.event(parent, "user_message", m(0), x_msg("user", "# AGENTS.md instructions"))
    await seed.event(parent, "user_message", m(0), x_msg("user", "new video?", "msg_u1"))
    await seed.event(
        parent, "user_message", m(0), x_line("event_msg", {"type": "user_message", "message": "x"})
    )
    await seed.event(parent, "assistant_message", m(1), x_msg("assistant", "Fresh walk", "msg_a1"))
    await seed.event(
        parent,
        "assistant_message",
        m(1),
        x_line("event_msg", {"type": "agent_message", "message": "Fresh walk"}),
    )
    await seed.event(
        parent,
        "event_msg",
        m(1),
        x_line("event_msg", {"type": "item_completed", "item": {"type": "AgentMessage"}}),
    )
    await seed.event(
        parent,
        "reasoning",
        m(1),
        x_line(
            "response_item",
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "**Plan**"}]},
        ),
    )

    # A forked subagent replays the parent's history, then works on its own.
    child = await seed.session(
        tool="codex",
        ext="01a0caa0-0000-7000-8000-000000000002",
        kind="spawned_subagent",
        parent=parent_ext,
        family=parent_ext,
    )
    await seed.event(child, "user_message", m(5), x_msg("user", "new video?", "msg_u1"))
    await seed.event(child, "assistant_message", m(5), x_msg("assistant", "Fresh walk", "msg_a1"))
    await seed.event(child, "assistant_message", m(6), x_msg("assistant", "Child work", "msg_c1"))

    await run_backfill(conn)
    assert [(r["speaker"], r["text"]) for r in await rows(conn, parent)] == [
        ("human", "new video?"),
        ("assistant", "Fresh walk"),
        ("reasoning", "**Plan**"),
    ]
    kid = await rows(conn, child)
    assert [(r["speaker"], r["text"]) for r in kid] == [("assistant", "Child work")]
    assert kid[0]["root"] == parent


async def test_late_parent_moves_root_and_drops_replay(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    parent_ext = "01a0c5b5-0000-7000-8000-00000000000a"
    child = await seed.session(
        tool="codex",
        ext="01a0caa0-0000-7000-8000-00000000000b",
        kind="spawned_subagent",
        parent=parent_ext,
        family=parent_ext,
    )
    await seed.event(child, "user_message", m(5), x_msg("user", "Review the diff", "msg_u1"))
    await seed.event(child, "assistant_message", m(6), x_msg("assistant", "Child work", "msg_c1"))
    await run_incremental(conn)
    st = await state(conn, child)
    assert st["family_root_session_id"] == uuid.UUID(child) and st["root_complete"] is False
    assert len(await rows(conn, child)) == 2

    parent = await seed.session(tool="codex", ext=parent_ext, originator="Codex Desktop")
    await seed.event(parent, "user_message", m(0), x_msg("user", "Review the diff", "msg_u1"))
    stats = await run_incremental(conn)
    assert stats["errors"] == 0
    kid = await rows(conn, child)
    assert [r["text"] for r in kid] == ["Child work"], "replayed parent line removed"
    assert {r["root"] for r in kid} == {parent}
    st = await state(conn, child)
    assert st["root_complete"] is True
    assert st["family_root_session_id"] == uuid.UUID(parent)


async def test_root_refresh_without_new_events(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root_ext, mid_ext = str(uuid.uuid4()), str(uuid.uuid4())
    mid = await seed.session(ext=mid_ext, parent=root_ext, family=root_ext)
    leaf = await seed.session(ext="agentleaf0000001", parent=mid_ext, family=root_ext)
    await seed.event(leaf, "assistant_message", m(1), c_assistant("leaf", isSidechain=True))
    await run_backfill(conn)
    assert {r["root"] for r in await rows(conn, leaf)} == {mid}
    assert (await state(conn, leaf))["root_complete"] is False

    root = await seed.session(ext=root_ext)
    assert await refresh_family_roots(conn) >= 1
    assert {r["root"] for r in await rows(conn, leaf)} == {root}
    assert (await state(conn, leaf))["root_complete"] is True


async def test_family_through_edges(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root = await seed.session(tool="grok", ext="grok-root")
    child = await seed.session(tool="grok", ext="grok-child", kind="spawned_subagent")
    await conn.execute(
        "INSERT INTO telemetry_session_edges (user_id, tool, src_external_id, dst_external_id, "
        "rel) VALUES ($1, 'grok', 'grok-root', 'grok-child', 'spawned_subagent')",
        USER,
    )
    await seed.event(child, "user_message", EPOCH, {"type": "user", "content": "Explore auth."})
    await run_backfill(conn)
    got = await rows(conn, child)
    assert [(r["speaker"], r["root"]) for r in got] == [("parent_agent", root)]


async def test_epoch_timestamps_use_real_stamps(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    # Grok chat_history lines carry no timestamp; started_at is the placeholder too.
    sid = await seed.session(tool="grok", ext="grok-epoch", started_at=EPOCH)
    q = {"type": "user", "content": [{"type": "text", "text": "<user_query>why?</user_query>"}]}
    await seed.event(sid, "user_message", EPOCH, q)
    await seed.event(sid, "raw_event", m(7), {"type": "session_meta", "info": {}})
    await seed.event(sid, "assistant_message", EPOCH, {"type": "assistant", "content": "Because."})
    await run_backfill(conn)
    got = await rows(conn, sid)
    assert [r["speaker"] for r in got] == ["human", "assistant"]
    # Before any real stamp: the session's first real event time; after: the nearest
    # earlier real stamp, even from an event that carries no text.
    assert [r["occurred_at"] for r in got] == [m(7), m(7)]
    assert all(r["occurred_at"] > REAL_START for r in got)

    # Later passes see stamps written by earlier uploads.
    await seed.event(sid, "raw_event", m(12), {"type": "session_meta", "info": {}})
    await seed.event(sid, "assistant_message", EPOCH, {"type": "assistant", "content": "More."})
    await run_incremental(conn)
    assert (await rows(conn, sid))[-1]["occurred_at"] == m(12)


async def test_epoch_started_at_falls_back_to_first_real_event(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session(started_at=EPOCH)
    await seed.event(sid, "user_message", EPOCH, c_user("no timestamp on this line"))
    await seed.event(sid, "assistant_message", m(3), c_assistant("stamped"))
    await run_backfill(conn)
    assert [r["occurred_at"] for r in await rows(conn, sid)] == [m(3), m(3)]


async def test_claude_fork_copy_dropped(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    orig_ext, fork_ext = str(uuid.uuid4()), str(uuid.uuid4())
    orig = await seed.session(ext=orig_ext)
    line_uuid = str(uuid.uuid4())
    shared = c_user("design the search API", sessionId=orig_ext)
    shared["uuid"] = line_uuid
    await seed.event(orig, "user_message", m(0), shared)
    fork = await seed.session(ext=fork_ext)
    await seed.event(fork, "user_message", m(0), shared)  # verbatim copy, same uuid + time
    await seed.event(fork, "user_message", m(9), c_user("now add paging", sessionId=fork_ext))
    stats = await run_backfill(conn)
    assert stats["copied_lines"] >= 1
    assert [r["text"] for r in await rows(conn, orig)] == ["design the search API"]
    assert [r["text"] for r in await rows(conn, fork)] == ["now add paging"]


async def test_failure_is_recorded_and_retried(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("boom prompt"))
    real = std.project_event

    def broken(event_type: str, payload: dict, ctx: Any) -> Any:
        raise RuntimeError("extract failed")

    monkeypatch.setattr(std, "project_event", broken)
    stats = await run_incremental(conn)
    assert stats["errors"] == 1 and stats["failed_pending"] == 1
    st = await state(conn, sid)
    assert "extract failed" in st["last_error"] and st["attempts"] == 1
    assert st["projected_seq"] == -1
    assert await rows(conn, sid) == []

    monkeypatch.setattr(std, "project_event", real)
    # The watermark moved past the session's events; the retry queue still finds it.
    await conn.execute(
        "UPDATE telemetry_productivity_state SET value_at = now() + interval '1 hour' "
        "WHERE key = $1",
        STATE_COMPUTED_THROUGH,
    )
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["retried_sessions"] == 1 and stats["errors"] == 0
    assert [r["text"] for r in await rows(conn, sid)] == ["boom prompt"]
    st = await state(conn, sid)
    assert st["last_error"] is None and st["attempts"] == 0


async def test_backfill_resumes_from_cursor(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sids = sorted([await seed.session() for _ in range(3)])
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user(f"prompt for {sid[:8]}"))
    snapshot = datetime.now(UTC)
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details) "
        "VALUES ($1, $2, $3::jsonb)",
        STATE_BACKFILL_CURSOR,
        snapshot,
        json.dumps({"after": sids[0], "rebuild": False, "sessions": 1}),
    )
    stats = await run_backfill(conn, batch_size=1)
    assert stats["resumed"] is True
    assert stats["sessions"] == 3  # 1 carried from the cursor + 2 projected now
    assert await rows(conn, sids[0]) == []
    assert [len(await rows(conn, s)) for s in sids[1:]] == [1, 1]
    cursor = await conn.fetchval(
        "SELECT count(*) FROM telemetry_productivity_state WHERE key = $1", STATE_BACKFILL_CURSOR
    )
    assert cursor == 0


async def test_lock_is_exclusive(conn: asyncpg.Connection) -> None:
    assert _DSN is not None
    other = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        assert await std.try_lock(other)
        assert await run_incremental(conn) == {"status": "locked"}
        assert await run_backfill(conn) == {"status": "locked"}
    finally:
        await std.unlock(other)
        await other.close()


async def test_session_delete_cascades(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("bye"))
    await run_backfill(conn)
    await conn.execute("DELETE FROM telemetry_sessions WHERE id = $1::uuid", sid)
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_text") == 0
    assert await conn.fetchval("SELECT count(*) FROM telemetry_session_text_state") == 0
