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

    async def test_upgrade_is_rerunnable_after_a_partial_apply(self, pool: asyncpg.Pool) -> None:
        """VALIDATE runs after the DDL commits, before the version stamp.

        A boot killed in between leaves the schema applied at version 016;
        the next boot must be able to run 017 again.
        """
        version = await pool.fetchval("SELECT version_num FROM alembic_version")
        if version != "017":
            pytest.skip(f"test DB is not alembic-managed at 017 (found {version!r})")
        stamp = _alembic("stamp", "016")
        assert stamp.returncode == 0, stamp.stderr
        up = _alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
        assert await pool.fetchval("SELECT version_num FROM alembic_version") == "017"
        for name in ("ck_telemetry_sessions_repo_source", "ck_session_repos_source"):
            validated = await pool.fetchval(
                "SELECT convalidated FROM pg_constraint WHERE conname = $1", name
            )
            assert validated is True

    async def test_unique_key_is_a_root_digest(self, pool: asyncpg.Pool) -> None:
        indexdef = await pool.fetchval(
            "SELECT indexdef FROM pg_indexes WHERE indexname = "
            "'uq_telemetry_git_contexts_user_host_root'"
        )
        assert indexdef is not None and "md5(root_path)" in indexdef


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
        # No sweep has finished the root yet, so it is still offered.
        assert again.reattribute_roots == [ROOT]

        await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=first.reattribute_roots
        )
        settled = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        assert (settled.accepted, settled.unchanged) == (0, 1)
        assert settled.reattribute_roots == []

    async def test_new_commit_is_accepted_without_a_sweep(self, repos: _Repos) -> None:
        user = _user()
        first = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=first.reattribute_roots
        )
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

    async def test_same_triple_resend_advances_the_watermark(self, repos: _Repos) -> None:
        """Review finding: an unchanged re-send left ``captured_at`` behind.

        A@10:00 stored; A re-sent @12:00 (unchanged); a delayed B @11:00
        then passed the gate and rolled the root back to an older remote.
        """
        user = _user()
        await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(captured_at=datetime(2026, 9, 24, 10, tzinfo=UTC))],
        )
        resend = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(captured_at=datetime(2026, 9, 24, 12, tzinfo=UTC))],
        )
        assert (resend.accepted, resend.unchanged) == (0, 1)
        row = await repos.contexts.get(user_id=user, hostname=HOST, root_path=ROOT)
        assert row is not None
        assert row["captured_at"] == datetime(2026, 9, 24, 12, tzinfo=UTC)

        delayed = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(
                    remote="https://github.com/abhirupghosh/old-name.git",
                    name="old-name",
                    captured_at=datetime(2026, 9, 24, 11, tzinfo=UTC),
                )
            ],
        )
        assert (delayed.accepted, delayed.unchanged) == (0, 1)
        row = await repos.contexts.get(user_id=user, hostname=HOST, root_path=ROOT)
        assert row is not None and row["repo_name"] == "neura-frontend"

    async def test_undated_entry_never_replaces_a_dated_row(self, repos: _Repos) -> None:
        """Review finding: an undated entry won and wiped ``captured_at``."""
        user = _user()
        await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(commit="new")]
        )
        undated = GitContextUpsert(
            root_path=ROOT,
            kind="cwd",
            remote_url=FRONTEND_REMOTE,
            repo_owner="abhirupghosh",
            repo_name="neura-frontend",
            branch="main",
            commit="old",
        )
        got = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[undated])
        assert (got.accepted, got.unchanged) == (0, 1)
        row = await repos.contexts.get(user_id=user, hostname=HOST, root_path=ROOT)
        assert row is not None
        assert row["commit"] == "new"
        assert row["captured_at"] is not None

    async def test_long_incompressible_root_is_stored(self, repos: _Repos) -> None:
        """Review finding: a 4096-char root overflowed the B-tree entry limit.

        The unique key is ``md5(root_path)`` so any root the route admits
        can be stored, and a sibling entry is stored with it.
        """
        import secrets

        user = _user()
        long_root = "/" + "/".join(secrets.token_hex(32) for _ in range(62))
        assert 3900 < len(long_root) <= 4096
        got = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(long_root), _entry()],
        )
        assert (got.accepted, got.unchanged) == (2, 0)
        again = await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(long_root)]
        )
        assert (again.accepted, again.unchanged) == (0, 1)

    async def test_new_roots_past_the_host_cap_are_rejected(self, repos: _Repos) -> None:
        """Review finding: stored roots per (user, host) were unbounded."""
        user = _user()
        first = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry("/r/a"), _entry("/r/b")],
            max_roots=2,
        )
        assert (first.accepted, first.rejected) == (2, 0)
        more = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry("/r/a", commit="c9", captured_at=datetime(2026, 9, 25, tzinfo=UTC)),
                _entry("/r/c"),
            ],
            max_roots=2,
        )
        # The update to a stored root goes through; the new root does not.
        assert (more.accepted, more.rejected) == (1, 1)
        assert await repos.contexts.get(user_id=user, hostname=HOST, root_path="/r/c") is None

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
        await _force(pool, earlier_context, "abhirupghosh", "neura-frontend", "git_context")

        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        # ``git_remote`` is never replaced; a ``git_context`` that already
        # names the longest root is not a candidate at all.
        assert result.candidates == 0
        assert result.written == 0
        assert await _attribution(pool, remote) == ("Other", "thing", "git_remote")
        assert await _attribution(pool, earlier_context) == (
            "abhirupghosh",
            "neura-frontend",
            "git_context",
        )

    async def test_mcp_is_replaced_per_contract_rank(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """``mcp`` ranks below ``git_context``, so the contract's gate replaces it.

        Pinned deliberately: the contract says "stored rank < git_context's",
        and ``mcp`` sits a rung lower. If ``mcp`` should be protected,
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


# ---------------------------------------------------------------------------
# Adversarial-review regressions (docs/reviews/2026-09-24-feat-telemetry-git-context-*)
# ---------------------------------------------------------------------------

MONO = "/home/dev/code/mono"
SUB = f"{MONO}/vendor/sub"


def _mono(**kw) -> GitContextUpsert:
    return _entry(MONO, remote="https://github.com/org/mono.git", owner="org", name="mono", **kw)


def _sub(**kw) -> GitContextUpsert:
    return _entry(SUB, remote="https://github.com/org/sub.git", owner="org", name="sub", **kw)


async def _facts(pool: asyncpg.Pool, session_id: str) -> set:
    rows = await pool.fetch(
        "SELECT DISTINCT repo_name FROM telemetry_fact_events WHERE session_id = $1::uuid",
        session_id,
    )
    return {r["repo_name"] for r in rows}


@requires_db
class TestNestedRootUploadedLater:
    """A cwd matched to a parent root must be correctable by a longer root."""

    async def test_sweep_corrects_parent_git_context(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_mono()])
        sid = await _session(repos, user, "s-sub")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{SUB}/src"})])
        assert await _attribution(pool, sid) == ("org", "mono", "git_context")

        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_sub()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.written == 1
        assert await _attribution(pool, sid) == ("org", "sub", "git_context")
        assert await _primary(pool, sid) == ["sub"]
        assert await _facts(pool, sid) == {"sub"}

    async def test_ingest_corrects_parent_git_context(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_mono()])
        sid = await _session(repos, user, "s-sub-ingest")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{SUB}/src"})])
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_sub()])
        # No sweep: the next ingest batch corrects it and re-stamps old facts.
        await repos.events.insert_batch([_ev(sid, "k1", {"cwd": f"{SUB}/src"})])
        assert await _attribution(pool, sid) == ("org", "sub", "git_context")
        assert await _primary(pool, sid) == ["sub"]
        assert await _facts(pool, sid) == {"sub"}

    async def test_parent_root_does_not_override_nested(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_sub()])
        sid = await _session(repos, user, "s-sub-first")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{SUB}/src"})])
        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_mono()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.candidates == 0
        await repos.events.insert_batch([_ev(sid, "k1", {"text": "x"})])
        assert await _attribution(pool, sid) == ("org", "sub", "git_context")


@requires_db
class TestIngestPromotionRestampsFacts:
    async def test_promotion_by_ingest_restamps_earlier_facts(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Review finding: ingest promoted to ``git_context`` before the sweep ran.

        The sweep then skipped the (already rank-3) session and the facts of
        earlier batches kept the heuristic name forever.
        """
        user = _user()
        cwd = "/home/dev/wt/feature-x"
        sid = await _session(repos, user, "s-race")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": cwd})])
        before = await _facts(pool, sid)
        assert before and "neura-frontend" not in before

        stored = await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(cwd)]
        )
        await repos.events.insert_batch([_ev(sid, "k1", {"text": "hi"})])
        assert (await _attribution(pool, sid))[2] == "git_context"
        assert await _facts(pool, sid) == {"neura-frontend"}

        # The sweep that was scheduled for the upload finds nothing to do and
        # settles the root.
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.candidates == 0
        assert result.completed_roots == 1

    async def test_same_name_jev_promotion_restamps_earlier_facts(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        cwd = "/home/dev/wt/feature-x"
        sid = await _session(repos, user, "s-jev")
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": cwd})])
        stored = await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(cwd)]
        )
        await pool.execute(
            "UPDATE telemetry_sessions SET repo_owner = 'abhirupghosh', "
            "repo_name = 'neura-frontend', repo_source = 'jev' "
            "WHERE id = $1::uuid",
            sid,
        )
        await pool.execute(
            "UPDATE telemetry_fact_events SET repo_name = 'stale-same-name' "
            "WHERE session_id = $1::uuid",
            sid,
        )

        await repos.events.insert_batch([_ev(sid, "k1", {"text": "hi"})])

        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "git_context",
        )
        assert (
            await pool.fetchval(
                "SELECT source FROM telemetry_session_repos "
                "WHERE session_id = $1::uuid AND role = 'primary' "
                "AND repo_name = 'neura-frontend'",
                sid,
            )
            == "git_context"
        )
        assert (
            await pool.fetchval(
                "SELECT count(*) FROM telemetry_fact_events "
                "WHERE session_id = $1::uuid AND repo_name IS DISTINCT FROM 'neura-frontend'",
                sid,
            )
            == 0
        )

        settled = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert settled.candidates == 0


@requires_db
class TestIngestReplacesUnverifiedFilePaths:
    async def test_touched_root_replaces_a_clone_prefix_guess(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Review finding: ingest only filled an *empty* slot with touched evidence."""
        user = _user()
        await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(kind="touched_path")]
        )
        sid = await _session(repos, user, "s-fp-guess")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = '/home/dev/code' WHERE id = $1::uuid", sid
        )
        await _force(pool, sid, None, "wrong-guess", "file_paths")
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
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "file_paths",
        )
        assert await _primary(pool, sid) == ["neura-frontend"]

    async def test_touched_root_confirming_a_jev_reading_becomes_evidence(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Review finding: a git-verified touch naming jev's own repo left it ``jev``.

        The distinct-guard matched 0 rows, so the session stayed a jev slot
        and the regex fallback then read the worktree directory (``fe-wt``)
        as the repository, over the one git verified.
        """
        user = _user()
        root = "/home/dev/code/fe-wt"
        await repos.contexts.upsert_many(
            user_id=user, hostname=HOST, entries=[_entry(root, kind="touched_path")]
        )
        sid = await _session(repos, user, "s-jev-confirmed")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = '/home/dev/code' WHERE id = $1::uuid", sid
        )
        await _force(pool, sid, "abhirupghosh", "neura-frontend", "jev")
        await pool.execute(
            "INSERT INTO telemetry_session_repos "
            "(session_id, repo_owner, repo_name, role, source, confidence) "
            "VALUES ($1::uuid, 'abhirupghosh', 'neura-frontend', 'primary', 'jev', 0.7)",
            sid,
        )
        # An earlier batch: its facts carry no repository while jev holds the slot.
        await repos.events.insert_batch([_ev(sid, "k0", {"cwd": "/home/dev/code"})])
        assert await _facts(pool, sid) == {None}
        await repos.events.insert_batch(
            [
                _ev(
                    sid,
                    "k1",
                    {"cwd": "/home/dev/code", **_read_payload(f"{root}/app/page.tsx")},
                    type="tool_call",
                )
            ]
        )
        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "file_paths",
        )
        fan = await pool.fetch(
            "SELECT repo_name, source FROM telemetry_session_repos "
            "WHERE session_id = $1::uuid AND role = 'primary'",
            sid,
        )
        assert [tuple(r) for r in fan] == [("neura-frontend", "file_paths")]
        assert await _facts(pool, sid) == {"neura-frontend"}

    async def test_cwd_root_confirming_a_jev_reading_resyncs_and_restamps(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Review finding: a git_context cwd naming jev's own repo changed nothing else.

        X -> X skipped both the primary re-sync (left ``source='jev'``, so the
        next re-inference deleted it) and the re-stamp of facts ingested while
        jev held the slot.
        """
        user = _user()
        sid = await _session(repos, user, "s-jev-cwd-confirmed")
        await _force(pool, sid, "abhirupghosh", "neura-frontend", "jev")
        await pool.execute(
            "INSERT INTO telemetry_session_repos "
            "(session_id, repo_owner, repo_name, role, source, confidence) "
            "VALUES ($1::uuid, 'abhirupghosh', 'neura-frontend', 'primary', 'jev', 0.7)",
            sid,
        )
        await repos.events.insert_batch([_ev(sid, "k0", {"text": "x"})])
        assert await _facts(pool, sid) == {None}
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])

        await repos.events.insert_batch([_ev(sid, "k1", {"cwd": f"{ROOT}/src"})])

        assert await _attribution(pool, sid) == (
            "abhirupghosh",
            "neura-frontend",
            "git_context",
        )
        fan = await pool.fetch(
            "SELECT repo_name, source FROM telemetry_session_repos "
            "WHERE session_id = $1::uuid AND role = 'primary'",
            sid,
        )
        assert [tuple(r) for r in fan] == [("neura-frontend", "git_context")]
        assert await _facts(pool, sid) == {"neura-frontend"}

    @pytest.mark.parametrize(
        ("root_name", "remote"),
        [
            ("neura-frontend", FRONTEND_REMOTE),
            ("neura", "https://github.com/abhirupghosh/neura.git"),
        ],
    )
    async def test_sweep_replaces_jev_with_a_later_touched_root(
        self, pool: asyncpg.Pool, repos: _Repos, root_name: str, remote: str
    ) -> None:
        """Review finding: the touch sweep skipped a jev session naming any host root.

        The candidate query's "already names a host root" exclusion ignored
        ``repo_source``, so a jev label matching *some* uploaded root kept
        the session out of the sweep and git-verified touches never
        replaced it (an idle session gets no further ingest batch).
        """
        user = _user()
        cwd = "/home/u/projects"
        root = f"{cwd}/foo"
        # The host already knows the jev-named repo (at a root the session
        # never touched), so the jev label matches one of its roots.
        await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        sid = await _session(repos, user, f"s-jev-sweep-{root_name}")
        await _force(pool, sid, "abhirupghosh", "neura-frontend", "jev")
        await pool.execute(
            "INSERT INTO telemetry_session_repos "
            "(session_id, repo_owner, repo_name, role, source, confidence) "
            "VALUES ($1::uuid, 'abhirupghosh', 'neura-frontend', 'primary', 'jev', 0.7)",
            sid,
        )
        await repos.events.insert_batch(
            [_ev(sid, "k0", {"cwd": cwd, **_read_payload(f"{root}/app.py")}, type="tool_call")]
        )
        # Nothing verified the repo yet: jev still holds the slot, facts are unstamped.
        assert await _attribution(pool, sid) == ("abhirupghosh", "neura-frontend", "jev")
        assert await _facts(pool, sid) == {None}

        stored = await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[_entry(root, remote=remote, name=root_name, kind="touched_path")],
        )
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots
        )
        assert result.written == 1
        assert await _attribution(pool, sid) == ("abhirupghosh", root_name, "file_paths")
        fan = await pool.fetch(
            "SELECT repo_name, source FROM telemetry_session_repos "
            "WHERE session_id = $1::uuid AND role = 'primary'",
            sid,
        )
        assert [tuple(r) for r in fan] == [(root_name, "file_paths")]
        assert await _facts(pool, sid) == {root_name}

    async def test_verified_file_paths_is_not_flipped_by_a_later_batch(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        user = _user()
        other = "/home/dev/code/neura"
        await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(kind="touched_path"),
                _entry(
                    other,
                    remote="https://github.com/abhirupghosh/neura.git",
                    name="neura",
                    kind="touched_path",
                ),
            ],
        )
        sid = await _session(repos, user, "s-fp-verified")
        await repos.events.insert_batch(
            [
                _ev(
                    sid,
                    "k0",
                    {"cwd": "/home/dev/code", **_read_payload(f"{ROOT}/a.tsx")},
                    type="tool_call",
                )
            ]
        )
        assert (await _attribution(pool, sid))[1] == "neura-frontend"
        await repos.events.insert_batch(
            [
                _ev(
                    sid,
                    "k1",
                    {"cwd": "/home/dev/code", **_read_payload(f"{other}/b.py")},
                    type="tool_call",
                )
            ]
        )
        assert (await _attribution(pool, sid))[1] == "neura-frontend"


@requires_db
class TestSweepResumes:
    async def test_capped_sweep_is_resumed_by_the_next_upload(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Review finding: sessions past the cap were never revisited."""
        user = _user()
        ids = []
        for i in range(3):
            sid = await _session(repos, user, f"s-resume-{i}")
            await pool.execute(
                "UPDATE telemetry_sessions SET cwd = $2, last_event_at = $3 WHERE id = $1::uuid",
                sid,
                ROOT,
                datetime(2026, 9, 24, tzinfo=UTC) + timedelta(minutes=i),
            )
            ids.append(sid)
        first = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        capped = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=first.reattribute_roots, max_sessions=2
        )
        assert capped.capped and capped.written == 2
        assert (await _attribution(pool, ids[0]))[2] is None

        # An *identical* re-send (no insert, no identity move) still offers
        # the unfinished root.
        again = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        assert again.unchanged == 1
        assert again.reattribute_roots == [ROOT]
        resumed = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=again.reattribute_roots, max_sessions=2
        )
        assert resumed.written == 1 and not resumed.capped
        assert resumed.completed_roots == 1
        assert (await _attribution(pool, ids[0]))[2] == "git_context"

        settled = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        assert settled.reattribute_roots == []

    async def test_cap_keeps_the_newest_across_both_scans(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """Review finding: cwd candidates were kept ahead of newer touched ones."""
        user = _user()
        old_cwd = await _session(repos, user, "s-old-cwd")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = $2, last_event_at = $3 WHERE id = $1::uuid",
            old_cwd,
            ROOT,
            datetime(2026, 1, 1, tzinfo=UTC),
        )
        new_touch = await _session(repos, user, "s-new-touch")
        await repos.events.insert_batch(
            [
                _ev(
                    new_touch,
                    "k0",
                    {"cwd": "/home/dev/code", **_read_payload(f"{ROOT}/app/page.tsx")},
                    type="tool_call",
                )
            ]
        )
        await _force(pool, new_touch, None, None, None)
        await pool.execute(
            "UPDATE telemetry_sessions SET last_event_at = $2 WHERE id = $1::uuid",
            new_touch,
            datetime(2026, 9, 1, tzinfo=UTC),
        )
        stored = await repos.contexts.upsert_many(user_id=user, hostname=HOST, entries=[_entry()])
        result = await repos.contexts.reattribute(
            user_id=user, hostname=HOST, root_paths=stored.reattribute_roots, max_sessions=1
        )
        assert result.capped
        assert (await _attribution(pool, new_touch))[2] == "file_paths"
        assert (await _attribution(pool, old_cwd))[2] is None


@requires_db
class TestSweepCompareAndSwap:
    async def test_row_rewritten_since_the_candidate_read_is_not_overwritten(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        """A sweep deciding from older roots must not clobber a fresher ingest write.

        Simulated directly: the decision was made when the row read
        ``org/mono``; ingest has since corrected it to ``org/sub``.
        """
        from neura.db.repositories.telemetry_git_context_repo import ReattributionResult

        user = _user()
        sid = await _session(repos, user, "s-cas")
        await _force(pool, sid, "org", "sub", "git_context")
        result = ReattributionResult()
        await repos.contexts._apply_chunk(
            user_id=user,
            chunk=[
                (
                    sid,
                    "org",
                    "mono-stale",
                    None,
                    "git_context",
                    3,
                    True,
                    ("org", "mono", "git_context"),
                )
            ],
            result=result,
        )
        assert (result.written, result.lost_rank) == (0, 1)
        assert await _attribution(pool, sid) == ("org", "sub", "git_context")
        assert await _primary(pool, sid) == []
        assert (
            await pool.fetchval(
                "SELECT count(*) FROM telemetry_fact_events WHERE session_id = $1::uuid", sid
            )
            == 0
        )

    async def test_fact_restamp_failure_rolls_back_the_sweep_row(
        self, pool: asyncpg.Pool, repos: _Repos
    ) -> None:
        from neura.db.repositories.telemetry_git_context_repo import ReattributionResult

        suffix = uuid.uuid4().hex
        function = f"fail_sweep_fact_restamp_{suffix}"
        trigger = f"fail_sweep_fact_restamp_{suffix}"
        await pool.execute(
            f"""
            CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NEW.repo_name = 'forced-name' THEN
                RAISE EXCEPTION 'test sweep restamp failure';
              END IF;
              RETURN NEW;
            END $$;
            """
        )
        await pool.execute(
            f"CREATE TRIGGER {trigger} BEFORE UPDATE OF repo_name ON telemetry_fact_events "
            f"FOR EACH ROW EXECUTE FUNCTION {function}()"
        )
        try:
            user = _user()
            sid = await _session(repos, user, "s-restamp-failure")
            await repos.events.insert_batch([_ev(sid, "k0", {"cwd": f"{ROOT}/app"})])
            await _force(pool, sid, "old-owner", "old-name", "jev")
            before = await _attribution(pool, sid)
            primary_before = await _primary(pool, sid)
            facts_before = await _facts(pool, sid)
            result = ReattributionResult()

            await repos.contexts._apply_chunk(
                user_id=user,
                chunk=[
                    (
                        sid,
                        "abhirupghosh",
                        "forced-name",
                        None,
                        "git_context",
                        3,
                        True,
                        before,
                    )
                ],
                result=result,
            )

            assert (result.written, result.failed) == (0, 1)
            assert await _attribution(pool, sid) == before
            assert await _primary(pool, sid) == primary_before
            assert await _facts(pool, sid) == facts_before
        finally:
            await pool.execute(f"DROP TRIGGER IF EXISTS {trigger} ON telemetry_fact_events")
            await pool.execute(f"DROP FUNCTION IF EXISTS {function}()")


@requires_db
class TestNormalizeKeepsGitsSpelling:
    @pytest.mark.parametrize("via", ["cwd", "touched_path"])
    async def test_a_spelling_a_host_root_carries_is_not_renamed_back_and_forth(
        self, pool: asyncpg.Pool, repos: _Repos, via: str
    ) -> None:
        """Review finding: normalization and ingest renamed an old clone's session forever.

        A clone whose remote is still ``abhirupghosh/pepper``: normalization
        moved the session onto ``platform``, the next batch's git-context
        correction (or verified touch) wrote ``pepper`` back and re-stamped
        every fact, hour after hour.
        """
        from neura.telemetry.repo_attribution_derivation import run_normalize_steps

        user = _user()
        root = "/home/dev/code/pepper"
        await repos.contexts.upsert_many(
            user_id=user,
            hostname=HOST,
            entries=[
                _entry(
                    root,
                    remote="https://github.com/abhirupghosh/pepper.git",
                    name="pepper",
                    kind=via,
                )
            ],
        )
        sid = await _session(repos, user, f"s-pepper-{via}")
        await pool.execute(
            "UPDATE telemetry_sessions SET cwd = '/home/dev/code' WHERE id = $1::uuid", sid
        )

        def batch(key: str) -> EventInput:
            if via == "cwd":
                return _ev(sid, key, {"cwd": f"{root}/src"})
            return _ev(
                sid,
                key,
                {"cwd": "/home/dev/code", **_read_payload(f"{root}/app.py")},
                type="tool_call",
            )

        await repos.events.insert_batch([batch("k0")])
        source = "git_context" if via == "cwd" else "file_paths"
        assert await _attribution(pool, sid) == ("abhirupghosh", "pepper", source)

        async with pool.acquire() as conn:
            normalized = await run_normalize_steps(conn)

        assert normalized.sessions == 0
        await repos.events.insert_batch([batch("k1")])
        assert await _attribution(pool, sid) == ("abhirupghosh", "pepper", source)
        assert await _facts(pool, sid) == {"pepper"}
