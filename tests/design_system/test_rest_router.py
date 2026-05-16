"""TestClient tests for the new REST write routes (phase 9).

Mirrors the pattern in :mod:`test_block_code_router` — the design-system
router is mounted on a fresh FastAPI app, the pool helper + writer
classes are monkeypatched, and the auth/rate-limit dependencies are
overridden so tests don't need a real bearer token.

Per-user gating is exercised by injecting ``request.state.user`` via a
middleware shim. The shared-token path (no user injected) must reject
every write with 403.
"""

from __future__ import annotations

import importlib
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.design_system.config import get_design_system_settings

ds_router = importlib.import_module("neura.design_system.router")


@pytest.fixture(autouse=True)
def _clear_design_system_settings_cache(monkeypatch: pytest.MonkeyPatch) -> Any:
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_design_system_settings.cache_clear()


def _component_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "btn",
        "name": "Button",
        "description": None,
        "status": "draft",
        "version": 1,
        "created_by": "abhirup@abhirupghosh.com",
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
        "canonical_prototype_id": None,
        "when_used": "When used prose for the test row meets length floor.",
        "how_behaves": "How behaves prose for the test row meets length floor.",
        "interactions": "Interactions prose for the test row meets the floor.",
        "information": "Information prose for the test row meets the floor.",
        "category": None,
        "tags": [],
        "component_path": None,
        "props_schema": None,
        "default_props": None,
        "storybook_ref": None,
    }
    row.update(overrides)
    return row


def _token_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "family": "color",
        "name": "brand/500",
        "value": {"hex": "#4f46e5"},
        "description": None,
        "usage_notes": None,
        "alias_of": None,
        "canonical_prototype_id": None,
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    row.update(overrides)
    return row


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: object | None = None,
    writer_overrides: dict[str, object] | None = None,
) -> TestClient:
    """Spin up a TestClient with the design-system router and shims.

    ``writer_overrides`` keys are the *writer class names* on the router
    module that should be replaced with a stub (usually an ``AsyncMock``
    or a factory returning one). The stubs do whatever each test needs.
    """
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    class _FakeConn:
        async def fetchrow(self, *_args: Any, **_kwargs: Any) -> Any:
            return {"exists": True}

        async def fetch(self, *_args: Any, **_kwargs: Any) -> list[Any]:
            return []

        async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
            return None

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
# Auth gating
# ---------------------------------------------------------------------------


def test_create_component_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No user in ``request.state`` → 403 with a clear message."""
    client = _make_client(monkeypatch)
    body = {
        "slug": "btn",
        "name": "Button",
        "when_used": "x" * 30,
        "how_behaves": "x" * 30,
        "interactions": "x" * 30,
        "information": "x" * 30,
    }
    resp = client.post("/api/design-system/components", json=body)
    assert resp.status_code == 403


def test_patch_token_requires_per_user_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(monkeypatch)
    resp = client.patch(
        f"/api/design-system/tokens/{uuid4()}",
        json={"description": "x"},
    )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Block creates
# ---------------------------------------------------------------------------


def test_create_component_returns_201(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    writer.create = AsyncMock(return_value=_component_row())
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"ComponentWriter": lambda _conn: writer},
    )
    body = {
        "slug": "btn",
        "name": "Button",
        "when_used": "x" * 30,
        "how_behaves": "x" * 30,
        "interactions": "x" * 30,
        "information": "x" * 30,
    }
    resp = client.post("/api/design-system/components", json=body)
    assert resp.status_code == 201
    assert resp.json()["slug"] == "btn"


def test_create_component_422_on_short_prose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(monkeypatch, user={"email": "abhirup@abhirupghosh.com"})
    body = {
        "slug": "btn",
        "name": "Button",
        "when_used": "too short",  # below PROSE_MIN_LEN floor
        "how_behaves": "x" * 30,
        "interactions": "x" * 30,
        "information": "x" * 30,
    }
    resp = client.post("/api/design-system/components", json=body)
    assert resp.status_code == 422


def test_create_component_409_on_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.design_system.writers import WriterError

    writer = AsyncMock()
    writer.create = AsyncMock(
        side_effect=WriterError(
            category="client",
            code="slug_already_exists",
            message="A component with slug='btn' already exists.",
        )
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"ComponentWriter": lambda _conn: writer},
    )
    body = {
        "slug": "btn",
        "name": "Button",
        "when_used": "x" * 30,
        "how_behaves": "x" * 30,
        "interactions": "x" * 30,
        "information": "x" * 30,
    }
    resp = client.post("/api/design-system/components", json=body)
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "slug_already_exists"


# ---------------------------------------------------------------------------
# Block patches
# ---------------------------------------------------------------------------


def test_patch_component_returns_updated_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = AsyncMock()
    writer.patch = AsyncMock(return_value=_component_row(name="Updated"))
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"ComponentWriter": lambda _conn: writer},
    )
    resp = client.patch(
        "/api/design-system/components/btn",
        json={"name": "Updated"},
    )
    assert resp.status_code == 200
    assert resp.json()["name"] == "Updated"


def test_patch_component_404_on_unknown_slug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.design_system.writers import WriterError

    writer = AsyncMock()
    writer.patch = AsyncMock(
        side_effect=WriterError(
            category="client",
            code="not_found",
            message="No component found for slug='ghost'.",
        )
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"ComponentWriter": lambda _conn: writer},
    )
    resp = client.patch(
        "/api/design-system/components/ghost",
        json={"name": "x"},
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Block deletes
# ---------------------------------------------------------------------------


def test_delete_component_returns_204(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    writer.soft_deprecate = AsyncMock(return_value=None)

    # Configure the fake connection's fetchrow to return a row so the
    # pre-flight existence check passes.
    class _FakeConn:
        async def fetchrow(self, *_a: Any, **_kw: Any) -> Any:
            return {"x": 1}

        async def execute(self, *_a: Any, **_kw: Any) -> Any:
            return None

    class _FakePool:
        def acquire(self) -> Any:
            class _Ctx:
                async def __aenter__(self) -> Any:
                    return _FakeConn()

                async def __aexit__(self, *_a: Any) -> None:
                    return None

            return _Ctx()

    async def _fake_pool() -> object:
        return _FakePool()

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool)
    monkeypatch.setattr(ds_router, "ComponentWriter", lambda _c: writer)

    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    @app.middleware("http")
    async def _user(request: Request, call_next):  # noqa: ANN001
        request.state.user = {"email": "abhirup@abhirupghosh.com"}
        return await call_next(request)

    app.include_router(ds_router.router)
    client = TestClient(app)
    resp = client.delete("/api/design-system/components/btn")
    assert resp.status_code == 204


def test_delete_component_404_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Pre-flight existence check returns None → router raises 404 without
    # ever calling the writer.
    class _FakeConn:
        async def fetchrow(self, *_a: Any, **_kw: Any) -> Any:
            return None

    class _FakePool:
        def acquire(self) -> Any:
            class _Ctx:
                async def __aenter__(self) -> Any:
                    return _FakeConn()

                async def __aexit__(self, *_a: Any) -> None:
                    return None

            return _Ctx()

    async def _fake_pool() -> object:
        return _FakePool()

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool)

    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    @app.middleware("http")
    async def _user(request: Request, call_next):  # noqa: ANN001
        request.state.user = {"email": "abhirup@abhirupghosh.com"}
        return await call_next(request)

    app.include_router(ds_router.router)
    client = TestClient(app)
    resp = client.delete("/api/design-system/components/ghost")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Token routes
# ---------------------------------------------------------------------------


def test_create_token_returns_token(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    writer.create = AsyncMock(
        return_value={
            "row": _token_row(),
            "conflict": False,
            "created": True,
        }
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"TokenWriter": lambda _conn: writer},
    )
    resp = client.post(
        "/api/design-system/tokens",
        json={"family": "color", "name": "brand/500", "value": {"hex": "#4f46e5"}},
    )
    assert resp.status_code == 200
    assert resp.json()["family"] == "color"


def test_create_token_409_on_value_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = AsyncMock()
    writer.create = AsyncMock(
        return_value={
            "row": _token_row(value={"hex": "#000000"}),
            "conflict": True,
            "created": False,
        }
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"TokenWriter": lambda _conn: writer},
    )
    resp = client.post(
        "/api/design-system/tokens",
        json={"family": "color", "name": "brand/500", "value": {"hex": "#4f46e5"}},
    )
    assert resp.status_code == 409


def test_create_token_returns_existing_when_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same value as existing row → 200 OK with the existing token shape."""
    writer = AsyncMock()
    writer.create = AsyncMock(
        return_value={
            "row": _token_row(),
            "conflict": False,
            "created": False,
        }
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"TokenWriter": lambda _conn: writer},
    )
    resp = client.post(
        "/api/design-system/tokens",
        json={"family": "color", "name": "brand/500", "value": {"hex": "#4f46e5"}},
    )
    assert resp.status_code == 200


def test_delete_token_404_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    writer.soft_deprecate = AsyncMock(return_value=False)
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"TokenWriter": lambda _conn: writer},
    )
    resp = client.delete(f"/api/design-system/tokens/{uuid4()}")
    assert resp.status_code == 404


def test_delete_token_204_when_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = AsyncMock()
    writer.soft_deprecate = AsyncMock(return_value=True)
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"TokenWriter": lambda _conn: writer},
    )
    resp = client.delete(f"/api/design-system/tokens/{uuid4()}")
    assert resp.status_code == 204


# ---------------------------------------------------------------------------
# Junction routes
# ---------------------------------------------------------------------------


def _section_component_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "section_id": str(uuid4()),
        "component_id": str(uuid4()),
        "position": 1,
        "slot_name": None,
        "props_override": None,
        "agent_notes": None,
    }
    row.update(overrides)
    return row


def test_add_section_component_returns_201(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = AsyncMock()
    writer.add = AsyncMock(return_value=_section_component_row(position=3))
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"SectionComponentRestWriter": lambda _c: writer},
    )
    resp = client.post(
        "/api/design-system/sections/sec/components",
        json={"component_slug": "c-1"},
    )
    assert resp.status_code == 201
    assert resp.json()["position"] == 3


def test_reorder_section_components_returns_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = AsyncMock()
    rows = [
        _section_component_row(position=1),
        _section_component_row(position=2),
    ]
    writer.reorder = AsyncMock(return_value=rows)
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"SectionComponentRestWriter": lambda _c: writer},
    )
    resp = client.post(
        "/api/design-system/sections/sec/components/reorder",
        json={"ordered_junction_ids": [str(uuid4()), str(uuid4())]},
    )
    assert resp.status_code == 200
    assert len(resp.json()) == 2


def test_reorder_422_on_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.writers import WriterError

    writer = AsyncMock()
    writer.reorder = AsyncMock(
        side_effect=WriterError(
            category="client",
            code="incomplete_reorder",
            message="reorder is missing 1 sibling(s).",
        )
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"SectionComponentRestWriter": lambda _c: writer},
    )
    resp = client.post(
        "/api/design-system/sections/sec/components/reorder",
        json={"ordered_junction_ids": [str(uuid4())]},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "incomplete_reorder"


def test_patch_section_component_position_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.design_system.writers import WriterError

    writer = AsyncMock()
    writer.patch = AsyncMock(
        side_effect=WriterError(
            category="client",
            code="position_taken",
            message="Target position is already taken.",
        )
    )
    client = _make_client(
        monkeypatch,
        user={"email": "abhirup@abhirupghosh.com"},
        writer_overrides={"SectionComponentRestWriter": lambda _c: writer},
    )
    resp = client.patch(
        f"/api/design-system/section-components/{uuid4()}",
        json={"position": 1},
    )
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "position_taken"
