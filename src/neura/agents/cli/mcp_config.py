"""MCP config file management for CLI agent sessions."""

from __future__ import annotations

import contextlib
import json
import tempfile
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

_CONFIG_DIR = Path(tempfile.gettempdir()) / "neura-mcp-configs"


def create_mcp_config(
    session_id: str,
    project_mcp_servers: dict | None = None,
    custom_servers: dict | None = None,
) -> str:
    """Create a temporary MCP config file for a CLI session.

    Merges project-level MCP servers with any custom overrides into a
    single JSON file that can be passed via ``--mcp-config``.

    Args:
        session_id: Session identifier (used in the filename).
        project_mcp_servers: Servers discovered from the project
            ``.mcp.json`` or ``~/.claude.json``.
        custom_servers: Additional servers to include.

    Returns:
        Absolute path to the created config file.
    """
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    servers: dict = {}
    if project_mcp_servers:
        servers.update(project_mcp_servers)
    if custom_servers:
        servers.update(custom_servers)

    config = {"mcpServers": servers}
    path = _CONFIG_DIR / f"mcp-config-{session_id}.json"
    path.write_text(json.dumps(config, indent=2))

    logger.debug(
        "mcp_config.created",
        session_id=session_id,
        path=str(path),
        server_count=len(servers),
    )
    return str(path)


def load_project_mcp_servers(project_dir: str) -> dict:
    """Load MCP server configs from project and global config files.

    Checks:
    1. ``<project_dir>/.mcp.json``
    2. ``~/.claude.json``

    Args:
        project_dir: Path to the project root.

    Returns:
        Dict of ``{server_name: server_config}`` merged from all sources.
    """
    servers: dict = {}

    # Project-level .mcp.json
    project_mcp = Path(project_dir) / ".mcp.json"
    if project_mcp.is_file():
        try:
            data = json.loads(project_mcp.read_text())
            servers.update(data.get("mcpServers", {}))
        except (json.JSONDecodeError, OSError):
            logger.warning("mcp_config.project_parse_error", path=str(project_mcp))

    # Global ~/.claude.json
    global_config = Path.home() / ".claude.json"
    if global_config.is_file():
        try:
            data = json.loads(global_config.read_text())
            # Global servers have lower priority — don't overwrite project ones
            for name, cfg in data.get("mcpServers", {}).items():
                if name not in servers:
                    servers[name] = cfg
        except (json.JSONDecodeError, OSError):
            logger.warning("mcp_config.global_parse_error", path=str(global_config))

    return servers


def cleanup_mcp_config(session_id: str) -> None:
    """Remove the temporary MCP config file for *session_id*.

    Silently ignores missing files.
    """
    path = _CONFIG_DIR / f"mcp-config-{session_id}.json"
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
