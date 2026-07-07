"""Tests for MCP server config module-level env overrides."""

from __future__ import annotations

import pytest

from neura.mcp.server_config import (
    MCPServerConfig,
    _resolve_value,
    clear_mcp_env_overrides,
    set_mcp_env_overrides,
)


@pytest.fixture(autouse=True)
def _clean_overrides():
    """Ensure overrides are cleared before and after every test."""
    clear_mcp_env_overrides()
    yield
    clear_mcp_env_overrides()


class TestMCPEnvOverrides:
    def test_set_overrides_used_by_resolve(self) -> None:
        """set_mcp_env_overrides populates fallback values used by _resolve_value."""
        set_mcp_env_overrides({"MY_TOKEN": "from-db"})
        assert _resolve_value("${MY_TOKEN}") == "from-db"

    def test_overrides_take_priority_over_environ(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Module overrides are checked before os.environ."""
        monkeypatch.setenv("MY_TOKEN", "from-env")
        set_mcp_env_overrides({"MY_TOKEN": "from-db"})
        assert _resolve_value("${MY_TOKEN}") == "from-db"

    def test_overrides_take_priority_over_default(self) -> None:
        """Overrides are used even when a ${VAR:-default} pattern is present."""
        set_mcp_env_overrides({"MY_TOKEN": "from-db"})
        assert _resolve_value("${MY_TOKEN:-fallback}") == "from-db"

    def test_clear_overrides_restores_environ(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """After clear, resolution falls back to os.environ."""
        monkeypatch.setenv("MY_TOKEN", "from-env")
        set_mcp_env_overrides({"MY_TOKEN": "from-db"})
        clear_mcp_env_overrides()
        assert _resolve_value("${MY_TOKEN}") == "from-env"

    def test_clear_selected_overrides_preserves_unrelated_values(self) -> None:
        """Callers can clear only one family of DB-backed overrides."""
        set_mcp_env_overrides({"A": "1", "B": "2"})
        clear_mcp_env_overrides(["A"])
        assert _resolve_value("${A}") == ""
        assert _resolve_value("${B}") == "2"

    def test_clear_overrides_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """After clear with no env var, resolves to empty string."""
        monkeypatch.delenv("MY_TOKEN", raising=False)
        set_mcp_env_overrides({"MY_TOKEN": "from-db"})
        clear_mcp_env_overrides()
        assert _resolve_value("${MY_TOKEN}") == ""

    def test_resolve_headers_uses_overrides(self) -> None:
        """MCPServerConfig.resolve_headers picks up module overrides."""
        set_mcp_env_overrides({"LINEAR_API_KEY": "lin_abc"})
        cfg = MCPServerConfig(
            name="linear",
            transport="http",
            url="https://mcp.linear.app/sse",
            headers={"Authorization": "Bearer ${LINEAR_API_KEY}"},
        )
        headers = cfg.resolve_headers()
        assert headers["Authorization"] == "Bearer lin_abc"

    def test_multiple_overrides(self) -> None:
        """Multiple keys can be set and resolved independently."""
        set_mcp_env_overrides({"A": "1", "B": "2"})
        assert _resolve_value("${A}-${B}") == "1-2"
