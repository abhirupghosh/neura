"""Tests for the promote-to-canonical writer + PATCH route (NEURA-534).

The writer is the contract surface — it owns the transactional swap
(demote prior canonical, promote target, audit revision). Tests stub a
fake asyncpg connection that captures SQL + params so we can assert
on the order of operations without needing a live Postgres.

The router tests assert: per-user auth gating (shared token 403),
404-on-missing prototype, 422 on a `false` body, and the happy path
returning the promoted row.
"""

from __future__ import annotations

import importlib
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import asyncpg
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.design_system.config import get_design_system_settings
from neura.design_system.writers import PrototypeWriter, WriterError

ds_router = importlib.import_module("neura.design_system.router")


@pytest.fixture(autouse=True)
def _reset_settings(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


# ---------------------------------------------------------------------------
# Writer tests
# ---------------------------------------------------------------------------


def _prototype_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": uuid4(),
        "target_kind": "component",
        "target_id": uuid4(),
        "source": "llm_generated",
        "image_url": "/static/p/abc.png",
        "video_url": None,
        "thumbnail_url": None,
        "is_live_rendition": True,
        "prompt": None,
        "model": "other",
        "parent_id": None,
        "notes": None,
        "created_by": "designer@abhirupghosh.com",
        "created_at": datetime.now(UTC),
        "run_id": uuid4(),
        "variant_index": 2,
    }
    row.update(overrides)
    return row


class _RecordingConn:
    """Captures SQL + params, returns canned rows per call.

    ``fetchrow_results`` is consumed in FIFO order. ``execute`` calls
    just record their SQL + params.
    """

    def __init__(self, fetchrow_results: list[Any]) -> None:
        self._fetchrow_results = list(fetchrow_results)
        self.calls: list[tuple[str, str, tuple[Any, ...]]] = []

    async def fetchrow(self, sql: str, *params: Any) -> Any:
        self.calls.append(("fetchrow", sql, params))
        if not self._fetchrow_results:
            raise AssertionError("Unexpected fetchrow call — no canned result")
        return self._fetchrow_results.pop(0)

    async def execute(self, sql: str, *params: Any) -> str:
        self.calls.append(("execute", sql, params))
        return "UPDATE 1"


async def test_promote_to_canonical_demotes_then_promotes_then_audits() -> None:
    target_kind = "component"
    target_id = uuid4()
    prototype_id = uuid4()

    promoted = _prototype_row(
        id=prototype_id,
        target_kind=target_kind,
        target_id=target_id,
        is_live_rendition=True,
    )

    conn = _RecordingConn(
        fetchrow_results=[
            {"target_kind": target_kind, "target_id": target_id},
            promoted,
        ]
    )
    writer = PrototypeWriter(conn)  # type: ignore[arg-type]

    result = await writer.promote_to_canonical(prototype_id, "designer@abhirupghosh.com")

    assert result["id"] == prototype_id
    assert result["is_live_rendition"] is True

    # Verify call order: target lookup → demote → promote → audit.
    kinds = [c[0] for c in conn.calls]
    assert kinds == ["fetchrow", "execute", "fetchrow", "execute"]

    demote_sql = conn.calls[1][1]
    assert "UPDATE prototypes" in demote_sql
    assert "is_live_rendition = FALSE" in demote_sql
    assert "is_live_rendition = TRUE" in demote_sql  # the WHERE side
    assert "id <> $3" in demote_sql

    promote_sql = conn.calls[2][1]
    assert "UPDATE prototypes" in promote_sql
    assert "is_live_rendition = TRUE" in promote_sql

    audit_sql = conn.calls[3][1]
    assert "INSERT INTO revisions" in audit_sql
    assert "promote_to_canonical" in audit_sql
    # The proposed_by parameter is the user email.
    assert conn.calls[3][2][3] == "designer@abhirupghosh.com"


async def test_promote_to_canonical_raises_not_found_for_missing_prototype() -> None:
    conn = _RecordingConn(fetchrow_results=[None])
    writer = PrototypeWriter(conn)  # type: ignore[arg-type]

    with pytest.raises(WriterError) as exc_info:
        await writer.promote_to_canonical(uuid4(), "designer@abhirupghosh.com")

    assert exc_info.value.code == "not_found"
    assert exc_info.value.category == "client"
    # Only the lookup ran — no demote / promote / audit.
    assert len(conn.calls) == 1


async def test_promote_to_canonical_translates_generic_pg_error() -> None:
    class _RaisingConn:
        async def fetchrow(self, sql: str, *params: Any) -> Any:
            raise asyncpg.exceptions.SerializationError("boom")

        async def execute(self, sql: str, *params: Any) -> str:
            return "OK"

    writer = PrototypeWriter(_RaisingConn())  # type: ignore[arg-type]
    with pytest.raises(WriterError) as exc_info:
        await writer.promote_to_canonical(uuid4(), "designer@abhirupghosh.com")

    assert exc_info.value.code == "write_failed"
    assert exc_info.value.category == "server"


# ---------------------------------------------------------------------------
# Router tests
# ---------------------------------------------------------------------------


def _make_app(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: object | None = None,
    prototype_writer: object | None = None,
) -> TestClient:
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    class _FakeConn:
        def transaction(self) -> Any:
            class _TxCtx:
                async def __aenter__(self_inner) -> Any:  # noqa: N805
                    return None

                async def __aexit__(self_inner, *_a: Any) -> None:  # noqa: N805
                    return None

            return _TxCtx()

    class _FakePool:
        def acquire(self) -> Any:
            class _Ctx:
                async def __aenter__(self_inner) -> Any:  # noqa: N805
                    return _FakeConn()

                async def __aexit__(self_inner, *_a: Any) -> None:  # noqa: N805
                    return None

            return _Ctx()

    fake_pool = _FakePool()

    async def _fake_pool_or_503() -> object:
        return fake_pool

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)
    if prototype_writer is not None:
        monkeypatch.setattr(ds_router, "PrototypeWriter", lambda _conn: prototype_writer)

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    @app.middleware("http")
    async def _inject_user(request: Request, call_next):  # noqa: ANN001
        if user is not None:
            request.state.user = user
        return await call_next(request)

    app.include_router(ds_router.router)
    return TestClient(app)


def test_patch_prototype_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shared service token (no request.state.user) gets 403."""
    client = _make_app(monkeypatch)
    resp = client.patch(
        f"/api/design-system/prototypes/{uuid4()}",
        json={"is_live_rendition": True},
    )
    assert resp.status_code == 403


def test_patch_prototype_rejects_demote(monkeypatch: pytest.MonkeyPatch) -> None:
    """``is_live_rendition: false`` is 422 — the route only promotes."""
    writer = MagicMock()
    writer.promote_to_canonical = AsyncMock()
    client = _make_app(
        monkeypatch,
        user={"email": "designer@abhirupghosh.com"},
        prototype_writer=writer,
    )
    resp = client.patch(
        f"/api/design-system/prototypes/{uuid4()}",
        json={"is_live_rendition": False},
    )
    assert resp.status_code == 422
    writer.promote_to_canonical.assert_not_awaited()


def test_patch_prototype_returns_404_on_unknown_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = MagicMock()
    writer.promote_to_canonical = AsyncMock(
        side_effect=WriterError(
            category="client",
            code="not_found",
            message="No prototype found for id=xyz.",
        )
    )
    client = _make_app(
        monkeypatch,
        user={"email": "designer@abhirupghosh.com"},
        prototype_writer=writer,
    )
    resp = client.patch(
        f"/api/design-system/prototypes/{uuid4()}",
        json={"is_live_rendition": True},
    )
    assert resp.status_code == 404


def test_patch_prototype_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    pid = uuid4()
    promoted_row = _prototype_row(id=pid, is_live_rendition=True)
    writer = MagicMock()
    writer.promote_to_canonical = AsyncMock(return_value=promoted_row)

    client = _make_app(
        monkeypatch,
        user={"email": "designer@abhirupghosh.com"},
        prototype_writer=writer,
    )
    resp = client.patch(
        f"/api/design-system/prototypes/{pid}",
        json={"is_live_rendition": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == str(pid)
    assert body["is_live_rendition"] is True

    # The writer received the per-user email.
    args = writer.promote_to_canonical.await_args.args
    assert args[0] == pid
    assert args[1] == "designer@abhirupghosh.com"
