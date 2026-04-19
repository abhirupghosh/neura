"""Tests for ProjectContext dataclass and load_project_context loader."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from neura.projects.context import (
    ProjectContext,
    ProjectContextError,
    RepoBinding,
    load_project_context,
)


def _project_row(
    project_id: str = "proj-123",
    workspace_root: str = "",
) -> dict:
    return {
        "project_id": project_id,
        "project_slug": "test-project",
        "workspace_root": workspace_root,
    }


def _linear_integration(
    linear_project_id: str = "lin-456",
    linear_team_id: str = "team-1",
) -> dict:
    return {
        "integration_type": "linear",
        "config": json.dumps(
            {"linear_project_id": linear_project_id, "linear_team_id": linear_team_id}
        ),
    }


def _github_integration(
    repo_full_name: str = "org/repo1",
    default_branch: str = "main",
) -> dict:
    return {
        "integration_type": "github",
        "config": json.dumps(
            {"repo_full_name": repo_full_name, "default_branch": default_branch}
        ),
    }


def _pool_with_rows(project_rows: list[dict], integration_rows: list[dict]) -> AsyncMock:
    """Build an AsyncMock db_pool that returns project rows then integration rows."""
    db_pool = AsyncMock()
    db_pool.execute = AsyncMock(side_effect=[project_rows, integration_rows])
    return db_pool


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
    async def test_loads_project_with_integrations(self) -> None:
        db_pool = _pool_with_rows(
            [_project_row(workspace_root="/work/proj")],
            [_linear_integration(), _github_integration()],
        )

        ctx = await load_project_context("proj-123", db_pool)
        assert ctx.project_id == "proj-123"
        assert ctx.linear_project_id == "lin-456"
        assert ctx.linear_team_id == "team-1"
        assert ctx.github_repo_full_name == "org/repo1"
        assert ctx.github_default_branch == "main"
        assert len(ctx.repo_bindings) == 1
        assert ctx.repo_bindings[0].name == "org/repo1"
        assert ctx.repo_bindings[0].path == "/work/proj"

    @pytest.mark.asyncio
    async def test_no_repo_binding_without_workspace_root(self) -> None:
        db_pool = _pool_with_rows(
            [_project_row(workspace_root="")],
            [_github_integration()],
        )

        ctx = await load_project_context("proj-123", db_pool)
        assert ctx.github_repo_full_name == "org/repo1"
        assert ctx.repo_bindings == ()

    @pytest.mark.asyncio
    async def test_missing_project_in_db_raises(self) -> None:
        db_pool = _pool_with_rows([], [])

        with pytest.raises(ProjectContextError, match="not found"):
            await load_project_context("proj-123", db_pool)

    @pytest.mark.asyncio
    async def test_missing_integrations_returns_empty_strings(self) -> None:
        db_pool = _pool_with_rows([_project_row()], [])

        ctx = await load_project_context("proj-123", db_pool)
        assert ctx.linear_project_id == ""
        assert ctx.github_repo_full_name == ""

    @pytest.mark.asyncio
    async def test_malformed_integration_config_is_ignored(self) -> None:
        db_pool = _pool_with_rows(
            [_project_row()],
            [{"integration_type": "linear", "config": "not-json"}],
        )

        ctx = await load_project_context("proj-123", db_pool)
        assert ctx.linear_project_id == ""

    @pytest.mark.asyncio
    async def test_db_query_failure_raises(self) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(side_effect=RuntimeError("connection lost"))

        with pytest.raises(ProjectContextError, match="DB query failed"):
            await load_project_context("proj-123", db_pool)

    @pytest.mark.asyncio
    async def test_integration_config_as_dict(self) -> None:
        """Some DB adapters return JSON columns pre-parsed as dicts."""
        db_pool = _pool_with_rows(
            [_project_row()],
            [
                {
                    "integration_type": "linear",
                    "config": {"linear_project_id": "lin-dict", "linear_team_id": "t"},
                }
            ],
        )

        ctx = await load_project_context("proj-123", db_pool)
        assert ctx.linear_project_id == "lin-dict"
