"""Tests for SlackClient.get_channel_name."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.slack.client import SlackClient


@pytest.fixture
def mock_web_client() -> AsyncMock:
    client = AsyncMock()
    return client


@pytest.fixture
def slack_client(mock_web_client: AsyncMock) -> SlackClient:
    client = SlackClient(token="xoxb-test-token")
    client._client = mock_web_client
    return client


class TestGetChannelName:
    async def test_returns_channel_name(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        mock_web_client.conversations_info.return_value = {"channel": {"name": "general"}}
        result = await slack_client.get_channel_name("C001")
        assert result == "general"
        mock_web_client.conversations_info.assert_called_once_with(channel="C001")

    async def test_fallback_on_error(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        mock_web_client.conversations_info.side_effect = Exception("API error")
        result = await slack_client.get_channel_name("C001")
        assert result == "C001"

    async def test_missing_name_field(
        self, slack_client: SlackClient, mock_web_client: AsyncMock
    ) -> None:
        mock_web_client.conversations_info.return_value = {"channel": {}}
        result = await slack_client.get_channel_name("C001")
        assert result == "C001"
