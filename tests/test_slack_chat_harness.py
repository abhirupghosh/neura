from __future__ import annotations

from typing import Any

import pytest

from neura.agents import chat_agent
from neura.agents.openrouter_chat import DoneEvent, MessageCreatedEvent, MessageDeltaEvent
from neura.server.api_chats import SLACK_DEFAULT_CHAT_MODEL
from neura.slack.chat_harness import SlackChatHarness, clean_slack_prompt, slack_legacy_session_id
from neura.slack.thread_store import configure_user_map


class FakeSlackClient:
    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []

    async def post_message(self, **kwargs: Any) -> dict[str, Any]:
        self.posts.append(kwargs)
        return {"ok": True, "ts": f"reply-{len(self.posts)}"}

    async def update_message(self, **kwargs: Any) -> dict[str, Any]:
        self.updates.append(kwargs)
        return {"ok": True}

    async def get_channel_name(self, channel: str) -> str:
        return f"name-{channel}"


class FakeConversationRepo:
    def __init__(self) -> None:
        self.conversations: dict[str, dict[str, Any]] = {}
        self.messages: list[dict[str, Any]] = []
        self.updated: dict[str, Any] = {}

    async def get_by_legacy_session_id(self, session_id: str) -> dict[str, Any] | None:
        return self.conversations.get(session_id)

    async def create(
        self,
        user_id: str,
        project_id: str | None,
        title: str,
        legacy_session_id: str | None = None,
    ) -> dict[str, Any]:
        row = {
            "id": 42,
            "user_id": user_id,
            "project_id": project_id,
            "title": title,
            "legacy_session_id": legacy_session_id,
        }
        self.conversations[str(legacy_session_id)] = row
        return row

    async def get(self, conversation_id: int) -> dict[str, Any] | None:
        return {
            "id": conversation_id,
            "user_id": "u1",
            "project_id": None,
            "title": "Slack",
        }

    async def list_messages(self, conversation_id: int) -> list[dict[str, Any]]:
        return list(self.messages)

    async def append_message(self, **kwargs: Any) -> dict[str, Any]:
        row = {"id": len(self.messages) + 1, **kwargs}
        self.messages.append(row)
        return row

    async def update_message(self, message_id: int, **kwargs: Any) -> None:
        self.updated = {"id": message_id, **kwargs}

    async def update_title(self, conversation_id: int, title: str) -> None:
        self.title = title


class FakeUserRepo:
    async def get_model_reasoning_prefs(self, user_id: str) -> dict[str, Any]:
        return {"default_model": "openai/gpt-5.5", "reasoning_by_model": {"openai/gpt-5.5": "low"}}

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        return {"id": "u1", "email": email}

    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        return {"id": user_id, "email": "agent@abhirupghosh.com"}


def test_slack_legacy_session_id_is_stable() -> None:
    assert slack_legacy_session_id("C1", "123.456") == "slack:C1:123.456"


def test_clean_slack_prompt_removes_leading_bot_mention() -> None:
    assert clean_slack_prompt("<@BOT> use sources", bot_user_id="BOT") == "use sources"


@pytest.mark.asyncio
async def test_slack_chat_harness_persists_and_replies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slack = FakeSlackClient()
    conversations = FakeConversationRepo()

    async def fake_stream_completion(**kwargs: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="From the chat harness.")
        yield DoneEvent(message_id="temp", model=kwargs["model"])

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Slack Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)
    configure_user_map({"U1": "agent@abhirupghosh.com"})

    result = await SlackChatHarness(
        slack_client=slack,
        conversation_repo=conversations,
        user_repo=FakeUserRepo(),
    ).run(
        {
            "channel": "C1",
            "user": "U1",
            "text": "What does Neura know?",
            "ts": "123.456",
        }
    )

    assert result.success is True
    assert conversations.conversations["slack:C1:123.456"]["user_id"] == "u1"
    assert conversations.messages[0]["role"] == "user"
    assert conversations.messages[0]["content"] == "What does Neura know?"
    assert slack.posts[0]["text"] == "Thinking..."
    assert slack.updates[-1]["text"] == "From the chat harness."
    assert conversations.updated == {
        "id": 2,
        "slack_channel": "C1",
        "slack_message_ts": "reply-1",
        "slack_thread_ts": "123.456",
    }


def test_slack_default_model_is_deepseek() -> None:
    assert SLACK_DEFAULT_CHAT_MODEL == "deepseek/deepseek-v4-pro"


class FakeUserRepoNoPrefs:
    async def get_model_reasoning_prefs(self, user_id: str) -> dict[str, Any]:
        return {}

    async def get_by_email(self, email: str) -> dict[str, Any] | None:
        return {"id": "u1", "email": email}

    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        return {"id": user_id, "email": "agent@abhirupghosh.com"}


@pytest.mark.asyncio
async def test_slack_chat_harness_uses_slack_default_model_when_no_prefs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slack = FakeSlackClient()
    conversations = FakeConversationRepo()
    captured: dict[str, Any] = {}

    async def fake_stream_completion(**kwargs: Any):
        captured.update(kwargs)
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="ok")
        yield DoneEvent(message_id="temp", model=kwargs["model"])

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Slack Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)
    configure_user_map({"U1": "agent@abhirupghosh.com"})

    result = await SlackChatHarness(
        slack_client=slack,
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    ).run(
        {
            "channel": "C1",
            "user": "U1",
            "text": "ping",
            "ts": "123.456",
        }
    )

    assert result.success is True
    assert captured["model"] == SLACK_DEFAULT_CHAT_MODEL
