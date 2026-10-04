from __future__ import annotations

from typing import Any

import pytest

from neura.agents import chat_agent
from neura.agents.gateway_chat import DoneEvent, MessageCreatedEvent, MessageDeltaEvent
from neura.llm.models import LUNA, SLACK_DEFAULT_CHAT_MODEL, SOL
from neura.slack.chat_harness import SlackChatHarness, clean_slack_prompt, slack_legacy_session_id
from neura.slack.thread_store import configure_user_map


class FakeSlackClient:
    def __init__(self, thread_replies: list[dict[str, Any]] | None = None) -> None:
        self.posts: list[dict[str, Any]] = []
        self.updates: list[dict[str, Any]] = []
        self.thread_replies = thread_replies or []
        self.thread_reply_calls = 0

    async def post_message(self, **kwargs: Any) -> dict[str, Any]:
        self.posts.append(kwargs)
        return {"ok": True, "ts": f"reply-{len(self.posts)}"}

    async def update_message(self, **kwargs: Any) -> dict[str, Any]:
        self.updates.append(kwargs)
        return {"ok": True}

    async def get_channel_name(self, channel: str) -> str:
        return f"name-{channel}"

    async def get_thread_replies(
        self, channel: str, thread_ts: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        self.thread_reply_calls += 1
        return list(self.thread_replies)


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
        return {"default_model": LUNA, "reasoning_by_model": {LUNA: "low"}}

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


def test_slack_default_model_is_gpt_6_1_sol() -> None:
    assert SLACK_DEFAULT_CHAT_MODEL == SOL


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


def _stub_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_stream_completion(**kwargs: Any):
        yield MessageCreatedEvent(message_id="temp")
        yield MessageDeltaEvent(message_id="temp", delta="answer")
        yield DoneEvent(message_id="temp", model=kwargs["model"])

    async def fake_summary(_: str) -> tuple[str, None]:
        return "Slack Title", None

    monkeypatch.setattr(chat_agent, "stream_completion", fake_stream_completion)
    monkeypatch.setattr(chat_agent, "summarize_title_with_usage", fake_summary)
    configure_user_map({"U1": "agent@abhirupghosh.com"})


@pytest.mark.asyncio
async def test_backfill_inserts_prior_human_messages_before_agent_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    slack = FakeSlackClient(
        thread_replies=[
            {"user": "U2", "text": "earlier human msg", "ts": "100.001", "bot_id": None},
            {"user": "U3", "text": "another human msg", "ts": "100.002", "bot_id": None},
            {"user": "U1", "text": "What does Neura know?", "ts": "123.456", "bot_id": None},
        ]
    )
    conversations = FakeConversationRepo()

    await SlackChatHarness(
        slack_client=slack,
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    ).run(
        {
            "channel": "C1",
            "user": "U1",
            "text": "What does Neura know?",
            "ts": "123.456",
        }
    )

    user_msgs = [m for m in conversations.messages if m["role"] == "user"]
    contents = [m["content"] for m in user_msgs]
    # Backfilled prior human messages come before the triggering message.
    assert contents == ["earlier human msg", "another human msg", "What does Neura know?"]
    backfilled_ts = [m["slack_message_ts"] for m in user_msgs[:2]]
    assert backfilled_ts == ["100.001", "100.002"]


@pytest.mark.asyncio
async def test_backfill_skips_current_triggering_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    slack = FakeSlackClient(
        thread_replies=[
            {"user": "U1", "text": "What does Neura know?", "ts": "123.456", "bot_id": None},
        ]
    )
    conversations = FakeConversationRepo()

    await SlackChatHarness(
        slack_client=slack,
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    ).run(
        {
            "channel": "C1",
            "user": "U1",
            "text": "What does Neura know?",
            "ts": "123.456",
        }
    )

    # Only one user row: the one the agent appends. The reply with the same ts
    # is not double-backfilled.
    user_ts = [m.get("slack_message_ts") for m in conversations.messages if m["role"] == "user"]
    assert user_ts.count("123.456") <= 1


@pytest.mark.asyncio
async def test_backfill_skips_bot_authored_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    slack = FakeSlackClient(
        thread_replies=[
            {"user": "U2", "text": "human says hi", "ts": "100.001", "bot_id": None},
            {"user": "B1", "text": "neura prior reply", "ts": "100.002", "bot_id": "BMSG"},
            {"user": "BOTUSER", "text": "neura by user id", "ts": "100.003", "bot_id": None},
        ]
    )
    conversations = FakeConversationRepo()

    await SlackChatHarness(
        slack_client=slack,
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    ).run(
        {
            "channel": "C1",
            "user": "U1",
            "text": "hello",
            "ts": "123.456",
            "bot_user_id": "BOTUSER",
        }
    )

    user_contents = [m["content"] for m in conversations.messages if m["role"] == "user"]
    assert "human says hi" in user_contents
    assert "neura prior reply" not in user_contents
    assert "neura by user id" not in user_contents


@pytest.mark.asyncio
async def test_backfill_is_idempotent_across_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    replies = [
        {"user": "U2", "text": "earlier human msg", "ts": "100.001", "bot_id": None},
    ]
    conversations = FakeConversationRepo()
    payload = {"channel": "C1", "user": "U1", "text": "hi", "ts": "123.456"}

    harness = SlackChatHarness(
        slack_client=FakeSlackClient(thread_replies=replies),
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    )
    await harness.run(payload)
    # Second mention in same thread: reply 100.001 already persisted.
    harness2 = SlackChatHarness(
        slack_client=FakeSlackClient(thread_replies=replies),
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    )
    await harness2.run({**payload, "ts": "123.999"})

    backfilled = [m for m in conversations.messages if m.get("slack_message_ts") == "100.001"]
    assert len(backfilled) == 1


@pytest.mark.asyncio
async def test_run_completes_when_no_thread_replies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stub_agent(monkeypatch)
    slack = FakeSlackClient(thread_replies=[])
    conversations = FakeConversationRepo()

    result = await SlackChatHarness(
        slack_client=slack,
        conversation_repo=conversations,
        user_repo=FakeUserRepoNoPrefs(),
    ).run({"channel": "C1", "user": "U1", "text": "ping", "ts": "123.456"})

    assert result.success is True
    # Only the agent-appended user message exists; no backfill rows.
    user_msgs = [m for m in conversations.messages if m["role"] == "user"]
    assert len(user_msgs) == 1


class _PrefsUserRepo(FakeUserRepoNoPrefs):
    def __init__(self, prefs: dict[str, Any]) -> None:
        self._prefs = prefs

    async def get_model_reasoning_prefs(self, user_id: str) -> dict[str, Any]:
        return self._prefs


async def _slack_turn_kwargs(
    monkeypatch: pytest.MonkeyPatch, prefs: dict[str, Any]
) -> dict[str, Any]:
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
        slack_client=FakeSlackClient(),
        conversation_repo=FakeConversationRepo(),
        user_repo=_PrefsUserRepo(prefs),
    ).run({"channel": "C1", "user": "U1", "text": "ping", "ts": "123.456"})
    assert result.success is True
    return captured


@pytest.mark.asyncio
async def test_slack_chat_harness_uses_saved_catalog_model_and_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured = await _slack_turn_kwargs(
        monkeypatch, {"default_model": LUNA, "reasoning_by_model": {LUNA: "high"}}
    )

    assert captured["model"] == LUNA
    assert captured["reasoning_effort"] == "high"


@pytest.mark.asyncio
async def test_slack_chat_harness_retired_saved_model_falls_back_to_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retired = "z-ai/glm-4.7:nitro"
    captured = await _slack_turn_kwargs(
        monkeypatch, {"default_model": retired, "reasoning_by_model": {retired: "low"}}
    )

    assert captured["model"] == SLACK_DEFAULT_CHAT_MODEL
    assert captured["reasoning_effort"] == "medium"
