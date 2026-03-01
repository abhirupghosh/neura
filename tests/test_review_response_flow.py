"""Tests for ReviewResponseFlow (NEURA-288, NEURA-289, NEURA-343)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.flows.base import NormalizedEvent
from neura.flows.review_response import (
    ReviewResponseFlow,
    parse_review_intent,
)
from neura.memory.types import CascadedMemory
from neura.projects.context import ProjectContext, ProjectContextError


def _make_review_event(
    event_type: str = "pull_request_review_comment",
    action: str = "created",
    comment_body: str = "Please fix the naming",
    review_state: str = "",
    comment_id: int = 100,
    file_path: str = "src/main.py",
    diff_hunk: str = "@@ -1,5 +1,5 @@\n-old\n+new",
    pr_number: int = 42,
    **extra_payload: object,
) -> NormalizedEvent:
    payload: dict = {
        "pull_request": {
            "number": pr_number,
            "head": {"ref": "feature/test", "sha": "abc123"},
        },
        "comment": {
            "id": comment_id,
            "body": comment_body,
            "path": file_path,
            "diff_hunk": diff_hunk,
        },
        **extra_payload,
    }
    if event_type == "pull_request_review":
        payload["review"] = {
            "body": comment_body,
            "state": review_state,
            "user": {"login": "reviewer1"},
        }
    return NormalizedEvent(
        source="github",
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
# Tests: parse_review_intent
# -----------------------------------------------------------------


class TestParseReviewIntent:
    def test_approved_state(self) -> None:
        assert parse_review_intent("LGTM", "approved") == "approve"

    def test_changes_requested_state(self) -> None:
        assert parse_review_intent("Fix this", "changes_requested") == "fix"

    def test_lgtm_body(self) -> None:
        assert parse_review_intent("LGTM, ship it") == "approve"

    def test_fix_body(self) -> None:
        assert parse_review_intent("Please fix the indentation") == "fix"

    def test_nit_body(self) -> None:
        assert parse_review_intent("nit: use snake_case here") == "fix"

    def test_question_body(self) -> None:
        assert parse_review_intent("Why did you choose this approach?") == "question"

    def test_empty_body(self) -> None:
        assert parse_review_intent("") == "acknowledge"

    def test_generic_comment(self) -> None:
        assert parse_review_intent("Interesting approach") == "acknowledge"


# -----------------------------------------------------------------
# Tests: matching
# -----------------------------------------------------------------


class TestMatches:
    def test_matches_review_comment_created(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event()
        assert flow.matches(event) is True

    def test_matches_review_submitted(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event(event_type="pull_request_review", action="submitted")
        assert flow.matches(event) is True

    def test_does_not_match_non_github(self) -> None:
        flow = ReviewResponseFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="pull_request_review_comment",
            action="created",
        )
        assert flow.matches(event) is False

    def test_does_not_match_wrong_action(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event(action="deleted")
        assert flow.matches(event) is False


# -----------------------------------------------------------------
# Tests: execute
# -----------------------------------------------------------------


class TestExecute:
    @pytest.fixture()
    def github_mock(self) -> AsyncMock:
        client = AsyncMock()
        client.reply_to_review_comment.return_value = {"id": 200}
        client.post_issue_comment.return_value = {"id": 1}
        return client

    @pytest.fixture()
    def slack_mock(self) -> AsyncMock:
        return AsyncMock()

    async def test_fix_intent_posts_reply(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = ReviewResponseFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_review_event(comment_body="Please fix the naming")
        result = await flow.execute(event, {"slack_channel": "C123"})

        assert result.success is True
        github_mock.reply_to_review_comment.assert_awaited_once()
        assert await flow.get_review_round("test-org/test-repo#42") == 1

    async def test_approve_intent_acknowledged(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = ReviewResponseFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_review_event(
            event_type="pull_request_review",
            action="submitted",
            review_state="approved",
            comment_body="LGTM",
        )
        result = await flow.execute(event, {"slack_channel": "C123"})

        assert result.success is True
        assert "approved" in result.output.lower()

    async def test_question_intent_replies(self, github_mock: AsyncMock) -> None:
        flow = ReviewResponseFlow(github_client=github_mock)
        event = _make_review_event(comment_body="Why this approach?")
        result = await flow.execute(event, {})

        assert result.success is True
        github_mock.reply_to_review_comment.assert_awaited_once()

    async def test_multiple_review_rounds(self, github_mock: AsyncMock) -> None:
        flow = ReviewResponseFlow(github_client=github_mock)

        # Round 1
        event1 = _make_review_event(comment_body="Please fix this")
        await flow.execute(event1, {})
        assert await flow.get_review_round("test-org/test-repo#42") == 1

        # Round 2
        event2 = _make_review_event(comment_body="Can you also fix that")
        await flow.execute(event2, {})
        assert await flow.get_review_round("test-org/test-repo#42") == 2

    async def test_returns_error_when_no_github(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event(comment_body="Please fix")
        result = await flow.execute(event, {})

        assert result.success is False
        assert "GitHubClient" in (result.error or "")

    async def test_no_pr_number_returns_error(self) -> None:
        flow = ReviewResponseFlow(github_client=AsyncMock())
        event = NormalizedEvent(
            source="github",
            event_type="pull_request_review_comment",
            action="created",
            repo_owner="o",
            repo_name="r",
            payload={"comment": {"body": "fix"}, "pull_request": {}},
        )
        result = await flow.execute(event, {})
        assert result.success is False
        assert "PR number" in (result.error or "")


# -----------------------------------------------------------------
# Tests: project scoping integration (NEURA-343)
# -----------------------------------------------------------------


class TestProjectScopingIntegration:
    """Verify project scoping is wired into ReviewResponseFlow."""

    @pytest.fixture()
    def project_context(self) -> ProjectContext:
        return _make_project_context()

    @pytest.fixture()
    def github_mock(self) -> AsyncMock:
        client = AsyncMock()
        client.reply_to_review_comment.return_value = {"id": 200}
        client.post_issue_comment.return_value = {"id": 1}
        return client

    @pytest.fixture()
    def tool_executor_mock(self) -> AsyncMock:
        return AsyncMock()

    async def test_loads_project_context_when_project_id_present(
        self, github_mock: AsyncMock, project_context: ProjectContext
    ) -> None:
        loader = AsyncMock(return_value=project_context)

        flow = ReviewResponseFlow(
            github_client=github_mock,
            project_context_loader=loader,
        )
        event = _make_review_event(project_id="proj-1")
        await flow.execute(event, {})

        loader.assert_awaited_once()
        call_args = loader.call_args
        assert call_args[0][0] == "proj-1"

    @patch("neura.flows.review_response.load_memory", new_callable=AsyncMock)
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

        flow = ReviewResponseFlow(
            github_client=github_mock,
            lifecycle_manager=lifecycle,
            project_context_loader=loader,
        )
        event = _make_review_event(project_id="proj-1")
        await flow.execute(event, {"working_dir": "/tmp/test"})

        # Verify the prompt sent to the agent includes memory context
        lifecycle.spawn.assert_awaited_once()
        prompt_arg = lifecycle.spawn.call_args[0][1]
        assert "Project Context" in prompt_arg
        assert "Use REST API v2" in prompt_arg

    @patch("neura.flows.review_response.GatedToolExecutor")
    @patch("neura.flows.review_response.ProjectToolGate")
    async def test_wraps_tool_executor_with_gate(
        self,
        mock_gate_cls: MagicMock,
        mock_gated_cls: MagicMock,
        github_mock: AsyncMock,
        project_context: ProjectContext,
        tool_executor_mock: AsyncMock,
    ) -> None:
        loader = AsyncMock(return_value=project_context)

        flow = ReviewResponseFlow(
            github_client=github_mock,
            project_context_loader=loader,
            tool_executor=tool_executor_mock,
        )
        event = _make_review_event(project_id="proj-1")
        await flow.execute(event, {})

        mock_gate_cls.assert_called_once_with(project_context)
        mock_gated_cls.assert_called_once_with(tool_executor_mock, mock_gate_cls.return_value)

    @patch("neura.flows.review_response.write_run_journal", new_callable=AsyncMock)
    @patch("neura.flows.review_response.update_issue_scratchpad", new_callable=AsyncMock)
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
            success=True, output="Fix applied", error=None, duration_seconds=2.0
        )
        lifecycle.spawn.return_value = ("agent-1", agent_result)

        flow = ReviewResponseFlow(
            github_client=github_mock,
            lifecycle_manager=lifecycle,
            project_context_loader=loader,
            tool_executor=tool_executor_mock,
        )
        event = _make_review_event(project_id="proj-1")

        await flow.execute(event, {"working_dir": "/tmp/test"})
        # Allow the background task to complete
        await asyncio.sleep(0.05)

        mock_journal.assert_awaited_once()
        mock_scratchpad.assert_awaited_once()

    async def test_skips_scoping_when_no_project_id(self, github_mock: AsyncMock) -> None:
        loader = AsyncMock()

        flow = ReviewResponseFlow(
            github_client=github_mock,
            project_context_loader=loader,
        )
        event = _make_review_event()
        await flow.execute(event, {})

        loader.assert_not_awaited()

    async def test_continues_when_project_context_fails(self, github_mock: AsyncMock) -> None:
        loader = AsyncMock(side_effect=ProjectContextError("DB down"))

        flow = ReviewResponseFlow(
            github_client=github_mock,
            project_context_loader=loader,
        )
        event = _make_review_event(project_id="proj-1")
        result = await flow.execute(event, {})

        # Flow should succeed (reply posted) despite project context failure
        assert result.success is True
        loader.assert_awaited_once()

    async def test_backward_compatible_without_project_id(self, github_mock: AsyncMock) -> None:
        """Verify existing behavior is unchanged when no project_id is present."""
        slack_mock = AsyncMock()
        flow = ReviewResponseFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_review_event(comment_body="Please fix the naming")
        result = await flow.execute(event, {"slack_channel": "C123"})

        assert result.success is True
        github_mock.reply_to_review_comment.assert_awaited_once()
