"""Live-DB tests for :class:`TokenWriter` (phase 9).

Tokens use ``(family, name)`` as their natural key and lack a ``status``
column, so the surface differs from blocks:

- ``create`` is idempotent on ``(family, name)`` — same value returns
  the existing row with ``conflict=False``; different value returns
  ``conflict=True`` so the router can emit 409.
- ``patch`` mutates ``value`` / ``description`` / ``usage_notes`` only.
- ``soft_deprecate`` is a plain DELETE (collapsed) with the original
  intent recorded in the revision audit row.
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from neura.design_system.inputs import TokenCreateInput, TokenPatchInput
from neura.design_system.writers import TokenWriter

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run token writer tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_token_writer_test")


_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)


@pytest.fixture(scope="function")
def schema_dsn(postgresql_db: Any) -> str:
    schema_sql = _SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with postgresql_db.cursor() as cur:
        cur.execute(schema_sql)
    postgresql_db.commit()
    info = postgresql_db.info
    return f"postgresql://{info.user}@{info.host}:{info.port}/{info.dbname}"


@pytest.fixture()
async def asyncpg_pool(schema_dsn: str) -> Any:
    pool = await asyncpg.create_pool(dsn=schema_dsn, min_size=1, max_size=2)
    try:
        yield pool
    finally:
        await pool.close()


def _decode_json(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


class TestTokenWriterCreate:
    async def test_first_create_returns_new_row(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            result = await TokenWriter(conn).create(
                TokenCreateInput(family="color", name="brand/500", value={"hex": "#4f46e5"}),
                created_by="a@b",
            )
        assert result["created"] is True
        assert result["conflict"] is False
        assert _decode_json(result["row"]["value"]) == {"hex": "#4f46e5"}

    async def test_idempotent_same_values_returns_existing(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        payload = TokenCreateInput(family="color", name="brand/500", value={"hex": "#4f46e5"})
        async with asyncpg_pool.acquire() as conn:
            first = await TokenWriter(conn).create(payload, created_by="a@b")
            second = await TokenWriter(conn).create(payload, created_by="a@b")
        assert first["created"] is True
        assert second["created"] is False
        assert second["conflict"] is False
        assert first["row"]["id"] == second["row"]["id"]

    async def test_idempotent_mismatched_value_signals_conflict(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            await TokenWriter(conn).create(
                TokenCreateInput(family="color", name="brand/500", value={"hex": "#4f46e5"}),
                created_by="a@b",
            )
            result = await TokenWriter(conn).create(
                TokenCreateInput(family="color", name="brand/500", value={"hex": "#000000"}),
                created_by="a@b",
            )
        assert result["created"] is False
        assert result["conflict"] is True


class TestTokenWriterPatch:
    async def test_patch_value_only(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            created = await TokenWriter(conn).create(
                TokenCreateInput(
                    family="color",
                    name="brand/500",
                    value={"hex": "#4f46e5"},
                    description="Original",
                ),
                created_by="a@b",
            )
            token_id = uuid.UUID(str(created["row"]["id"]))
            row = await TokenWriter(conn).patch(
                token_id,
                TokenPatchInput(value={"hex": "#000000"}),
                updated_by="b@c",
            )
        assert _decode_json(row["value"]) == {"hex": "#000000"}
        # Description untouched.
        assert row["description"] == "Original"

    async def test_patch_usage_notes(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            created = await TokenWriter(conn).create(
                TokenCreateInput(family="spacing", name="md", value={"px": 16}),
                created_by="a@b",
            )
            token_id = uuid.UUID(str(created["row"]["id"]))
            row = await TokenWriter(conn).patch(
                token_id,
                TokenPatchInput(usage_notes="Reserve for grid gutters."),
                updated_by="b@c",
            )
        assert row["usage_notes"] == "Reserve for grid gutters."

    async def test_patch_unknown_id_raises(self, asyncpg_pool: asyncpg.Pool) -> None:
        from neura.design_system.writers import WriterError

        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await TokenWriter(conn).patch(
                    uuid.uuid4(),
                    TokenPatchInput(description="x"),
                    updated_by="a@b",
                )
        assert exc.value.code == "not_found"


class TestTokenWriterDelete:
    async def test_soft_deprecate_removes_row(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            created = await TokenWriter(conn).create(
                TokenCreateInput(family="color", name="brand/500", value={"hex": "#fff"}),
                created_by="a@b",
            )
            token_id = uuid.UUID(str(created["row"]["id"]))
            removed = await TokenWriter(conn).soft_deprecate(token_id, deleted_by="a@b")
            row = await conn.fetchrow("SELECT id FROM design_tokens WHERE id = $1", token_id)
        assert removed is True
        assert row is None

    async def test_soft_deprecate_unknown_returns_false(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            removed = await TokenWriter(conn).soft_deprecate(uuid.uuid4(), deleted_by="a@b")
        assert removed is False
