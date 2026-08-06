"""Tests for the bootstrap module."""

from __future__ import annotations

import pytest

from neura.bootstrap import AppContext, create_app_context
from neura.brainstorm import DeterministicGraphGroundingService
from neura.config import Settings
from neura.mcp.server_config import clear_mcp_env_overrides
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter
from neura.slack.client import SlackClient

_DB_ENV_VARS = (
    "DATABASE_URL",
    "DATABASE_DIALECT",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DATABASE",
)


@pytest.fixture(autouse=True)
def _clear_mcp_overrides():
    clear_mcp_env_overrides()
    yield
    clear_mcp_env_overrides()


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for env_var in _DB_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-test-token")
    monkeypatch.setenv("SLACK_SIGNING_SECRET", "test-signing-secret")
    return Settings(_env_file=None)


@pytest.fixture
def settings_no_slack(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for env_var in _DB_ENV_VARS:
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("SLACK_BOT_TOKEN", "")
    return Settings(_env_file=None)


class TestCreateAppContext:
    def test_returns_app_context(self, settings: Settings) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx, AppContext)

    def test_slack_client_created_when_configured(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.slack_client, SlackClient)

    def test_slack_client_none_when_not_configured(
        self,
        settings_no_slack: Settings,
    ) -> None:
        ctx = create_app_context(settings_no_slack)
        assert ctx.slack_client is None

    def test_flow_registry_has_slack_mention(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.flow_registry, FlowRegistry)
        flows = ctx.flow_registry.list_flows()
        names = [f.name for f in flows]
        assert "slack-mention" in names

    def test_flow_registry_has_expected_flows(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        flows = ctx.flow_registry.list_flows()
        names = [f.name for f in flows]
        assert "slack-mention" in names
        assert "slack-thread-reply" in names
        assert "merge-cleanup" in names

    def test_event_router_created(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.event_router, EventRouter)

    def test_graph_grounding_service_created_once(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.graph_grounding_service, DeterministicGraphGroundingService)

    def test_meeting_intelligence_service_removed(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert ctx.meeting_intelligence_service is None
        assert ctx.meeting_proxy_service is None
        assert ctx.cron_orchestration_service is None
        assert ctx.e2e_seed_service is None

    def test_app_context_db_fields_default_none(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert ctx.db_pool is None
        assert ctx.session_repo is None
        assert ctx.action_repo is None
        assert ctx.task_repo is None
        assert ctx.repo_config_repo is None
        assert ctx.memory_query_service is None
        assert ctx.memory_runtime_status["reason"] == "disabled"

    def test_memory_query_service_always_disabled(
        self,
        settings: Settings,
    ) -> None:
        settings.NEURA_MEMORY_QUERY_ENABLED = True
        ctx = create_app_context(settings)
        assert ctx.memory_query_service is None
        assert ctx.memory_runtime_status["reason"] == "disabled"

    def test_postgres_context_created_without_password(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        settings = Settings(
            _env_file=None,
            DATABASE_DIALECT="postgres",
            POSTGRES_HOST="postgres.local",
            POSTGRES_USER="neura_pg",
            POSTGRES_PASSWORD="",
            POSTGRES_DATABASE="neura_pg",
        )

        ctx = create_app_context(settings)

        assert ctx.db_pool is not None
        assert ctx.db_pool.dialect == "postgres"
        assert ctx.meeting_preferences_repo is None

    def test_pr_tracker_created(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert ctx.pr_tracker is not None

    def test_github_client_not_singleton(
        self,
        settings: Settings,
    ) -> None:
        # NEURA-485: under the GitHub App architecture, every API call must use
        # an installation token. There is no app-wide GitHubClient singleton —
        # callers build a client per-request via GitHubClient.from_installation.
        ctx = create_app_context(settings)
        assert ctx.github_client is None
