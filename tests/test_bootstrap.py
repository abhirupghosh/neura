"""Tests for the bootstrap module."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from neura.agents.lifecycle import AgentLifecycleManager
from neura.agents.registry import AgentRegistry
from neura.bootstrap import AppContext, create_app_context
from neura.config import Settings
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter
from neura.slack.client import SlackClient


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-token")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "test-signing-secret")
    return Settings()


@pytest.fixture
def settings_no_slack(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "")
    return Settings()


@pytest.fixture(autouse=True)
def _reset_registry():
    AgentRegistry.reset()
    yield
    AgentRegistry.reset()


class TestCreateAppContext:
    def test_returns_app_context(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx, AppContext)

    def test_agent_registry_loaded(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.agent_registry, AgentRegistry)
        agents = ctx.agent_registry.list_agents()
        assert len(agents) > 0

    def test_lifecycle_manager_created(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.lifecycle_manager, AgentLifecycleManager)

    def test_slack_client_created_when_configured(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.slack_client, SlackClient)

    def test_slack_client_none_when_not_configured(self, settings_no_slack: Settings) -> None:
        ctx = create_app_context(settings_no_slack)
        assert ctx.slack_client is None

    def test_flow_registry_has_slack_mention(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.flow_registry, FlowRegistry)
        flows = ctx.flow_registry.list_flows()
        names = [f.name for f in flows]
        assert "slack-mention" in names

    def test_event_router_created(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.event_router, EventRouter)

    def test_neura_agent_registered(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        neura_def = ctx.agent_registry.get("neura")
        assert neura_def.backend == "claude-agent-sdk"
        # Model is configurable — just check it's a non-empty string
        assert isinstance(neura_def.model, str)
        assert len(neura_def.model) > 0

    def test_handles_missing_agents_dir(self, settings: Settings) -> None:
        with patch("neura.bootstrap._AGENTS_DIR", Path("/nonexistent/dir")):
            ctx = create_app_context(settings)
            # Should still create context, just with empty registry
            assert isinstance(ctx, AppContext)
            assert len(ctx.agent_registry.list_agents()) == 0

    def test_app_context_db_fields_default_none(self, settings: Settings) -> None:
        """AppContext has db_pool and repo fields that default to None."""
        ctx = create_app_context(settings)
        assert ctx.db_pool is None
        assert ctx.session_repo is None
        assert ctx.action_repo is None
        assert ctx.task_repo is None
        assert ctx.repo_config_repo is None

    def test_app_context_dataclass_fields(self, settings: Settings) -> None:
        """AppContext exposes all expected fields."""
        ctx = create_app_context(settings)
        # Core fields
        assert hasattr(ctx, "agent_registry")
        assert hasattr(ctx, "lifecycle_manager")
        assert hasattr(ctx, "flow_registry")
        assert hasattr(ctx, "event_router")
        assert hasattr(ctx, "slack_client")
        # DB fields added in NEURA-273
        assert hasattr(ctx, "db_pool")
        assert hasattr(ctx, "session_repo")
        assert hasattr(ctx, "action_repo")
        assert hasattr(ctx, "task_repo")
        assert hasattr(ctx, "repo_config_repo")
