"""Commit attribution SQL over a real telemetry DB (project 033).

Opt in with ``TELEMETRY_TEST_DATABASE_URL`` (Timescale, telemetry migrations at head,
023_commits). Drives :class:`AsyncpgTelemetryReader`'s commit queries and
:class:`TelemetryCommitRepository`'s upsert on live rows.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.telemetry_commit_repo import TelemetryCommitRepository
from neura.telemetry.commit_attribution import PrCommit, PrContext
from neura.telemetry.commits import normalize_commit
from neura.telemetry.originating_sessions import AsyncpgTelemetryReader, resolve

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(_DSN is None, reason="Set TELEMETRY_TEST_DATABASE_URL.")

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
REPO = "abhirupghosh/neura"
SHA = "1a2b3c4d" + "e" * 32


def _dsn() -> str:
    assert _DSN is not None
    return _DSN.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest_asyncio.fixture
async def conn() -> AsyncIterator[asyncpg.Connection]:
    c = await asyncpg.connect(_dsn())
    try:
        await c.execute("TRUNCATE telemetry_sessions, telemetry_commits CASCADE")
        yield c
    finally:
        await c.close()


async def _session(
    c: asyncpg.Connection,
    *,
    user: str = "u1",
    tool: str = "codex",
    repo: tuple[str | None, str] | None = ("abhirupghosh", "neura"),
    cwd: str = "/code/neura",
    started: datetime = T0,
    last: datetime | None = None,
    ext: str | None = None,
) -> tuple[str, str]:
    ext = ext or f"ext-{uuid.uuid4()}"
    sid = await c.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
        "last_event_at, repo_owner, repo_name, cwd) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) "
        "RETURNING id::text",
        user,
        tool,
        ext,
        started,
        last or started + timedelta(hours=1),
        repo[0] if repo else None,
        repo[1] if repo else None,
        cwd,
    )
    await c.execute(
        "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
        "occurred_at) VALUES ($1::uuid, 1, $2, 'user_message', $3::jsonb, $4)",
        sid,
        str(uuid.uuid4()),
        '{"type": "event_msg", "payload": {"type": "user_message", "message": "fix the bug"}}',
        started + timedelta(minutes=1),
    )
    return sid, ext


async def test_sightings_are_prefix_matched_and_repo_scoped(conn):
    r = AsyncpgTelemetryReader(conn)
    a, _ = await _session(conn)
    b, _ = await _session(conn, repo=("other", "repo"))
    c, _ = await _session(conn)
    for sid, short, repo in ((a, SHA[:9], REPO), (b, SHA[:7], ""), (c, SHA[:7], "")):
        await conn.execute(
            "INSERT INTO telemetry_session_commits VALUES ($1::uuid, $2, $3, 'feat/x', $4)",
            sid,
            short,
            repo,
            T0,
        )
    got = await r.session_commit_sightings(REPO, [SHA[:7]])
    # b's sighting is unresolved and its session is in another repo: never matched.
    assert sorted(got) == sorted([(a, SHA[:9]), (c, SHA[:7])])


async def test_commit_log_repo_upsert_and_resolve_end_to_end(conn):
    sid, ext = await _session(conn, tool="codex")
    # Upsert through the repository SQL on the same DB (asyncpg-level execute).
    rec = normalize_commit(
        "u1",
        {
            "sha": SHA,
            "remote_url": "git@github.com:abhirupghosh/neura.git",
            "committed_at": (T0 + timedelta(minutes=5)).isoformat(),
            "tool": "human",
        },
    )
    later = normalize_commit(
        "u1",
        {
            "sha": SHA,
            "remote_url": "git@github.com:abhirupghosh/neura.git",
            "committed_at": (T0 + timedelta(minutes=9)).isoformat(),
            "tool": "codex",
            "session_id": ext,
            "cwd": "/code/neura",
        },
    )

    class _Db:
        dialect = "postgres"

        async def execute(self, query: str, args: tuple = ()) -> list[dict]:
            from neura.db.connection import translate_placeholders

            await conn.execute(translate_placeholders(query, len(args)), *args)
            return []

    repo = TelemetryCommitRepository(_Db())  # type: ignore[arg-type]
    await repo.upsert_many([rec])
    await repo.upsert_many([later])
    row = await conn.fetchrow("SELECT * FROM telemetry_commits")
    # Agent tool upgrades 'human'; the session fills in; the earliest time is kept.
    assert (row["tool"], row["session_id"], row["committed_at"]) == (
        "codex",
        ext,
        T0 + timedelta(minutes=5),
    )

    reader = AsyncpgTelemetryReader(conn)
    log = await reader.commit_log(REPO, [SHA])
    assert log[SHA].session_id == ext
    res = await resolve(
        reader, REPO, 1, context=PrContext(commits=[PrCommit(SHA)], author_user_id="u1")
    )
    assert res is not None and (res.rule, res.session_ids) == ("commit_log", [sid])


async def test_sessions_near_window_repo_and_cwd(conn):
    r = AsyncpgTelemetryReader(conn)
    at = T0 + timedelta(hours=2)
    near, _ = await _session(conn, last=at - timedelta(minutes=10))
    stale, _ = await _session(conn, last=at - timedelta(minutes=45))
    sub_cwd, _ = await _session(conn, repo=None, cwd="/code", last=at)
    sibling, _ = await _session(conn, repo=None, cwd="/code/neura-other", last=at)
    other_user, _ = await _session(conn, user="u2", last=at)
    got = await r.sessions_near("u1", REPO, "/code/neura", at, timedelta(minutes=30))
    assert {m.id for m in got} == {near, sub_cwd}
    assert stale not in {m.id for m in got} and sibling not in {m.id for m in got}
    assert other_user not in {m.id for m in got}


async def test_external_id_lookup_and_user_has_sessions(conn):
    r = AsyncpgTelemetryReader(conn)
    sid, ext = await _session(conn, tool="claude")
    got = await r.sessions_by_external_id([ext, "missing"])
    assert [m.id for m in got[ext]] == [sid] and "missing" not in got
    assert await r.user_has_sessions("u1") and not await r.user_has_sessions("nobody")


async def test_owner_less_sessions_match_on_repo_name(conn):
    """Prod sessions often carry repo_name without repo_owner (cwd heuristic)."""
    r = AsyncpgTelemetryReader(conn)
    at = T0 + timedelta(hours=2)
    ownerless, _ = await _session(conn, repo=(None, "Neura"), cwd="/x", last=at)
    wrong_owner, _ = await _session(conn, repo=("someone", "neura"), cwd="/y", last=at)
    got = await r.sessions_near("u1", REPO, None, at, timedelta(minutes=30))
    assert {m.id for m in got} == {ownerless}
    await conn.execute(
        "INSERT INTO telemetry_session_commits VALUES ($1::uuid, $2, '', NULL, $3)",
        ownerless,
        SHA[:7],
        T0,
    )
    assert await r.session_commit_sightings(REPO, [SHA[:7]]) == [(ownerless, SHA[:7])]
    assert wrong_owner


async def test_second_user_cannot_rewrite_a_reported_commit(conn):
    from neura.db.connection import translate_placeholders

    class _Db:
        dialect = "postgres"

        async def execute(self, query: str, args: tuple = ()) -> list[dict]:
            await conn.execute(translate_placeholders(query, len(args)), *args)
            return []

    repo = TelemetryCommitRepository(_Db())  # type: ignore[arg-type]
    item = {"sha": SHA, "remote_url": "git@github.com:abhirupghosh/neura.git",
            "committed_at": T0.isoformat(), "tool": "human"}  # fmt: skip
    await repo.upsert_many([normalize_commit("u1", item)])
    forged = item | {"tool": "claude", "session_id": "evil", "committed_at": "2020-01-01T00:00:00Z"}
    await repo.upsert_many([normalize_commit("u2", forged)])
    rows = await conn.fetch(
        "SELECT user_id, tool, session_id FROM telemetry_commits ORDER BY user_id"
    )
    # Each reporter keeps its own row; u1's is untouched.
    assert [tuple(r) for r in rows] == [("u1", "human", None), ("u2", "claude", "evil")]
    reader = AsyncpgTelemetryReader(conn)
    assert (await reader.commit_log(REPO, [SHA], "u1"))[SHA].tool == "human"
    assert (await reader.commit_log(REPO, [SHA], "u2"))[SHA].session_id == "evil"


async def test_same_batch_duplicate_enriches_and_tool_session_stay_coherent(conn):
    from neura.db.connection import translate_placeholders

    class _Db:
        dialect = "postgres"

        async def execute(self, query: str, args: tuple = ()) -> list[dict]:
            await conn.execute(translate_placeholders(query, len(args)), *args)
            return []

    repo = TelemetryCommitRepository(_Db())  # type: ignore[arg-type]
    base = {"sha": SHA, "remote_url": "git@github.com:abhirupghosh/neura.git",
            "committed_at": T0.isoformat()}  # fmt: skip
    n = await repo.upsert_many([
        normalize_commit("u1", base | {"tool": "human"}),
        normalize_commit("u1", base | {"tool": "codex", "session_id": "cx"}),
    ])  # fmt: skip
    assert n == 1
    q = "SELECT tool, session_id FROM telemetry_commits"
    assert tuple(await conn.fetchrow(q)) == ("codex", "cx")
    await conn.execute("UPDATE telemetry_commits SET tool='claude', session_id=NULL")
    await repo.upsert_many([normalize_commit("u1", base | {"tool": "codex", "session_id": "cx"})])
    assert tuple(await conn.fetchrow(q)) == ("claude", None)  # never grafted across tools
