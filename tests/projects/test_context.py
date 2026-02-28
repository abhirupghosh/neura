"""Tests for ProjectContext dataclass and load_project_context loader."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from neura.projects.context import (
    ProjectContext,
    ProjectContextError,
    RepoBinding,
    load_project_context,
)
from neura.projects.manifest import ProjectManifest, write_manifest
from neura.projects.manifest import RepoBinding as ManifestRepoBinding


def _make_db_row(
    project_id: str = "proj-123",
    linear_project_id: str = "lin-456",
    notion_root_page_id: str = "notion-789",
    allowed_notion_page_ids: str = "[]",
) -> dict:
    return {
        "project_id": project_id,
        "project_slug": "test-project",
        "linear_project_id": linear_project_id,
        "notion_root_page_id": notion_root_page_id,
        "allowed_notion_page_ids": allowed_notion_page_ids,
        "repo_bindings": "[]",
        "workspace_root": "",
        "branch_name": "",
    }


def _write_test_manifest(
    workspace_path: Path,
    project_id: str = "proj-123",
    linear_project_id: str = "lin-456",
    notion_root_page_id: str = "notion-789",
) -> None:
    manifest = ProjectManifest(
        project_id=project_id,
        linear_project_id=linear_project_id,
        notion_root_page_id=notion_root_page_id,
        repos=[ManifestRepoBinding(name="repo1", path="repos/repo1", branch="main")],
    )
    write_manifest(workspace_path, manifest)


class TestProjectContext:
    def test_frozen_rejects_attribute_assignment(self) -> None:
        ctx = ProjectContext(
            project_id="p1",
            notion_root_page_id="n1",
            linear_project_id="l1",
            allowed_notion_page_ids=frozenset(),
            repo_bindings=(),
        )
        with pytest.raises(AttributeError):
            ctx.project_id = "changed"  # type: ignore[misc]

    def test_repo_binding_frozen(self) -> None:
        rb = RepoBinding(name="r", path="/p", branch="main")
        with pytest.raises(AttributeError):
            rb.name = "changed"  # type: ignore[misc]

    @pytest.mark.asyncio
    async def test_loads_from_db_and_manifest(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(return_value=[_make_db_row()])
        _write_test_manifest(tmp_path)

        ctx = await load_project_context("proj-123", db_pool, tmp_path)
        assert ctx.project_id == "proj-123"
        assert ctx.linear_project_id == "lin-456"
        assert ctx.notion_root_page_id == "notion-789"
        assert len(ctx.repo_bindings) == 1
        assert ctx.repo_bindings[0].name == "repo1"

    @pytest.mark.asyncio
    async def test_drift_linear_project_id_raises(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(return_value=[_make_db_row(linear_project_id="lin-DIFFERENT")])
        _write_test_manifest(tmp_path)

        with pytest.raises(ProjectContextError, match="Drift detected"):
            await load_project_context("proj-123", db_pool, tmp_path)

    @pytest.mark.asyncio
    async def test_drift_notion_root_page_id_raises(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(
            return_value=[_make_db_row(notion_root_page_id="notion-DIFFERENT")]
        )
        _write_test_manifest(tmp_path)

        with pytest.raises(ProjectContextError, match="Drift detected"):
            await load_project_context("proj-123", db_pool, tmp_path)

    @pytest.mark.asyncio
    async def test_missing_project_in_db_raises(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(return_value=[])
        _write_test_manifest(tmp_path)

        with pytest.raises(ProjectContextError, match="not found"):
            await load_project_context("proj-123", db_pool, tmp_path)

    @pytest.mark.asyncio
    async def test_missing_manifest_raises(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(return_value=[_make_db_row()])
        # Don't write manifest

        with pytest.raises(ProjectContextError, match="manifest"):
            await load_project_context("proj-123", db_pool, tmp_path)

    @pytest.mark.asyncio
    async def test_allowed_notion_page_ids_loaded(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(
            return_value=[_make_db_row(allowed_notion_page_ids=json.dumps(["page-a", "page-b"]))]
        )
        _write_test_manifest(tmp_path)

        ctx = await load_project_context("proj-123", db_pool, tmp_path)
        assert ctx.allowed_notion_page_ids == frozenset({"page-a", "page-b"})

    @pytest.mark.asyncio
    async def test_db_query_failure_raises(self, tmp_path: Path) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(side_effect=RuntimeError("connection lost"))
        _write_test_manifest(tmp_path)

        with pytest.raises(ProjectContextError, match="DB query failed"):
            await load_project_context("proj-123", db_pool, tmp_path)

    @pytest.mark.asyncio
    async def test_allowed_notion_page_ids_as_list(self, tmp_path: Path) -> None:
        """When DB returns allowed_notion_page_ids as a list (not JSON string)."""
        row = _make_db_row()
        row["allowed_notion_page_ids"] = ["page-x", "page-y"]
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(return_value=[row])
        _write_test_manifest(tmp_path)

        ctx = await load_project_context("proj-123", db_pool, tmp_path)
        assert ctx.allowed_notion_page_ids == frozenset({"page-x", "page-y"})

    @pytest.mark.asyncio
    async def test_allowed_notion_page_ids_none(self, tmp_path: Path) -> None:
        """When DB returns allowed_notion_page_ids as None."""
        row = _make_db_row()
        row["allowed_notion_page_ids"] = None
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(return_value=[row])
        _write_test_manifest(tmp_path)

        ctx = await load_project_context("proj-123", db_pool, tmp_path)
        assert ctx.allowed_notion_page_ids == frozenset()
