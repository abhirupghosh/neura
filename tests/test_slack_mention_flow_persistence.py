"""Tests for SlackMentionFlow persistence hook (NEURA-313)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from neura.agents.base import AgentResult
from neura.flows.base import NormalizedEvent
from neura.flows.slack_mention import SlackMentionFlow


@pytest.fixture(autouse=True)
def _clear_store():
    from neura.slack.thread_store import _channel_threads, _slack_threads, configure_user_map

    _slack_threads.clear()
    _channel_threads.clear()
    configure_user_map({})


@pytest.fixture
def flow() -> SlackMentionFlow:
    return SlackMentionFlow()


@pytest.fixture
def mention_event() -> NormalizedEvent:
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
def mock_slack_client() -> AsyncMock:
    client = AsyncMock()
    client.post_message.return_value = {"ok": True, "ts": "1234.5678"}
    client.update_message.return_value = {"ok": True}
    client.get_channel_name.return_value = "general"
    return client


@pytest.fixture
def mock_lifecycle() -> AsyncMock:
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


class TestSlackMentionFlowPersistence:
    async def test_records_interaction_on_success(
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
        from neura.slack.thread_store import get_thread

        thread = get_thread("111.222")
        assert thread is not None
        assert thread.channel_id == "C001"
        assert thread.channel_name == "general"
        assert thread.user_text == "hello Neura"
        assert thread.neura_response == "Hello! I'm Neura."
        assert thread.success is True

    async def test_records_interaction_on_agent_failure(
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
        from neura.slack.thread_store import get_thread

        thread = get_thread("111.222")
        assert thread is not None
        assert thread.success is False
        assert "agent crashed" in thread.neura_response

    async def test_resolves_channel_name(
        self,
        flow: SlackMentionFlow,
        mention_event: NormalizedEvent,
        mock_slack_client: AsyncMock,
        mock_lifecycle: AsyncMock,
        tmp_path: Path,
    ) -> None:
        mock_slack_client.get_channel_name.return_value = "engineering"
        context = {
            "slack_client": mock_slack_client,
            "lifecycle_manager": mock_lifecycle,
            "work_dir": str(tmp_path),
        }
        await flow.execute(mention_event, context)

        mock_slack_client.get_channel_name.assert_called_once_with("C001")
        from neura.slack.thread_store import get_thread

        thread = get_thread("111.222")
        assert thread is not None
        assert thread.channel_name == "engineering"

    async def test_uses_ts_fallback_when_no_thread_ts(
        self,
        flow: SlackMentionFlow,
        mock_slack_client: AsyncMock,
        mock_lifecycle: AsyncMock,
        tmp_path: Path,
    ) -> None:
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            payload={
                "channel": "C001",
                "user": "U999",
                "text": "hello Neura",
                "ts": "222.333",
                # no thread_ts
            },
        )
        context = {
            "slack_client": mock_slack_client,
            "lifecycle_manager": mock_lifecycle,
            "work_dir": str(tmp_path),
        }
        await flow.execute(event, context)

        from neura.slack.thread_store import get_thread

        thread = get_thread("222.333")
        assert thread is not None
