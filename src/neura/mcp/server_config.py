"""MCP server configuration model and YAML loader."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

_ENV_VAR_RE = re.compile(r"\$\{([^}]+)\}")

# Module-level overrides — checked before os.environ when resolving ${VAR}
# references.  Populated at startup with workspace-level tokens from the DB
# so that MCP configs pick up DB-stored keys as a fallback.
_overrides: dict[str, str] = {}


def set_mcp_env_overrides(overrides: dict[str, str]) -> None:
    """Set module-level env overrides (checked before os.environ)."""
    _overrides.update(overrides)


def clear_mcp_env_overrides(keys: Iterable[str] | None = None) -> None:
    """Remove module-level env overrides."""
    if keys is None:
        _overrides.clear()
        return
    for key in keys:
        _overrides.pop(key, None)


def _resolve_value(val: str) -> str:
    """Resolve all ${VAR} and ${VAR:-default} references in a string."""

    def _replace(m: re.Match[str]) -> str:
        ref = m.group(1)
        if ":-" in ref:
            env_name, default = ref.split(":-", 1)
            return _overrides.get(env_name, os.environ.get(env_name, default))
        return _overrides.get(ref, os.environ.get(ref, ""))

    return _ENV_VAR_RE.sub(_replace, val)


class MCPOAuthClientCredentialsConfig(BaseModel):
    """OAuth client-credentials settings for an HTTP MCP server."""

    token_url: str
    client_id: str
    client_secret: str
    scope: str = ""


class MCPServerConfig(BaseModel):
    """Configuration for a single MCP server."""

    name: str
    description: str = ""
    transport: str  # "stdio" or "http"
    command: str | None = None  # For stdio transport
    args: list[str] = Field(default_factory=list)
    url: str | None = None  # For http transport
    headers: dict[str, str] = Field(default_factory=dict)
    env: dict[str, str] = Field(default_factory=dict)
    oauth_client_credentials: MCPOAuthClientCredentialsConfig | None = None
    categories: list[str] = Field(default_factory=list)
    always_loaded_tools: list[str] = Field(default_factory=list)

    def resolve_env(self) -> dict[str, str]:
        """Resolve ${VAR} references in env values from os.environ."""
        return {k: _resolve_value(v) for k, v in self.env.items()}

    def resolve_headers(self) -> dict[str, str]:
        """Resolve ${VAR} references in header values from os.environ."""
        return {k: _resolve_value(v) for k, v in self.headers.items()}

    def resolve_url(self) -> str:
        """Resolve ${VAR} references in the URL."""
        return _resolve_value(self.url) if self.url else ""

    def resolve_oauth_client_credentials(self) -> dict[str, str] | None:
        """Resolve OAuth client-credentials placeholders, when configured."""
        config = self.oauth_client_credentials
        if config is None:
            return None
        return {
            "token_url": _resolve_value(config.token_url),
            "client_id": _resolve_value(config.client_id),
            "client_secret": _resolve_value(config.client_secret),
            "scope": _resolve_value(config.scope),
        }


def load_mcp_configs(config_dir: str | Path) -> list[MCPServerConfig]:
    """Load all MCP server configs from YAML files in a directory."""
    config_dir = Path(config_dir)
    configs: list[MCPServerConfig] = []
    if not config_dir.is_dir():
        return configs
    for yaml_file in sorted(config_dir.glob("*.yaml")):
        with yaml_file.open() as f:
            data = yaml.safe_load(f)
        if data:
            configs.append(MCPServerConfig.model_validate(data))
    return configs
