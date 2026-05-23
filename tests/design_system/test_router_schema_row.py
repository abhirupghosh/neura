"""Tests for ``GET /api/design-system/{plural}/{slug}/schema-row`` (NEURA-544).

The schema-row endpoint returns the raw canonical Postgres row + column
metadata so the workbench inspector can render a typed view. Registered
for all five hierarchy kinds (component / section / screen / page /
flow) via the dynamic loop.
"""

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


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    row: dict[str, Any] | None,
    columns: list[dict[str, Any]] | None = None,
) -> TestClient:
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    async def _fake_pool_or_503() -> object:
        return object()

    repo = AsyncMock()
    repo.fetch_row = AsyncMock(return_value=row)
    repo.introspect_columns = AsyncMock(return_value=columns or [])
    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)
    monkeypatch.setattr(ds_router, "SchemaRowRepo", lambda _pool: repo)

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.include_router(ds_router.router)
    return TestClient(app)


@pytest.mark.parametrize(
    "plural,kind",
    [
        ("components", "component"),
        ("sections", "section"),
        ("screens", "screen"),
        ("pages", "page"),
        ("flows", "flow"),
    ],
)
def test_schema_row_registered_for_all_five_kinds(
    plural: str,
    kind: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = {
        "id": str(uuid4()),
        "slug": "demo",
        "version": 3,
        "updated_at": "2024-05-01T00:00:00+00:00",
        "props_schema": {"variant": "primary"},
    }
    columns = [
        {"name": "id", "type": "uuid", "nullable": False, "is_jsonb": False, "fk_to": None},
        {"name": "slug", "type": "text", "nullable": False, "is_jsonb": False, "fk_to": None},
        {
            "name": "props_schema",
            "type": "jsonb",
            "nullable": True,
            "is_jsonb": True,
            "fk_to": None,
        },
    ]
    client = _make_client(monkeypatch, row=row, columns=columns)
    resp = client.get(f"/api/design-system/{plural}/demo/schema-row")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == kind
    assert body["row"]["slug"] == "demo"
    assert body["row"]["props_schema"] == {"variant": "primary"}
    assert body["version"] == 3
    assert body["updated_at"].startswith("2024-05-01")
    names = [c["name"] for c in body["columns"]]
    assert names == ["id", "slug", "props_schema"]
    jsonb_col = next(c for c in body["columns"] if c["name"] == "props_schema")
    assert jsonb_col["is_jsonb"] is True


def test_schema_row_404_when_slug_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _make_client(monkeypatch, row=None)
    resp = client.get("/api/design-system/components/ghost/schema-row")
    assert resp.status_code == 404


def test_schema_row_handles_missing_version_and_updated_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``version`` / ``updated_at`` are optional on the response model."""
    row = {"id": str(uuid4()), "slug": "x"}
    client = _make_client(monkeypatch, row=row, columns=[])
    resp = client.get("/api/design-system/flows/x/schema-row")
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] is None
    assert body["updated_at"] is None
    assert body["columns"] == []


def test_schema_row_exposes_fk_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """FK columns surface via the ``fk_to`` field for the inspector."""
    row = {"id": str(uuid4()), "slug": "topbar", "page_id": str(uuid4())}
    columns = [
        {"name": "page_id", "type": "uuid", "nullable": True, "is_jsonb": False, "fk_to": "pages"},
    ]
    client = _make_client(monkeypatch, row=row, columns=columns)
    resp = client.get("/api/design-system/screens/topbar/schema-row")
    assert resp.status_code == 200
    body = resp.json()
    assert body["columns"][0]["fk_to"] == "pages"
