"""Tests for ``PrototypeFeedbackWriter`` upsert semantics.

Asserts the contract the router + MCP tools rely on:

- First call inserts a fresh row.
- Subsequent calls from the same ``(prototype_id, user_id)`` update the
  existing row, bumping ``updated_at`` but preserving ``created_at``.
- A missing prototype id raises a ``foreign_key_not_found`` WriterError.

We exercise the writer against a fake asyncpg connection that captures
SQL + params and returns canned rows. Real DB parity for the SQL is
covered by the integration suite.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from neura.design_system.writers import PrototypeFeedbackWriter, WriterError

_ = pytest  # asyncio_mode=auto handles coroutine tests


class _FakeConn:
    """Recording connection that replays canned fetchrow shapes.

    The first ``fetchrow`` invocation returns ``first``; subsequent
    calls return ``second``. Both ``execute`` and ``fetchrow`` capture
    their SQL + params for later assertion.
    """

    def __init__(self, *, first: dict[str, Any], second: dict[str, Any]) -> None:
        self._first = first
        self._second = second
        self._fetchrow_count = 0
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetchrow(self, sql: str, *params: Any) -> Any:
        self.calls.append((sql, params))
        self._fetchrow_count += 1
        return self._first if self._fetchrow_count == 1 else self._second


async def test_upsert_inserts_then_updates_preserves_created_at() -> None:
    created_at = datetime.now(UTC)
    later = created_at + timedelta(seconds=42)
    proto_id = uuid4()
    first_row = {
        "id": uuid4(),
        "prototype_id": proto_id,
        "user_id": "reviewer@abhirupghosh.com",
        "vote": "thumbs_up",
        "rank": 1,
        "comment": "love it",
        "created_at": created_at,
        "updated_at": created_at,
    }
    second_row = {
        **first_row,
        "vote": "thumbs_down",
        "comment": "actually nope",
        "updated_at": later,
    }
    conn = _FakeConn(first=first_row, second=second_row)
    writer = PrototypeFeedbackWriter(conn)  # type: ignore[arg-type]

    inserted = await writer.upsert(
        prototype_id=proto_id,
        user_id="reviewer@abhirupghosh.com",
        vote="thumbs_up",
        rank=1,
        comment="love it",
    )
    updated = await writer.upsert(
        prototype_id=proto_id,
        user_id="reviewer@abhirupghosh.com",
        vote="thumbs_down",
        rank=1,
        comment="actually nope",
    )

    assert inserted["vote"] == "thumbs_up"
    assert updated["vote"] == "thumbs_down"
    # ``created_at`` is preserved across the upsert because the
    # ON CONFLICT clause only bumps updated_at.
    assert updated["created_at"] == inserted["created_at"]
    assert updated["updated_at"] > inserted["updated_at"]

    # Both calls used the same ON CONFLICT shape.
    for sql, _ in conn.calls:
        assert "ON CONFLICT (prototype_id, user_id) DO UPDATE" in sql


async def test_upsert_translates_fk_violation() -> None:
    class _RaisingConn:
        async def fetchrow(self, sql: str, *params: Any) -> Any:
            raise asyncpg.exceptions.ForeignKeyViolationError("FK fail")

    writer = PrototypeFeedbackWriter(_RaisingConn())  # type: ignore[arg-type]
    with pytest.raises(WriterError) as exc_info:
        await writer.upsert(
            prototype_id=uuid4(),
            user_id="reviewer@abhirupghosh.com",
            vote="thumbs_up",
            rank=None,
            comment=None,
        )
    assert exc_info.value.code == "foreign_key_not_found"


async def test_upsert_translates_generic_pg_error_to_write_failed() -> None:
    class _RaisingConn:
        async def fetchrow(self, sql: str, *params: Any) -> Any:
            raise asyncpg.exceptions.SerializationError("boom")

    writer = PrototypeFeedbackWriter(_RaisingConn())  # type: ignore[arg-type]
    with pytest.raises(WriterError) as exc_info:
        await writer.upsert(
            prototype_id=uuid4(),
            user_id="x",
            vote=None,
            rank=None,
            comment=None,
        )
    assert exc_info.value.code == "write_failed"
    assert exc_info.value.category == "server"
