"""Tests for ``GET /api/design-system/components/{slug}/stories`` (NEURA-544).

The stories endpoint reads a component's ``*.stories.tsx`` from a local
checkout of the ``design-system-schema`` repo. The contract:

- 404 when the slug doesn't resolve to a component.
- 200 with ``exists: false`` when the repo path isn't configured.
- 200 with ``exists: false`` when no stories file matches.
- 200 with the file contents when ``Button.stories.tsx`` (or a
  fallback suffix) exists next to ``component_path``.
- 200 with ``exists: false`` (never a 500) when a hostile
  ``component_path`` tries to escape the repo root.
"""

from __future__ import annotations

import sys
from pathlib import Path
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
    monkeypatch.delenv("DESIGN_SYSTEM_SCHEMA_REPO_PATH", raising=False)
    yield
    get_design_system_settings.cache_clear()


def _make_component_row(**overrides: Any) -> Any:
    from neura.design_system.models import Component

    row: dict[str, Any] = {
        "id": str(uuid4()),
        "slug": "button",
        "name": "Button",
        "when_used": "x",
        "how_behaves": "x",
        "interactions": "x",
        "information": "x",
        "category": "action",
        "tags": [],
        "component_path": "ui/Button/Button.tsx",
        "props_schema": None,
        "default_props": None,
        "storybook_ref": None,
        "description": None,
        "status": "approved",
        "version": 1,
    }
    row.update(overrides)
    return Component.model_validate(row)


def _make_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    component: Any | None,
) -> TestClient:
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    async def _fake_pool_or_503() -> object:
        return object()

    repo = AsyncMock()
    repo.get = AsyncMock(return_value=component)
    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)
    monkeypatch.setattr(ds_router, "ComponentsRepo", lambda _pool: repo)

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.include_router(ds_router.router)
    return TestClient(app)


def test_stories_404_when_slug_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _make_client(monkeypatch, component=None)
    resp = client.get("/api/design-system/components/ghost/stories")
    assert resp.status_code == 404


def test_stories_returns_empty_when_repo_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(monkeypatch, component=_make_component_row())
    resp = client.get("/api/design-system/components/button/stories")
    assert resp.status_code == 200
    body = resp.json()
    assert body["exists"] is False
    assert body["source"] == ""
    assert body["language"] == "tsx"
    # Still returns a stable path label so the UI can render it.
    assert body["path"]


def test_stories_returns_empty_when_component_path_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DESIGN_SYSTEM_SCHEMA_REPO_PATH", str(tmp_path))
    get_design_system_settings.cache_clear()
    client = _make_client(
        monkeypatch,
        component=_make_component_row(component_path=None),
    )
    resp = client.get("/api/design-system/components/button/stories")
    assert resp.status_code == 200
    body = resp.json()
    assert body["exists"] is False
    assert body["source"] == ""
    assert "button.stories.tsx" in body["path"]


def test_stories_returns_source_when_file_exists(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    component_path = "ui/Button/Button.tsx"
    story_rel = "ui/Button/Button.stories.tsx"
    story_abs = tmp_path / story_rel
    story_abs.parent.mkdir(parents=True)
    story_abs.write_text("export const Default = () => 'btn'\n", encoding="utf-8")

    monkeypatch.setenv("DESIGN_SYSTEM_SCHEMA_REPO_PATH", str(tmp_path))
    get_design_system_settings.cache_clear()
    client = _make_client(
        monkeypatch,
        component=_make_component_row(component_path=component_path),
    )
    resp = client.get("/api/design-system/components/button/stories")
    assert resp.status_code == 200
    body = resp.json()
    assert body["exists"] is True
    assert body["path"] == story_rel
    assert "export const Default" in body["source"]


def test_stories_falls_back_to_alternate_suffix(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``.stories.ts`` fallback is honoured when ``.stories.tsx`` doesn't exist."""
    component_path = "ui/Tag/Tag.tsx"
    story_rel = "ui/Tag/Tag.stories.ts"
    story_abs = tmp_path / story_rel
    story_abs.parent.mkdir(parents=True)
    story_abs.write_text("// stories.ts\n", encoding="utf-8")

    monkeypatch.setenv("DESIGN_SYSTEM_SCHEMA_REPO_PATH", str(tmp_path))
    get_design_system_settings.cache_clear()
    client = _make_client(
        monkeypatch,
        component=_make_component_row(slug="tag", component_path=component_path),
    )
    resp = client.get("/api/design-system/components/tag/stories")
    assert resp.status_code == 200
    body = resp.json()
    assert body["exists"] is True
    assert body["path"] == story_rel


def test_stories_rejects_path_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A ``component_path`` with ``..`` segments cannot escape the repo root."""
    sibling = tmp_path.parent / "outside"
    sibling.mkdir(exist_ok=True)
    (sibling / "Pwn.stories.tsx").write_text("secret", encoding="utf-8")

    monkeypatch.setenv("DESIGN_SYSTEM_SCHEMA_REPO_PATH", str(tmp_path))
    get_design_system_settings.cache_clear()
    client = _make_client(
        monkeypatch,
        component=_make_component_row(component_path="../outside/Pwn.tsx"),
    )
    resp = client.get("/api/design-system/components/button/stories")
    assert resp.status_code == 200
    body = resp.json()
    assert body["exists"] is False
    assert "secret" not in body["source"]
