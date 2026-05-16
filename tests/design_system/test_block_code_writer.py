"""Integration tests for ``BlockCodeWriter``.

Boots a real Postgres 16 via ``pytest-postgresql`` against the committed
schema fixture (which now includes the partial unique index from
migration 007). Verifies:

- First upsert creates v1 with ``is_current=True``.
- Second upsert flips v1's ``is_current`` to ``False`` and inserts v2
  pointing back at v1 via ``parent_id``.
- Round-tripping multiple languages keeps each language on its own
  versioning lane.
- The partial unique index is enforced — direct inserts that bypass
  the writer get rejected.

Skips when no local ``postgres`` binary is on PATH (CI installs it).
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from neura.design_system.inputs import BlockCodeWriteInput
from neura.design_system.writers import BlockCodeWriter

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run block_code writer tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_block_code_test")


_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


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


async def _seed_component(pool: asyncpg.Pool) -> uuid.UUID:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO components (
                slug, name, when_used, how_behaves, interactions, information
            ) VALUES (
                'btn', 'Button',
                'Test prose: when used here.',
                'Test prose: how it behaves visually.',
                'Test prose: keyboard ARIA and touch interactions.',
                'Test prose: data inputs and outputs.'
            )
            RETURNING id
            """
        )
    assert row is not None
    return row["id"]


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


class TestBlockCodeWriter:
    async def test_first_upsert_creates_v1(self, asyncpg_pool: asyncpg.Pool) -> None:
        target_id = await _seed_component(asyncpg_pool)
        async with asyncpg_pool.acquire() as conn:
            row = await BlockCodeWriter(conn).upsert(
                target_kind="component",
                target_id=target_id,
                language="react_tsx",
                source="export const Button = () => null;",
                status="draft",
                created_by="agent@abhirupghosh.com",
            )
        assert row["version"] == 1
        assert row["is_current"] is True
        assert row["parent_id"] is None
        assert row["status"] == "draft"
        assert row["created_by"] == "agent@abhirupghosh.com"

    async def test_second_upsert_flips_prior_and_chains_parent(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        target_id = await _seed_component(asyncpg_pool)
        async with asyncpg_pool.acquire() as conn:
            v1 = await BlockCodeWriter(conn).upsert(
                target_kind="component",
                target_id=target_id,
                language="react_tsx",
                source="v1",
                status="draft",
                created_by="a@b",
            )
            v2 = await BlockCodeWriter(conn).upsert(
                target_kind="component",
                target_id=target_id,
                language="react_tsx",
                source="v2",
                status="draft",
                created_by="a@b",
            )
            v1_after = await conn.fetchrow(
                "SELECT version, is_current FROM block_code WHERE id = $1",
                v1["id"],
            )
        assert v1["version"] == 1
        assert v2["version"] == 2
        assert v2["is_current"] is True
        assert v2["parent_id"] == v1["id"]
        assert v1_after is not None
        assert v1_after["is_current"] is False

    async def test_languages_have_independent_lanes(self, asyncpg_pool: asyncpg.Pool) -> None:
        target_id = await _seed_component(asyncpg_pool)
        async with asyncpg_pool.acquire() as conn:
            tsx = await BlockCodeWriter(conn).upsert(
                target_kind="component",
                target_id=target_id,
                language="react_tsx",
                source="tsx-v1",
                status="draft",
                created_by="a@b",
            )
            tw = await BlockCodeWriter(conn).upsert(
                target_kind="component",
                target_id=target_id,
                language="tailwind",
                source="tw-v1",
                status="draft",
                created_by="a@b",
            )
        # Each language starts at v1; neither flips the other off.
        assert tsx["version"] == 1
        assert tw["version"] == 1
        assert tsx["is_current"] is True
        assert tw["is_current"] is True

    async def test_partial_unique_index_blocks_parallel_currents(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """A direct INSERT that bypasses the writer must fail.

        The writer is the only safe path — if a programmatic caller
        tried to set ``is_current=true`` on two rows for the same
        (target, language), the partial unique index should reject the
        second one.
        """
        target_id = await _seed_component(asyncpg_pool)
        async with asyncpg_pool.acquire() as conn:
            await BlockCodeWriter(conn).upsert(
                target_kind="component",
                target_id=target_id,
                language="react_tsx",
                source="legit",
                status="draft",
                created_by="a@b",
            )
            with pytest.raises(asyncpg.exceptions.UniqueViolationError):
                await conn.execute(
                    """
                    INSERT INTO block_code (
                        target_kind, target_id, language, source,
                        version, is_current, status
                    ) VALUES (
                        'component'::block_kind, $1, 'react_tsx', 'evil',
                        99, TRUE, 'draft'::block_status
                    )
                    """,
                    target_id,
                )

    async def test_upsert_from_input_unpacks_payload(self, asyncpg_pool: asyncpg.Pool) -> None:
        target_id = await _seed_component(asyncpg_pool)
        payload = BlockCodeWriteInput(source="from-input", status="proposed")
        async with asyncpg_pool.acquire() as conn:
            row = await BlockCodeWriter(conn).upsert_from_input(
                target_kind="component",
                target_id=target_id,
                language="html",
                payload=payload,
                created_by="agent@abhirupghosh.com",
            )
        assert row["source"] == "from-input"
        assert row["status"] == "proposed"
        assert row["language"] == "html"

    async def test_invalid_language_rejected_by_check(self, asyncpg_pool: asyncpg.Pool) -> None:
        target_id = await _seed_component(asyncpg_pool)
        async with asyncpg_pool.acquire() as conn:
            from neura.design_system.writers import WriterError

            with pytest.raises(WriterError) as exc:
                await BlockCodeWriter(conn).upsert(
                    target_kind="component",
                    target_id=target_id,
                    language="rust",
                    source="fn main(){}",
                    status="draft",
                    created_by="a@b",
                )
        assert exc.value.category == "server"
        assert exc.value.code == "write_failed"
