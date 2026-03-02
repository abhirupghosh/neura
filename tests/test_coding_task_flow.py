"""Tests for CodingTaskFlow (NEURA-287, NEURA-343)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.flows.base import NormalizedEvent
from neura.flows.coding_task import (
    CodingTaskFlow,
    _extract_task_description,
    _generate_branch_name,
)
from neura.memory.types import CascadedMemory
from neura.projects.context import ProjectContext, ProjectContextError

# -----------------------------------------------------------------
# Unit helpers
# -----------------------------------------------------------------


def _make_event(
    source: str = "slack",
    event_type: str = "app_mention",
    action: str = "created",
    text: str = "implement user login",
    **extra_payload: object,
) -> NormalizedEvent:
    payload: dict = {"text": text, "channel": "C123", **extra_payload}
    return NormalizedEvent(
        source=source,
        event_type=event_type,
        action=action,
        repo_owner="test-org",
        repo_name="test-repo",
        payload=payload,
    )


def _make_project_context() -> ProjectContext:
    return ProjectContext(
        project_id="proj-1",
        notion_root_page_id="page-abc",
        linear_project_id="lin-1",
        allowed_notion_page_ids=frozenset(),
        repo_bindings=(),
    )


# -----------------------------------------------------------------
# Tests: matching
# -----------------------------------------------------------------


class TestMatches:
    def test_matches_slack_mention_with_coding_keyword(self) -> None:
        flow = CodingTaskFlow()
        event = _make_event(text="implement a new feature")
        assert flow.matches(event) is True

    def test_does_not_match_slack_greeting(self) -> None:
        flow = CodingTaskFlow()
        event = _make_event(text="hello there")
        assert flow.matches(event) is False

    def test_matches_linear_issue_created(self) -> None:
        flow = CodingTaskFlow()
        event = _make_event(source="linear", event_type="issue", action="created")
        assert flow.matches(event) is True

    def test_does_not_match_github_event(self) -> None:
        flow = CodingTaskFlow()
        event = _make_event(source="github", event_type="push", action="pushed")
        assert flow.matches(event) is False


# -----------------------------------------------------------------
# Tests: helpers
# -----------------------------------------------------------------


class TestHelpers:
    def test_generate_branch_name(self) -> None:
        branch = _generate_branch_name("my-task-123")
        assert branch.startswith("neura/my-task-123-")
        assert len(branch) > len("neura/my-task-123-")

    def test_extract_task_description_slack(self) -> None:
        event = _make_event(text="implement user login")
        desc = _extract_task_description(event)
        assert desc == "implement user login"

    def test_extract_task_description_linear(self) -> None:
        event = _make_event(
            source="linear",
            event_type="issue",
            action="created",
            text="",
        )
        event.payload["title"] = "Add dark mode"
        event.payload["description"] = "Support dark mode toggle"
        desc = _extract_task_description(event)
        assert "Add dark mode" in desc
        assert "Support dark mode toggle" in desc


# -----------------------------------------------------------------
# Tests: execute
# -----------------------------------------------------------------


class TestExecute:
    @pytest.fixture()
    def github_mock(self) -> AsyncMock:
        client = AsyncMock()
        client.create_pull_request.return_value = {
            "number": 42,
            "html_url": "https://github.com/test-org/test-repo/pull/42",
        }
        return client

    @pytest.fixture()
    def slack_mock(self) -> AsyncMock:
        return AsyncMock()

    async def test_creates_pr_on_success(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = CodingTaskFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_event(text="implement feature X")
        result = await flow.execute(event, {"default_branch": "main"})

        assert result.success is True
        assert "pull/42" in result.output
        github_mock.create_pull_request.assert_awaited_once()

    async def test_posts_slack_status(self, github_mock: AsyncMock, slack_mock: AsyncMock) -> None:
        flow = CodingTaskFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_event(text="add new endpoint")
        await flow.execute(event, {})

        # Should have posted at least the initial status + completion
        assert slack_mock.post_message.call_count >= 2

    async def test_returns_error_when_no_github(self) -> None:
        flow = CodingTaskFlow()
        event = _make_event(text="implement something")
        result = await flow.execute(event, {})

        assert result.success is False
        assert "GitHubClient" in (result.error or "")

    async def test_handles_github_failure(self, slack_mock: AsyncMock) -> None:
        github_mock = AsyncMock()
        github_mock.create_pull_request.side_effect = RuntimeError("API down")

        flow = CodingTaskFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_event(text="fix bug")
        result = await flow.execute(event, {})

        assert result.success is False
        assert "API down" in (result.error or "")

    async def test_uses_lifecycle_manager(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        lifecycle = AsyncMock()
        agent_result = MagicMock()
        agent_result.success = True
        agent_result.output = "Done"
        agent_result.error = None
        agent_result.duration_seconds = 3.0
        lifecycle.spawn.return_value = ("agent-1", agent_result)

        flow = CodingTaskFlow(
            github_client=github_mock,
            slack_client=slack_mock,
            lifecycle_manager=lifecycle,
        )
        event = _make_event(text="create new module")
        context = {"working_dir": "/tmp/test"}
        result = await flow.execute(event, context)

        assert result.success is True
        lifecycle.spawn.assert_awaited_once()


# -----------------------------------------------------------------
# Tests: project scoping integration (NEURA-343)
# -----------------------------------------------------------------


class TestProjectScopingIntegration:
    """Verify project scoping is wired into CodingTaskFlow."""

    @pytest.fixture()
    def project_context(self) -> ProjectContext:
        return _make_project_context()

    @pytest.fixture()
    def github_mock(self) -> AsyncMock:
        client = AsyncMock()
        client.create_pull_request.return_value = {
            "number": 99,
            "html_url": "https://github.com/test-org/test-repo/pull/99",
        }
        return client

    @pytest.fixture()
    def tool_executor_mock(self) -> AsyncMock:
        return AsyncMock()

    async def test_loads_project_context_when_project_id_present(
        self, github_mock: AsyncMock, project_context: ProjectContext
    ) -> None:
        loader = AsyncMock(return_value=project_context)

        flow = CodingTaskFlow(
            github_client=github_mock,
            project_context_loader=loader,
        )
        event = _make_event(text="implement feature", project_id="proj-1")
        await flow.execute(event, {})

        loader.assert_awaited_once()
        call_args = loader.call_args
        assert call_args[0][0] == "proj-1"

    @patch("neura.flows.coding_task.load_memory", new_callable=AsyncMock)
    async def test_injects_memory_into_prompt(
        self,
        mock_load_memory: AsyncMock,
        github_mock: AsyncMock,
        project_context: ProjectContext,
    ) -> None:
        memory = CascadedMemory()
        memory.add_layer("L1", "Use REST API v2", "project_notes")
        mock_load_memory.return_value = memory

        loader = AsyncMock(return_value=project_context)
        lifecycle = AsyncMock()
        agent_result = MagicMock(success=True, output="Done", error=None, duration_seconds=1.0)
        lifecycle.spawn.return_value = ("agent-1", agent_result)

        flow = CodingTaskFlow(
            github_client=github_mock,
            lifecycle_manager=lifecycle,
            project_context_loader=loader,
        )
        event = _make_event(text="implement feature", project_id="proj-1")
        await flow.execute(event, {"working_dir": "/tmp/test"})

        # Verify the prompt sent to the agent includes memory context
        lifecycle.spawn.assert_awaited_once()
        prompt_arg = lifecycle.spawn.call_args[0][1]
        assert "Project Context" in prompt_arg
        assert "Use REST API v2" in prompt_arg

    @patch("neura.flows.coding_task.GatedToolExecutor")
    @patch("neura.flows.coding_task.ProjectToolGate")
    async def test_wraps_tool_executor_with_gate(
        self,
        mock_gate_cls: MagicMock,
        mock_gated_cls: MagicMock,
        github_mock: AsyncMock,
        project_context: ProjectContext,
        tool_executor_mock: AsyncMock,
    ) -> None:
        loader = AsyncMock(return_value=project_context)

        flow = CodingTaskFlow(
            github_client=github_mock,
            project_context_loader=loader,
            tool_executor=tool_executor_mock,
        )
        event = _make_event(text="implement feature", project_id="proj-1")
        await flow.execute(event, {})

        mock_gate_cls.assert_called_once_with(project_context)
        mock_gated_cls.assert_called_once_with(tool_executor_mock, mock_gate_cls.return_value)

    @patch("neura.flows.coding_task.write_run_journal", new_callable=AsyncMock)
    @patch("neura.flows.coding_task.update_issue_scratchpad", new_callable=AsyncMock)
    async def test_fires_writeback_after_agent(
        self,
        mock_scratchpad: AsyncMock,
        mock_journal: AsyncMock,
        github_mock: AsyncMock,
        project_context: ProjectContext,
        tool_executor_mock: AsyncMock,
    ) -> None:
        loader = AsyncMock(return_value=project_context)
        lifecycle = AsyncMock()
        agent_result = MagicMock(
            success=True, output="Changes applied", error=None, duration_seconds=2.0
        )
        lifecycle.spawn.return_value = ("agent-1", agent_result)

        flow = CodingTaskFlow(
            github_client=github_mock,
            lifecycle_manager=lifecycle,
            project_context_loader=loader,
            tool_executor=tool_executor_mock,
        )
        event = _make_event(text="implement feature", project_id="proj-1")

        await flow.execute(event, {"working_dir": "/tmp/test"})
        # Allow the background task to complete
        await asyncio.sleep(0.05)

        mock_journal.assert_awaited_once()
        mock_scratchpad.assert_awaited_once()

    async def test_skips_scoping_when_no_project_id(self, github_mock: AsyncMock) -> None:
        loader = AsyncMock()

        flow = CodingTaskFlow(
            github_client=github_mock,
            project_context_loader=loader,
        )
        event = _make_event(text="implement feature")
        await flow.execute(event, {})

        loader.assert_not_awaited()

    async def test_continues_when_project_context_fails(self, github_mock: AsyncMock) -> None:
        loader = AsyncMock(side_effect=ProjectContextError("DB down"))

        flow = CodingTaskFlow(
            github_client=github_mock,
            project_context_loader=loader,
        )
        event = _make_event(text="implement feature", project_id="proj-1")
        result = await flow.execute(event, {})

        # Flow should succeed (PR creation) despite project context failure
        assert result.success is True
        loader.assert_awaited_once()

    async def test_backward_compatible_without_project_id(self, github_mock: AsyncMock) -> None:
        """Verify existing behavior is unchanged when no project_id is present."""
        slack_mock = AsyncMock()
        flow = CodingTaskFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_event(text="implement feature X")
        result = await flow.execute(event, {"default_branch": "main"})

        assert result.success is True
        assert "pull/99" in result.output
        github_mock.create_pull_request.assert_awaited_once()
