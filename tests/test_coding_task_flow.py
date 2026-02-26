"""Tests for CodingTaskFlow (NEURA-287)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.flows.base import NormalizedEvent
from neura.flows.coding_task import (
    CodingTaskFlow,
    _extract_task_description,
    _generate_branch_name,
)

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
        event.payload["data"] = {
            "title": "Add dark mode",
            "description": "Support dark mode toggle",
        }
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

    async def test_posts_slack_status(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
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
