"""Tests for ProjectConstructFlow (NEURA-340)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

from neura.events.normalized import NormalizedEvent
from neura.flows.project_construct import ProjectConstructFlow

_DEFAULT_PAYLOAD: dict[str, str] = {
    "project_slug": "test-project",
    "linear_project_id": "lin-123",
    "notion_root_page_id": "notion-456",
    "team_id": "team-1",
}


def _make_event(payload: dict | None = None) -> NormalizedEvent:
    """Create a NormalizedEvent for project_create."""
    return NormalizedEvent(
        source="api",
        event_type="project_create",
        action="create",
        payload=_DEFAULT_PAYLOAD if payload is None else payload,
    )


class TestProjectConstructFlowProperties:
    """Test basic flow properties and matching."""

    def test_name(self) -> None:
        flow = ProjectConstructFlow()
        assert flow.name == "project_construct"

    def test_description(self) -> None:
        flow = ProjectConstructFlow()
        assert "project" in flow.description.lower()

    def test_matches_project_create(self) -> None:
        flow = ProjectConstructFlow()
        event = _make_event()
        assert flow.matches(event) is True

    def test_does_not_match_other_events(self) -> None:
        flow = ProjectConstructFlow()
        event = NormalizedEvent(
            source="github",
            event_type="push",
            action="push",
            payload={},
        )
        assert flow.matches(event) is False

    def test_does_not_match_pull_request(self) -> None:
        flow = ProjectConstructFlow()
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            payload={},
        )
        assert flow.matches(event) is False


class TestProjectConstructFlowValidation:
    """Test input validation in execute()."""

    @pytest.mark.asyncio
    async def test_missing_slug_returns_error(self) -> None:
        flow = ProjectConstructFlow()
        event = _make_event({
            "linear_project_id": "lin",
            "notion_root_page_id": "n",
        })
        result = await flow.execute(event, {})
        assert result.success is False
        assert result.error is not None
        assert "project_slug" in result.error

    @pytest.mark.asyncio
    async def test_missing_linear_id_returns_error(self) -> None:
        flow = ProjectConstructFlow()
        event = _make_event({
            "project_slug": "test",
            "notion_root_page_id": "n",
        })
        result = await flow.execute(event, {})
        assert result.success is False
        assert result.error is not None
        assert "linear_project_id" in result.error

    @pytest.mark.asyncio
    async def test_missing_notion_id_returns_error(self) -> None:
        flow = ProjectConstructFlow()
        event = _make_event({
            "project_slug": "test",
            "linear_project_id": "lin",
        })
        result = await flow.execute(event, {})
        assert result.success is False
        assert result.error is not None
        assert "notion_root_page_id" in result.error

    @pytest.mark.asyncio
    async def test_missing_ids_returns_error(self) -> None:
        flow = ProjectConstructFlow()
        event = _make_event({"project_slug": "test"})
        result = await flow.execute(event, {})
        assert result.success is False
        assert result.error is not None
        assert "linear_project_id" in result.error

    @pytest.mark.asyncio
    async def test_empty_payload_returns_error(self) -> None:
        flow = ProjectConstructFlow()
        event = _make_event({})
        result = await flow.execute(event, {})
        assert result.success is False


class TestProjectConstructFlowExecution:
    """Test the full execution pipeline."""

    @pytest.mark.asyncio
    async def test_full_flow_success(self, tmp_path: object) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock()

        flow = ProjectConstructFlow(db_pool=db_pool)
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        assert "successfully" in result.output
        assert "test-project" in result.output

    @pytest.mark.asyncio
    async def test_db_record_created(self, tmp_path: object) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock()

        flow = ProjectConstructFlow(db_pool=db_pool)
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        db_pool.execute.assert_called_once()

    @pytest.mark.asyncio
    async def test_flow_without_db_pool(self, tmp_path: object) -> None:
        flow = ProjectConstructFlow()
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        assert "db_record" in result.output

    @pytest.mark.asyncio
    async def test_flow_result_has_duration(
        self, tmp_path: object
    ) -> None:
        flow = ProjectConstructFlow()
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )
        assert result.duration_seconds >= 0

    @pytest.mark.asyncio
    async def test_workspace_directories_created(
        self, tmp_path: object
    ) -> None:
        flow = ProjectConstructFlow()
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        # Workspace contains a project-id dir with repos/ and .neura/
        import os

        workspace_dirs = os.listdir(str(tmp_path))
        assert len(workspace_dirs) == 1
        project_dir = tmp_path / workspace_dirs[0]  # type: ignore[operator]
        assert (project_dir / "repos").is_dir()
        assert (project_dir / ".neura").is_dir()

    @pytest.mark.asyncio
    async def test_manifest_written(self, tmp_path: object) -> None:
        flow = ProjectConstructFlow()
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True

        import os

        workspace_dirs = os.listdir(str(tmp_path))
        project_dir = tmp_path / workspace_dirs[0]  # type: ignore[operator]
        manifest_path = project_dir / ".neura" / "project.yaml"
        assert manifest_path.exists()

        manifest = yaml.safe_load(manifest_path.read_text())
        assert manifest["linear_project_id"] == "lin-123"
        assert manifest["notion_root_page_id"] == "notion-456"

    @pytest.mark.asyncio
    async def test_steps_completed_list(
        self, tmp_path: object
    ) -> None:
        flow = ProjectConstructFlow()
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        assert "db_record" in result.output
        assert "workspace" in result.output
        assert "manifest" in result.output

    @pytest.mark.asyncio
    async def test_notion_scaffold_with_executor(
        self, tmp_path: object
    ) -> None:
        executor = AsyncMock()
        executor.execute = AsyncMock(
            return_value=MagicMock(
                output=json.dumps({"id": "page-1"}),
                error=None,
            )
        )

        flow = ProjectConstructFlow(tool_executor=executor)
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        assert "notion_scaffold" in result.output
        # scaffold_notion_project calls get_block_children + create_page per page
        assert executor.execute.call_count >= 1

    @pytest.mark.asyncio
    async def test_worktree_created_when_repo_name(
        self, tmp_path: object
    ) -> None:
        worktree_mgr = AsyncMock()
        worktree_mgr.create_worktree = AsyncMock(return_value={})

        event = _make_event({
            "project_slug": "test-project",
            "linear_project_id": "lin-123",
            "notion_root_page_id": "notion-456",
            "repo_name": "my-repo",
        })

        flow = ProjectConstructFlow(worktree_manager=worktree_mgr)
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        assert "worktree" in result.output
        worktree_mgr.create_worktree.assert_called_once_with(
            "neura/project/test-project"
        )

    @pytest.mark.asyncio
    async def test_worktree_skipped_without_repo_name(
        self, tmp_path: object
    ) -> None:
        worktree_mgr = AsyncMock()

        flow = ProjectConstructFlow(worktree_manager=worktree_mgr)
        event = _make_event()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True
        assert "worktree" not in result.output
        worktree_mgr.create_worktree.assert_not_called()

    @pytest.mark.asyncio
    async def test_exception_returns_failure(self) -> None:
        db_pool = AsyncMock()
        db_pool.execute = AsyncMock(
            side_effect=RuntimeError("db down")
        )

        flow = ProjectConstructFlow(db_pool=db_pool)
        event = _make_event()
        result = await flow.execute(event, {})

        assert result.success is False
        assert result.error is not None
        assert "Project construction failed" in result.error
        assert result.duration_seconds >= 0

    @pytest.mark.asyncio
    async def test_manifest_includes_repo_binding(
        self, tmp_path: object
    ) -> None:
        event = _make_event({
            "project_slug": "test-project",
            "linear_project_id": "lin-123",
            "notion_root_page_id": "notion-456",
            "repo_name": "my-repo",
        })

        flow = ProjectConstructFlow()
        result = await flow.execute(
            event, {"workspaces_root": str(tmp_path)}
        )

        assert result.success is True

        import os

        workspace_dirs = os.listdir(str(tmp_path))
        project_dir = tmp_path / workspace_dirs[0]  # type: ignore[operator]
        manifest_path = project_dir / ".neura" / "project.yaml"
        manifest = yaml.safe_load(manifest_path.read_text())

        assert len(manifest["repos"]) == 1
        assert manifest["repos"][0]["name"] == "my-repo"
        assert "neura/project/test-project" in manifest["repos"][0]["branch"]
