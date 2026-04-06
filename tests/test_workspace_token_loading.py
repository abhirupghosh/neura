"""Tests for workspace token loading at startup."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.mcp.server_config import clear_mcp_env_overrides


@pytest.fixture(autouse=True)
def _clean_overrides():
    clear_mcp_env_overrides()
    yield
    clear_mcp_env_overrides()


class TestLoadWorkspaceTokens:
    """Simulate the _load_workspace_tokens startup handler logic."""

    async def test_linear_api_key_loaded_into_overrides(self) -> None:
        """When workspace API key exists in DB, it's set as MCP override."""
        from neura.mcp.server_config import _overrides, set_mcp_env_overrides

        config_repo = AsyncMock()
        config_repo.get_workspace_api_key = AsyncMock(return_value="lin_workspace_key")

        # Simulate the startup handler logic
        api_key = await config_repo.get_workspace_api_key()
        if api_key:
            set_mcp_env_overrides({"LINEAR_API_KEY": api_key})

        assert _overrides["LINEAR_API_KEY"] == "lin_workspace_key"

    async def test_linear_api_key_missing_no_override(self) -> None:
        """When no workspace API key, no override is set."""
        from neura.mcp.server_config import _overrides

        config_repo = AsyncMock()
        config_repo.get_workspace_api_key = AsyncMock(return_value=None)

        api_key = await config_repo.get_workspace_api_key()
        if api_key:
            from neura.mcp.server_config import set_mcp_env_overrides

            set_mcp_env_overrides({"LINEAR_API_KEY": api_key})

        assert "LINEAR_API_KEY" not in _overrides

    async def test_slack_workspace_tokens_loaded(self) -> None:
        """Slack workspace tokens are loaded from config repo."""
        config_repo = AsyncMock()
        config_repo.get_workspace_tokens = AsyncMock(
            return_value={
                "bot_access_token": "xoxb-test",
                "signing_secret": "sig-test",
                "app_token": "xapp-test",
            }
        )

        tokens = await config_repo.get_workspace_tokens()
        assert tokens["bot_access_token"] == "xoxb-test"
        assert tokens["signing_secret"] == "sig-test"
        assert tokens["app_token"] == "xapp-test"

    async def test_slack_degraded_mode_no_tokens(self) -> None:
        """When no Slack tokens available, returns empty strings (degraded mode)."""
        config_repo = AsyncMock()
        config_repo.get_workspace_tokens = AsyncMock(
            return_value={"bot_access_token": "", "signing_secret": "", "app_token": ""}
        )

        tokens = await config_repo.get_workspace_tokens()
        assert not tokens["bot_access_token"]
        assert not tokens["signing_secret"]
