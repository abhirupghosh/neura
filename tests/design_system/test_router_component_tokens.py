"""Tests for the ``component_tokens`` CRUD routes (NEURA-545).

Endpoints under test:

- ``GET /api/design-system/components/{slug}/tokens``
- ``PUT /api/design-system/components/{slug}/tokens/{prop_name}``
- ``DELETE /api/design-system/components/{slug}/tokens/{prop_name}``

Writes go through ``_require_per_user_email`` so the shared service
token cannot mutate bindings — only a per-user session can.
"""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import neura.design_system.router  # noqa: F401 — populate sys.modules
from neura.design_system.config import get_design_system_settings

ds_router = sys.modules["neura.design_system.router"]


@pytest.fixture(autouse=True)
def _clear_settings_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_design_system_settings.cache_clear()


def _make_component(slug: str = "button") -> Any:
    from neura.design_system.models import Component

    return Component.model_validate(
        {
            "id": str(uuid4()),
            "slug": slug,
            "name": slug.title(),
            "when_used": "x",
            "how_behaves": "x",
            "interactions": "x",
            "information": "x",
            "category": "action",
            "tags": [],
            "component_path": None,
            "props_schema": None,
            "default_props": None,
            "storybook_ref": None,
            "description": None,
            "status": "approved",
            "version": 1,
        }
    )


def _binding_row(
    *,
    component_id: Any,
    token_id: Any,
    prop_name: str = "color",
    family: str = "color",
    name: str = "brand-500",
) -> dict[str, Any]:
    return {
        "component_id": str(component_id),
        "token_id": str(token_id),
        "prop_name": prop_name,
        "token_family": family,
        "token_name": name,
        "created_at": "2024-05-01T00:00:00+00:00",
    }


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: dict[str, Any] | None = None,
    component: Any | None = None,
    repo_overrides: dict[str, Any] | None = None,
    writer_overrides: dict[str, Any] | None = None,
) -> TestClient:
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    class _FakeConn:
        pass

    class _FakePool:
        def acquire(self) -> Any:
            class _CtxMgr:
                async def __aenter__(self) -> Any:
                    return _FakeConn()

                async def __aexit__(self, *_a: Any) -> None:
                    return None

            return _CtxMgr()

    fake_pool = _FakePool()

    async def _fake_pool_or_503() -> object:
        return fake_pool

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)

    components_repo = AsyncMock()
    components_repo.get = AsyncMock(return_value=component)
    monkeypatch.setattr(ds_router, "ComponentsRepo", lambda _pool: components_repo)

    for name, override in (repo_overrides or {}).items():
        monkeypatch.setattr(ds_router, name, override)
    for name, override in (writer_overrides or {}).items():
        monkeypatch.setattr(ds_router, name, override)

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
# GET /components/{slug}/tokens
# ---------------------------------------------------------------------------


def test_list_bindings_returns_array(monkeypatch: pytest.MonkeyPatch) -> None:
    component = _make_component()
    repo = AsyncMock()
    repo.list_for_component = AsyncMock(
        return_value=[
            _binding_row(
                component_id=component.id,
                token_id=uuid4(),
                prop_name="color",
                name="brand-500",
            ),
            _binding_row(
                component_id=component.id,
                token_id=uuid4(),
                prop_name="padding",
                family="space",
                name="md",
            ),
        ]
    )
    client = _make_client(
        monkeypatch,
        component=component,
        repo_overrides={"ComponentTokensRepo": lambda _pool: repo},
    )
    resp = client.get("/api/design-system/components/button/tokens")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 2
    assert {b["prop_name"] for b in body} == {"color", "padding"}


def test_list_bindings_404_on_unknown_component(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(monkeypatch, component=None)
    resp = client.get("/api/design-system/components/ghost/tokens")
    assert resp.status_code == 404


def test_list_bindings_returns_empty_when_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    component = _make_component()
    repo = AsyncMock()
    repo.list_for_component = AsyncMock(return_value=[])
    client = _make_client(
        monkeypatch,
        component=component,
        repo_overrides={"ComponentTokensRepo": lambda _pool: repo},
    )
    resp = client.get("/api/design-system/components/button/tokens")
    assert resp.status_code == 200
    assert resp.json() == []


# ---------------------------------------------------------------------------
# PUT /components/{slug}/tokens/{prop_name}
# ---------------------------------------------------------------------------


def test_put_binding_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shared-token caller (no request.state.user) is rejected with 403."""
    client = _make_client(monkeypatch, component=_make_component())
    resp = client.put(
        "/api/design-system/components/button/tokens/color",
        json={"token_id": str(uuid4())},
    )
    assert resp.status_code == 403


def test_put_binding_404_when_component_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=None,
    )
    resp = client.put(
        "/api/design-system/components/ghost/tokens/color",
        json={"token_id": str(uuid4())},
    )
    assert resp.status_code == 404


def test_put_binding_404_when_token_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Postgres FK violation → 404 with a clear message."""
    component = _make_component()
    writer = AsyncMock()
    writer.upsert = AsyncMock(side_effect=asyncpg.ForeignKeyViolationError("FK violation"))
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=component,
        writer_overrides={"ComponentTokensWriter": lambda _conn: writer},
    )
    resp = client.put(
        "/api/design-system/components/button/tokens/color",
        json={"token_id": str(uuid4())},
    )
    assert resp.status_code == 404


def test_put_binding_returns_joined_row(monkeypatch: pytest.MonkeyPatch) -> None:
    component = _make_component()
    token_id = uuid4()
    writer = AsyncMock()
    writer.upsert = AsyncMock(
        return_value=_binding_row(
            component_id=component.id,
            token_id=token_id,
            prop_name="color",
            family="color",
            name="brand-500",
        )
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=component,
        writer_overrides={"ComponentTokensWriter": lambda _conn: writer},
    )
    resp = client.put(
        "/api/design-system/components/button/tokens/color",
        json={"token_id": str(token_id)},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["prop_name"] == "color"
    assert body["token_name"] == "brand-500"
    assert body["token_family"] == "color"


def test_put_binding_422_on_overlong_prop_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    component = _make_component()
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=component,
    )
    long_prop = "x" * 200
    resp = client.put(
        f"/api/design-system/components/button/tokens/{long_prop}",
        json={"token_id": str(uuid4())},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /components/{slug}/tokens/{prop_name}
# ---------------------------------------------------------------------------


def test_delete_binding_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(monkeypatch, component=_make_component())
    resp = client.delete("/api/design-system/components/button/tokens/color")
    assert resp.status_code == 403


def test_delete_binding_404_when_component_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=None,
    )
    resp = client.delete("/api/design-system/components/ghost/tokens/color")
    assert resp.status_code == 404


def test_delete_binding_204_when_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    component = _make_component()
    writer = AsyncMock()
    writer.delete = AsyncMock(return_value=True)
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=component,
        writer_overrides={"ComponentTokensWriter": lambda _conn: writer},
    )
    resp = client.delete("/api/design-system/components/button/tokens/color")
    assert resp.status_code == 204
    assert resp.content == b""


def test_delete_binding_404_when_no_row(monkeypatch: pytest.MonkeyPatch) -> None:
    component = _make_component()
    writer = AsyncMock()
    writer.delete = AsyncMock(return_value=False)
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        component=component,
        writer_overrides={"ComponentTokensWriter": lambda _conn: writer},
    )
    resp = client.delete("/api/design-system/components/button/tokens/no-such-prop")
    assert resp.status_code == 404
