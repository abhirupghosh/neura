"""Real-Postgres integration tests for the database-view SQL engine.

These tests execute the compiled SQL path of ``DatabaseViewRepository`` against
a throwaway scratch database, proving the casts (``::numeric`` / ``::timestamptz``
/ ``::boolean``), the ``= ANY(%s::...[])`` array binding through the
``%s`` -> asyncpg ``$N`` translation, the ``LATERAL jsonb_each_text`` facet
query, and the ``telemetry_fact`` nested ``WITH scoped`` CTE all actually run --
none of which the in-memory unit-test fake can verify.

Gating (so CI without Postgres never breaks):

- The whole module is skipped unless ``NEURA_DB_INTEGRATION=1``.
- ``NEURA_DB_INTEGRATION_DSN`` (or ``DATABASE_URL``) supplies the admin DSN;
  it defaults to the localhost:5433 dev DSN. The module also skips if that DSN
  is unreachable.

The admin DSN's database is never mutated: a uniquely-named scratch database is
created, migrated with ``alembic upgrade head``, seeded, and dropped in a
fixture teardown.

Run locally:
    NEURA_DB_INTEGRATION=1 \
    NEURA_DB_INTEGRATION_DSN=postgresql://neura:neura-dev@localhost:5433/neura \
    uv run pytest tests/test_database_view_repository_integration.py -q
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlsplit, urlunsplit

import pytest

asyncpg = pytest.importorskip("asyncpg")

from neura.db.connection import DatabasePool  # noqa: E402
from neura.db.repositories.database_views import DatabaseViewRepository  # noqa: E402

pytestmark = pytest.mark.skipif(
    os.environ.get("NEURA_DB_INTEGRATION") != "1",
    reason="set NEURA_DB_INTEGRATION=1 to run real-Postgres integration tests",
)

_DEFAULT_ADMIN_DSN = "postgresql://neura:neura-dev@localhost:5433/neura"


def _admin_dsn() -> str:
    return (
        os.environ.get("NEURA_DB_INTEGRATION_DSN")
        or os.environ.get("DATABASE_URL")
        or _DEFAULT_ADMIN_DSN
    ).replace("postgresql+asyncpg://", "postgresql://")


def _swap_database(dsn: str, database: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit(parts._replace(path=f"/{database}"))


async def _reachable(dsn: str) -> bool:
    try:
        conn = await asyncpg.connect(dsn, timeout=5)
    except Exception:
        return False
    await conn.close()
    return True


@pytest.fixture(scope="module")
def scratch_database() -> Iterator[tuple[str, dict[str, object]]]:
    """Create + migrate + seed a throwaway database; drop it on teardown.

    Yields ``(scratch_dsn, seed_ids)``. Skips the module if the admin DSN is
    unreachable. All async work here runs through ``asyncio.run`` on a private,
    short-lived loop (and its connections are closed before returning), so it
    never collides with the per-test event loop that pytest-asyncio owns.
    """
    import asyncio

    admin = _admin_dsn()
    if not asyncio.run(_reachable(admin)):
        pytest.skip(f"admin Postgres DSN not reachable: {admin}")

    scratch_name = f"neura_dbviews_it_{uuid.uuid4().hex[:12]}"
    scratch_dsn = _swap_database(admin, scratch_name)

    async def _create() -> None:
        conn = await asyncpg.connect(admin)
        try:
            # CREATE DATABASE cannot run inside a transaction block.
            await conn.execute(f'CREATE DATABASE "{scratch_name}"')
        finally:
            await conn.close()

    async def _drop() -> None:
        conn = await asyncpg.connect(admin)
        try:
            # Terminate stragglers so DROP DATABASE does not block.
            await conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = $1 AND pid <> pg_backend_pid()",
                scratch_name,
            )
            await conn.execute(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        finally:
            await conn.close()

    asyncio.run(_create())
    try:
        _run_alembic_upgrade(scratch_dsn)
        ids = asyncio.run(_seed_via_connection(scratch_dsn))
        yield scratch_dsn, ids
    finally:
        asyncio.run(_drop())


def _run_alembic_upgrade(dsn: str) -> None:
    """Run ``alembic upgrade head`` against *dsn* via the repo's alembic.ini."""
    env = dict(os.environ)
    # The migration env reads DATABASE_URL; normalize to a bare postgres scheme
    # (env.py rewrites it to postgresql+asyncpg internally).
    env["DATABASE_URL"] = dsn
    env.pop("POSTGRES_HOST", None)  # force DATABASE_URL to win
    result = subprocess.run(
        [
            "alembic",
            "-c",
            "src/neura/db/migrations/alembic.ini",
            "upgrade",
            "head",
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"alembic upgrade head failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )


@pytest.fixture
async def seeded_pool(
    scratch_database: tuple[str, dict[str, object]],
) -> AsyncIterator[tuple[DatabasePool, dict[str, object]]]:
    """Per-test DatabasePool on the test's own event loop.

    The pool is connected and disconnected inside each test's pytest-asyncio
    event loop (not the module-scoped ``asyncio.run`` loop used for setup), so
    asyncpg connections stay bound to a live loop. The scratch DB is already
    seeded read-only, so concurrent tests safely share the same rows.
    """
    scratch_dsn, ids = scratch_database
    parts = urlsplit(scratch_dsn)
    pool = DatabasePool(
        host=parts.hostname or "localhost",
        port=parts.port or 5432,
        user=parts.username or "neura",
        password=parts.password or "",
        db=parts.path.lstrip("/"),
    )
    await pool.connect()
    try:
        yield pool, ids
    finally:
        await pool.disconnect()


async def _seed_via_connection(scratch_dsn: str) -> dict[str, object]:
    """Seed users/projects + rows across code/telemetry/browser families.

    Returns the generated ids needed for assertions. The first three code
    sessions are linked to the project via ``database_resource_project_links``;
    ``cs_unlinked`` (owned by another user) is left unlinked and must never
    appear in project-shared queries. Telemetry + browser rows are personal
    scope for the multi-family UNION assertions.
    """
    conn = await asyncpg.connect(scratch_dsn)
    try:
        user_id = "u-itest"
        other_user = "u-other"
        project_id = "p-itest"

        await conn.execute(
            "INSERT INTO users (id, email, name, password_hash) VALUES "
            "($1,$2,$3,'x'), ($4,$5,$6,'x')",
            user_id,
            "itest@example.com",
            "itest",
            other_user,
            "other@example.com",
            "other",
        )
        await conn.execute(
            "INSERT INTO projects (project_id, project_slug, linear_project_id, "
            "notion_root_page_id, name) VALUES ($1,$2,$3,$4,$5)",
            project_id,
            "itest-proj",
            "lin-itest",
            "notion-itest",
            "ITest Project",
        )

        # --- code sessions (personal owner = user_id) ---
        # cs_linked: failed/codex/cost=5.0, linked to the project.
        cs_linked = await conn.fetchval(
            "INSERT INTO code_sessions "
            "(actor_user_id, trigger_source, repo_full_name, runtime, status, "
            " branch, cost_usd, pr_url, error, created_at, started_at, finished_at) "
            "VALUES ($1,'manual','o/repo-a','codex','failed','main',5.0,"
            " 'https://x/pr/1', '{\"msg\":\"boom\"}'::jsonb, "
            " '2026-05-01T10:00:00Z','2026-05-01T10:00:00Z','2026-05-01T10:05:00Z') "
            "RETURNING id::text",
            user_id,
        )
        # cs_done: pushed/claude/cost=1.0, also linked; error empty.
        # ('done' is not a valid code_sessions.status -- the real DB CHECK
        #  surfaced this; allowed set is pending/dispatched/running/pushed/
        #  in_review/failed/released.)
        cs_done = await conn.fetchval(
            "INSERT INTO code_sessions "
            "(actor_user_id, trigger_source, repo_full_name, runtime, status, "
            " branch, cost_usd, created_at, started_at, finished_at) "
            "VALUES ($1,'manual','o/repo-b','claude','pushed','feature/x',1.0,"
            " '2026-05-02T10:00:00Z','2026-05-02T10:00:00Z','2026-05-02T10:01:00Z') "
            "RETURNING id::text",
            user_id,
        )
        # cs_running: running/codex/cost NULL, no started_at -> NULL sort key.
        cs_running = await conn.fetchval(
            "INSERT INTO code_sessions "
            "(actor_user_id, trigger_source, repo_full_name, runtime, status, "
            " branch, created_at) "
            "VALUES ($1,'manual','o/repo-c','codex','running','dev',"
            " '2026-05-03T10:00:00Z') "
            "RETURNING id::text",
            user_id,
        )
        # cs_unlinked: belongs to the other user AND has no project link.
        cs_unlinked = await conn.fetchval(
            "INSERT INTO code_sessions "
            "(actor_user_id, trigger_source, repo_full_name, runtime, status, created_at) "
            "VALUES ($1,'manual','o/repo-z','codex','failed','2026-05-04T10:00:00Z') "
            "RETURNING id::text",
            other_user,
        )

        # Link the first three code sessions to the project (cs_unlinked stays out).
        for rid in (cs_linked, cs_done, cs_running):
            await conn.execute(
                "INSERT INTO database_resource_project_links "
                "(resource_family, resource_id, project_id, resolution_source) "
                "VALUES ('code_session',$1,$2,'manual_test')",
                rid,
                project_id,
            )

        # --- telemetry sessions (personal scope = user_id) ---
        ts1 = await conn.fetchval(
            "INSERT INTO telemetry_sessions "
            "(user_id, tool, external_session_id, repo_owner, repo_name, branch, "
            " base_commit, started_at, last_event_at, created_at) "
            "VALUES ($1,'codex','ext-1','o','repo-a','main','abc',"
            " '2026-05-01T09:00:00Z','2026-05-01T09:30:00Z','2026-05-01T09:00:00Z') "
            "RETURNING id::text",
            user_id,
        )

        # --- browser runs (personal scope: created_by = user_id via browser_tests) ---
        test_id = str(uuid.uuid4())
        await conn.execute(
            "INSERT INTO browser_tests (id, name, target_url, instructions, created_by) "
            "VALUES ($1,'t','https://e','do',$2)",
            test_id,
            user_id,
        )
        br1 = await conn.fetchval(
            "INSERT INTO browser_test_runs "
            "(id, test_id, status, trigger, trigger_source, duration_ms, "
            " created_at, started_at, completed_at) "
            "VALUES ($1,$2,'passed','manual','cli',1200,"
            " '2026-05-01 08:00:00','2026-05-01 08:00:00','2026-05-01 08:01:00') "
            "RETURNING id::text",
            str(uuid.uuid4()),
            test_id,
        )

        # --- telemetry_fact_events ---
        # This table normally lives in the separate telemetry/Timescale DB
        # (created by the alembic_telemetry tree), so it is NOT in the main-app
        # scratch schema. We create a minimal column-compatible table here so
        # the telemetry_fact family's nested ``WITH scoped`` CTE genuinely
        # executes against real rows. (The real DB surfacing the missing table
        # is itself a useful signal -- documented in the test report.)
        await conn.execute(
            "CREATE TABLE telemetry_fact_events ("
            " event_id uuid DEFAULT gen_random_uuid(),"
            " session_id uuid,"
            " user_id varchar(36),"
            " repo_name text,"
            " occurred_at timestamptz NOT NULL,"
            " input_tokens integer,"
            " output_tokens integer,"
            " cache_read_tokens integer,"
            " cache_create_tokens integer,"
            " tool_name_canonical text,"
            " error_type text,"
            " skill_name text"
            ")"
        )
        await conn.execute(
            "INSERT INTO telemetry_fact_events "
            "(session_id, user_id, repo_name, occurred_at, input_tokens, output_tokens) "
            "VALUES ($1,$2,'repo-a','2026-05-01T10:15:00Z',100,40),"
            "       ($1,$2,'repo-a','2026-05-01T10:45:00Z',60,20)",
            ts1,
            user_id,
        )

        return {
            "user_id": user_id,
            "other_user": other_user,
            "project_id": project_id,
            "cs_linked": cs_linked,
            "cs_done": cs_done,
            "cs_running": cs_running,
            "cs_unlinked": cs_unlinked,
            "ts1": ts1,
            "br1": br1,
        }
    finally:
        await conn.close()


def _repo(seeded_pool: tuple[DatabasePool, dict[str, object]]) -> DatabaseViewRepository:
    pool, _ = seeded_pool
    return DatabaseViewRepository(pool)


# --------------------------------------------------------------------------
# Filters
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_eq_filter_on_status(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={"field": "status", "op": "eq", "value": "failed"},
        limit=100,
    )
    rids = {row["resource_id"] for row in result["rows"]}
    # Personal scope = actor_user_id, so only this user's sessions.
    assert rids == {ids["cs_linked"]}
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_contains_filter_on_text_branch(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={"field": "branch", "op": "contains", "value": "FEAT"},
        limit=100,
    )
    assert {row["resource_id"] for row in result["rows"]} == {ids["cs_done"]}
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_in_filter_on_enum_runtime_array_binding(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={"field": "runtime", "op": "in", "value": ["claude"]},
        limit=100,
    )
    assert {row["resource_id"] for row in result["rows"]} == {ids["cs_done"]}
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_is_empty_filter_on_error_json(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={"field": "error", "op": "is_empty"},
        limit=100,
    )
    # cs_linked has a non-empty error; cs_done + cs_running have NULL error.
    assert {row["resource_id"] for row in result["rows"]} == {
        ids["cs_done"],
        ids["cs_running"],
    }
    assert result["total"] == 2


@pytest.mark.asyncio
async def test_datetime_after_filter_casts_timestamptz(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={
            "field": "started_at",
            "op": "after",
            "value": "2026-05-01T12:00:00Z",
        },
        limit=100,
    )
    # cs_linked started 05-01 10:00 (before); cs_done 05-02 (after);
    # cs_running has NULL started_at (excluded by NULL-guard).
    assert {row["resource_id"] for row in result["rows"]} == {ids["cs_done"]}
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_numeric_gt_filter_on_cost_casts_numeric(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={"field": "cost_usd", "op": "gt", "value": 2},
        limit=100,
    )
    # cs_linked cost=5.0 (>2); cs_done cost=1.0; cs_running cost NULL.
    assert {row["resource_id"] for row in result["rows"]} == {ids["cs_linked"]}
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_nested_and_or_tree(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        filters={
            "and": [
                {"field": "runtime", "op": "eq", "value": "codex"},
                {
                    "or": [
                        {"field": "status", "op": "eq", "value": "failed"},
                        {"field": "status", "op": "eq", "value": "running"},
                    ]
                },
            ]
        },
        limit=100,
    )
    # codex AND (failed OR running) -> cs_linked + cs_running (cs_done is claude).
    assert {row["resource_id"] for row in result["rows"]} == {
        ids["cs_linked"],
        ids["cs_running"],
    }
    assert result["total"] == 2


# --------------------------------------------------------------------------
# Sorting
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sort_started_at_desc_nulls_last(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        sorts=[{"field": "started_at", "direction": "desc"}],
        limit=100,
    )
    ordered = [row["resource_id"] for row in result["rows"]]
    # cs_done (05-02) before cs_linked (05-01); cs_running has NULL -> last.
    assert ordered == [ids["cs_done"], ids["cs_linked"], ids["cs_running"]]


# --------------------------------------------------------------------------
# Grouping
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_grouping_counts_over_full_filtered_set(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        grouping={"field": "status"},
        limit=1,  # page is tiny; groups must still cover the full set
    )
    groups = {g["value"]: g["count"] for g in result["groups"]}
    assert groups == {"failed": 1, "pushed": 1, "running": 1}
    assert result["total"] == 3
    assert len(result["rows"]) == 1  # paging applied to rows only


# --------------------------------------------------------------------------
# Facets
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_facets_for_status_enum(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["code_session"],
        limit=100,
    )
    status_facet = {b["value"]: b["count"] for b in result["facets"]["status"]}
    assert status_facet == {"failed": 1, "pushed": 1, "running": 1}
    runtime_facet = {b["value"]: b["count"] for b in result["facets"]["runtime"]}
    assert runtime_facet == {"codex": 2, "claude": 1}
    # Buckets carry value + label and are sorted by count desc.
    assert result["facets"]["runtime"][0] == {
        "value": "codex",
        "label": "codex",
        "count": 2,
    }
    # error (json) / pr_url (url) are non-faceted -> absent.
    assert "error" not in result["facets"]
    assert "pr_url" not in result["facets"]


# --------------------------------------------------------------------------
# Project scoping
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_project_scoped_query_excludes_unresolved_rows(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        project_id=str(ids["project_id"]),
        resource_families=["code_session"],
        limit=100,
    )
    rids = {row["resource_id"] for row in result["rows"]}
    # Only the three project-linked sessions; cs_unlinked must never appear.
    assert rids == {ids["cs_linked"], ids["cs_done"], ids["cs_running"]}
    assert ids["cs_unlinked"] not in rids
    assert result["total"] == 3
    assert all(row["project_id"] == ids["project_id"] for row in result["rows"])


@pytest.mark.asyncio
async def test_project_scoped_filter_combines_with_scope(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        project_id=str(ids["project_id"]),
        resource_families=["code_session"],
        filters={"field": "status", "op": "eq", "value": "failed"},
        limit=100,
    )
    # cs_linked is failed AND linked; cs_unlinked is failed but NOT linked.
    assert {row["resource_id"] for row in result["rows"]} == {ids["cs_linked"]}
    assert result["total"] == 1


# --------------------------------------------------------------------------
# Multi-family UNION
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multi_family_union_merges_telemetry_and_browser(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["telemetry_session", "browser_run"],
        sorts=[{"field": "resource", "direction": "asc"}],
        limit=100,
    )
    by_family = {row["resource_family"] for row in result["rows"]}
    assert by_family == {"telemetry_session", "browser_run"}
    assert result["total"] == 2
    rids = {(row["resource_family"], row["resource_id"]) for row in result["rows"]}
    assert ("telemetry_session", ids["ts1"]) in rids
    assert ("browser_run", ids["br1"]) in rids


@pytest.mark.asyncio
async def test_telemetry_fact_nested_cte_executes(seeded_pool) -> None:
    repo = _repo(seeded_pool)
    ids = seeded_pool[1]
    # Two events in the same hour/repo -> three non-zero hourly metric rows:
    # events=2, input_tokens=160, output_tokens=60 (cache/tool/skill = 0 are
    # filtered out by ``m.value <> 0``). Proves the nested ``WITH scoped`` CTE
    # + CROSS JOIN LATERAL (VALUES ...) executes and aggregates for real.
    result = await repo.list_execution_rows(
        user_id=str(ids["user_id"]),
        resource_families=["telemetry_fact"],
        grouping={"field": "metric"},
        limit=100,
    )
    by_metric = {row["values"]["metric"]: row["values"]["value"] for row in result["rows"]}
    assert by_metric == {"events": 2, "input_tokens": 160, "output_tokens": 60}
    assert result["total"] == 3
    groups = {g["value"]: g["count"] for g in result["groups"]}
    assert groups == {"events": 1, "input_tokens": 1, "output_tokens": 1}
    # metric is a telemetry_fact enum -> faceted.
    metric_facet = {b["value"]: b["count"] for b in result["facets"]["metric"]}
    assert metric_facet == {"events": 1, "input_tokens": 1, "output_tokens": 1}


# --------------------------------------------------------------------------
# Layout CHECK constraint (migration 056) — board must persist, not 500
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_board_layout_persists_on_create_update_override(seeded_pool) -> None:
    """Regression for the saved-view 500: ``ck_dsv_layout`` / ``ck_dsvo_layout``
    must allow ``'board'`` after migration 056. Before the fix, saving a
    Board-layout view raised ``asyncpg.CheckViolationError`` (unhandled -> 500),
    because Phase 3 widened the API enum to ``table|board`` without widening the
    DB CHECK constraints (which migration 055 pinned to ``'table'``).
    """
    repo = _repo(seeded_pool)
    uid = str(seeded_pool[1]["user_id"])

    created = await repo.create_saved_view(
        scope="personal",
        owner_user_id=uid,
        created_by_user_id=uid,
        name="layout-regression",
        resource_families=["code_session"],
        layout="table",
    )
    # PATCH a table view -> board (the exact frontend "Save" path that 500'd).
    updated = await repo.update_saved_view(
        created["id"],
        updated_by_user_id=uid,
        group_json={"field": "status"},
        layout="board",
    )
    assert updated is not None and updated["layout"] == "board"

    # A board view created directly also persists.
    board = await repo.create_saved_view(
        scope="personal",
        owner_user_id=uid,
        created_by_user_id=uid,
        name="board-direct",
        resource_families=["code_session"],
        group_json={"field": "status"},
        layout="board",
    )
    assert board["layout"] == "board"

    # The overrides table (ck_dsvo_layout) must accept board too.
    override = await repo.upsert_override(
        created["id"],
        uid,
        group_json={"field": "status"},
        layout="board",
    )
    assert override["layout"] == "board"
