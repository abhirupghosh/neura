"""Integration tests for the L1 session-text projection (telemetry migration 024).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` pointing at a TimescaleDB with the
telemetry Alembic tree at head. Seeds raw sessions / events shaped like the
daemon's uploads for Claude, Codex and Grok, runs
:func:`run_backfill` / :func:`run_incremental` / :func:`project_session_batch`
and checks the rows: drops, dedup, family roots, redaction, epoch timestamps,
idempotent re-projection, retries.
"""

from __future__ import annotations

import asyncio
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
from neura.telemetry.session_text import RULE_VERSION
from neura.telemetry.session_text_derivation import (
    INCOMPLETE_ERROR,
    MAX_ATTEMPTS,
    REAL_START,
    STATE_BACKFILL_CURSOR,
    STATE_COMPUTED_THROUGH,
    list_retry_sessions,
    list_stale_sessions,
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


async def make_old(conn: asyncpg.Connection, *sids: str) -> None:
    """Age sessions out of the incremental window: uploaded and created 2 days ago,
    with the watermark stamped now (``run_incremental(lookback_hours=0)`` then
    scans only the last :data:`WATERMARK_MARGIN`)."""
    for sid in sids:
        await conn.execute(
            "UPDATE telemetry_events SET ingested_at = ingested_at - interval '2 days' "
            "WHERE session_id = $1::uuid",
            sid,
        )
        await conn.execute(
            "UPDATE telemetry_sessions SET created_at = created_at - interval '2 days' "
            "WHERE id = $1::uuid",
            sid,
        )
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details) "
        "VALUES ($1, now(), '{}') ON CONFLICT (key) DO UPDATE SET value_at = now()",
        STATE_COMPUTED_THROUGH,
    )


async def watermark(conn: asyncpg.Connection) -> Any:
    return await conn.fetchval(
        "SELECT value_at FROM telemetry_productivity_state WHERE key = $1", STATE_COMPUTED_THROUGH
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

    # The child is long out of the window when its parent finally arrives: only
    # the fork-candidate path can bring it back.
    await make_old(conn, child)
    parent = await seed.session(tool="codex", ext=parent_ext, originator="Codex Desktop")
    await seed.event(parent, "user_message", m(0), x_msg("user", "Review the diff", "msg_u1"))
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["errors"] == 0
    assert stats["fork_candidates"] >= 1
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
        json.dumps(
            {"after": sids[0], "rebuild": False, "rule_version": RULE_VERSION, "sessions": 1}
        ),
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


# ---------------------------------------------------------------- review round 1


async def test_claude_fork_copy_dropped_when_original_arrives_later(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    orig_ext, fork_ext = str(uuid.uuid4()), str(uuid.uuid4())
    shared = c_user("design the search API", sessionId=orig_ext)
    fork = await seed.session(ext=fork_ext)
    await seed.event(fork, "user_message", m(0), shared)
    await seed.event(fork, "user_message", m(9), c_user("now add paging", sessionId=fork_ext))
    await run_incremental(conn)
    assert len(await rows(conn, fork)) == 2, "no original yet: the copy cannot be proven"

    await make_old(conn, fork)
    orig = await seed.session(ext=orig_ext)
    await seed.event(orig, "user_message", m(0), shared)
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["fork_candidates"] >= 1 and stats["errors"] == 0
    assert [r["text"] for r in await rows(conn, fork)] == ["now add paging"]
    assert [r["text"] for r in await rows(conn, orig)] == ["design the search API"]


async def test_rule_bump_reaches_idle_sessions_through_the_hourly_run(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("prompt"))
    await run_backfill(conn)
    await make_old(conn, sid)

    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["status"] == "completed"
    assert stats["stale_sessions"] == 1 and stats["rebuilt"] == 1
    assert (await state(conn, sid))["rule_version"] == "test-next"
    assert [r["text"] for r in await rows(conn, sid)] == ["prompt"]

    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["stale_sessions"] == 0 and stats["sessions"] == 0


async def test_identity_change_reattributes_speakers(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session(ext="a1b2c3d4e5f6a7b8d")
    await seed.event(sid, "user_message", m(0), c_user("Review the diff for auth bugs."))
    await run_backfill(conn)
    assert [r["speaker"] for r in await rows(conn, sid)] == ["human"]
    assert (await state(conn, sid))["context_key"] == "claude:0:0"

    # A later upload names the parent: the same line is a brief, not a person.
    await conn.execute(
        "UPDATE telemetry_sessions SET kind = 'spawned_subagent', "
        "parent_external_id = 'parent-ext' WHERE id = $1::uuid",
        sid,
    )
    stats = await project_session_batch(conn, [sid])
    assert stats.rebuilt == 1 and stats.errors == 0
    assert [(r["speaker"], r["text"]) for r in await rows(conn, sid)] == [
        ("parent_agent", "Review the diff for auth bugs.")
    ]
    assert (await state(conn, sid))["context_key"] == "claude:1:0"


async def test_edge_arriving_after_the_child_moves_its_root(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    root = await seed.session(tool="grok", ext="grok-root-late")
    child = await seed.session(tool="grok", ext="grok-child-late", kind="spawned_subagent")
    await seed.event(child, "user_message", m(1), {"type": "user", "content": "Explore auth."})
    await run_backfill(conn)
    st = await state(conn, child)
    assert st["family_root_session_id"] == uuid.UUID(child)
    assert st["root_complete"] is False, "a subagent with no parent link yet is provisional"

    await make_old(conn, child)
    await conn.execute(
        "INSERT INTO telemetry_session_edges (user_id, tool, src_external_id, dst_external_id, "
        "rel) VALUES ($1, 'grok', 'grok-root-late', 'grok-child-late', 'spawned_subagent')",
        USER,
    )
    await seed.event(root, "user_message", m(2), {"type": "user", "content": "spawned"})
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["edge_children"] == 1
    assert {r["root"] for r in await rows(conn, child)} == {root}
    st = await state(conn, child)
    assert st["family_root_session_id"] == uuid.UUID(root) and st["root_complete"] is True


async def test_provisional_subagent_root_is_refreshed_without_new_events(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    root = await seed.session(tool="grok", ext="grok-root-r")
    child = await seed.session(tool="grok", ext="grok-child-r", kind="spawned_subagent")
    await seed.event(child, "user_message", m(1), {"type": "user", "content": "Explore."})
    await run_backfill(conn)
    await conn.execute(
        "INSERT INTO telemetry_session_edges (user_id, tool, src_external_id, dst_external_id, "
        "rel) VALUES ($1, 'grok', 'grok-root-r', 'grok-child-r', 'spawned_subagent')",
        USER,
    )
    assert await refresh_family_roots(conn) == 1
    assert {r["root"] for r in await rows(conn, child)} == {root}


async def test_claude_workflow_run_is_a_final_root(conn: asyncpg.Connection) -> None:
    """A Claude ``wf_`` run never gets a parent link, so it never waits for one.

    Its journal yields no text, but it is projected (a state row) like any
    session. Were it provisional it would sit in the ``refresh_family_roots``
    queue forever, one more row per workflow ever run, crowding out roots that
    do resolve. A Grok workflow run, whose spawn edge can still arrive, stays
    provisional; a Claude agent transcript beside the journal is untouched.
    """
    seed = _Seeder(conn)
    run = await seed.session(ext="wf_00e559de-19a", kind="workflow_run")
    for i, line in enumerate(
        (
            {"type": "launched"},
            {"type": "started", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d"},
            {"type": "result", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d", "result": "ok"},
        )
    ):
        await seed.event(run, "raw_event", m(i), line)
    grok_run = await seed.session(tool="grok", ext="wf_grok", kind="workflow_run")
    await seed.event(grok_run, "user_message", m(1), {"type": "user", "content": "Plan it."})
    await run_backfill(conn)

    assert await rows(conn, run) == []
    st = await state(conn, run)
    assert st["family_root_session_id"] == uuid.UUID(run)
    assert st["root_complete"] is True
    assert (await state(conn, grok_run))["root_complete"] is False
    # Only the Grok run is waiting for its parent.
    assert await conn.fetchval(
        "SELECT array_agg(session_id::text) FROM telemetry_session_text_state "
        "WHERE NOT root_complete"
    ) == [grok_run]


async def test_failure_on_a_projected_session_keeps_its_watermark(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("first prompt"))
    await run_backfill(conn)
    await seed.event(sid, "user_message", m(1), c_user("second prompt"))
    real = std.project_event

    def broken(event_type: str, payload: dict, ctx: Any) -> Any:
        raise RuntimeError("extract failed")

    monkeypatch.setattr(std, "project_event", broken)
    stats = await run_incremental(conn)
    assert stats["errors"] == 1
    assert stats["events"] == 0, "a failed session's events are not counted"
    st = await state(conn, sid)
    assert st["projected_seq"] == 1 and st["rule_version"] == RULE_VERSION
    assert st["attempts"] == 1 and "extract failed" in st["last_error"]
    await run_incremental(conn)
    assert (await state(conn, sid))["attempts"] == 2

    monkeypatch.setattr(std, "project_event", real)
    stats = await run_incremental(conn)
    assert stats["errors"] == 0 and stats["units"] == 1
    assert [r["text"] for r in await rows(conn, sid)] == ["first prompt", "second prompt"]
    st = await state(conn, sid)
    assert st["last_error"] is None and st["attempts"] == 0 and st["projected_seq"] == 2

    await conn.execute(
        "UPDATE telemetry_session_text_state SET last_error = 'x', attempts = $2 "
        "WHERE session_id = $1::uuid",
        sid,
        MAX_ATTEMPTS,
    )
    assert sid not in await list_retry_sessions(conn)
    await conn.execute(
        "UPDATE telemetry_session_text_state SET attempts = $2 WHERE session_id = $1::uuid",
        sid,
        MAX_ATTEMPTS - 1,
    )
    assert sid in await list_retry_sessions(conn)


async def _seed_mixed(seed: _Seeder, sid: str) -> list[str]:
    """Seven events, five of them text, in seq order."""
    await seed.event(sid, "user_message", m(0), c_user("p1"))
    await seed.event(sid, "assistant_message", m(1), c_tool_use())
    await seed.event(sid, "user_message", m(2), c_tool_result("out"))
    await seed.event(sid, "assistant_message", m(3), c_assistant("a1"))
    await seed.event(sid, "user_message", m(4), c_user("p2"))
    await seed.event(sid, "assistant_message", m(5), c_assistant("a2"))
    await seed.event(sid, "user_message", m(6), c_user("p3"))
    return ["p1", "a1", "p2", "a2", "p3"]


async def test_multi_page_projection_writes_each_unit_once(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid = await seed.session()
    expected = await _seed_mixed(seed, sid)
    watermarks: list[tuple[int, bool]] = []
    real_write = std.write_page

    async def spy(conn_: Any, s: Any, root: Any, page: Any) -> None:
        await real_write(conn_, s, root, page)
        watermarks.append((page.projected_seq, page.final))

    monkeypatch.setattr(std, "write_page", spy)
    yields = 0
    real_sleep = asyncio.sleep

    async def counting_sleep(delay: float, *args: Any) -> Any:
        nonlocal yields
        yields += delay == 0
        return await real_sleep(delay, *args)

    monkeypatch.setattr(std, "YIELD_EVERY", 2)
    monkeypatch.setattr(std.asyncio, "sleep", counting_sleep)
    stats = await project_session_batch(conn, [sid])
    monkeypatch.setattr(std.asyncio, "sleep", real_sleep)
    assert yields == 2, "the event loop is offered every YIELD_EVERY events"
    assert stats.errors == 0 and stats.units == 5 and stats.events == 5
    got = await rows(conn, sid)
    assert [r["text"] for r in got] == expected
    assert len({(r["seq"], r["unit_index"]) for r in got}) == len(got)
    # One transaction per page of two text events; the last one is final.
    assert watermarks == [(4, False), (6, False), (7, True)]
    st = await state(conn, sid)
    assert st["projected_seq"] == 7 and st["units"] == 5 and st["last_error"] is None


async def test_interrupted_rebuild_resumes_from_its_last_page(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid = await seed.session()
    expected = await _seed_mixed(seed, sid)
    await run_backfill(conn)

    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    real = std.project_event

    def fail_on_p2(event_type: str, payload: dict, ctx: Any) -> Any:
        if payload.get("message", {}).get("content") == "p2":
            raise RuntimeError("boom")
        return real(event_type, payload, ctx)

    monkeypatch.setattr(std, "project_event", fail_on_p2)
    stats = await project_session_batch(conn, [sid])
    assert stats.errors == 1
    st = await state(conn, sid)
    assert st["rule_version"] == "test-next" and st["projected_seq"] == 4
    assert "boom" in st["last_error"]
    assert [r["text"] for r in await rows(conn, sid)] == ["p1", "a1"], "old rows were cleared"

    monkeypatch.setattr(std, "project_event", real)
    stats = await project_session_batch(conn, [sid])
    assert stats.rebuilt == 0, "resumed from the page watermark, not rebuilt again"
    assert [r["text"] for r in await rows(conn, sid)] == expected
    st = await state(conn, sid)
    assert st["last_error"] is None and st["projected_seq"] == 7


async def test_cancelled_pass_is_queued_for_retry(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid = await seed.session()
    expected = await _seed_mixed(seed, sid)
    real_write = std.write_page
    calls = 0

    async def cancel_second(conn_: Any, s: Any, root: Any, page: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise asyncio.CancelledError
        await real_write(conn_, s, root, page)

    monkeypatch.setattr(std, "write_page", cancel_second)
    with pytest.raises(asyncio.CancelledError):
        await project_session_batch(conn, [sid])
    st = await state(conn, sid)
    assert st["last_error"] == INCOMPLETE_ERROR and st["projected_seq"] == 4
    assert sid in await list_retry_sessions(conn)

    monkeypatch.setattr(std, "write_page", real_write)
    await project_session_batch(conn, await list_retry_sessions(conn))
    assert [r["text"] for r in await rows(conn, sid)] == expected
    assert (await state(conn, sid))["last_error"] is None


async def test_epoch_stamps_carry_across_pages(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid = await seed.session(tool="grok", ext="grok-pages", started_at=EPOCH)

    def answer(text: str) -> dict:
        return {"type": "assistant", "content": text}

    meta = {"type": "session_meta", "info": {}}
    q = {"type": "user", "content": [{"type": "text", "text": "<user_query>q</user_query>"}]}
    await seed.event(sid, "raw_event", m(1), meta)
    await seed.event(sid, "user_message", EPOCH, q)
    await seed.event(sid, "assistant_message", EPOCH, answer("a1"))
    await seed.event(sid, "assistant_message", m(3), answer("a2"))
    await seed.event(sid, "assistant_message", m(4), answer("a3"))
    await seed.event(sid, "raw_event", m(5), meta)
    await seed.event(sid, "assistant_message", EPOCH, answer("a4"))
    await seed.event(sid, "assistant_message", EPOCH, answer("a5"))
    await run_backfill(conn)
    got = await rows(conn, sid)
    assert [r["text"] for r in got] == ["q", "a1", "a2", "a3", "a4", "a5"]
    assert [r["occurred_at"] for r in got] == [m(1), m(1), m(3), m(4), m(5), m(5)]


async def test_run_stops_at_its_session_cap_without_stamping(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sids = sorted([await seed.session() for _ in range(3)])
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user(f"prompt {sid[:8]}"))
    stats = await run_incremental(conn, batch_size=1, max_sessions=1)
    assert stats["status"] == "partial" and stats["sessions"] == 1
    assert await watermark(conn) is None
    assert len(await rows(conn, sids[0])) == 1 and await rows(conn, sids[2]) == []

    stats = await run_incremental(conn, batch_size=1)
    assert stats["status"] == "completed"
    assert stats["sessions"] == 2 and stats["unchanged"] == 1
    assert all([len(await rows(conn, s)) == 1 for s in sids])
    assert await watermark(conn) is not None


async def test_run_stops_when_its_time_budget_is_spent(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("later"))
    stats = await run_incremental(conn, budget_seconds=0)
    assert stats["status"] == "partial" and stats["sessions"] == 0
    assert await watermark(conn) is None
    assert (await run_incremental(conn))["sessions"] == 1


async def test_batch_read_failure_queues_the_batch_and_continues(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    bad, good = sorted([await seed.session() for _ in range(2)])
    for sid in (bad, good):
        await seed.event(sid, "user_message", m(0), c_user("hello there"))
    real = std.load_copied_seqs

    async def flaky(conn_: Any, sessions: Any) -> Any:
        if any(s.id == bad for s in sessions):
            raise RuntimeError("read failed")
        return await real(conn_, sessions)

    monkeypatch.setattr(std, "load_copied_seqs", flaky)
    stats = await run_incremental(conn, batch_size=1)
    assert stats["status"] == "completed" and stats["errors"] == 1
    assert "read failed" in (await state(conn, bad))["last_error"]
    assert [r["text"] for r in await rows(conn, good)] == ["hello there"]


@pytest.mark.parametrize(
    "details",
    [
        {"rebuild": False, "rule_version": RULE_VERSION},
        {"rebuild": True, "rule_version": "old-rules"},
    ],
    ids=["plain-cursor", "old-rule-cursor"],
)
async def test_rebuild_discards_a_cursor_it_cannot_resume(
    conn: asyncpg.Connection, details: dict[str, Any]
) -> None:
    seed = _Seeder(conn)
    sids = sorted([await seed.session() for _ in range(3)])
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user(f"prompt {sid[:8]}"))
    await run_backfill(conn)
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details) "
        "VALUES ($1, now(), $2::jsonb)",
        STATE_BACKFILL_CURSOR,
        json.dumps({"after": sids[1], "sessions": 2, **details}),
    )
    stats = await run_backfill(conn, rebuild=True)
    assert stats["resumed"] is False and stats["discarded_cursor"] is True
    assert stats["mode"] == "rebuild" and stats["rebuilt"] == 3


# ---------------------------------------------------------------- review round 2


async def _repo(conn: asyncpg.Connection, sid: str) -> set[tuple[str | None, str | None]]:
    got = await conn.fetch(
        "SELECT DISTINCT repo_owner, repo_name FROM telemetry_session_text "
        "WHERE session_id = $1::uuid",
        sid,
    )
    return {(r["repo_owner"], r["repo_name"]) for r in got}


async def test_repo_reattribution_restamps_rows(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("first prompt"))
    await seed.event(sid, "assistant_message", m(1), c_assistant("first answer"))
    await run_backfill(conn)
    assert await _repo(conn, sid) == {("abhirupghosh", "neura")}
    await make_old(conn, sid)

    # The git-context sweep rewrites the session's repo without new events.
    await conn.execute(
        "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', repo_name = 'platform' "
        "WHERE id = $1::uuid",
        sid,
    )
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["reattributed_sessions"] == 1 and stats["sessions"] == 1
    assert stats["units"] == 0 and stats["rebuilt"] == 0
    assert await _repo(conn, sid) == {("abhirupghosh", "platform")}
    st = await state(conn, sid)
    assert (st["repo_owner"], st["repo_name"]) == ("abhirupghosh", "platform")

    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["reattributed_sessions"] == 0 and stats["sessions"] == 0


async def test_failed_session_past_max_attempts_is_rebuilt_by_a_rule_bump(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("old prompt"))
    await run_backfill(conn)
    await make_old(conn, sid)
    await conn.execute(
        "UPDATE telemetry_session_text_state SET last_error = 'x', attempts = $2 "
        "WHERE session_id = $1::uuid",
        sid,
        MAX_ATTEMPTS,
    )
    assert sid not in await list_retry_sessions(conn)

    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    assert sid in await list_stale_sessions(conn)
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["rebuilt"] == 1 and stats["errors"] == 0
    st = await state(conn, sid)
    assert st["rule_version"] == "test-next" and st["last_error"] is None
    assert st["attempts"] == 0
    assert [r["text"] for r in await rows(conn, sid)] == ["old prompt"]


async def test_stale_session_that_still_fails_loses_its_old_rows(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("leaky old prompt"))
    await run_backfill(conn)
    await make_old(conn, sid)
    await conn.execute(
        "UPDATE telemetry_session_text_state SET last_error = 'x', attempts = $2 "
        "WHERE session_id = $1::uuid",
        sid,
        MAX_ATTEMPTS,
    )

    async def broken_states(conn_: Any, ids: Any) -> Any:
        raise RuntimeError("state read failed")

    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    monkeypatch.setattr(std, "load_states", broken_states)
    stats = await run_incremental(conn, lookback_hours=0)
    assert stats["errors"] == 1
    assert await rows(conn, sid) == [], "text stored under the old rules is not left readable"
    st = await state(conn, sid)
    assert st["rule_version"] == "test-next" and st["projected_seq"] == -1
    assert st["units"] == 0 and "state read failed" in st["last_error"]
    assert st["attempts"] == MAX_ATTEMPTS + 1
    assert sid not in await list_stale_sessions(conn)


async def test_tail_truncation_still_stamps_and_refreshes_roots(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    # Another user's sessions: not fork candidates of the fresh one.
    stale = sorted([await seed.session(user="user-l1-2") for _ in range(2)])
    for sid in stale:
        await seed.event(sid, "user_message", m(0), c_user(f"stale {sid[:8]}"))
    root = await seed.session(tool="grok", ext="grok-root-tail")
    child = await seed.session(tool="grok", ext="grok-child-tail", kind="spawned_subagent")
    await seed.event(child, "user_message", m(1), {"type": "user", "content": "Explore."})
    await run_backfill(conn)
    await make_old(conn, *stale, root, child)
    await conn.execute(
        "INSERT INTO telemetry_session_edges (user_id, tool, src_external_id, dst_external_id, "
        "rel, created_at) VALUES ($1, 'grok', 'grok-root-tail', 'grok-child-tail', "
        "'spawned_subagent', now() - interval '2 days')",
        USER,
    )
    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    await conn.execute(
        "UPDATE telemetry_session_text_state SET rule_version = $1 WHERE session_id = $2::uuid "
        "OR session_id = $3::uuid",
        "test-next",
        root,
        child,
    )
    fresh = await seed.session()
    await seed.event(fresh, "user_message", m(5), c_user("fresh prompt"))
    before = await watermark(conn)

    stats = await run_incremental(conn, lookback_hours=0, batch_size=1, max_sessions=1)
    assert stats["status"] == "completed", "fresh work finished; only the tail waits"
    assert stats["sessions"] == 1 and stats["tail_deferred"] == 2
    assert stats["roots_moved"] == 1
    assert await watermark(conn) > before
    assert [r["text"] for r in await rows(conn, fresh)] == ["fresh prompt"]
    assert {r["root"] for r in await rows(conn, child)} == {root}
    assert {(await state(conn, s))["rule_version"] for s in stale} == {RULE_VERSION}

    stats = await run_incremental(conn, lookback_hours=0, batch_size=1)
    assert stats["status"] == "completed" and stats["tail_deferred"] == 0
    assert stats["rebuilt"] == 2


async def test_thinking_and_grok_reasoning_pass_the_sql_prefilter(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    claude = await seed.session()
    await seed.event(
        claude,
        "assistant_message",
        m(0),
        {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "hmm"}]}},
    )
    await seed.event(
        claude,
        "assistant_message",
        m(1),
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "thinking", "thinking": "plan it"},
                    {"type": "tool_use", "id": "t1", "name": "Bash", "input": {}},
                    {"type": "text", "text": "Done."},
                ]
            },
        },
    )
    grok = await seed.session(tool="grok", ext="grok-reasoning")
    await seed.event(grok, "raw_event", m(2), {"type": "session_meta", "info": {}})
    await seed.event(
        grok,
        "raw_event",
        m(3),
        {
            "type": "reasoning",
            "summary": [
                {"type": "summary_text", "text": "Check the auth flow."},
                {"type": "summary_text", "text": "Then the tests."},
            ],
        },
    )
    await seed.event(grok, "raw_event", m(4), {"type": "reasoning", "encrypted_content": "x"})
    stats = await run_backfill(conn)
    assert stats["errors"] == 0
    assert [
        (r["seq"], r["unit_index"], r["speaker"], r["text"]) for r in await rows(conn, claude)
    ] == [
        (1, 0, "reasoning", "hmm"),
        (2, 0, "reasoning", "plan it"),
        (2, 1, "assistant", "Done."),
    ]
    assert [
        (r["seq"], r["unit_index"], r["speaker"], r["text"]) for r in await rows(conn, grok)
    ] == [
        (2, 0, "reasoning", "Check the auth flow.\n\nThen the tests."),
    ]


async def test_epoch_stamps_carry_through_consecutive_placeholder_pages(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    started = T0 - timedelta(days=1)
    sid = await seed.session(tool="grok", ext="grok-carry", started_at=started)

    def answer(text: str) -> dict:
        return {"type": "assistant", "content": text}

    await seed.event(sid, "assistant_message", EPOCH, answer("a1"))
    await seed.event(sid, "assistant_message", EPOCH, answer("a2"))
    await seed.event(sid, "raw_event", m(3), {"type": "session_meta", "info": {}})
    await seed.event(sid, "assistant_message", EPOCH, answer("a3"))
    await seed.event(sid, "assistant_message", EPOCH, answer("a4"))
    await run_backfill(conn)
    got = await rows(conn, sid)
    assert [r["text"] for r in got] == ["a1", "a2", "a3", "a4"]
    # No real stamp before the first page: the session start. Page two takes
    # the stamp read between the pages (no backward probe).
    assert [r["occurred_at"] for r in got] == [started, started, m(3), m(3)]


async def test_epoch_stamp_left_pending_by_a_page_carries_into_the_next(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    started = T0 - timedelta(days=1)
    sid = await seed.session(tool="grok", ext="grok-drain", started_at=started)

    def answer(text: str) -> dict:
        return {"type": "assistant", "content": text}

    await seed.event(sid, "assistant_message", EPOCH, answer("a1"))
    await seed.event(sid, "assistant_message", m(2), answer("a2"))
    await seed.event(sid, "assistant_message", EPOCH, answer("a3"))
    await seed.event(sid, "assistant_message", EPOCH, answer("a4"))
    await run_backfill(conn)
    got = await rows(conn, sid)
    assert [r["text"] for r in got] == ["a1", "a2", "a3", "a4"]
    assert [r["occurred_at"] for r in got] == [started, m(2), m(2), m(2)]


async def test_resumed_backfill_never_rewinds_the_watermark(conn: asyncpg.Connection) -> None:
    seed = _Seeder(conn)
    sids = sorted([await seed.session() for _ in range(2)])
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user(f"prompt {sid[:8]}"))
    old_snapshot = datetime.now(UTC) - timedelta(days=3)
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details) "
        "VALUES ($1, $2, $3::jsonb)",
        STATE_BACKFILL_CURSOR,
        old_snapshot,
        json.dumps({"after": sids[0], "rebuild": False, "rule_version": RULE_VERSION}),
    )
    # An incremental run stamped a later watermark while the backfill was paused.
    newer = datetime.now(UTC) - timedelta(hours=1)
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details) VALUES ($1, $2, '{}')",
        STATE_COMPUTED_THROUGH,
        newer,
    )
    stats = await run_backfill(conn)
    assert stats["resumed"] is True
    assert await watermark(conn) == newer

    # With no later stamp, the backfill's own snapshot is stamped.
    await conn.execute(
        "UPDATE telemetry_productivity_state SET value_at = $2 WHERE key = $1",
        STATE_COMPUTED_THROUGH,
        old_snapshot - timedelta(days=1),
    )
    await run_backfill(conn)
    assert await watermark(conn) > old_snapshot


async def test_fork_with_proven_copies_is_a_noop_on_the_second_pass(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    orig_ext, fork_ext = str(uuid.uuid4()), str(uuid.uuid4())
    orig = await seed.session(ext=orig_ext)
    shared = c_user("design the search API", sessionId=orig_ext)
    await seed.event(orig, "user_message", m(0), shared)
    fork = await seed.session(ext=fork_ext)
    await seed.event(fork, "user_message", m(0), shared)
    await seed.event(fork, "user_message", m(9), c_user("now add paging", sessionId=fork_ext))
    stats = await run_backfill(conn)
    assert stats["copied_lines"] == 1
    projected_at = (await state(conn, fork))["projected_at"]

    stats = await run_backfill(conn)
    assert stats["sessions"] == 0 and stats["unchanged"] == 2
    assert stats["copied_lines"] == 0
    assert (await state(conn, fork))["projected_at"] == projected_at
    assert [r["text"] for r in await rows(conn, fork)] == ["now add paging"]


async def test_backfill_since_is_not_resumable_and_leaves_the_watermark(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    sid = await seed.session()
    await seed.event(sid, "user_message", m(0), c_user("recent prompt"))
    stats = await run_backfill(conn, since=T0 - timedelta(days=1))
    assert stats["status"] == "completed" and stats["sessions"] == 1
    assert await watermark(conn) is None
    cursor = await conn.fetchval(
        "SELECT count(*) FROM telemetry_productivity_state WHERE key = $1", STATE_BACKFILL_CURSOR
    )
    assert cursor == 0
    assert [r["text"] for r in await rows(conn, sid)] == ["recent prompt"]


async def test_restart_discards_the_cursor_and_walks_from_the_start(
    conn: asyncpg.Connection,
) -> None:
    seed = _Seeder(conn)
    sids = sorted([await seed.session() for _ in range(3)])
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user(f"prompt {sid[:8]}"))
    await conn.execute(
        "INSERT INTO telemetry_productivity_state (key, value_at, details) "
        "VALUES ($1, now(), $2::jsonb)",
        STATE_BACKFILL_CURSOR,
        json.dumps({"after": sids[1], "rebuild": False, "rule_version": RULE_VERSION}),
    )
    stats = await run_backfill(conn, restart=True)
    assert stats["resumed"] is False and stats["discarded_cursor"] is True
    assert stats["sessions"] == 3
    assert [len(await rows(conn, s)) for s in sids] == [1, 1, 1]


async def test_dead_connection_ends_the_run_with_its_real_error(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sids = sorted([await seed.session() for _ in range(3)])
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user("hello there"))
    failures: list[str] = []
    real_record = std.record_failure

    async def counting_record(conn_: Any, session_id: str, error: str) -> None:
        failures.append(session_id)
        await real_record(conn_, session_id, error)

    async def dead(*_: Any, **__: Any) -> Any:
        raise asyncpg.ConnectionDoesNotExistError("connection was closed in the middle")

    async def broken_unlock(conn_: Any) -> None:
        raise asyncpg.InterfaceError("connection is closed")

    monkeypatch.setattr(std, "record_failure", counting_record)
    monkeypatch.setattr(std, "_project_one", dead)
    real_unlock = std.unlock
    monkeypatch.setattr(std, "unlock", broken_unlock)
    try:
        with pytest.raises(asyncpg.ConnectionDoesNotExistError):
            await run_incremental(conn, batch_size=1)
    finally:
        await real_unlock(conn)
    assert failures == [], "a dead connection is not recorded once per session"

    # A per-session error is still recorded and the run goes on.
    async def flaky(conn_: Any, s: Any, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(f"bad session {s.id}")

    monkeypatch.setattr(std, "_project_one", flaky)
    monkeypatch.setattr(std, "unlock", real_unlock)
    stats = await run_incremental(conn, batch_size=1)
    assert stats["errors"] == 3 and sorted(failures) == sids


async def test_deadline_stops_a_session_between_pages(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3: the budget is checked before every page, not only per batch."""
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid, later = sorted([await seed.session(), await seed.session()])
    expected = await _seed_mixed(seed, sid)
    await seed.event(later, "user_message", m(0), c_user("never started"))
    spent = False
    real_past, real_write = std._past, std.write_page

    async def spend_after_first_page(conn_: Any, s: Any, root: Any, page: Any) -> None:
        nonlocal spent
        await real_write(conn_, s, root, page)
        spent = True

    monkeypatch.setattr(std, "_past", lambda deadline: spent or real_past(deadline))
    monkeypatch.setattr(std, "write_page", spend_after_first_page)
    stats = await run_incremental(conn, batch_size=2)
    assert stats["status"] == "partial", "stopped inside the fresh work"
    assert await watermark(conn) is None
    st = await state(conn, sid)
    assert st["last_error"] == INCOMPLETE_ERROR and st["projected_seq"] == 4
    assert st["units"] == 0, "counts are refreshed on the final page only"
    assert [r["text"] for r in await rows(conn, sid)] == ["p1", "a1"]
    assert await state(conn, later) is None, "no session starts past the deadline"
    assert sid in await list_retry_sessions(conn)

    spent = False
    monkeypatch.setattr(std, "write_page", real_write)
    stats = await run_incremental(conn, batch_size=2)
    assert stats["status"] == "completed"
    assert [r["text"] for r in await rows(conn, sid)] == expected
    st = await state(conn, sid)
    assert st["last_error"] is None and st["projected_seq"] == 7 and st["units"] == 5
    assert [r["text"] for r in await rows(conn, later)] == ["never started"]


async def test_deadline_in_the_tail_counts_the_stopped_session_as_deferred(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    old = sorted([await seed.session(user="user-l1-2") for _ in range(2)])
    for sid in old:
        await _seed_mixed(seed, sid)
    await run_backfill(conn)
    await make_old(conn, *old)
    monkeypatch.setattr(std, "RULE_VERSION", "test-next")
    spent = False
    real_past, real_write = std._past, std.write_page

    async def spend_after_first_page(conn_: Any, s: Any, root: Any, page: Any) -> None:
        nonlocal spent
        await real_write(conn_, s, root, page)
        spent = True

    monkeypatch.setattr(std, "_past", lambda deadline: spent or real_past(deadline))
    monkeypatch.setattr(std, "write_page", spend_after_first_page)
    before = await watermark(conn)
    stats = await run_incremental(conn, lookback_hours=0, batch_size=2)
    assert stats["status"] == "completed", "the window's work is done; only the tail waits"
    assert stats["tail_deferred"] == 2
    assert await watermark(conn) > before
    assert (await state(conn, old[0]))["last_error"] == INCOMPLETE_ERROR


async def test_queued_prompt_attachment_is_a_human_unit(conn: asyncpg.Connection) -> None:
    """Review round 3: a prompt typed while Claude was busy reaches L1."""
    seed = _Seeder(conn)
    sid = await seed.session()

    def queued(prompt: str, kind: str, mode: str = "prompt") -> dict:
        return {
            "type": "attachment",
            "isSidechain": False,
            "uuid": str(uuid.uuid4()),
            "attachment": {
                "type": "queued_command",
                "prompt": prompt,
                "commandMode": mode,
                "origin": {"kind": kind},
            },
        }

    await seed.event(sid, "user_message", m(0), c_user("start the migration"))
    await seed.event(sid, "attachment", m(1), queued(f"use subagents, token {GHP}", "human"))
    await seed.event(sid, "attachment", m(2), queued('<agent-message from="x">done', "peer"))
    await seed.event(
        sid, "attachment", m(3), {"type": "attachment", "attachment": {"type": "hook_success"}}
    )
    await project_session_batch(conn, [sid])
    got = await rows(conn, sid)
    assert [(r["speaker"], r["text"]) for r in got] == [
        ("human", "start the migration"),
        ("human", "use subagents, token [REDACTED:github_token]"),
    ]
    assert got[1]["redaction_hits"] == 1


def _past_after(calls: int) -> Any:
    """A ``_past`` stand-in whose deadline passes on its ``calls + 1``-th check."""
    seen = 0

    def past(deadline: float | None) -> bool:
        nonlocal seen
        seen += 1
        return deadline is not None and seen > calls

    return past


async def test_deadline_stops_a_session_between_pages_and_it_resumes(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3: the budget is checked per session and per page, not per batch."""
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid = await seed.session()
    expected = await _seed_mixed(seed, sid)
    # Checks: the batch's session loop, the session's start, then after its first page.
    monkeypatch.setattr(std, "_past", _past_after(2))
    stats = await project_session_batch(conn, [sid], deadline=1.0)
    assert stats.deferred == 1 and stats.errors == 0 and stats.sessions == 1
    st = await state(conn, sid)
    assert st["last_error"] == INCOMPLETE_ERROR and st["projected_seq"] == 4
    assert [r["text"] for r in await rows(conn, sid)] == ["p1", "a1"]
    assert sid in await list_retry_sessions(conn)

    monkeypatch.setattr(std, "_past", lambda deadline: False)
    stats = await project_session_batch(conn, [sid])
    assert stats.deferred == 0 and stats.errors == 0
    assert [r["text"] for r in await rows(conn, sid)] == expected
    assert (await state(conn, sid))["last_error"] is None


async def test_no_session_starts_past_the_deadline(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = _Seeder(conn)
    sids = [await seed.session() for _ in range(2)]
    for sid in sids:
        await seed.event(sid, "user_message", m(0), c_user("hello"))
    monkeypatch.setattr(std, "_past", _past_after(0))
    stats = await project_session_batch(conn, sids, deadline=1.0)
    assert stats.deferred == 2 and stats.sessions == 0
    assert [await state(conn, sid) for sid in sids] == [None, None]


async def test_run_cut_short_inside_a_session_is_partial(
    conn: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(std, "EVENT_PAGE_SIZE", 2)
    seed = _Seeder(conn)
    sid = await seed.session()
    expected = await _seed_mixed(seed, sid)
    # Checks: the chunk, the batch's session loop, the session's start, then
    # after its first page.
    monkeypatch.setattr(std, "_past", _past_after(3))
    stats = await run_incremental(conn)
    assert stats["status"] == "partial" and stats["sessions"] == 1
    assert await watermark(conn) is None
    assert (await state(conn, sid))["last_error"] == INCOMPLETE_ERROR

    monkeypatch.setattr(std, "_past", lambda deadline: False)
    stats = await run_incremental(conn)
    assert stats["status"] == "completed"
    assert [r["text"] for r in await rows(conn, sid)] == expected
    assert await watermark(conn) is not None


async def test_queued_human_prompt_passes_the_sql_prefilter(conn: asyncpg.Connection) -> None:
    """Review round 3: a prompt typed mid-turn is stored only as an attachment."""
    seed = _Seeder(conn)
    sid = await seed.session()

    def queued(prompt: str, mode: str, origin: dict | None) -> dict:
        att: dict[str, Any] = {"type": "queued_command", "prompt": prompt, "commandMode": mode}
        if origin is not None:
            att["origin"] = origin
        return {"type": "attachment", "isSidechain": False, "attachment": att}

    await seed.event(sid, "user_message", m(0), c_user("start the refactor"))
    await seed.event(sid, "attachment", m(1), queued("use subagents", "prompt", {"kind": "human"}))
    await seed.event(
        sid, "attachment", m(2), queued("<task-notification>x", "task-notification", None)
    )
    await seed.event(
        sid,
        "attachment",
        m(3),
        {"type": "attachment", "attachment": {"type": "hook_success", "content": "use subagents"}},
    )
    stats = await run_backfill(conn)
    assert stats["errors"] == 0
    assert [(r["seq"], r["speaker"], r["text"]) for r in await rows(conn, sid)] == [
        (1, "human", "start the refactor"),
        (2, "human", "use subagents"),
    ]
