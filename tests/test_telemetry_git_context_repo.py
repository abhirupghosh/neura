"""DB-gated tests for git contexts (telemetry migration 017).

Run against a database migrated with ``alembic -c alembic_telemetry.ini
upgrade head`` — these exercise the real 017 table, the widened
``repo_source`` CHECKs, the fact tables ingest writes, and the alembic
round-trip itself. Opt in with ``TELEMETRY_TEST_DATABASE_URL``; without it
(or against a database 017 has not been applied to) every test skips.

Covers:

* :class:`TestMigration017` — schema shape, the widened CHECKs, and a
  ``downgrade 016`` / ``upgrade head`` round-trip.
* :class:`TestUpsert` — accepted / unchanged accounting, idempotency,
  stale re-sends, in-batch duplicates, which roots trigger a sweep.
* :class:`TestIngestAttribution` — step 5 (cwd) and step 5b (touched
  paths) attribute via ``git_context``; payload remotes still win; no
  device ⇒ no matching; another host's roots are ignored.
* :class:`TestReattribution` — the sweep upgrades lower-ranked sessions,
  re-syncs the ``primary`` fan-out and re-stamps facts, and never
  replaces an equal-or-better attribution.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from neura.db.repositories.telemetry_git_context_repo import (
    GitContextUpsert,
    TelemetryGitContextRepository,
)
from neura.db.repositories.telemetry_repo import (
    EventInput,
    TelemetryDeviceRepository,
    TelemetryEventRepository,
    TelemetrySessionRepository,
)

_DSN = os.environ.get("TELEMETRY_TEST_DATABASE_URL")
REPO_ROOT = Path(__file__).resolve().parents[1]

requires_db = pytest.mark.skipif(
    _DSN is None,
    reason="git-context DB tests need TELEMETRY_TEST_DATABASE_URL (a migrated telemetry DB).",
)

HOST = "devbox-1"
ROOT = "/home/dev/code/neura-frontend"
FRONTEND_REMOTE = "https://github.com/abhirupghosh/neura-frontend.git"

_TABLES = (
    "telemetry_git_contexts",
    "telemetry_fact_knowledge_touch",
    "telemetry_fact_events",
    "telemetry_fact_sessions",
    "telemetry_session_repos",
    "telemetry_events",
    "telemetry_sessions",
    "telemetry_devices",
)


class _PoolAdapter:
    """Minimal ``DatabasePool`` facade over asyncpg (as in test_telemetry_repo)."""

    dialect = "postgres"

    def __init__(self, raw_pool: asyncpg.Pool) -> None:
        self._raw = raw_pool

    @property
    def pool(self) -> asyncpg.Pool:
        return self._raw

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import translate_placeholders

        pg_query = translate_placeholders(query, len(args))
        async with self._raw.acquire() as conn:
            rows = await conn.fetch(pg_query, *args)
            return [dict(r) for r in rows]


def _plain_dsn() -> str:
    assert _DSN is not None
    return _DSN.replace("postgresql+asyncpg://", "postgresql://", 1)


async def _truncate(conn: asyncpg.Connection) -> None:
    present = [t for t in _TABLES if await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", t)]
    if present:
        await conn.execute(f"TRUNCATE {', '.join(present)} CASCADE")


@pytest_asyncio.fixture()
async def pool() -> AsyncIterator[asyncpg.Pool]:
    pg_pool = await asyncpg.create_pool(dsn=_plain_dsn(), min_size=1, max_size=4)
    try:
        has_017 = await pg_pool.fetchval(
            "SELECT to_regclass('public.telemetry_git_contexts') IS NOT NULL"
        )
        if not has_017:
            pytest.skip("telemetry migration 017 is not applied to the test database")
        async with pg_pool.acquire() as conn:
            await _truncate(conn)
        yield pg_pool
    finally:
        try:
            async with pg_pool.acquire() as conn:
                await _truncate(conn)
        finally:
            await pg_pool.close()


class _Repos:
    def __init__(self, pool: asyncpg.Pool) -> None:
        adapter = _PoolAdapter(pool)
        self.devices = TelemetryDeviceRepository(adapter)  # type: ignore[arg-type]
        self.sessions = TelemetrySessionRepository(adapter)  # type: ignore[arg-type]
        self.events = TelemetryEventRepository(adapter)  # type: ignore[arg-type]
        self.contexts = TelemetryGitContextRepository(adapter)  # type: ignore[arg-type]


@pytest.fixture()
def repos(pool: asyncpg.Pool) -> _Repos:
    return _Repos(pool)


def _entry(
    root: str = ROOT,
    *,
    remote: str | None = FRONTEND_REMOTE,
    owner: str | None = "abhirupghosh",
    name: str | None = "neura-frontend",
    commit: str = "c0",
    branch: str = "main",
    captured_at: datetime | None = None,
    kind: str = "cwd",
) -> GitContextUpsert:
    return GitContextUpsert(
        root_path=root,
        kind=kind,
        observed_path=root,
        remote_url=remote,
        repo_owner=owner,
        repo_name=name,
        branch=branch,
        commit=commit,
        captured_at=captured_at or datetime(2026, 9, 24, 12, 0, tzinfo=UTC),
        resolver_version=2,
    )


def _ev(session_id: str, key: str, payload: dict, *, type: str = "user_message") -> EventInput:  # noqa: A002
    return EventInput(
        session_id=session_id,
        type=type,
        payload=payload,
        occurred_at=datetime(2026, 9, 24, 10, 0, tzinfo=UTC),
        idempotency_key=key,
    )


def _read_payload(path: str) -> dict:
    return {
        "type": "assistant",
        "message": {
            "content": [{"type": "tool_use", "name": "Read", "input": {"file_path": path}}]
        },
    }


async def _session(
    repos: _Repos,
    user_id: str,
    ext: str,
    *,
    host: str | None = HOST,
) -> str:
    device_id = None
    if host is not None:
        device = await repos.devices.register(user_id=user_id, hostname=host)
        device_id = str(device["id"])
    row = await repos.sessions.upsert(
        user_id=user_id, tool="claude", external_session_id=ext, device_id=device_id
    )
    return str(row["id"])


async def _attribution(pool: asyncpg.Pool, session_id: str) -> tuple:
    row = await pool.fetchrow(
        "SELECT repo_owner, repo_name, repo_source FROM telemetry_sessions WHERE id = $1::uuid",
        session_id,
    )
    return (row["repo_owner"], row["repo_name"], row["repo_source"])


async def _primary(pool: asyncpg.Pool, session_id: str) -> list[str]:
    rows = await pool.fetch(
        "SELECT repo_name FROM telemetry_session_repos "
        "WHERE session_id = $1::uuid AND role = 'primary'",
        session_id,
    )
    return [r["repo_name"] for r in rows]


def _user() -> str:
    return uuid.uuid4().hex[:32]


# ---------------------------------------------------------------------------
# Migration 017
# ---------------------------------------------------------------------------


def _alembic(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "TELEMETRY_DATABASE_URL": _plain_dsn()}
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic_telemetry.ini", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


async def _constraint(pool: asyncpg.Pool, name: str) -> str | None:
    return await pool.fetchval(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = $1", name
    )


@requires_db
class TestMigration017:
    async def test_checks_admit_git_context(self, pool: asyncpg.Pool) -> None:
        for name in ("ck_telemetry_sessions_repo_source", "ck_session_repos_source"):
            assert "git_context" in (await _constraint(pool, name) or "")
        kind = await _constraint(pool, "ck_telemetry_git_contexts_kind") or ""
        assert "cwd" in kind and "touched_path" in kind

    async def test_kind_check_rejects_unknown(self, pool: asyncpg.Pool) -> None:
        with pytest.raises(asyncpg.CheckViolationError):
            await pool.execute(
                "INSERT INTO telemetry_git_contexts (user_id, hostname, root_path, kind) "
                "VALUES ('u', 'h', '/r', 'bogus')"
            )

    async def test_unique_on_user_host_root(self, pool: asyncpg.Pool) -> None:
        insert = (
            "INSERT INTO telemetry_git_contexts (user_id, hostname, root_path, kind) "
            "VALUES ('u', 'h', '/r', 'cwd')"
        )
        await pool.execute(insert)
        with pytest.raises(asyncpg.UniqueViolationError):
            await pool.execute(insert)

    async def test_downgrade_then_upgrade_round_trip(self, pool: asyncpg.Pool) -> None:
        version = await pool.fetchval("SELECT version_num FROM alembic_version")
        if version != "017":
            pytest.skip(f"test DB is not alembic-managed at 017 (found {version!r})")

        down = _alembic("downgrade", "016")
        assert down.returncode == 0, down.stderr
        try:
            assert not await pool.fetchval(
                "SELECT to_regclass('public.telemetry_git_contexts') IS NOT NULL"
            )
            narrowed = await _constraint(pool, "ck_telemetry_sessions_repo_source") or ""
            assert "git_context" not in narrowed
            assert "file_paths" in narrowed
        finally:
            up = _alembic("upgrade", "head")
            assert up.returncode == 0, up.stderr

        assert await pool.fetchval("SELECT version_num FROM alembic_version") == "017"
        for name in ("ck_telemetry_sessions_repo_source", "ck_session_repos_source"):
            validated = await pool.fetchval(
                "SELECT convalidated FROM pg_constraint WHERE conname = $1", name
            )
            assert validated is True
            assert "git_context" in (await _constraint(pool, name) or "")


# ---------------------------------------------------------------------------
# Upsert
# ---------------------------------------------------------------------------


@requires_db
class TestUpsert:
    async def test_insert_then_identical_resend_is_unchanged(self, repos: _Repos) -> None:
        user = _user()
        first = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        assert (first.accepted, first.unchanged) == (1, 0)
        assert first.reattribute_roots == [ROOT]

        again = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        assert (again.accepted, again.unchanged) == (0, 1)
        assert again.reattribute_roots == []

    async def test_new_commit_is_accepted_without_a_sweep(self, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        moved = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(commit="c1", captured_at=datetime(2026, 9, 24, 13, tzinfo=UTC))],
        )
        assert (moved.accepted, moved.unchanged) == (1, 0)
        # Same repo identity: nothing to re-attribute.
        assert moved.reattribute_roots == []
        row = await repos.contexts.get(user_id=user, hostname=HOST, root_path=ROOT)
        assert row is not None and row["commit"] == "c1"

    async def test_identity_change_triggers_a_sweep(self, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        renamed = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(
                    remote="https://github.com/abhirupghosh/web.git",
                    name="web",
                    captured_at=datetime(2026, 9, 24, 13, tzinfo=UTC),
                )
            ],
        )
        assert renamed.reattribute_roots == [ROOT]

    async def test_stale_resend_never_rolls_back(self, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry(commit="c5")])
        stale = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(commit="c4", captured_at=datetime(2026, 9, 23, tzinfo=UTC))],
        )
        assert (stale.accepted, stale.unchanged) == (0, 1)
        row = await repos.contexts.get(user_id=user, hostname=HOST, root_path=ROOT)
        assert row is not None and row["commit"] == "c5"

    async def test_in_batch_duplicates_count_once(self, repos: _Repos) -> None:
        user = _user()
        later = datetime(2026, 9, 24, 14, tzinfo=UTC)
        got = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(commit="old"), _entry(commit="new", captured_at=later)],
        )
        assert (got.accepted, got.unchanged) == (1, 1)
        row = await repos.contexts.get(user_id=user, hostname=HOST, root_path=ROOT)
        assert row is not None and row["commit"] == "new"

    async def test_nameless_root_is_stored_but_not_swept(self, repos: _Repos) -> None:
        user = _user()
        got = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(
                    "/home/dev/code/tool", remote="https://gitlab.com/o/tool", owner=None, name=None
                )
            ],
        )
        assert got.accepted == 1
        assert got.reattribute_roots == []

    async def test_keyed_per_user_and_host(self, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        other_host = await repos.contexts.upsert_many(
            user_id=user, hostname="laptop", entries=[_entry()]
        )
        other_user = await repos.contexts.upsert_many(
            user_id=_user(), hostname=HOST, entries=[_entry()]
        )
        assert other_host.accepted == 1
        assert other_user.accepted == 1


# ---------------------------------------------------------------------------
# Ingest attribution
# ---------------------------------------------------------------------------


@requires_db
class TestIngestAttribution:
    async def test_cwd_under_root_is_git_context(self, pool: asyncpg.Pool, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        sid = await _session(repos, user, "s-cwd")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{ROOT}/app"})])
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "git_context",
        )
        assert await _primary(pool, sid) == ["neura-frontend"]
        branch = await pool.fetchval(
            "SELECT branch FROM telemetry_sessions WHERE id = $1::uuid", sid
        )
        assert branch == "main"

    async def test_git_context_upgrades_an_earlier_cwd_heuristic(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """A later batch re-checks the stored cwd once a root exists."""
        user = _user()
        # A worktree shape the heuristic names wrongly.
        cwd = "/home/dev/wt/feature-x"
        sid = await _session(repos, user, "s-late")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": cwd})])
        before = await _attribution(pool, sid)
        assert before[2] != "git_context"

        await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry("/home/dev/wt/feature-x")]
        )
        # No cwd in this batch: the match uses the session's stored cwd.
        await repos.events.insert_batch([_ev(sid, "k1", {"text": "hi"})])
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "git_context",
        )

    async def test_touched_paths_when_cwd_matches_nothing(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(kind="touched_path")]
        )
        sid = await _session(repos, user, "s-touch")
        await repos.events.insert_batch(
            [
                _ev(sid, "k0", {"cwd": "/home/dev/code"}),
                _ev(
                    sid,
                    "k1",
                    {"cwd": "/home/dev/code", **_read_payload(f"{ROOT}/app/page.tsx")},
                    type="tool_call",
                ),
            ]
        )
        # Touched-path evidence is written at the ``file_paths`` rank so the
        # session's own cwd root can still correct it later.
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "file_paths",
        )
        facts = await pool.fetch(
            "SELECT DISTINCT repo_name FROM telemetry_fact_events WHERE session_id = $1::uuid",
            sid,
        )
        assert [r["repo_name"] for r in facts] == ["neura-frontend"]

    async def test_payload_git_remote_still_wins(self, pool: asyncpg.Pool, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        sid = await _session(repos, user, "s-remote")
        await repos.events.insert_batch(
            [
                _ev(
                    sid,
                    "k0",
                    {
                        "type": "session_meta",
                        "payload": {
                            "cwd": ROOT,
                            "git": {"repository_url": "https://github.com/Other/thing.git"},
                        },
                    },
                    type="session_meta",
                )
            ]
        )
        owner, name, source = await _attribution(pool, sid)
        assert source == "git_remote"
        assert (owner, name) == ("Other", "thing")

    async def test_no_device_skips_git_context(self, pool: asyncpg.Pool, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        sid = await _session(repos, user, "s-nodev", host=None)
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{ROOT}/app"})])
        assert (await _attribution(pool, sid))[2] == "cwd_heuristic"

    async def test_other_hosts_roots_are_ignored(self, pool: asyncpg.Pool, repos: _Repos) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname="another-box", entries=[_entry()])
        sid = await _session(repos, user, "s-otherhost")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{ROOT}/app"})])
        assert (await _attribution(pool, sid))[2] == "cwd_heuristic"


# ---------------------------------------------------------------------------
# Re-attribution on upsert
# ---------------------------------------------------------------------------


async def _force(
    pool: asyncpg.Pool,
    session_id: str,
    owner: str | None,
    name: str | None,
    source: str | None,
) -> None:
    await pool.execute(
        "UPDATE telemetry_sessions SET repo_owner = $2, repo_name = $3, repo_source = $4 "
        "WHERE id = $1::uuid",
        session_id,
        owner,
        name,
        source,
    )


@requires_db
class TestReattribution:
    async def test_upgrades_lower_ranked_sessions_and_restamps(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        heuristic = await _session(repos, user, "s-heur")
        await repos.events.insert_batch([_ev(heuristic, "k0", {"cwd": f"{ROOT}/src"})])
        assert (await _attribution(pool, heuristic))[2] == "cwd_heuristic"
        fact_before = await pool.fetchval(
            "SELECT count(*) FROM telemetry_fact_events WHERE session_id = $1::uuid", heuristic
        )
        assert fact_before >= 1

        empty = await _session(repos, user, "s-empty")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = $2 WHERE id = $1::uuid", empty, ROOT
        )
        file_paths = await _session(repos, user, "s-fp")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = $2 WHERE id = $1::uuid", file_paths, ROOT
        )
        await _force(pool, file_paths, None, "wrong", "file_paths")

        await repos.events.insert_batch([_ev(heuristic, "k-noop", {"text": "x"})])
        # Make the heuristic session's stored name wrong so the re-stamp is visible.
        await _force(pool, heuristic, None, "wrong-heuristic", "cwd_heuristic")
        await pool.execute(
            "UPDATE telemetry_fact_events SET repo_name = 'wrong-heuristic' "
            "WHERE session_id = $1::uuid",
            heuristic,
        )

        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.written == 3
        assert result.failed == 0
        assert result.facts_restamped >= fact_before
        for sid in (heuristic, empty, file_paths):
            assert await _attribution(pool, sid) == (
                "abhirupghosh",
                "neura-frontend",
                "git_context",
            )
            assert await _primary(pool, sid) == ["neura-frontend"]
        stale_facts = await pool.fetchval(
            "SELECT count(*) FROM telemetry_fact_events "
            "WHERE session_id = $1::uuid AND repo_name IS DISTINCT FROM 'neura-frontend'",
            heuristic,
        )
        assert stale_facts == 0

    async def test_rank_gate_protects_git_remote_and_git_context(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        remote = await _session(repos, user, "s-remote")
        earlier_context = await _session(repos, user, "s-gc")
        for sid in (remote, earlier_context):
            await pool.execute(
                "UPDATE telemetry_sessions SET cwd = $2 WHERE id = $1::uuid", sid, ROOT
            )
        await _force(pool, remote, "Other", "thing", "git_remote")
        await _force(pool, earlier_context, "Other", "older", "git_context")

        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.written == 0
        assert await _attribution(pool, remote) == ("Other", "thing", "git_remote")
        assert await _attribution(pool, earlier_context) == ("Other", "older", "git_context")

    async def test_mcp_is_replaced_per_contract_rank(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """``mcp`` ranks 2 < ``git_context`` 3, so the contract's gate replaces it.

        Pinned deliberately: the contract says "stored rank < 3", and
        ``REPO_SOURCE_RANKS['mcp'] == 2``. If ``mcp`` should be protected,
        that is a contract change (raise its rank), not a special case here.
        """
        user = _user()
        mcp = await _session(repos, user, "s-mcp")
        await pool.execute("UPDATE telemetry_sessions SET cwd = $2 WHERE id = $1::uuid", mcp, ROOT)
        await _force(pool, mcp, "Other", "via-mcp", "mcp")
        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert await _attribution(pool, mcp) == (
            "abhirupghosh",
            "neura-frontend",
            "git_context",
        )

    async def test_touched_path_evidence_from_knowledge_touch(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        sid = await _session(repos, user, "s-kt")
        await repos.events.insert_batch(
            [
                _ev(
                    sid,
                    "k0",
                    {"cwd": "/home/dev/code", **_read_payload(f"{ROOT}/app/page.tsx")},
                    type="tool_call",
                )
            ]
        )
        touches = await pool.fetchval(
            "SELECT count(*) FROM telemetry_fact_knowledge_touch "
            "WHERE session_id = $1::uuid AND extras->>'path_abs' LIKE $2",
            sid,
            f"{ROOT}/%",
        )
        assert touches >= 1
        # Pretend the regex locator never found it.
        await _force(pool, sid, None, None, None)

        stored = await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(kind="touched_path")]
        )
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.touch_scan == "ok"
        assert result.written == 1
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "file_paths",
        )

    async def test_later_cwd_root_corrects_a_touched_path_attribution(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Upload order must not decide the answer.

        The daemon may ship a session's touched-path roots before its cwd
        root. Were the touched-path match written at ``git_context`` rank,
        the cwd root (also rank 3) could never replace it.
        """
        user = _user()
        worktree = "/home/dev/code/.responsive-worktrees/s3c"
        sid = await _session(repos, user, "s-order")
        await repos.events.insert_batch(
            [
                _ev(
                    sid,
                    "k0",
                    {"cwd": worktree, **_read_payload(f"{ROOT}/app/page.tsx")},
                    type="tool_call",
                )
            ]
        )
        await _force(pool, sid, None, None, None)

        first = await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(kind="touched_path")]
        )
        await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=first.reattribute_roots
        )
        assert (await _attribution(pool, sid))[2] == "file_paths"

        second = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(
                    worktree,
                    remote="https://github.com/abhirupghosh/neura-website.git",
                    name="neura-website",
                )
            ],
        )
        await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=second.reattribute_roots
        )
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-website",
            "git_context",
        )
        assert await _primary(pool, sid) == ["neura-website"]

    async def test_longest_root_wins_during_sweep(self, pool: asyncpg.Pool, repos: _Repos) -> None:
        user = _user()
        nested = f"{ROOT}/packages/ui"
        sid = await _session(repos, user, "s-nested")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = $2 WHERE id = $1::uuid", sid, f"{nested}/src"
        )
        await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(nested, remote="https://github.com/abhirupghosh/ui.git", name="ui"),
            ],
        )
        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert await _attribution(pool, sid) == ("abhirupghosh", "ui", "git_context")

    async def test_no_device_and_other_host_are_skipped(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        no_device = await _session(repos, user, "s-nodev", host=None)
        elsewhere = await _session(repos, user, "s-elsewhere", host="laptop")
        for sid in (no_device, elsewhere):
            await pool.execute(
                "UPDATE telemetry_sessions SET cwd = $2 WHERE id = $1::uuid", sid, ROOT
            )
        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.candidates == 0
        assert (await _attribution(pool, no_device))[2] is None
        assert (await _attribution(pool, elsewhere))[2] is None

    async def test_session_cap_is_honoured_and_reported(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        ids = []
        for i in range(3):
            sid = await _session(repos, user, f"s-cap-{i}")
            await pool.execute(
                "UPDATE telemetry_sessions SET cwd = $2, last_event_at = $3 WHERE id = $1::uuid",
                sid,
                ROOT,
                datetime(2026, 9, 24, tzinfo=UTC) + timedelta(minutes=i),
            )
            ids.append(sid)
        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots, max_sessions=2
        )
        assert result.capped
        assert result.written == 2
        # Newest activity first: the oldest session is the one left over.
        assert (await _attribution(pool, ids[0]))[2] is None
