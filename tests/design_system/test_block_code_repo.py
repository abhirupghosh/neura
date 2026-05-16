"""Unit tests for ``BlockCodeRepo``.

Mocks ``asyncpg`` at the connection boundary. Sibling integration
parity tests live in ``test_writers_schema_parity.py`` once Postgres
is available on PATH.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from neura.design_system.models import BlockCode
from neura.design_system.repositories import BlockCodeRepo


@pytest.fixture()
def conn() -> AsyncMock:
    mock = AsyncMock()
    mock.fetch = AsyncMock(return_value=[])
    mock.fetchrow = AsyncMock(return_value=None)
    return mock


def _block_code_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": uuid4(),
        "target_kind": "component",
        "target_id": uuid4(),
        "language": "react_tsx",
        "source": "export const Button = () => null;",
        "version": 1,
        "is_current": True,
        "status": "draft",
        "parent_id": None,
        "created_by": "agent@abhirupghosh.com",
        "created_at": datetime.now(UTC),
    }
    row.update(overrides)
    return row


@pytest.mark.asyncio
async def test_list_for_returns_empty_when_no_rows(conn: AsyncMock) -> None:
    conn.fetch.return_value = []
    rows = await BlockCodeRepo(conn).list_for("component", uuid4())
    assert rows == []
    args = conn.fetch.await_args
    assert "ORDER BY" in args.args[0]


@pytest.mark.asyncio
async def test_list_for_filters_by_language(conn: AsyncMock) -> None:
    target_id = uuid4()
    conn.fetch.return_value = [_block_code_row(target_id=target_id)]
    rows = await BlockCodeRepo(conn).list_for("component", target_id, language="react_tsx")
    assert len(rows) == 1
    assert isinstance(rows[0], BlockCode)
    sql, *params = conn.fetch.await_args.args
    assert "AND language = $3" in sql
    assert params == ["component", target_id, "react_tsx"]


@pytest.mark.asyncio
async def test_list_for_without_language(conn: AsyncMock) -> None:
    target_id = uuid4()
    conn.fetch.return_value = []
    await BlockCodeRepo(conn).list_for("section", target_id)
    sql, *params = conn.fetch.await_args.args
    assert "AND language" not in sql
    assert params == ["section", target_id]


@pytest.mark.asyncio
async def test_current_returns_none_on_miss(conn: AsyncMock) -> None:
    conn.fetchrow.return_value = None
    result = await BlockCodeRepo(conn).current("component", uuid4(), "react_tsx")
    assert result is None


@pytest.mark.asyncio
async def test_current_decodes_row(conn: AsyncMock) -> None:
    row = _block_code_row(version=3)
    conn.fetchrow.return_value = row
    result = await BlockCodeRepo(conn).current("component", row["target_id"], "react_tsx")
    assert result is not None
    assert result.version == 3
    assert result.is_current is True


@pytest.mark.asyncio
async def test_current_query_constrains_is_current(conn: AsyncMock) -> None:
    conn.fetchrow.return_value = None
    await BlockCodeRepo(conn).current("component", uuid4(), "react_tsx")
    sql = conn.fetchrow.await_args.args[0]
    assert "is_current = TRUE" in sql
    assert "LIMIT 1" in sql


@pytest.mark.asyncio
async def test_get_by_id_returns_none_on_miss(conn: AsyncMock) -> None:
    conn.fetchrow.return_value = None
    assert await BlockCodeRepo(conn).get_by_id(uuid4()) is None


@pytest.mark.asyncio
async def test_get_by_id_decodes_row(conn: AsyncMock) -> None:
    row = _block_code_row()
    conn.fetchrow.return_value = row
    result = await BlockCodeRepo(conn).get_by_id(row["id"])
    assert result is not None
    assert result.id == row["id"]


@pytest.mark.asyncio
async def test_list_current_for_block_returns_models(conn: AsyncMock) -> None:
    target_id = uuid4()
    conn.fetch.return_value = [
        _block_code_row(target_id=target_id, language="react_tsx"),
        _block_code_row(target_id=target_id, language="tailwind", source=".btn{}"),
    ]
    rows = await BlockCodeRepo(conn).list_current_for_block("component", target_id)
    assert len(rows) == 2
    assert {r.language for r in rows} == {"react_tsx", "tailwind"}
    sql = conn.fetch.await_args.args[0]
    assert "is_current = TRUE" in sql
