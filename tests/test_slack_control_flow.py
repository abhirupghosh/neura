"""Tests for the feature-flagged Slack command-control flow."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.config import Settings
from neura.flows.base import NormalizedEvent
from neura.flows.slack_control import SlackControlFlow, parse_slack_control_command
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter


class FakeUser:
    def __init__(self, *, is_active: bool = True) -> None:
        self.id = "user-1"
        self.email = "person@abhirupghosh.com"
        self.is_active = is_active


_DEFAULT_USER = object()


class FakeUserRepo:
    def __init__(self, user: FakeUser | None | object = _DEFAULT_USER) -> None:
        self.user = FakeUser() if user is _DEFAULT_USER else user

    async def get_by_email(self, email: str) -> FakeUser | None:
        assert email == "person@abhirupghosh.com"
        return self.user


def _settings(**overrides: Any) -> Settings:
    return Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test-secret",
        **overrides,
    )


def _slack_event(text: str = "status", *, user: str = "U123") -> NormalizedEvent:
    return NormalizedEvent(
        source="slack",
        event_type="app_mention",
        action="mention",
        payload={
            "channel": "C123",
            "user": user,
            "text": text,
            "ts": "111.222",
            "thread_ts": "111.222",
        },
    )


def test_parse_slack_control_command_is_strict() -> None:
    assert parse_slack_control_command("status") is not None
    assert parse_slack_control_command("<@U999> memory") is not None
    assert parse_slack_control_command("Neura source status") is not None
    assert parse_slack_control_command("/neura automations") is not None
    assert parse_slack_control_command("what is the status of Project A?") is None
    assert parse_slack_control_command("please sync Notion now") is None


def test_flow_does_not_match_when_flag_is_disabled() -> None:
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=False,
        )
    )

    assert flow.matches(_slack_event("status")) is False


def test_flow_does_not_match_when_intelligence_flag_is_disabled() -> None:
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=False,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    assert flow.matches(_slack_event("status")) is False


def test_flow_matches_strict_command_when_enabled() -> None:
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    assert flow.matches(_slack_event("sources")) is True
    assert flow.matches(_slack_event("memory")) is True
    assert flow.matches(_slack_event("what sources can you use for this answer?")) is False


def test_router_preserves_chat_fallback_for_non_commands() -> None:
    control = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    class FallbackFlow(SlackControlFlow):
        @property
        def name(self) -> str:
            return "fallback-chat"

        def matches(self, event: NormalizedEvent) -> bool:
            return event.source == "slack"

    registry = FlowRegistry()
    registry.register(control)
    registry.register(
        FallbackFlow(
            settings=_settings(
                NEURA_INTELLIGENCE_ENABLED=True,
                NEURA_SLACK_CONTROL_ENABLED=True,
            )
        )
    )
    router = EventRouter(registry)

    assert router.route(_slack_event("status")) is control
    assert router.route(_slack_event("please summarize this thread")) is not control


async def test_execute_posts_status_for_allowed_neura_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        assert slack_user_id == "U123"
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("status"),
        {
            "slack_client": slack_client,
            "conversation_repo": object(),
            "ingest_event_repo": object(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    slack_client.post_message.assert_awaited_once()
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura status*" in text
    assert "Slack control: on" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_rejects_unmapped_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(slack_user_id: str) -> None:
        return None

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(_slack_event("sources"), {"slack_client": slack_client})

    assert result.success is False
    assert result.error == "Unauthorized"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "connected Neura users" in text


async def test_execute_rejects_missing_neura_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sources"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo(None)},
    )

    assert result.success is False
    assert result.error == "Unauthorized"


async def test_execute_rejects_inactive_neura_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sources"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo(FakeUser(is_active=False))},
    )

    assert result.success is False
    assert result.error == "Unauthorized"


async def test_execute_renders_read_only_automation_inventory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("automations"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo()},
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura automations*" in text
    assert "Secrets and tokens are never shown in Slack." in text
    assert "cron" not in text.lower()


async def test_execute_renders_source_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sources"),
        {
            "slack_client": slack_client,
            "ingest_event_repo": object(),
            "project_integration_repo": object(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Source coverage*" in text
    assert "Slack conversations: ingest ready, knowledge ready" in text
    assert "Notion pages: ingest available, knowledge available" in text
    assert "Linear issues: ingest available, knowledge available" in text
    assert "GitHub pull requests: ingest available, knowledge available" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text
