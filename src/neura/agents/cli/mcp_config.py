"""MCP configuration file management for CLI agent sessions."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)


def create_mcp_config(
    session_id: str,
    project_mcp_servers: dict | None = None,
    custom_servers: dict | None = None,
) -> str:
    """Write /tmp/mcp-config-{session_id}.json. Returns path."""
    config: dict = {"mcpServers": {}}
    if project_mcp_servers:
        config["mcpServers"].update(project_mcp_servers)
    if custom_servers:
        config["mcpServers"].update(custom_servers)
    path = f"/tmp/mcp-config-{session_id}.json"
    Path(path).write_text(json.dumps(config, indent=2))
    logger.info("mcp_config.created", session_id=session_id, path=path)
    return path


def load_project_mcp_servers(project_path: str) -> dict:
    """Read MCP server configs from .mcp.json and ~/.claude.json."""
    servers: dict = {}
    # 1. Project .mcp.json
    mcp_json = Path(project_path) / ".mcp.json"
    if mcp_json.exists():
        data = json.loads(mcp_json.read_text())
        servers.update(data.get("mcpServers", {}))
    # 2. Global ~/.claude.json
    global_claude = Path.home() / ".claude.json"
    if global_claude.exists():
        data = json.loads(global_claude.read_text())
        servers.update(data.get("mcpServers", {}))
    return servers


def cleanup_mcp_config(session_id: str) -> None:
    """Delete config file after 5-second delay in daemon thread."""

    def _delayed_delete() -> None:
        time.sleep(5)
        path = Path(f"/tmp/mcp-config-{session_id}.json")
        path.unlink(missing_ok=True)
        logger.debug("mcp_config.cleaned_up", session_id=session_id)

    t = threading.Thread(target=_delayed_delete, daemon=True)
    t.start()
