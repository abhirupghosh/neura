"""Tests for the Slack Thread Reply flow."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from neura.agents.base import AgentResult
from neura.flows.base import NormalizedEvent
from neura.flows.slack_thread_reply import SlackThreadReplyFlow


class TestSlackThreadReplyFlowMatches:
    def test_matches_thread_reply(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="thread_reply",
            payload={"text": "follow-up question", "thread_ts": "100.100"},
        )
        assert flow.matches(event) is True

    def test_does_not_match_app_mention(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={"text": "hello"},
        )
        assert flow.matches(event) is False

    def test_does_not_match_non_thread_message(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="message",
            action="mention",
            payload={"text": "top-level message"},
        )
        assert flow.matches(event) is False

    def test_does_not_match_github(self) -> None:
        flow = SlackThreadReplyFlow()
        event = NormalizedEvent(
            source="github",
            event_type="message",
            action="thread_reply",
        )
        assert flow.matches(event) is False


class TestSlackThreadReplyFlowExecute:
    @pytest.fixture
    def flow(self) -> SlackThreadReplyFlow:
        return SlackThreadReplyFlow()

    @pytest.fixture
    def thread_reply_event(self) -> NormalizedEvent:
        return NormalizedEvent(
            source="slack",
            event_type="message",
            action="thread_reply",
            payload={
                "channel": "C001",
                "user": "U999",
                "text": "follow-up question",
                "ts": "222.333",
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
            "agent-456",
            AgentResult(
                output="Here is my follow-up answer.",
                exit_code=0,
                duration_seconds=1.2,
                backend="claude-agent-sdk",
            ),
        )
        return lifecycle

    async def test_execute_with_streaming_agent(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
        mock_lifecycle: AsyncMock,
        tmp_path: Path,
    ) -> None:
        context = {
            "slack_client": mock_slack_client,
            "lifecycle_manager": mock_lifecycle,
            "work_dir": str(tmp_path),
        }
        result = await flow.execute(thread_reply_event, context)

        assert result.success is True
        assert result.output == "Here is my follow-up answer."
        mock_lifecycle.spawn_streaming.assert_called_once()
        call_args = mock_lifecycle.spawn_streaming.call_args
        assert call_args[0][0] == "neura"
        assert call_args[0][1] == "follow-up question"

    async def test_execute_without_lifecycle_manager(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
    ) -> None:
        context = {"slack_client": mock_slack_client}
        result = await flow.execute(thread_reply_event, context)

        assert result.success is False
        assert "not available" in (result.error or "")

    async def test_execute_without_slack_client(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
        mock_lifecycle: AsyncMock,
    ) -> None:
        context = {"lifecycle_manager": mock_lifecycle}
        result = await flow.execute(thread_reply_event, context)

        assert result.success is False

    async def test_execute_agent_failure(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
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
        result = await flow.execute(thread_reply_event, context)

        assert result.success is False
        assert "agent crashed" in (result.error or "")

    async def test_flow_properties(self, flow: SlackThreadReplyFlow) -> None:
        assert flow.name == "slack-thread-reply"
        assert "thread" in flow.description.lower()

    async def test_execute_creates_work_dir(
        self,
        flow: SlackThreadReplyFlow,
        thread_reply_event: NormalizedEvent,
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
        await flow.execute(thread_reply_event, context)
        assert work_dir.exists()
