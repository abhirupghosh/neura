"""Tests for ``GET /api/design-system/tokens/{token_id}`` (NEURA-545)."""

from __future__ import annotations

import sys
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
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


def _make_token_row(**overrides: Any) -> Any:
    from neura.design_system.models import Token

    row: dict[str, Any] = {
        "id": str(uuid4()),
        "family": "color",
        "name": "neutral-100",
        "value": {"hex": "#f5f5f5"},
        "description": "Lightest neutral",
        "usage_notes": None,
        "alias_of": None,
        "canonical_prototype_id": None,
        "created_at": "2024-01-01T00:00:00+00:00",
        "updated_at": "2024-01-01T00:00:00+00:00",
    }
    row.update(overrides)
    return Token.model_validate(row)


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    token: Any | None,
) -> TestClient:
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    async def _fake_pool_or_503() -> object:
        return object()

    repo = AsyncMock()
    repo.get_by_id = AsyncMock(return_value=token)
    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)
    monkeypatch.setattr(ds_router, "TokensRepo", lambda _pool: repo)

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.include_router(ds_router.router)
    return TestClient(app)


def test_get_token_returns_row(monkeypatch: pytest.MonkeyPatch) -> None:
    token = _make_token_row(name="brand-500", value={"hex": "#3b82f6"})
    client = _make_client(monkeypatch, token=token)
    resp = client.get(f"/api/design-system/tokens/{token.id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "brand-500"
    assert body["value"] == {"hex": "#3b82f6"}


def test_get_token_404_when_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _make_client(monkeypatch, token=None)
    resp = client.get(f"/api/design-system/tokens/{uuid4()}")
    assert resp.status_code == 404


def test_get_token_422_on_invalid_uuid(monkeypatch: pytest.MonkeyPatch) -> None:
    """FastAPI rejects a malformed UUID at the path-parameter layer."""
    client = _make_client(monkeypatch, token=None)
    resp = client.get("/api/design-system/tokens/not-a-uuid")
    assert resp.status_code == 422
