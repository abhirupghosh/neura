"""Tests for the Slack Mention flow (streaming agent version)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from neura.agents.base import AgentResult
from neura.flows.base import NormalizedEvent
from neura.flows.slack_mention import SlackMentionFlow


class TestSlackMentionFlowMatches:
    def test_matches_slack_app_mention(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={"text": "hello"},
        )
        assert flow.matches(event) is True

    def test_matches_slack_group_message(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="group_message",
            payload={"text": "hello"},
        )
        assert flow.matches(event) is True

    def test_does_not_match_github(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="github",
            event_type="app_mention",
            action="mention",
        )
        assert flow.matches(event) is False

    def test_does_not_match_slack_message(self) -> None:
        flow = SlackMentionFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="sent",
        )
        assert flow.matches(event) is False


class TestSlackMentionFlowExecute:
    @pytest.fixture
    def flow(self) -> SlackMentionFlow:
        return SlackMentionFlow()

    @pytest.fixture
    def mention_event(self) -> NormalizedEvent:
        return NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={
                "channel": "C001",
                "user": "U999",
                "text": "hello Neura",
                "ts": "111.222",
                "thread_ts": "111.222",
            },
        )

    @pytest.fixture
    def mock_slack_client(self) -> AsyncMock:
        client = AsyncMock()
        client.post_message.return_value = {"ok": True, "ts": "1234.5678"}
        client.update_message.return_value = {"ok": True}
        return client

    @pytest.fixture
    def mock_lifecycle(self) -> AsyncMock:
        lifecycle = AsyncMock()
        lifecycle.spawn_streaming.return_value = (
            "agent-123",
            AgentResult(
                output="Hello! I'm Neura.",
                exit_code=0,
                duration_seconds=1.5,
                backend="claude-agent-sdk",
            ),
        )
        return lifecycle

    async def test_execute_with_streaming_agent(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
        mock_lifecycle: AsyncMock,
        tmp_path: Path,
    ) -> None:
        context = {
            "slack_client": mock_slack_client,
            "lifecycle_manager": mock_lifecycle,
            "work_dir": str(tmp_path),
        }
        result = await flow.execute(mention_event, context)

        assert result.success is True
        assert result.output == "Hello! I'm Neura."
        mock_lifecycle.spawn_streaming.assert_called_once()
        call_args = mock_lifecycle.spawn_streaming.call_args
        assert call_args[0][0] == "neura"  # agent_name
        assert call_args[0][1] == "hello Neura"  # prompt = event text

    async def test_execute_without_lifecycle_manager(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
    ) -> None:
        context = {"slack_client": mock_slack_client}
        result = await flow.execute(mention_event, context)

        assert result.success is False
        assert "not available" in (result.error or "")

    async def test_execute_without_slack_client(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        mock_lifecycle: AsyncMock,
    ) -> None:
        context = {"lifecycle_manager": mock_lifecycle}
        result = await flow.execute(mention_event, context)

        assert result.success is False

    async def test_execute_agent_failure(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
        tmp_path: Path,
    ) -> None:
        lifecycle = AsyncMock()
        lifecycle.spawn_streaming.side_effect = RuntimeError("agent crashed")

        context = {
            "slack_client": mock_slack_client,
            "lifecycle_manager": lifecycle,
            "work_dir": str(tmp_path),
        }
        result = await flow.execute(mention_event, context)

        assert result.success is False
        assert "agent crashed" in (result.error or "")

    async def test_flow_properties(self, flow: SlackMentionFlow) -> None:
        assert flow.name == "slack-mention"
        assert "Slack" in flow.description

    async def test_execute_creates_work_dir(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
        mock_lifecycle: AsyncMock,
        tmp_path: Path,
    ) -> None:
        work_dir = tmp_path / "nonexistent"
        context = {
            "slack_client": mock_slack_client,
            "lifecycle_manager": mock_lifecycle,
            "work_dir": str(work_dir),
        }
        await flow.execute(mention_event, context)
        assert work_dir.exists()
