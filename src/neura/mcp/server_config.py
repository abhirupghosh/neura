"""MCP server configuration model and YAML loader."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class MCPServerConfig(BaseModel):
    """Configuration for a single MCP server."""

    name: str
    description: str = ""
    transport: str  # "stdio" or "http"
    command: str | None = None  # For stdio transport
    args: list[str] = Field(default_factory=list)
    url: str | None = None  # For http transport
    env: dict[str, str] = Field(default_factory=dict)
    categories: list[str] = Field(default_factory=list)
    always_loaded_tools: list[str] = Field(default_factory=list)

    def resolve_env(self) -> dict[str, str]:
        """Resolve ${VAR} references in env values from os.environ."""
        resolved = {}
        for key, val in self.env.items():
            if val.startswith("${") and val.endswith("}"):
                env_ref = val[2:-1]
                # Handle default: ${VAR:-default}
                if ":-" in env_ref:
                    env_name, default = env_ref.split(":-", 1)
                    resolved[key] = os.environ.get(env_name, default)
                else:
                    resolved[key] = os.environ.get(env_ref, "")
            else:
                resolved[key] = val
        return resolved

    def resolve_url(self) -> str:
        """Resolve ${VAR} references in the URL."""
        if not self.url:
            return ""
        url = self.url
        if url.startswith("${") and url.endswith("}"):
            env_ref = url[2:-1]
            if ":-" in env_ref:
                env_name, default = env_ref.split(":-", 1)
                return os.environ.get(env_name, default)
            return os.environ.get(env_ref, "")
        return url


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
