"""Tests for the bootstrap module."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

import neura.bootstrap as bootstrap
from neura.bootstrap import AppContext, create_app_context
from neura.brainstorm import DeterministicGraphGroundingService
from neura.config import Settings
from neura.intelligence.memory_query import MemoryQueryService
from neura.mcp.server_config import clear_mcp_env_overrides, set_mcp_env_overrides
from neura.meetings import MeetingIntelligenceService, MeetingPreferenceRepository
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

    def test_memory_credential_encryption_key_validated(
        self,
        settings: Settings,
    ) -> None:
        settings.NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY = Fernet.generate_key().decode()
        ctx = create_app_context(settings)
        assert isinstance(ctx, AppContext)

    def test_invalid_memory_credential_encryption_key_raises(
        self,
        settings: Settings,
    ) -> None:
        settings.NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY = "not-a-fernet-key"

        with pytest.raises(ValueError, match="NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY"):
            create_app_context(settings)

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

    def test_meeting_intelligence_service_wired_to_phase_3_seams(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(settings)
        assert isinstance(ctx.meeting_intelligence_service, MeetingIntelligenceService)
        assert ctx.meeting_proxy_service is ctx.meeting_intelligence_service
        assert ctx.cron_orchestration_service is ctx.meeting_intelligence_service
        assert ctx.e2e_seed_service is ctx.meeting_intelligence_service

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
        assert ctx.memory_runtime_status.reason == "disabled"

    def test_memory_query_service_stays_unwired_without_mcp_settings(
        self,
        settings: Settings,
    ) -> None:
        ctx = create_app_context(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET=settings.GITHUB_WEBHOOK_SECRET,
                NEURA_MEMORY_QUERY_ENABLED=True,
            )
        )

        assert ctx.memory_query_service is None

    def test_memory_mcp_config_is_ignored_when_memory_query_disabled(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        for env_var in _DB_ENV_VARS:
            monkeypatch.delenv(env_var, raising=False)
        mcp_dir = tmp_path / "mcp_servers"
        mcp_dir.mkdir()
        (mcp_dir / "memory.yaml").write_text(
            "\n".join(
                [
                    "name: neura-memory",
                    'description: "Neura memory provider"',
                    "transport: http",
                    'url: "http://127.0.0.1:9999/mcp"',
                ]
            )
        )
        monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)

        ctx = create_app_context(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET="test-secret",
                SLACK_BOT_TOKEN="",
                NEURA_MEMORY_QUERY_ENABLED=False,
                NEURA_MEMORY_MCP_SERVER_NAME="neura-memory",
                NEURA_MEMORY_MCP_TOOL_NAME="answer_memory",
            )
        )

        assert ctx.memory_query_service is None
        assert ctx.mcp_manager is None
        assert ctx.mcp_configs == []

    def test_memory_mcp_config_is_ignored_without_tool_setting(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        for env_var in _DB_ENV_VARS:
            monkeypatch.delenv(env_var, raising=False)
        mcp_dir = tmp_path / "mcp_servers"
        mcp_dir.mkdir()
        (mcp_dir / "memory.yaml").write_text(
            "\n".join(
                [
                    "name: neura-memory",
                    'description: "Neura memory provider"',
                    "transport: http",
                    'url: "http://127.0.0.1:9999/mcp"',
                ]
            )
        )
        monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)

        ctx = create_app_context(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET="test-secret",
                SLACK_BOT_TOKEN="",
                NEURA_MEMORY_QUERY_ENABLED=True,
                NEURA_MEMORY_MCP_SERVER_NAME="neura-memory",
                NEURA_MEMORY_MCP_TOOL_NAME="",
            )
        )

        assert ctx.memory_query_service is None
        assert ctx.mcp_manager is None
        assert ctx.mcp_configs == []

    def test_memory_query_service_wires_configured_mcp_provider(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        for env_var in _DB_ENV_VARS:
            monkeypatch.delenv(env_var, raising=False)
        mcp_dir = tmp_path / "mcp_servers"
        mcp_dir.mkdir()
        (mcp_dir / "memory.yaml").write_text(
            "\n".join(
                [
                    "name: neura-memory",
                    'description: "Neura memory provider"',
                    "transport: http",
                    'url: "http://127.0.0.1:9999/mcp"',
                ]
            )
        )
        monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)

        ctx = create_app_context(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET="test-secret",
                SLACK_BOT_TOKEN="",
                NEURA_MEMORY_QUERY_ENABLED=True,
                NEURA_MEMORY_MCP_SERVER_NAME="neura-memory",
                NEURA_MEMORY_MCP_TOOL_NAME="answer_memory",
            )
        )

        assert isinstance(ctx.memory_query_service, MemoryQueryService)
        assert ctx.memory_runtime_status.reason == "runtime_ready"
        assert ctx.mcp_manager is not None
        assert [config.name for config in ctx.mcp_configs or []] == ["neura-memory"]

    def test_memory_query_service_wires_committed_neura_memory_template(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        for env_var in _DB_ENV_VARS:
            monkeypatch.delenv(env_var, raising=False)
        mcp_dir = tmp_path / "mcp_servers"
        mcp_dir.mkdir()
        template = bootstrap._SRC_ROOT / "mcp_servers" / "neura-memory.yaml"
        (mcp_dir / "neura-memory.yaml").write_text(template.read_text())
        monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)
        monkeypatch.setenv("NEURA_MEMORY_MCP_URL", "http://127.0.0.1:8765/mcp")
        monkeypatch.setenv("NEURA_MEMORY_MCP_TOKEN_URL", "http://127.0.0.1:8765/token")
        monkeypatch.setenv("NEURA_MEMORY_MCP_CLIENT_ID", "test-memory-client")
        monkeypatch.setenv("NEURA_MEMORY_MCP_CLIENT_SECRET", "test-memory-secret")

        ctx = create_app_context(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET="test-secret",
                SLACK_BOT_TOKEN="",
                NEURA_MEMORY_QUERY_ENABLED=True,
                NEURA_MEMORY_MCP_SERVER_NAME="neura-memory",
                NEURA_MEMORY_MCP_TOOL_NAME="query",
            )
        )

        assert isinstance(ctx.memory_query_service, MemoryQueryService)
        assert ctx.mcp_manager is not None
        assert [config.name for config in ctx.mcp_configs or []] == ["neura-memory"]
        config = (ctx.mcp_configs or [])[0]
        assert config.resolve_url() == "http://127.0.0.1:8765/mcp"
        assert config.resolve_oauth_client_credentials() == {
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "test-memory-client",
            "client_secret": "test-memory-secret",
            "scope": "read",
        }

    def test_committed_neura_memory_template_is_skipped_without_oauth_credentials(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        for env_var in _DB_ENV_VARS:
            monkeypatch.delenv(env_var, raising=False)
        mcp_dir = tmp_path / "mcp_servers"
        mcp_dir.mkdir()
        template = bootstrap._SRC_ROOT / "mcp_servers" / "neura-memory.yaml"
        (mcp_dir / "neura-memory.yaml").write_text(template.read_text())
        monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)
        monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_ID", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_SECRET", raising=False)

        ctx = create_app_context(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET="test-secret",
                SLACK_BOT_TOKEN="",
                NEURA_MEMORY_QUERY_ENABLED=True,
                NEURA_MEMORY_MCP_SERVER_NAME="neura-memory",
                NEURA_MEMORY_MCP_TOOL_NAME="query",
            )
        )

        assert ctx.memory_query_service is None
        assert ctx.mcp_manager is None
        assert ctx.mcp_configs == []
        assert ctx.memory_runtime_status.reason == "not_configured"

    def test_mcp_runtime_can_load_memory_template_from_db_overrides(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        for env_var in _DB_ENV_VARS:
            monkeypatch.delenv(env_var, raising=False)
        mcp_dir = tmp_path / "mcp_servers"
        mcp_dir.mkdir()
        template = bootstrap._SRC_ROOT / "mcp_servers" / "neura-memory.yaml"
        (mcp_dir / "neura-memory.yaml").write_text(template.read_text())
        monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)
        monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_ID", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_SECRET", raising=False)
        set_mcp_env_overrides(
            {
                "NEURA_MEMORY_MCP_TOKEN_URL": "http://127.0.0.1:8765/db-token",
                "NEURA_MEMORY_MCP_CLIENT_ID": "db-memory-client",
                "NEURA_MEMORY_MCP_CLIENT_SECRET": "db-memory-secret",
                "NEURA_MEMORY_MCP_SCOPE": "read",
            }
        )

        manager, configs, service = bootstrap.build_mcp_runtime(
            Settings(
                _env_file=None,
                GITHUB_WEBHOOK_SECRET="test-secret",
                SLACK_BOT_TOKEN="",
                NEURA_MEMORY_QUERY_ENABLED=True,
                NEURA_MEMORY_MCP_SERVER_NAME="neura-memory",
                NEURA_MEMORY_MCP_TOOL_NAME="query",
            )
        )

        assert manager is not None
        assert isinstance(service, MemoryQueryService)
        assert [config.name for config in configs] == ["neura-memory"]
        assert configs[0].resolve_oauth_client_credentials() == {
            "token_url": "http://127.0.0.1:8765/db-token",
            "client_id": "db-memory-client",
            "client_secret": "db-memory-secret",
            "scope": "read",
        }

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
        assert isinstance(ctx.meeting_preferences_repo, MeetingPreferenceRepository)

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
