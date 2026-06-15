"""Tests for MCP server configuration model and YAML loader (NEURA-275)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from neura.mcp.server_config import MCPServerConfig, load_mcp_configs


class TestMCPServerConfig:
    def test_minimal_config(self) -> None:
        """Config can be created with only required fields."""
        cfg = MCPServerConfig(name="test-server", transport="stdio")
        assert cfg.name == "test-server"
        assert cfg.transport == "stdio"
        assert cfg.description == ""
        assert cfg.command is None
        assert cfg.args == []
        assert cfg.url is None
        assert cfg.env == {}
        assert cfg.categories == []
        assert cfg.always_loaded_tools == []

    def test_full_stdio_config(self) -> None:
        """Full stdio server config with all fields."""
        cfg = MCPServerConfig(
            name="filesystem",
            description="File system server",
            transport="stdio",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-filesystem"],
            env={"HOME": "/tmp"},
            categories=["file"],
            always_loaded_tools=["read_file", "write_file"],
        )
        assert cfg.command == "npx"
        assert len(cfg.args) == 2
        assert cfg.categories == ["file"]
        assert cfg.always_loaded_tools == ["read_file", "write_file"]

    def test_full_http_config(self) -> None:
        """HTTP transport config with URL."""
        cfg = MCPServerConfig(
            name="remote-server",
            transport="http",
            url="https://mcp.example.com",
        )
        assert cfg.transport == "http"
        assert cfg.url == "https://mcp.example.com"

    def test_resolve_env_literal(self) -> None:
        """Literal env values pass through unchanged."""
        cfg = MCPServerConfig(name="s", transport="stdio", env={"KEY": "literal-value"})
        resolved = cfg.resolve_env()
        assert resolved["KEY"] == "literal-value"

    def test_resolve_env_from_environ(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """${VAR} references resolve from os.environ."""
        monkeypatch.setenv("MY_SECRET", "s3cret")
        cfg = MCPServerConfig(name="s", transport="stdio", env={"TOKEN": "${MY_SECRET}"})
        resolved = cfg.resolve_env()
        assert resolved["TOKEN"] == "s3cret"

    def test_resolve_env_missing_returns_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Missing env var without default resolves to empty string."""
        monkeypatch.delenv("NONEXISTENT_VAR_XYZ", raising=False)
        cfg = MCPServerConfig(name="s", transport="stdio", env={"X": "${NONEXISTENT_VAR_XYZ}"})
        resolved = cfg.resolve_env()
        assert resolved["X"] == ""

    def test_resolve_env_with_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """${VAR:-default} uses default when var is missing."""
        monkeypatch.delenv("MISSING_VAR", raising=False)
        cfg = MCPServerConfig(name="s", transport="stdio", env={"X": "${MISSING_VAR:-fallback}"})
        resolved = cfg.resolve_env()
        assert resolved["X"] == "fallback"

    def test_resolve_env_with_default_present(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """${VAR:-default} uses env value when var is present."""
        monkeypatch.setenv("PRESENT_VAR", "real-value")
        cfg = MCPServerConfig(name="s", transport="stdio", env={"X": "${PRESENT_VAR:-fallback}"})
        resolved = cfg.resolve_env()
        assert resolved["X"] == "real-value"

    def test_resolve_url_literal(self) -> None:
        """Literal URL passes through unchanged."""
        cfg = MCPServerConfig(name="s", transport="http", url="https://example.com")
        assert cfg.resolve_url() == "https://example.com"

    def test_resolve_url_from_environ(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """${VAR} URL resolves from os.environ."""
        monkeypatch.setenv("MCP_URL", "https://mcp.test")
        cfg = MCPServerConfig(name="s", transport="http", url="${MCP_URL}")
        assert cfg.resolve_url() == "https://mcp.test"

    def test_resolve_url_with_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """${VAR:-default} URL uses default when var is missing."""
        monkeypatch.delenv("MISSING_URL", raising=False)
        cfg = MCPServerConfig(name="s", transport="http", url="${MISSING_URL:-http://localhost}")
        assert cfg.resolve_url() == "http://localhost"

    def test_resolve_url_none(self) -> None:
        """resolve_url returns empty string when url is None."""
        cfg = MCPServerConfig(name="s", transport="stdio")
        assert cfg.resolve_url() == ""

    def test_resolve_oauth_client_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OAuth client-credentials placeholders resolve from the environment."""
        monkeypatch.setenv("MCP_TOKEN_URL", "https://auth.test/token")
        monkeypatch.setenv("MCP_CLIENT_ID", "client-1")
        monkeypatch.setenv("MCP_CLIENT_SECRET", "secret-1")
        cfg = MCPServerConfig(
            name="s",
            transport="http",
            url="https://mcp.test/mcp",
            oauth_client_credentials={
                "token_url": "${MCP_TOKEN_URL}",
                "client_id": "${MCP_CLIENT_ID}",
                "client_secret": "${MCP_CLIENT_SECRET}",
                "scope": "${MCP_SCOPE:-read}",
            },
        )

        assert cfg.resolve_oauth_client_credentials() == {
            "token_url": "https://auth.test/token",
            "client_id": "client-1",
            "client_secret": "secret-1",
            "scope": "read",
        }

    def test_resolve_oauth_client_credentials_none(self) -> None:
        """OAuth settings are optional for HTTP configs."""
        cfg = MCPServerConfig(name="s", transport="http", url="https://mcp.test/mcp")
        assert cfg.resolve_oauth_client_credentials() is None


class TestLoadMCPConfigs:
    def test_load_from_yaml_dir(self, tmp_path: Path) -> None:
        """Load configs from a directory of YAML files."""
        (tmp_path / "a-server.yaml").write_text(
            yaml.dump({"name": "alpha", "transport": "stdio", "command": "alpha-cmd"})
        )
        (tmp_path / "b-server.yaml").write_text(
            yaml.dump({"name": "beta", "transport": "http", "url": "http://beta"})
        )
        configs = load_mcp_configs(tmp_path)
        assert len(configs) == 2
        assert configs[0].name == "alpha"
        assert configs[1].name == "beta"

    def test_load_empty_dir(self, tmp_path: Path) -> None:
        """Empty directory returns no configs."""
        configs = load_mcp_configs(tmp_path)
        assert configs == []

    def test_load_nonexistent_dir(self, tmp_path: Path) -> None:
        """Non-existent directory returns no configs."""
        configs = load_mcp_configs(tmp_path / "no-such-dir")
        assert configs == []

    def test_load_skips_empty_yaml(self, tmp_path: Path) -> None:
        """Empty YAML files are skipped."""
        (tmp_path / "empty.yaml").write_text("")
        (tmp_path / "good.yaml").write_text(yaml.dump({"name": "good", "transport": "stdio"}))
        configs = load_mcp_configs(tmp_path)
        assert len(configs) == 1
        assert configs[0].name == "good"

    def test_load_sorted_alphabetically(self, tmp_path: Path) -> None:
        """Config files are loaded in alphabetical order."""
        (tmp_path / "z-last.yaml").write_text(yaml.dump({"name": "last", "transport": "stdio"}))
        (tmp_path / "a-first.yaml").write_text(yaml.dump({"name": "first", "transport": "stdio"}))
        configs = load_mcp_configs(tmp_path)
        assert configs[0].name == "first"
        assert configs[1].name == "last"

    def test_committed_neura_memory_template_is_provider_neutral(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The committed memory MCP template is a Neura-named, OAuth-gated read adapter."""
        monkeypatch.delenv("NEURA_MEMORY_MCP_URL", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_TOKEN_URL", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_ID", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_SECRET", raising=False)
        monkeypatch.delenv("NEURA_MEMORY_MCP_SCOPE", raising=False)

        configs = {config.name: config for config in load_mcp_configs(Path("mcp_servers"))}

        config = configs["neura-memory"]
        assert config.transport == "http"
        assert config.resolve_url() == "http://127.0.0.1:8765/mcp"
        assert "Authorization" not in config.resolve_headers()
        assert config.resolve_oauth_client_credentials() == {
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "",
            "client_secret": "",
            "scope": "read",
        }
        assert config.categories == ["memory", "knowledge"]
        assert config.always_loaded_tools == ["query"]

    def test_committed_neura_memory_template_resolves_url_and_oauth(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("NEURA_MEMORY_MCP_URL", "http://127.0.0.1:9999/mcp")
        monkeypatch.setenv("NEURA_MEMORY_MCP_TOKEN_URL", "http://127.0.0.1:9999/token")
        monkeypatch.setenv("NEURA_MEMORY_MCP_CLIENT_ID", "memory-client")
        monkeypatch.setenv("NEURA_MEMORY_MCP_CLIENT_SECRET", "memory-secret")
        monkeypatch.setenv("NEURA_MEMORY_MCP_SCOPE", "read write")

        configs = {config.name: config for config in load_mcp_configs(Path("mcp_servers"))}

        config = configs["neura-memory"]
        assert config.resolve_url() == "http://127.0.0.1:9999/mcp"
        assert config.resolve_oauth_client_credentials() == {
            "token_url": "http://127.0.0.1:9999/token",
            "client_id": "memory-client",
            "client_secret": "memory-secret",
            "scope": "read write",
        }
