"""Real two-database integration tests for database views (main DB + telemetry DB).

The telemetry families (``telemetry_session`` / ``telemetry_event`` /
``telemetry_fact``) read the Timescale telemetry DB; the harness families,
saved views, annotations and project links read the main app DB. This module
migrates a scratch database of each (both Alembic trees), seeds both, and
proves against real Postgres:

* the merged page is the first ``limit`` rows of the combined order, and a
  cursor walk at any page size returns exactly the one-shot order (no row
  skipped or repeated), including text ties under the "C" collation;
* filters, totals, groups and facets span both databases;
* ``telemetry_session`` rows are the sessions a person started (the
  ``GET /telemetry/sessions`` predicate), orphans are one ``lineage`` filter
  away, and ``child_runs`` counts what each root launched;
* project scoping goes through the main DB's links, evidence is scoped the
  same way, and annotations attach to telemetry rows;
* the stale main-DB copy of the telemetry tables is never read.

Gating (so CI without both servers never breaks): skipped unless
``NEURA_DB_INTEGRATION=1``. ``NEURA_DB_INTEGRATION_DSN`` (or ``DATABASE_URL``)
is the main admin DSN (default ``localhost:5433``);
``NEURA_TELEMETRY_DB_INTEGRATION_DSN`` the admin DSN of a TimescaleDB server
(skipped when unset or unreachable). Neither admin database is mutated:
uniquely named scratch databases are created, migrated and dropped.

Run locally:
    NEURA_DB_INTEGRATION=1 \
    NEURA_DB_INTEGRATION_DSN=postgresql://neura:neura-dev@localhost:5433/neura \
    NEURA_TELEMETRY_DB_INTEGRATION_DSN=postgresql://neura:neura-dev@localhost:5434/neura \
    uv run pytest tests/test_database_views_cross_db_integration.py -q
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import pytest

asyncpg = pytest.importorskip("asyncpg")

from neura.db.connection import DatabasePool  # noqa: E402
from neura.db.repositories.database_views import DatabaseViewRepository  # noqa: E402
from neura.db.repositories.telemetry_repo import TelemetrySessionRepository  # noqa: E402
from tests.database_view_payload_corpus import (  # noqa: E402
    corpus,
    project_like_sql,
    secrets_removed_by_full_redaction,
)
from tests.test_database_view_repository_integration import (  # noqa: E402
    _admin_dsn,
    _reachable,
    _run_alembic_upgrade,
    _swap_database,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("NEURA_DB_INTEGRATION") != "1",
    reason="set NEURA_DB_INTEGRATION=1 to run real-Postgres integration tests",
)

USER = "u-xdb"
OTHER = "u-xdb-other"
THIRD = "u-xdb-third"
TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
SINCE_APRIL = {"field": "occurred_at", "op": "after", "value": "2026-04-01T00:00:00Z"}
#: Secrets the transcripts API's key-aware redactor recognises by their key or
#: sibling, not by their shape (the reviewer's cases), keyed by case name.
CORPUS = corpus()
KEY_AWARE_SECRETS: dict[str, tuple[dict[str, Any], str]] = {
    "parameter_pair": (
        {"Parameters": [{"ParameterKey": "DbPassword", "ParameterValue": "Tr0ub4dor&3-prod"}]},
        "Tr0ub4dor&3-prod",
    ),
    "secret_pair": ({"secretKey": "github", "secretValue": "abcd1234efgh"}, "abcd1234efgh"),
    "ssm_parameter": ({"Name": "/prod/db/password", "Value": "pa55word!x"}, "pa55word!x"),
    "bare_authorization": ({"headers": {"Authorization": "abc123xyz789"}}, "abc123xyz789"),
    "proxy_digest": (
        {"headers": {"Proxy-Authorization": "Digest abcdefg12345"}},
        "abcdefg12345",
    ),
    "escaped_name_value": (
        {"output": json.dumps({"name": "DB_PASSWORD", "value": "zzz-111-yyy"})},
        "zzz-111-yyy",
    ),
}
PROJECT = "p-xdb"
T0 = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def _telemetry_admin_dsn() -> str | None:
    dsn = os.environ.get("NEURA_TELEMETRY_DB_INTEGRATION_DSN")
    return dsn.replace("postgresql+asyncpg://", "postgresql://") if dsn else None


def _run_telemetry_alembic_upgrade(dsn: str) -> None:
    env = dict(os.environ)
    env["TELEMETRY_DATABASE_URL"] = dsn
    for key in list(env):
        if key.startswith("TELEMETRY_POSTGRES_"):
            env.pop(key)
    result = subprocess.run(
        ["alembic", "-c", "alembic_telemetry.ini", "upgrade", "head"],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"telemetry alembic upgrade failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


async def _create(admin: str, name: str) -> None:
    conn = await asyncpg.connect(admin)
    try:
        # TimescaleDB's background scheduler briefly connects to every database,
        # template1 included, and CREATE DATABASE refuses while it is there.
        for attempt in range(10):
            try:
                await conn.execute(f'CREATE DATABASE "{name}"')
                return
            except asyncpg.exceptions.ObjectInUseError:
                if attempt == 9:
                    raise
                await asyncio.sleep(0.5)
    finally:
        await conn.close()


async def _drop(admin: str, name: str) -> None:
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = $1 AND pid <> pg_backend_pid()",
            name,
        )
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
    finally:
        await conn.close()


def _pool_for(dsn: str) -> DatabasePool:
    parts = urlsplit(dsn)
    return DatabasePool(
        host=parts.hostname or "localhost",
        port=parts.port or 5432,
        user=parts.username or "neura",
        password=parts.password or "",
        db=parts.path.lstrip("/"),
    )


@pytest.fixture(scope="module")
def scratch_databases() -> Iterator[tuple[str, str, dict[str, Any]]]:
    main_admin = _admin_dsn()
    telemetry_admin = _telemetry_admin_dsn()
    if telemetry_admin is None:
        pytest.skip("set NEURA_TELEMETRY_DB_INTEGRATION_DSN to a TimescaleDB admin DSN")
    for dsn in (main_admin, telemetry_admin):
        if not asyncio.run(_reachable(dsn)):
            pytest.skip(f"admin Postgres DSN not reachable: {dsn}")
    suffix = uuid.uuid4().hex[:12]
    main_name, telemetry_name = f"neura_xdb_main_{suffix}", f"neura_xdb_tel_{suffix}"
    main_dsn = _swap_database(main_admin, main_name)
    telemetry_dsn = _swap_database(telemetry_admin, telemetry_name)
    asyncio.run(_create(main_admin, main_name))
    asyncio.run(_create(telemetry_admin, telemetry_name))
    try:
        _run_alembic_upgrade(main_dsn)
        _run_telemetry_alembic_upgrade(telemetry_dsn)
        ids = asyncio.run(_seed(main_dsn, telemetry_dsn))
        yield main_dsn, telemetry_dsn, ids
    finally:
        asyncio.run(_drop(main_admin, main_name))
        asyncio.run(_drop(telemetry_admin, telemetry_name))


async def _seed(main_dsn: str, telemetry_dsn: str) -> dict[str, Any]:
    ids: dict[str, Any] = {}
    tel = await asyncpg.connect(telemetry_dsn)
    try:

        async def session(key: str, **cols: Any) -> str:
            cols.setdefault("user_id", USER)
            cols.setdefault("tool", "claude")
            cols.setdefault("external_session_id", key)
            names = ", ".join(cols)
            marks = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
            sid = await tel.fetchval(
                f"INSERT INTO telemetry_sessions ({names}) VALUES ({marks}) RETURNING id::text",
                *cols.values(),
            )
            ids[key] = sid
            return sid

        # Sessions a person started (mixed-case ids exercise the "C" collation).
        await session(
            "Root-A",
            started_at=T0 - timedelta(hours=1),
            last_event_at=T0,
            repo_owner="abhirupghosh",
            repo_name="neura",
            kind="human_root",
        )
        await session(
            "root-b",
            tool="codex",
            started_at=T0 - timedelta(hours=5),
            last_event_at=T0 - timedelta(hours=4),
            repo_name="other",
        )
        await session("root-c", started_at=T0 - timedelta(hours=3), last_event_at=T0)
        # A subagent of Root-A: lives on Root-A's page, never a row.
        await session(
            "child-a1",
            started_at=T0 - timedelta(minutes=30),
            last_event_at=T0 - timedelta(minutes=10),
            parent_external_id="Root-A",
            parent_via="claude.isSidechain",
            kind="spawned_subagent",
        )
        # Orphans: a launcher never captured, and a program-started session.
        await session(
            "orphan-sub",
            started_at=T0 - timedelta(hours=2),
            parent_external_id="never-uploaded",
            parent_via="claude.isSidechain",
            kind="spawned_subagent",
        )
        await session(
            "exec-run",
            tool="codex",
            started_at=T0 - timedelta(hours=6),
            originator="codex_exec",
        )
        # Never listed: a memory: row and another user's session.
        await session("memory:consolidation", started_at=T0)
        await session("theirs", user_id=OTHER, started_at=T0)
        # Another user's orchestrator started outside the repository; its
        # subagent worked inside it (and is the only member linked to it).
        await session("orch", user_id=THIRD, started_at=T0, repo_name="elsewhere")
        await session(
            "orch-sub",
            user_id=THIRD,
            started_at=T0,
            parent_external_id="orch",
            parent_via="claude.isSidechain",
            kind="spawned_subagent",
            repo_owner="abhirupghosh",
            repo_name="neura",
        )
        await TelemetrySessionRepository(_RawAdapter(tel)).refresh_lineage_roots(  # type: ignore[arg-type]
            [
                ids[k]
                for k in (
                    "Root-A",
                    "root-b",
                    "root-c",
                    "child-a1",
                    "orphan-sub",
                    "exec-run",
                    "orch",
                    "orch-sub",
                )
            ]
        )

        async def event(
            key: str, session_key: str, seq: int, at: datetime, payload: str = '{"tool":"Bash"}'
        ) -> str:
            eid = await tel.fetchval(
                "INSERT INTO telemetry_events "
                "(session_id, seq, idempotency_key, type, payload, occurred_at) "
                "VALUES ($1, $2, $3, 'tool_call', $5::jsonb, $4) "
                "RETURNING id::text",
                ids[session_key],
                seq,
                key,
                at,
                payload,
            )
            ids[key] = eid
            return eid

        await event("ev-a0", "Root-A", 0, T0 - timedelta(minutes=50))
        await event("ev-child", "child-a1", 0, T0 - timedelta(minutes=20))
        # A pasted credential in a linked session the owner and a project
        # viewer both read.
        await event(
            "ev-secret",
            "root-b",
            0,
            T0 - timedelta(hours=4, minutes=30),
            json.dumps({"command": f"export GITHUB_TOKEN={TOKEN} && make deploy"}),
        )
        # Each key-aware case twice on the linked root-b: inline, and padded
        # past the 64 KiB summary limit with incompressible data.
        for seq, (case, (payload, _secret)) in enumerate(KEY_AWARE_SECRETS.items(), start=10):
            await event(
                f"ev-small-{case}", "root-b", seq, T0 - timedelta(hours=4), json.dumps(payload)
            )
            padded = {**payload, "zpad": base64.b64encode(os.urandom(120_000)).decode()}
            big = await event(
                f"ev-big-{case}", "root-b", seq + 100, T0 - timedelta(hours=4), json.dumps(padded)
            )
            stored = await tel.fetchval(
                "SELECT pg_column_size(payload) FROM telemetry_events WHERE id = $1::uuid", big
            )
            assert stored > 65_536, stored  # really takes the oversized path
        for seq, (case, payload) in enumerate(sorted(CORPUS.items()), start=500):
            corpus_event = await event(
                f"ev-corpus-{case}", "root-b", seq, T0 - timedelta(hours=4), json.dumps(payload)
            )
            stored = await tel.fetchval(
                "SELECT pg_column_size(payload) FROM telemetry_events WHERE id = $1::uuid",
                corpus_event,
            )
            assert stored > 65_536, (case, stored)
        await tel.execute(
            "INSERT INTO telemetry_fact_events (session_id, user_id, occurred_at, event_type, "
            "provider, source_event_id, repo_name, input_tokens) VALUES "
            "($1, $3, $4, 'tool_call', 'claude', $2, 'neura', 100), "
            "($5, $3, $6, 'tool_call', 'claude', $7, 'neura', 40)",
            ids["Root-A"],
            ids["ev-a0"],
            USER,
            T0 - timedelta(minutes=50),
            ids["child-a1"],
            T0 - timedelta(minutes=20),
            ids["ev-child"],
        )
    finally:
        await tel.close()

    main = await asyncpg.connect(main_dsn)
    try:
        await main.execute(
            "INSERT INTO users (id, email, name, password_hash) VALUES "
            "($1, 'xdb@example.com', 'xdb', 'x'), ($2, 'xdb2@example.com', 'xdb2', 'x')",
            USER,
            OTHER,
        )
        await main.execute(
            "INSERT INTO projects (project_id, project_slug, linear_project_id, "
            "notion_root_page_id, name) VALUES ($1, 'xdb', 'lin-xdb', 'notion-xdb', 'XDB')",
            PROJECT,
        )
        await main.execute(
            "INSERT INTO browser_tests (id, name, target_url, instructions, created_by) "
            "VALUES ('bt-xdb', 't', 'https://e', 'do', $1)",
            USER,
        )
        for key, hours, status, project in (
            ("br-new", 0.5, "passed", None),
            ("br-mid", 2.5, "failed", PROJECT),
            ("br-old", 7.0, "passed", None),
        ):
            at = (T0 - timedelta(hours=hours)).replace(tzinfo=None)
            await main.execute(
                "INSERT INTO browser_test_runs (id, test_id, status, trigger, trigger_source, "
                "created_at, started_at, project_id) VALUES ($1, 'bt-xdb', $2, 'manual', "
                "'cli', $3, $3, $4)",
                key,
                status,
                at,
                project,
            )
            ids[key] = key
        # The project links root-b and Root-A's subagent (never a row), plus a
        # junk id; Root-A itself stays unlinked.
        for resource_id in (ids["root-b"], ids["child-a1"], "not-a-uuid"):
            await main.execute(
                "INSERT INTO database_resource_project_links "
                "(resource_family, resource_id, project_id, resolution_source) "
                "VALUES ('telemetry_session', $1, $2, 'test')",
                resource_id,
                PROJECT,
            )
        # A stale main-DB copy row (written before the NEURA-646 cutover). It must
        # never surface: the copies are not read any more.
        await main.execute(
            "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at) "
            "VALUES ($1, 'claude', 'STALE-main-copy', $2)",
            USER,
            T0 + timedelta(days=1),
        )
        await main.execute(
            "INSERT INTO project_integrations (id, project_id, integration_type, config) "
            "VALUES ('pi-xdb', $1, 'github', '{\"repo_full_name\": \"abhirupghosh/neura\"}')",
            PROJECT,
        )
    finally:
        await main.close()
    return ids


class _RawAdapter:
    """``DatabasePool``-shaped facade over one asyncpg connection (seeding only)."""

    dialect = "postgres"

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.pool = _OneConnPool(conn)

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        from neura.db.connection import translate_placeholders

        rows = await self._conn.fetch(translate_placeholders(query, len(args)), *args)
        return [dict(r) for r in rows]


class _OneConnPool:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        conn = self._conn

        class _Ctx:
            async def __aenter__(self) -> Any:
                return conn

            async def __aexit__(self, *exc: object) -> None:
                return None

        return _Ctx()


@pytest.fixture
async def repo(
    scratch_databases: tuple[str, str, dict[str, Any]],
) -> AsyncIterator[tuple[DatabaseViewRepository, dict[str, Any], DatabasePool]]:
    main_dsn, telemetry_dsn, ids = scratch_databases
    main_pool, telemetry_pool = _pool_for(main_dsn), _pool_for(telemetry_dsn)
    await main_pool.connect()
    await telemetry_pool.connect()
    try:
        yield DatabaseViewRepository(main_pool, telemetry_db=telemetry_pool), ids, main_pool
    finally:
        await main_pool.disconnect()
        await telemetry_pool.disconnect()


FAMILIES = ["telemetry_session", "browser_run"]
NEWEST_FIRST = [{"field": "started_or_created_at", "direction": "desc"}]


def _rids(result: dict[str, Any]) -> list[str]:
    return [row["resource_id"] for row in result["rows"]]


async def _walk(repo: DatabaseViewRepository, page: int, **kw: Any) -> list[str]:
    seen: list[str] = []
    cursor = None
    for _ in range(50):
        result = await repo.list_execution_rows(limit=page, cursor=cursor, **kw)
        seen.extend(_rids(result))
        cursor = result["next_cursor"]
        if cursor is None:
            return seen
    raise AssertionError("cursor walk did not terminate")


# --------------------------------------------------------------------------
# Merge order, cursors, roots only
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_default_view_merges_both_databases_newest_first(repo) -> None:
    repo, ids, _ = repo
    result = await repo.list_execution_rows(
        user_id=USER, resource_families=FAMILIES, sorts=NEWEST_FIRST, limit=100
    )

    # started_or_created_at: br-new -0.5h, Root-A -1h, br-mid -2.5h, root-c -3h,
    # root-b -5h, br-old -7h. Agent runs, orphans, memory: rows, another user's
    # session and the stale main-DB copy are not rows.
    assert _rids(result) == [
        "br-new",
        ids["Root-A"],
        "br-mid",
        ids["root-c"],
        ids["root-b"],
        "br-old",
    ]
    assert result["total"] == 6
    assert result["next_cursor"] is None
    by_id = {row["resource_id"]: row["values"] for row in result["rows"]}
    assert by_id[ids["Root-A"]]["child_runs"] == 1
    assert by_id[ids["root-c"]]["child_runs"] == 0
    assert by_id[ids["Root-A"]]["lineage"] == "root"
    assert "child_runs" not in by_id["br-new"]
    assert {b["value"]: b["count"] for b in result["facets"]["lineage"]} == {
        "root": 3,
        "orphan": 2,
    }


@pytest.mark.parametrize("page", [1, 2, 4])
@pytest.mark.parametrize(
    "sorts",
    [
        NEWEST_FIRST,
        [{"field": "name_or_id", "direction": "asc"}],
        [{"field": "tool_or_runtime", "direction": "desc"}],
        [{"field": "finished_or_last_event_at", "direction": "asc"}],
        [
            {"field": "finished_or_last_event_at", "direction": "desc"},
            {"field": "status", "direction": "asc"},
        ],
        [],
    ],
)
@pytest.mark.asyncio
async def test_cursor_walk_equals_the_one_shot_order(repo, page, sorts) -> None:
    repo, _, _ = repo
    kw = {"user_id": USER, "resource_families": FAMILIES, "sorts": sorts}

    one_shot = _rids(await repo.list_execution_rows(limit=100, **kw))
    walked = await _walk(repo, page, **kw)

    assert walked == one_shot
    assert len(set(walked)) == len(walked) == 6


@pytest.mark.asyncio
async def test_text_sort_is_code_point_order_across_databases(repo) -> None:
    repo, ids, _ = repo
    result = await repo.list_execution_rows(
        user_id=USER,
        resource_families=FAMILIES,
        sorts=[{"field": "name_or_id", "direction": "asc"}],
        limit=100,
    )

    names = [row["values"]["name_or_id"] for row in result["rows"]]
    # Upper case sorts before lower case under "C", identically on both DBs
    # and in the Python merge.
    assert names == sorted(names)
    assert names[0] == "Root-A"


@pytest.mark.asyncio
async def test_lineage_filter_lists_orphans_with_their_reason(repo) -> None:
    repo, ids, _ = repo
    result = await repo.list_execution_rows(
        user_id=USER,
        resource_families=FAMILIES,
        filters={"field": "lineage", "op": "eq", "value": "orphan"},
        sorts=NEWEST_FIRST,
        limit=100,
    )

    assert _rids(result) == [ids["orphan-sub"], ids["exec-run"]]
    reasons = [row["values"]["orphan_reason"] for row in result["rows"]]
    assert reasons == ["parent_not_captured", "automated"]

    # The narrowed fragment (pinned lineage) gives exactly what the unnarrowed
    # one gives under the same predicate.
    unnarrowed = await repo.list_execution_rows(
        user_id=USER,
        resource_families=FAMILIES,
        filters={
            "or": [
                {"field": "lineage", "op": "eq", "value": "orphan"},
                {"field": "lineage", "op": "eq", "value": "orphan"},
            ]
        },
        sorts=NEWEST_FIRST,
        limit=100,
    )
    assert _rids(unnarrowed) == _rids(result)
    both = await repo.list_execution_rows(
        user_id=USER,
        resource_families=["telemetry_session"],
        filters={"field": "lineage", "op": "in", "value": ["root", "orphan"]},
        limit=100,
    )
    assert both["total"] == 5


@pytest.mark.asyncio
async def test_filters_groups_and_facets_span_both_databases(repo) -> None:
    repo, ids, _ = repo
    result = await repo.list_execution_rows(
        user_id=USER,
        resource_families=FAMILIES,
        filters={"field": "tool_or_runtime", "op": "in", "value": ["browser", "codex"]},
        grouping={"field": "tool_or_runtime"},
        sorts=NEWEST_FIRST,
        limit=2,
    )

    assert result["total"] == 4
    assert _rids(result) == ["br-new", "br-mid"]
    assert {g["value"]: g["count"] for g in result["groups"]} == {"browser": 3, "codex": 1}
    assert {b["value"]: b["count"] for b in result["facets"]["tool_or_runtime"]} == {
        "browser": 3,
        "codex": 1,
    }
    rest = await repo.list_execution_rows(
        user_id=USER,
        resource_families=FAMILIES,
        filters={"field": "tool_or_runtime", "op": "in", "value": ["browser", "codex"]},
        grouping={"field": "tool_or_runtime"},
        sorts=NEWEST_FIRST,
        limit=2,
        cursor=result["next_cursor"],
    )
    assert _rids(rest) == [ids["root-b"], "br-old"]
    assert rest["next_cursor"] is None


# --------------------------------------------------------------------------
# Events and facts
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_child_events_are_attributed_to_the_root_and_facts_keep_all_work(repo) -> None:
    repo, ids, _ = repo
    # Older than the default window: nothing without a date bound, and a notice.
    windowed = await repo.list_execution_rows(
        user_id=USER, resource_families=["telemetry_event", "telemetry_fact"], limit=100
    )
    assert windowed["rows"] == [] and windowed["notices"]

    events = await repo.list_execution_rows(
        user_id=USER, resource_families=["telemetry_event"], filters=SINCE_APRIL, limit=100
    )
    session_of = {row["resource_id"]: row["values"]["session_id"] for row in events["rows"]}
    assert session_of[ids["ev-a0"]] == session_of[ids["ev-child"]] == ids["Root-A"]
    assert session_of[ids["ev-secret"]] == ids["root-b"]
    # An upper bound alone: the default window ends there and the notice says so.
    before = await repo.list_execution_rows(
        user_id=USER,
        resource_families=["telemetry_event"],
        filters={"field": "occurred_at", "op": "before", "value": "2026-05-02T00:00:00Z"},
        limit=100,
    )
    assert ids["ev-a0"] in _rids(before)
    assert any("ending 2026-05-02 00:00 UTC" in notice for notice in before["notices"])
    pinned = await repo.list_execution_rows(
        user_id=USER,
        resource_families=["telemetry_event", "telemetry_fact"],
        filters={"field": "session_id", "op": "eq", "value": ids["Root-A"]},
        limit=100,
    )
    assert {row["resource_id"] for row in pinned["rows"]} == {ids["ev-a0"], ids["ev-child"]}

    facts = await repo.list_execution_rows(
        user_id=USER,
        resource_families=["telemetry_fact"],
        filters={"field": "bucket", "op": "on_or_after", "value": "2026-04-01T00:00:00Z"},
        limit=100,
    )
    tokens = {
        row["values"]["metric"]: row["values"]["value"]
        for row in facts["rows"]
        if row["values"]["metric"] == "input_tokens"
    }
    assert tokens == {"input_tokens": 140}


# --------------------------------------------------------------------------
# Project scoping and evidence
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_project_view_reads_linked_roots_only(repo) -> None:
    repo, ids, _ = repo
    result = await repo.list_execution_rows(
        user_id=OTHER,  # any project viewer; telemetry rows are not owner-scoped here
        project_id=PROJECT,
        resource_families=FAMILIES,
        sorts=NEWEST_FIRST,
        limit=100,
    )

    # br-mid is the project's browser run; root-b is linked; Root-A is not
    # linked itself but its subagent child-a1 is, so the project admits the
    # family through its root (child-a1 stays on Root-A's page).
    assert _rids(result) == [ids["Root-A"], "br-mid", ids["root-b"]]
    assert all(row["project_id"] == PROJECT for row in result["rows"])


@pytest.mark.asyncio
async def test_evidence_is_scoped_like_the_rows(repo) -> None:
    repo, ids, _ = repo
    mine = await repo.get_execution_row_evidence(
        user_id=USER, resource_family="telemetry_session", resource_id=ids["Root-A"]
    )
    assert mine is not None
    assert [event["id"] for event in mine["events"]] == [ids["ev-a0"]]
    assert mine["child_runs"] == 1 and mine["lineage"] == "root"

    assert (
        await repo.get_execution_row_evidence(
            user_id=OTHER, resource_family="telemetry_session", resource_id=ids["Root-A"]
        )
        is None
    )
    # Reached through its linked descendant, like its row.
    assert (
        await repo.get_execution_row_evidence(
            user_id=OTHER,
            resource_family="telemetry_session",
            resource_id=ids["Root-A"],
            project_id=PROJECT,
        )
        is not None
    )
    # root-c's family has no linked member.
    assert (
        await repo.get_execution_row_evidence(
            user_id=OTHER,
            resource_family="telemetry_session",
            resource_id=ids["root-c"],
            project_id=PROJECT,
        )
        is None
    )
    linked = await repo.get_execution_row_evidence(
        user_id=OTHER,
        resource_family="telemetry_session",
        resource_id=ids["root-b"],
        project_id=PROJECT,
    )
    assert linked is not None and linked["row"]["external_session_id"] == "root-b"

    child_event = await repo.get_execution_row_evidence(
        user_id=USER, resource_family="telemetry_event", resource_id=ids["ev-child"]
    )
    assert child_event is not None and child_event["root_session_id"] == ids["Root-A"]
    # The child's event is visible to the project (its session is linked)...
    assert (
        await repo.get_execution_row_evidence(
            user_id=OTHER,
            resource_family="telemetry_event",
            resource_id=ids["ev-child"],
            project_id=PROJECT,
        )
        is not None
    )
    # ...and so is Root-A's: the family is admitted as a whole.
    assert (
        await repo.get_execution_row_evidence(
            user_id=OTHER,
            resource_family="telemetry_event",
            resource_id=ids["ev-a0"],
            project_id=PROJECT,
        )
        is not None
    )


@pytest.mark.asyncio
async def test_annotations_attach_to_telemetry_rows_and_drive_the_python_path(repo) -> None:
    repo, ids, _ = repo
    field = await repo.create_annotation_field(
        scope="personal",
        owner_user_id=USER,
        resource_family="telemetry_session",
        slug=f"note_{uuid.uuid4().hex[:6]}",
        label="Note",
        value_type="text",
        created_by_user_id=USER,
    )
    await repo.upsert_annotation_value(
        field_id=str(field["id"]),
        resource_family="telemetry_session",
        resource_id=ids["root-c"],
        value="keep",
        updated_by_user_id=USER,
    )
    slug = f"annotation:{field['id']}"

    sql_path = await repo.list_execution_rows(
        user_id=USER, resource_families=FAMILIES, sorts=NEWEST_FIRST, limit=100
    )
    by_id = {row["resource_id"]: row for row in sql_path["rows"]}
    assert by_id[ids["root-c"]]["values"][slug] == "keep"

    python_path = await repo.list_execution_rows(
        user_id=USER,
        resource_families=FAMILIES,
        filters={"field": slug, "op": "eq", "value": "keep"},
        limit=100,
    )
    assert _rids(python_path) == [ids["root-c"]]
    assert python_path["rows"][0]["values"]["child_runs"] == 0


# --------------------------------------------------------------------------
# Stale copies, missing pool, link materialization
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_without_the_telemetry_pool_the_stale_copy_is_still_not_read(repo) -> None:
    _, _, main_pool = repo
    main_only = DatabaseViewRepository(main_pool)
    result = await main_only.list_execution_rows(
        user_id=USER, resource_families=FAMILIES, sorts=NEWEST_FIRST, limit=100
    )
    assert _rids(result) == ["br-new", "br-mid", "br-old"]


@pytest.mark.asyncio
async def test_link_materialization_reads_telemetry_and_writes_main(repo) -> None:
    repo, ids, main_pool = repo
    rows = await repo.materialize_telemetry_session_project_links(
        session_ids=[ids["Root-A"], ids["root-b"], ids["orch-sub"]]
    )

    # Root-A's repo is abhirupghosh/neura, bound to exactly one project; so is
    # orch-sub's, which links itself and its family root (orch, started
    # elsewhere): the root is the project's row, its own link survives a re-root.
    assert sorted((row["resource_id"], row["project_id"]) for row in rows) == sorted(
        [(ids["Root-A"], PROJECT), (ids["orch"], PROJECT), (ids["orch-sub"], PROJECT)]
    )
    again = await repo.materialize_telemetry_session_project_links(
        session_ids=[ids["Root-A"], ids["orch-sub"]]
    )
    assert again == []  # unchanged rows are not rewritten
    view = await repo.list_execution_rows(
        user_id=USER,
        project_id=PROJECT,
        resource_families=["telemetry_session"],
        limit=100,
    )
    assert ids["orch"] in _rids(view) and ids["orch-sub"] not in _rids(view)
    stored = await main_pool.execute(
        "SELECT resolution_source FROM database_resource_project_links "
        "WHERE resource_id = %s AND project_id = %s",
        (ids["Root-A"], PROJECT),
    )
    assert stored == [{"resolution_source": "code_telemetry_repo_match"}]
    await main_pool.execute(
        "DELETE FROM database_resource_project_links WHERE resource_id = ANY(%s::text[])",
        ([ids["Root-A"], ids["orch"], ids["orch-sub"]],),
    )


# --------------------------------------------------------------------------
# Redaction, timeouts, partial results, backfill
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_payloads_are_redacted_for_the_owner_and_a_project_viewer(repo) -> None:
    repo, ids, _ = repo
    for user_id, project_id in ((USER, None), (OTHER, PROJECT)):
        rows = await repo.list_execution_rows(
            user_id=user_id,
            project_id=project_id,
            resource_families=["telemetry_event"],
            filters=SINCE_APRIL,
            limit=100,
        )
        summary = {r["resource_id"]: r["values"]["payload_summary"] for r in rows["rows"]}[
            ids["ev-secret"]
        ]
        assert TOKEN not in summary and "REDACTED" in summary
        assert "make deploy" in summary

        event = await repo.get_execution_row_evidence(
            user_id=user_id,
            resource_family="telemetry_event",
            resource_id=ids["ev-secret"],
            project_id=project_id,
        )
        assert event is not None and TOKEN not in json.dumps(event, default=str)

        session = await repo.get_execution_row_evidence(
            user_id=user_id,
            resource_family="telemetry_session",
            resource_id=ids["root-b"],
            project_id=project_id,
            limit=200,
        )
        assert session is not None and session["events"]
        assert TOKEN not in json.dumps(session, default=str)


@pytest.mark.asyncio
async def test_a_view_past_the_statement_timeout_is_cancelled(repo, monkeypatch) -> None:
    import neura.db.repositories.database_views_telemetry as telemetry_module

    repo, _, _ = repo
    monkeypatch.setattr(telemetry_module, "VIEW_STATEMENT_TIMEOUT_MS", 1)
    with pytest.raises(telemetry_module.DatabaseViewTimeoutError):
        for _ in range(20):  # a 1 ms budget; the facet query alone outlasts it
            await repo.list_execution_rows(
                user_id=USER,
                resource_families=["telemetry_session", "telemetry_event"],
                filters=SINCE_APRIL,
                limit=100,
            )


@pytest.mark.asyncio
async def test_an_unreachable_telemetry_db_degrades_to_main_rows(repo) -> None:
    _, _, main_pool = repo
    down = _pool_for("postgresql://neura:x@127.0.0.1:9/nope")  # never connected
    degraded = DatabaseViewRepository(main_pool, telemetry_db=down)

    result = await degraded.list_execution_rows(
        user_id=USER, resource_families=FAMILIES, sorts=NEWEST_FIRST, limit=100
    )

    assert result["partial"] is True
    assert _rids(result) == ["br-new", "br-mid", "br-old"]
    assert any("unavailable" in notice for notice in result["notices"])
    # Evidence has no fallback: a clear "unavailable", not a 500.
    from neura.db.repositories.database_views_telemetry import DatabaseViewUnavailableError

    with pytest.raises(DatabaseViewUnavailableError):
        await degraded.get_execution_row_evidence(
            user_id=USER,
            resource_family="telemetry_session",
            resource_id="00000000-0000-4000-8000-000000000001",
        )


@pytest.mark.asyncio
async def test_backfill_links_every_family_root_once(repo) -> None:
    import importlib.util
    from pathlib import Path

    repo, ids, main_pool = repo
    script = Path(__file__).resolve().parents[1] / "scripts/backfill_database_view_project_links.py"
    spec = importlib.util.spec_from_file_location("backfill_dbv_links_it", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    dry = await module.backfill(repo, repo.telemetry_source, since=None, batch=3, dry_run=True)
    first = await module.backfill(repo, repo.telemetry_source, since=None, batch=3)
    second = await module.backfill(repo, repo.telemetry_source, since=None, batch=3)

    assert dry["sessions"] == first["sessions"] == second["sessions"] == 10
    assert dry["links_would_write"] == first["links_written"] == 3
    assert second["links_written"] == 0
    linked = await main_pool.execute(
        "SELECT resource_id FROM database_resource_project_links "
        "WHERE project_id = %s AND resolution_source = 'code_telemetry_repo_match'",
        (PROJECT,),
    )
    assert {row["resource_id"] for row in linked} == {ids["Root-A"], ids["orch"], ids["orch-sub"]}
    await main_pool.execute(
        "DELETE FROM database_resource_project_links WHERE resolution_source = %s",
        ("code_telemetry_repo_match",),
    )


@pytest.mark.parametrize("size", ["small", "big"])
@pytest.mark.parametrize("case", sorted(KEY_AWARE_SECRETS))
@pytest.mark.asyncio
async def test_key_aware_secrets_never_reach_a_viewer(repo, case: str, size: str) -> None:
    repo, ids, _ = repo
    secret = KEY_AWARE_SECRETS[case][1]
    event_id = ids[f"ev-{size}-{case}"]
    for user_id, project_id in ((USER, None), (OTHER, PROJECT)):
        rows = await repo.list_execution_rows(
            user_id=user_id,
            project_id=project_id,
            resource_families=["telemetry_event"],
            filters={
                "and": [SINCE_APRIL, {"field": "session_id", "op": "eq", "value": ids["root-b"]}]
            },
            limit=100,
        )
        summary = {r["resource_id"]: r["values"]["payload_summary"] for r in rows["rows"]}[event_id]
        assert summary and secret not in summary, (case, size, summary)
        if size == "big":
            # Summarised from the structural projection, not a text head.
            assert "characters>" in summary, summary
        event = await repo.get_execution_row_evidence(
            user_id=user_id,
            resource_family="telemetry_event",
            resource_id=event_id,
            project_id=project_id,
        )
        assert event is not None and secret not in json.dumps(event, default=str)
        assert "idempotency_key" not in event["row"]


@pytest.mark.parametrize("case", sorted(CORPUS))
@pytest.mark.asyncio
async def test_sql_projection_matches_its_twin_and_hides_every_secret(repo, case: str) -> None:
    from neura.db.repositories.database_views_telemetry import _PAYLOAD_PROJECTION_SQL

    repo, ids, _ = repo
    event_id = ids[f"ev-corpus-{case}"]
    rows = await repo.telemetry_source._execute(  # type: ignore[union-attr]
        f"SELECT {_PAYLOAD_PROJECTION_SQL} AS projection FROM telemetry_events e "
        "WHERE e.id = %s::uuid",
        (event_id,),
    )
    assert json.loads(rows[0]["projection"]) == project_like_sql(CORPUS[case])

    secrets = secrets_removed_by_full_redaction(CORPUS[case])
    assert secrets
    for user_id, project_id in ((USER, None), (OTHER, PROJECT)):
        result = await repo.list_execution_rows(
            user_id=user_id,
            project_id=project_id,
            resource_families=["telemetry_event"],
            filters={
                "and": [SINCE_APRIL, {"field": "session_id", "op": "eq", "value": ids["root-b"]}]
            },
            limit=200,
        )
        summary = {r["resource_id"]: r["values"]["payload_summary"] for r in result["rows"]}[
            event_id
        ]
        for secret in secrets:
            assert secret not in summary, (case, secret, summary)
