"""Tests for ``ShotgunEngine``.

The engine drives a small state machine over ``prototype_runs`` /
``prototypes``. These tests use a fake asyncpg pool that records every
statement so we can assert the transition order without touching
Postgres. The OpenAI client and storage backend are AsyncMock-shaped.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from neura.config import get_settings
from neura.design_system.shotgun.engine import (
    DEFAULT_SHOTGUN_MODEL,
    ShotgunEngine,
)
from neura.design_system.shotgun.openai_client import ShotgunGenerationError

_ = pytest  # asyncio_mode=auto handles coroutine tests


@pytest.fixture(autouse=True)
def _settings_reset(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    yield
    get_settings.cache_clear()


class _RecordingConn:
    """Tiny asyncpg.Connection stand-in.

    Records every (sql, params) tuple so the engine's lifecycle
    transitions can be asserted by introspection. ``fetchrow`` returns
    a canned row whose contents depend on the SQL text (a few
    well-known queries are routed to known shapes).
    """

    def __init__(self, *, run_id: UUID, target_id: UUID) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._run_id = run_id
        self._target_id = target_id
        # The variant counter — bumped each time INSERT INTO prototypes runs.
        self.variant_inserts = 0

    async def execute(self, sql: str, *params: Any) -> str:
        self.calls.append((sql, params))
        if sql.lstrip().startswith("INSERT INTO prototypes"):
            self.variant_inserts += 1
        return "OK"

    async def set_type_codec(self, *args: Any, **kwargs: Any) -> None:
        # No-op: the engine registers a JSONB codec on every acquire to
        # round-trip dict ↔ jsonb; in-memory mocks store dicts directly.
        return None

    async def fetchrow(self, sql: str, *params: Any) -> Any:
        self.calls.append((sql, params))
        if "FROM components WHERE slug" in sql:
            return {"id": self._target_id}
        if sql.lstrip().startswith("INSERT INTO prototype_runs"):
            return {
                "id": self._run_id,
                "target_kind": "component",
                "target_id": self._target_id,
                "model": DEFAULT_SHOTGUN_MODEL,
                "count": params[3],
                "focus_prompt": params[4],
                "prompt_context": params[5],
                "status": "pending",
                "parent_run_id": params[6],
                "error": None,
                "created_by": params[7],
                "created_at": None,
                "started_at": None,
                "completed_at": None,
            }
        if "SELECT id, target_kind::text" in sql and "FROM prototype_runs" in sql:
            return {
                "id": self._run_id,
                "target_kind": "component",
                "target_id": self._target_id,
                "model": DEFAULT_SHOTGUN_MODEL,
                "count": 2,
                "focus_prompt": "premium feel",
                "prompt_context": json.dumps(
                    {
                        "block": {
                            "slug": "button",
                            "name": "B",
                            "kind": "component",
                            "when_used": "primary actions",
                            "how_behaves": "hover",
                            "interactions": "enter",
                            "information": "label",
                        },
                        "sub_components": [],
                        "parent_block": None,
                        "tokens": {},
                        "image_size": "1024x1024",
                    }
                ),
                "status": "pending",
                "parent_run_id": None,
                "error": None,
                "created_by": "agent@abhirupghosh.com",
                "created_at": None,
                "started_at": None,
                "completed_at": None,
            }
        if sql.lstrip().startswith("INSERT INTO prototypes"):
            self.variant_inserts += 1
            return {"id": uuid4()}
        # The context-builder SQL paths are routed through the same
        # fetchrow shape; we keep them minimal here so render still
        # produces a non-trivial prompt.
        if "FROM components WHERE id" in sql:
            return {
                "slug": "button",
                "name": "Button",
                "kind": "component",
                "status": "approved",
                "when_used": "primary",
                "how_behaves": "hover",
                "interactions": "enter",
                "information": "label",
            }
        return None

    async def fetch(self, sql: str, *params: Any) -> list[Any]:
        self.calls.append((sql, params))
        return []

    async def fetchval(self, sql: str, *params: Any) -> Any:
        self.calls.append((sql, params))
        return None


class _RecordingPool:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        outer = self

        class _Ctx:
            async def __aenter__(self) -> _RecordingConn:
                return outer._conn

            async def __aexit__(self, *_a: Any) -> None:
                return None

        return _Ctx()


def _statements(conn: _RecordingConn) -> list[str]:
    return [c[0].strip() for c in conn.calls]


async def test_launch_inserts_pending_row_with_model_pinned() -> None:
    run_id, target_id = uuid4(), uuid4()
    conn = _RecordingConn(run_id=run_id, target_id=target_id)
    pool = _RecordingPool(conn)
    storage = AsyncMock()
    client = AsyncMock()

    engine = ShotgunEngine(storage=storage, client=client, pool=pool, settings=get_settings())
    row = await engine.launch(
        target_kind="component",
        slug="button",
        count=3,
        focus_prompt="iterate",
        parent_run_id=None,
        created_by="agent@abhirupghosh.com",
        image_size="1024x1024",
    )
    assert row["id"] == run_id
    # The persisted model literal MUST be the pinned constant.
    assert row["model"] == DEFAULT_SHOTGUN_MODEL
    # No images were generated yet — launch is a pure DB insert.
    assert storage.put.await_count == 0
    assert client.generate_image.await_count == 0


async def test_launch_rejects_invalid_count() -> None:
    conn = _RecordingConn(run_id=uuid4(), target_id=uuid4())
    pool = _RecordingPool(conn)
    engine = ShotgunEngine(
        storage=AsyncMock(), client=AsyncMock(), pool=pool, settings=get_settings()
    )
    with pytest.raises(ValueError):
        await engine.launch(
            target_kind="component",
            slug="button",
            count=0,
            focus_prompt=None,
            parent_run_id=None,
            created_by="agent@abhirupghosh.com",
        )


async def test_launch_unknown_slug_raises_lookuperror() -> None:
    """A target with no row in the kind's table surfaces ``LookupError``."""

    class _NoBlockConn(_RecordingConn):
        async def fetchrow(self, sql: str, *params: Any) -> Any:
            self.calls.append((sql, params))
            if "FROM components WHERE slug" in sql:
                return None
            return await super().fetchrow(sql, *params)

    conn = _NoBlockConn(run_id=uuid4(), target_id=uuid4())
    pool = _RecordingPool(conn)
    engine = ShotgunEngine(
        storage=AsyncMock(), client=AsyncMock(), pool=pool, settings=get_settings()
    )
    with pytest.raises(LookupError):
        await engine.launch(
            target_kind="component",
            slug="ghost",
            count=1,
            focus_prompt=None,
            parent_run_id=None,
            created_by="agent@abhirupghosh.com",
        )


async def test_execute_walks_state_machine_on_success() -> None:
    run_id, target_id = uuid4(), uuid4()
    conn = _RecordingConn(run_id=run_id, target_id=target_id)
    pool = _RecordingPool(conn)

    storage = AsyncMock()
    storage.put = AsyncMock(return_value=("http://x/a.png", "http://x/a.png"))

    client = AsyncMock()
    client.generate_image = AsyncMock(return_value=[b"image-bytes"])

    engine = ShotgunEngine(storage=storage, client=client, pool=pool, settings=get_settings())
    await engine.execute(run_id)

    sqls = _statements(conn)
    # Lifecycle markers fired in order.
    assert any("SET status = 'running'" in s for s in sqls)
    assert any("SET status = 'completed'" in s for s in sqls)
    # Two variants got persisted (count=2 from the fixture row).
    assert conn.variant_inserts == 2
    # The image API was called twice with the pinned model.
    assert client.generate_image.await_count == 2
    for call in client.generate_image.await_args_list:
        assert call.kwargs["model"] == DEFAULT_SHOTGUN_MODEL


async def test_execute_marks_failed_on_openai_error() -> None:
    run_id, target_id = uuid4(), uuid4()
    conn = _RecordingConn(run_id=run_id, target_id=target_id)
    pool = _RecordingPool(conn)

    storage = AsyncMock()
    client = AsyncMock()
    client.generate_image = AsyncMock(side_effect=ShotgunGenerationError("rate-limited"))

    engine = ShotgunEngine(storage=storage, client=client, pool=pool, settings=get_settings())
    await engine.execute(run_id)

    sqls = _statements(conn)
    # The run was marked failed with the error string captured.
    failed_calls = [c for c in conn.calls if "SET status = 'failed'" in c[0]]
    assert failed_calls, "expected status='failed' transition"
    assert any("rate-limited" in str(c[1]) for c in failed_calls)
    # No completed marker on failure paths.
    assert not any("SET status = 'completed'" in s for s in sqls)


async def test_execute_returns_silently_when_run_missing() -> None:
    """A run id that doesn't exist should log + return without crashing."""

    class _MissingRunConn(_RecordingConn):
        async def fetchrow(self, sql: str, *params: Any) -> Any:
            self.calls.append((sql, params))
            if "FROM prototype_runs WHERE id" in sql:
                return None
            return None

    conn = _MissingRunConn(run_id=uuid4(), target_id=uuid4())
    pool = _RecordingPool(conn)
    engine = ShotgunEngine(
        storage=AsyncMock(), client=AsyncMock(), pool=pool, settings=get_settings()
    )
    # Should not raise.
    await engine.execute(uuid4())
