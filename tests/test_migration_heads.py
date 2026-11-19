"""Main-DB graph and optional localhost-only migration roundtrips.

Set NEURA_DB_INTEGRATION=1 and NEURA_DB_INTEGRATION_DSN to a local Postgres
admin DSN. Each integration case creates and drops its own scratch database.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import asyncpg
import pytest
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]


def test_main_database_has_one_migration_head() -> None:
    scripts = ScriptDirectory(str(ROOT / "src/neura/db/migrations"))
    heads = scripts.get_heads()
    assert heads == ["096_review_launcher_presence"], heads
    head = scripts.get_revision("096_review_launcher_presence")
    assert head is not None
    assert head.down_revision == "095_lead_research"


def test_sessions_and_deployment_plane_heads_are_merged() -> None:
    scripts = ScriptDirectory(str(ROOT / "src/neura/db/migrations"))
    merge = scripts.get_revision("082_merge_sessions_plane")
    assert merge is not None
    assert set(merge.down_revision) == {"080_native_sessions", "081_deployment_provenance"}


@pytest.fixture
def scratch_database() -> Iterator[str]:
    admin_dsn = os.environ.get("NEURA_DB_INTEGRATION_DSN", "")
    if not admin_dsn:
        pytest.fail("Set NEURA_DB_INTEGRATION_DSN to a local Postgres admin DSN")
    admin_dsn = admin_dsn.replace("postgresql+asyncpg://", "postgresql://", 1)
    parts = urlsplit(admin_dsn)
    if (
        parts.scheme != "postgresql"
        or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parts.query
        or parts.fragment
    ):
        pytest.fail("Migration tests require a local Postgres DSN without query overrides")
    database = "neura_migrations_it_" + uuid4().hex[:12]
    scratch_dsn = urlunsplit(parts._replace(path="/" + database))

    async def execute(sql: str) -> None:
        connection = await asyncpg.connect(admin_dsn, timeout=5)
        try:
            await connection.execute(sql)
        finally:
            await connection.close()

    asyncio.run(execute(f'CREATE DATABASE "{database}"'))
    try:
        yield scratch_dsn
    finally:
        asyncio.run(execute(f'DROP DATABASE "{database}" WITH (FORCE)'))


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://db.example.invalid/neura",
        "postgresql://localhost/neura?host=db.example.invalid",
        "postgresql://localhost/neura?database=existing",
        "postgresql://localhost/neura?host=db.example.invalid&database=existing",
    ],
)
def test_scratch_database_rejects_routing_overrides_before_io(
    monkeypatch: pytest.MonkeyPatch, dsn: str
) -> None:
    monkeypatch.setenv("NEURA_DB_INTEGRATION_DSN", dsn)

    async def unexpected_connection(*args: object, **kwargs: object) -> None:
        raise AssertionError("DSN validation must happen before connecting")

    monkeypatch.setattr(asyncpg, "connect", unexpected_connection)
    with pytest.raises(pytest.fail.Exception, match="local Postgres DSN"):
        next(scratch_database.__wrapped__())


def _migrate(dsn: str, operation: str, revision: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "src/neura/db/migrations/alembic.ini",
            operation,
            revision,
        ],
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": dsn, "GITHUB_WEBHOOK_SECRET": "ci-test-secret"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(
    os.environ.get("NEURA_DB_INTEGRATION") != "1",
    reason="Set NEURA_DB_INTEGRATION=1 for localhost-only migration roundtrips",
)
@pytest.mark.parametrize(
    "start",
    ["base", "079_comment_objective_v2", "080_native_sessions", "081_deployment_provenance"],
)
def test_upgrade_head_from_empty_database_or_either_branch(
    scratch_database: str, start: str
) -> None:
    if start != "base":
        _migrate(scratch_database, "upgrade", start)
    _migrate(scratch_database, "upgrade", "head")

    async def verify(revision: str, *, present: bool = True) -> None:
        connection = await asyncpg.connect(scratch_database, timeout=5)
        try:
            heads = [
                row["version_num"]
                for row in await connection.fetch("SELECT version_num FROM alembic_version")
            ]
            assert heads == [revision]
            for table in (
                "employee_session_snapshots",
                "employee_session_audit",
                "deployment_plane_configs",
                "deployment_plane_releases",
                "deployment_plane_targets",
                "deployment_plane_observations",
                "deployment_plane_registrations",
                "deployment_plane_assessments",
            ):
                exists = await connection.fetchval("SELECT to_regclass($1)", table) is not None
                assert exists is present, table
        finally:
            await connection.close()

    head = ScriptDirectory(str(ROOT / "src/neura/db/migrations")).get_current_head()
    assert head is not None
    asyncio.run(verify(head))
    _migrate(scratch_database, "upgrade", "head")
    _migrate(scratch_database, "downgrade", "079_comment_objective_v2")
    asyncio.run(verify("079_comment_objective_v2", present=False))
    _migrate(scratch_database, "upgrade", "head")
    asyncio.run(verify(head))
