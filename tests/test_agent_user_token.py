"""Tests for per-user Linear token injection into MCP server configs."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import yaml

from neura.agents.claude_agent_sdk_backend import ClaudeAgentSDKBackend


@pytest.fixture()
def mcp_dir(tmp_path: Path) -> Path:
    """Create a temporary MCP servers directory with a Linear config."""
    (tmp_path / "linear.yaml").write_text(
        yaml.dump(
            {
                "name": "linear",
                "transport": "http",
                "url": "https://mcp.linear.app/sse",
                "headers": {"Authorization": "Bearer ${LINEAR_API_KEY}"},
            }
        )
    )
    (tmp_path / "greptile.yaml").write_text(
        yaml.dump(
            {
                "name": "greptile",
                "transport": "http",
                "url": "https://mcp.greptile.com/sse",
                "headers": {"Authorization": "Bearer ${GREPTILE_API_KEY}"},
            }
        )
    )
    return tmp_path


class TestBuildMCPServersWithToken:
    def test_linear_token_injects_authorization(
        self, mcp_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When linear_token is provided, the Authorization header is overridden."""
        monkeypatch.setenv("LINEAR_API_KEY", "env-key")
        monkeypatch.setenv("GREPTILE_API_KEY", "greptile-key")

        with patch(
            "neura.agents.claude_agent_sdk_backend._MCP_SERVERS_DIR", mcp_dir
        ):
            servers = ClaudeAgentSDKBackend._build_mcp_servers(
                linear_token="user-token-123"
            )

        assert servers["linear"]["headers"]["Authorization"] == "Bearer user-token-123"
        # Greptile should NOT be affected
        assert servers["greptile"]["headers"]["Authorization"] == "Bearer greptile-key"

    def test_no_token_uses_env(
        self, mcp_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When no linear_token, falls back to env var resolution."""
        monkeypatch.setenv("LINEAR_API_KEY", "env-key")
        monkeypatch.setenv("GREPTILE_API_KEY", "greptile-key")

        with patch(
            "neura.agents.claude_agent_sdk_backend._MCP_SERVERS_DIR", mcp_dir
        ):
            servers = ClaudeAgentSDKBackend._build_mcp_servers(linear_token=None)

        assert "linear" in servers
        assert servers["linear"]["headers"]["Authorization"] == "Bearer env-key"

    def test_linear_token_overrides_env(
        self, mcp_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """User-level token takes precedence over env var."""
        monkeypatch.setenv("LINEAR_API_KEY", "env-key")
        monkeypatch.setenv("GREPTILE_API_KEY", "greptile-key")

        with patch(
            "neura.agents.claude_agent_sdk_backend._MCP_SERVERS_DIR", mcp_dir
        ):
            servers = ClaudeAgentSDKBackend._build_mcp_servers(
                linear_token="user-oauth-tok"
            )

        assert servers["linear"]["headers"]["Authorization"] == "Bearer user-oauth-tok"

    def test_empty_env_skips_server(
        self, mcp_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Servers with empty auth tokens are skipped when no token provided."""
        monkeypatch.delenv("LINEAR_API_KEY", raising=False)
        monkeypatch.setenv("GREPTILE_API_KEY", "greptile-key")

        with patch(
            "neura.agents.claude_agent_sdk_backend._MCP_SERVERS_DIR", mcp_dir
        ):
            servers = ClaudeAgentSDKBackend._build_mcp_servers(linear_token=None)

        assert "linear" not in servers
        assert "greptile" in servers

    def test_linear_token_rescues_empty_env(
        self, mcp_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Even when LINEAR_API_KEY is empty, a user token enables the server."""
        monkeypatch.delenv("LINEAR_API_KEY", raising=False)
        monkeypatch.setenv("GREPTILE_API_KEY", "greptile-key")

        with patch(
            "neura.agents.claude_agent_sdk_backend._MCP_SERVERS_DIR", mcp_dir
        ):
            servers = ClaudeAgentSDKBackend._build_mcp_servers(
                linear_token="user-tok"
            )

        assert "linear" in servers
        assert servers["linear"]["headers"]["Authorization"] == "Bearer user-tok"


class TestFlowPassesToken:
    """Verify that flows resolve and forward the linear_token kwarg."""

    async def test_slack_mention_passes_token_to_spawn(self) -> None:
        """SlackMentionFlow resolves user token and passes to spawn_streaming."""
        from neura.events.normalized import NormalizedEvent
        from neura.flows.slack_mention import SlackMentionFlow

        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="created",
            payload={"text": "hi", "channel": "C1", "user": "U123", "ts": "1"},
        )

        lifecycle = AsyncMock()
        lifecycle.spawn_streaming = AsyncMock(
            return_value=("aid", AsyncMock(success=True, output="ok", error=None))
        )
        slack_client = AsyncMock()
        slack_client.get_channel_name = AsyncMock(return_value="general")

        token_mgr = AsyncMock()
        token_mgr.get_valid_token = AsyncMock(return_value="user-linear-token")

        user_slack_repo = AsyncMock()
        user_slack_repo.get_by_slack_user_id = AsyncMock(
            return_value={"user_id": "u1"}
        )

        flow = SlackMentionFlow()
        await flow.execute(
            event,
            {
                "slack_client": slack_client,
                "lifecycle_manager": lifecycle,
                "work_dir": "/tmp/test",
                "user_slack_tokens_repo": user_slack_repo,
                "linear_token_manager": token_mgr,
            },
        )

        # Verify spawn_streaming was called with linear_token kwarg
        lifecycle.spawn_streaming.assert_called_once()
        call_kwargs = lifecycle.spawn_streaming.call_args
        assert call_kwargs.kwargs.get("linear_token") == "user-linear-token"

    async def test_slack_mention_no_token_passes_none(self) -> None:
        """When user has no Linear token, None is passed (fallback to env)."""
        from neura.events.normalized import NormalizedEvent
        from neura.flows.slack_mention import SlackMentionFlow

        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="created",
            payload={"text": "hi", "channel": "C1", "user": "U999", "ts": "1"},
        )

        lifecycle = AsyncMock()
        lifecycle.spawn_streaming = AsyncMock(
            return_value=("aid", AsyncMock(success=True, output="ok", error=None))
        )
        slack_client = AsyncMock()
        slack_client.get_channel_name = AsyncMock(return_value="general")

        # No repos → can't resolve user → linear_token stays None
        flow = SlackMentionFlow()
        await flow.execute(
            event,
            {
                "slack_client": slack_client,
                "lifecycle_manager": lifecycle,
                "work_dir": "/tmp/test",
            },
        )

        call_kwargs = lifecycle.spawn_streaming.call_args
        assert call_kwargs.kwargs.get("linear_token") is None
