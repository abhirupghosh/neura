"""Tests for the ``/api/design-system/.../code`` router endpoints.

Mirrors ``test_router.py`` patterns: the router is mounted on a fresh
FastAPI app, the pool helper + repos are monkeypatched, and the auth
+ rate-limit dependencies are overridden so tests don't need a bearer
token.

Per-user gating for the PUT route is exercised by injecting a fake
``request.state.user`` via a middleware shim.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import neura.design_system.router  # noqa: F401 — populate sys.modules
from neura.design_system.config import get_design_system_settings

ds_router = sys.modules["neura.design_system.router"]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_design_system_settings_cache(monkeypatch: pytest.MonkeyPatch):
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_design_system_settings.cache_clear()


def _block_code_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "target_kind": "component",
        "target_id": str(uuid4()),
        "language": "react_tsx",
        "source": "export const X = () => null;",
        "version": 1,
        "is_current": True,
        "status": "draft",
        "parent_id": None,
        "created_by": "agent@abhirupghosh.com",
        "created_at": datetime.now(UTC).isoformat(),
    }
    row.update(overrides)
    return row


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    repo: object,
    writer: object | None = None,
    resolve_id: UUID | None = None,
    user: object | None = None,
) -> TestClient:
    """Build a FastAPI app with the design-system router mounted.

    ``repo`` is the BlockCodeRepo instance (usually an AsyncMock).
    ``writer`` is the BlockCodeWriter; if None, PUT routes won't be hit.
    ``resolve_id`` is what ``_resolve_target_id`` returns; pass None to
    have it raise 404.
    ``user`` is what ``request.state.user`` should be on the PUT path.
    """
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    class _FakePool:
        def acquire(self) -> Any:
            class _CtxMgr:
                async def __aenter__(self) -> Any:
                    return AsyncMock()

                async def __aexit__(self, *_a: Any) -> None:
                    return None

            return _CtxMgr()

    fake_pool = _FakePool()

    async def _fake_pool_or_503() -> object:
        return fake_pool

    async def _fake_resolve(_pool: object, _kind: str, slug: str) -> UUID:
        if resolve_id is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=f"not found: {slug}")
        return resolve_id

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)
    monkeypatch.setattr(ds_router, "_resolve_target_id", _fake_resolve)
    monkeypatch.setattr(ds_router, "BlockCodeRepo", lambda _pool: repo)
    if writer is not None:
        monkeypatch.setattr(ds_router, "BlockCodeWriter", lambda _conn: writer)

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


# ---------------------------------------------------------------------------
# GET /code (list current)
# ---------------------------------------------------------------------------


def test_list_current_returns_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    target_id = uuid4()
    repo = AsyncMock()
    repo.list_current_for_block = AsyncMock(
        return_value=[
            type(
                "Row",
                (),
                {
                    "model_dump": lambda self, **_: _block_code_row(
                        language="react_tsx", target_id=str(target_id)
                    )
                },
            )()
        ]
    )
    # Use a real model instance — TestClient response_model serialises it.
    from neura.design_system.models import BlockCode

    repo.list_current_for_block = AsyncMock(
        return_value=[
            BlockCode.model_validate(
                _block_code_row(language="react_tsx", target_id=str(target_id))
            )
        ]
    )
    client = _make_client(monkeypatch, repo=repo, resolve_id=target_id)
    resp = client.get("/api/design-system/components/button/code")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["language"] == "react_tsx"


def test_list_current_404_when_slug_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = AsyncMock()
    client = _make_client(monkeypatch, repo=repo, resolve_id=None)
    resp = client.get("/api/design-system/components/missing/code")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /code/history
# ---------------------------------------------------------------------------


def test_history_passes_language_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.models import BlockCode

    target_id = uuid4()
    repo = AsyncMock()
    repo.list_for = AsyncMock(
        return_value=[
            BlockCode.model_validate(
                _block_code_row(language="react_tsx", version=2, is_current=True)
            ),
            BlockCode.model_validate(
                _block_code_row(language="react_tsx", version=1, is_current=False)
            ),
        ]
    )
    client = _make_client(monkeypatch, repo=repo, resolve_id=target_id)
    resp = client.get("/api/design-system/components/button/code/history?language=react_tsx")
    assert resp.status_code == 200
    body = resp.json()
    assert [r["version"] for r in body] == [2, 1]
    repo.list_for.assert_awaited_once()
    args, kwargs = repo.list_for.await_args
    assert args == ("component", target_id, "react_tsx")


def test_history_returns_empty_list(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = AsyncMock()
    repo.list_for = AsyncMock(return_value=[])
    client = _make_client(monkeypatch, repo=repo, resolve_id=uuid4())
    resp = client.get("/api/design-system/sections/topbar/code/history")
    assert resp.status_code == 200
    assert resp.json() == []


# ---------------------------------------------------------------------------
# GET /code/{code_id}
# ---------------------------------------------------------------------------


def test_get_by_id_returns_row(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.models import BlockCode

    code = BlockCode.model_validate(_block_code_row())
    repo = AsyncMock()
    repo.get_by_id = AsyncMock(return_value=code)
    client = _make_client(monkeypatch, repo=repo)
    resp = client.get(f"/api/design-system/code/{code.id}")
    assert resp.status_code == 200
    assert resp.json()["id"] == str(code.id)


def test_get_by_id_404_on_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = AsyncMock()
    repo.get_by_id = AsyncMock(return_value=None)
    client = _make_client(monkeypatch, repo=repo)
    resp = client.get(f"/api/design-system/code/{uuid4()}")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# PUT /code/{language}
# ---------------------------------------------------------------------------


def test_put_requires_per_user_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shared-token caller (no request.state.user) is rejected with 403."""
    repo = AsyncMock()
    writer = AsyncMock()
    client = _make_client(
        monkeypatch,
        repo=repo,
        writer=writer,
        resolve_id=uuid4(),
        user=None,
    )
    resp = client.put(
        "/api/design-system/components/button/code/react_tsx",
        json={"source": "code"},
    )
    assert resp.status_code == 403
    assert "per-user session" in resp.json()["detail"]


def test_put_rejects_user_without_email(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = AsyncMock()
    writer = AsyncMock()
    client = _make_client(
        monkeypatch,
        repo=repo,
        writer=writer,
        resolve_id=uuid4(),
        user={"id": "u1", "email": ""},
    )
    resp = client.put(
        "/api/design-system/components/button/code/react_tsx",
        json={"source": "code"},
    )
    assert resp.status_code == 403


def test_put_rejects_unsupported_language(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = AsyncMock()
    writer = AsyncMock()
    client = _make_client(
        monkeypatch,
        repo=repo,
        writer=writer,
        resolve_id=uuid4(),
        user={"id": "u1", "email": "a@b"},
    )
    resp = client.put(
        "/api/design-system/components/button/code/rust",
        json={"source": "code"},
    )
    assert resp.status_code == 400


def test_put_happy_path_calls_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.models import BlockCode

    target_id = uuid4()
    code_row = _block_code_row(version=1, target_id=str(target_id))
    # Writer returns a plain dict that the route validates into a BlockCode.
    writer = AsyncMock()
    writer.upsert_from_input = AsyncMock(return_value=code_row)
    repo = AsyncMock()
    client = _make_client(
        monkeypatch,
        repo=repo,
        writer=writer,
        resolve_id=target_id,
        user={"id": "u1", "email": "designer@abhirupghosh.com"},
    )
    resp = client.put(
        "/api/design-system/components/button/code/react_tsx",
        json={"source": "export const Button = () => null;"},
    )
    assert resp.status_code == 200
    body = resp.json()
    # response_model = BlockCode, so the body matches the model fields.
    assert body["language"] == "react_tsx"
    writer.upsert_from_input.assert_awaited_once()
    kwargs = writer.upsert_from_input.await_args.kwargs
    assert kwargs["target_kind"] == "component"
    assert kwargs["target_id"] == target_id
    assert kwargs["language"] == "react_tsx"
    assert kwargs["created_by"] == "designer@abhirupghosh.com"
    # Smoke: model can be reconstructed from the body.
    BlockCode.model_validate(body)


def test_put_writer_error_surfaces_as_400(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.writers import WriterError

    writer = AsyncMock()
    writer.upsert_from_input = AsyncMock(
        side_effect=WriterError(category="client", code="invalid_input", message="bad payload")
    )
    client = _make_client(
        monkeypatch,
        repo=AsyncMock(),
        writer=writer,
        resolve_id=uuid4(),
        user={"id": "u1", "email": "a@b"},
    )
    resp = client.put(
        "/api/design-system/components/button/code/react_tsx",
        json={"source": "x"},
    )
    assert resp.status_code == 400
    body = resp.json()["detail"]
    assert body["error"] == "invalid_input"


def test_put_writer_server_error_surfaces_as_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.design_system.writers import WriterError

    writer = AsyncMock()
    writer.upsert_from_input = AsyncMock(
        side_effect=WriterError(category="server", code="write_failed", message="boom")
    )
    client = _make_client(
        monkeypatch,
        repo=AsyncMock(),
        writer=writer,
        resolve_id=uuid4(),
        user={"id": "u1", "email": "a@b"},
    )
    resp = client.put(
        "/api/design-system/components/button/code/react_tsx",
        json={"source": "x"},
    )
    assert resp.status_code == 500


def test_put_rejects_empty_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pydantic should reject ``source=""`` (min_length=1)."""
    client = _make_client(
        monkeypatch,
        repo=AsyncMock(),
        writer=AsyncMock(),
        resolve_id=uuid4(),
        user={"id": "u1", "email": "a@b"},
    )
    resp = client.put(
        "/api/design-system/components/button/code/react_tsx",
        json={"source": ""},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Coverage across kinds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("plural", ["components", "sections", "screens", "pages", "flows"])
def test_all_kinds_have_code_routes(monkeypatch: pytest.MonkeyPatch, plural: str) -> None:
    from neura.design_system.models import BlockCode

    repo = AsyncMock()
    repo.list_current_for_block = AsyncMock(
        return_value=[BlockCode.model_validate(_block_code_row())]
    )
    client = _make_client(monkeypatch, repo=repo, resolve_id=uuid4())
    resp = client.get(f"/api/design-system/{plural}/slug-x/code")
    assert resp.status_code == 200
