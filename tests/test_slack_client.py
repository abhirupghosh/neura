"""Tests for the Slack client wrapper."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from slack_sdk.errors import SlackApiError

from neura.slack.client import SlackClient


@pytest.fixture
def mock_web_client() -> AsyncMock:
    """Provide a mock AsyncWebClient."""
    client = AsyncMock()
    # Default response shape
    response = MagicMock()
    response.data = {"ok": True, "ts": "111.222"}
    response.get = lambda k, d=None: response.data.get(k, d)
    client.chat_postMessage.return_value = response
    client.chat_update.return_value = response
    client.reactions_add.return_value = response
    return client


@pytest.fixture
def slack_client(mock_web_client: AsyncMock) -> SlackClient:
    """Provide a SlackClient with mocked internals."""
    client = SlackClient(token="xoxb-test-token")
    client._client = mock_web_client
    return client


class TestPostMessage:
    async def test_posts_message(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        result = await slack_client.post_message(channel="C001", text="hello")
        call_kwargs = mock_web_client.chat_postMessage.call_args[1]
        assert call_kwargs["channel"] == "C001"
        assert call_kwargs["text"] == "hello"
        assert call_kwargs["thread_ts"] is None
        assert call_kwargs["blocks"][0]["type"] == "section"
        assert call_kwargs["blocks"][0]["text"]["type"] == "mrkdwn"
        assert result["ok"] is True

    async def test_posts_threaded_message(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        await slack_client.post_message(channel="C001", text="reply", thread_ts="111.222")
        call_kwargs = mock_web_client.chat_postMessage.call_args[1]
        assert call_kwargs["channel"] == "C001"
        assert call_kwargs["text"] == "reply"
        assert call_kwargs["thread_ts"] == "111.222"


class TestUpdateMessage:
    async def test_updates_message(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        result = await slack_client.update_message(channel="C001", ts="111.222", text="updated")
        call_kwargs = mock_web_client.chat_update.call_args[1]
        assert call_kwargs["channel"] == "C001"
        assert call_kwargs["ts"] == "111.222"
        assert call_kwargs["text"] == "updated"
        assert call_kwargs["blocks"][0]["text"]["type"] == "mrkdwn"
        assert result["ok"] is True


class TestLookupUserByEmail:
    async def test_returns_user_id(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.get = lambda k, d=None: {"user": {"id": "U123"}}.get(k, d)
        mock_web_client.users_lookupByEmail.return_value = response

        result = await slack_client.lookup_user_by_email("priya@abhirupghosh.com")

        mock_web_client.users_lookupByEmail.assert_called_once_with(email="priya@abhirupghosh.com")
        assert result == "U123"

    async def test_returns_none_when_slack_lookup_raises(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.get = lambda k, d=None: {"error": "users_not_found"}.get(k, d)
        mock_web_client.users_lookupByEmail.side_effect = SlackApiError(
            message="not found",
            response=response,
        )

        result = await slack_client.lookup_user_by_email("external@example.com")

        mock_web_client.users_lookupByEmail.assert_called_once_with(email="external@example.com")
        assert result is None


class TestOpenDm:
    async def test_returns_dm_channel(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.get = lambda k, d=None: {"channel": {"id": "D123"}}.get(k, d)
        mock_web_client.conversations_open.return_value = response

        result = await slack_client.open_dm("U123")

        mock_web_client.conversations_open.assert_called_once_with(users="U123")
        assert result == "D123"

    async def test_returns_none_when_dm_open_raises(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.get = lambda k, d=None: {"error": "cannot_dm_bot"}.get(k, d)
        mock_web_client.conversations_open.side_effect = SlackApiError(
            message="cannot open dm",
            response=response,
        )

        result = await slack_client.open_dm("U123")

        mock_web_client.conversations_open.assert_called_once_with(users="U123")
        assert result is None


class TestConversationsList:
    async def test_delegates_to_web_client(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.data = {"ok": True, "channels": [{"id": "C123"}]}
        mock_web_client.conversations_list.return_value = response

        result = await slack_client.conversations_list(
            types="public_channel",
            exclude_archived=True,
            limit=10,
        )

        mock_web_client.conversations_list.assert_called_once_with(
            types="public_channel",
            exclude_archived=True,
            limit=10,
        )
        assert result == {"ok": True, "channels": [{"id": "C123"}]}


class TestAddReaction:
    async def test_adds_reaction(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        result = await slack_client.add_reaction(
            channel="C001", timestamp="111.222", name="thumbsup"
        )
        mock_web_client.reactions_add.assert_called_once_with(
            channel="C001", timestamp="111.222", name="thumbsup"
        )
        assert result["ok"] is True


class TestGetThreadReplies:
    async def test_returns_simplified_chronological_dicts(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.get = lambda k, d=None: {
            "messages": [
                {"user": "U2", "text": "second", "ts": "100.002"},
                {"user": "U1", "text": "first", "ts": "100.001"},
                {"user": "", "text": "bot msg", "ts": "100.003", "bot_id": "B1"},
            ]
        }.get(k, d)
        mock_web_client.conversations_replies.return_value = response

        result = await slack_client.get_thread_replies(channel="C001", thread_ts="100.001")

        mock_web_client.conversations_replies.assert_called_once_with(
            channel="C001", ts="100.001", limit=50
        )
        assert result == [
            {"user": "U1", "text": "first", "ts": "100.001", "bot_id": None},
            {"user": "U2", "text": "second", "ts": "100.002", "bot_id": None},
            {"user": "", "text": "bot msg", "ts": "100.003", "bot_id": "B1"},
        ]

    async def test_returns_empty_on_missing_scope(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        response = MagicMock()
        response.get = lambda k, d=None: {"error": "missing_scope"}.get(k, d)
        mock_web_client.conversations_replies.side_effect = SlackApiError(
            message="missing_scope",
            response=response,
        )

        result = await slack_client.get_thread_replies(channel="C001", thread_ts="100.001")

        assert result == []

    async def test_returns_empty_on_unexpected_error(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        mock_web_client.conversations_replies.side_effect = RuntimeError("boom")

        result = await slack_client.get_thread_replies(channel="C001", thread_ts="100.001")

        assert result == []
