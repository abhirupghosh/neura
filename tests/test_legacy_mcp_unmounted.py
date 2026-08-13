"""Legacy MCP mounts are no longer registered on the FastAPI app."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from neura.bootstrap import _CHAT_MCP_SERVER_NAMES
from neura.main import create_app
from neura.mcp.server_config import load_mcp_configs

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MOUNTED = "/mcp/agent-workbench"
_UNMOUNTED = ("/mcp/pr-evidence", "/mcp/agent-memory", "/mcp/agent-orchestrator")


def test_legacy_mcp_paths_are_unmounted() -> None:
    app = create_app()
    client = TestClient(app)
    for path in (
        "/mcp/pr-evidence/setup",
        "/mcp/agent-memory/setup",
        "/mcp/agent-orchestrator/setup",
    ):
        assert client.get(path).status_code == 404


def test_workbench_mcp_setup_still_public() -> None:
    app = create_app()
    client = TestClient(app)
    resp = client.get("/mcp/agent-workbench/setup")
    assert resp.status_code == 200
    assert "/mcp/agent-workbench" in resp.text


def test_chat_mcp_allowlist_loads_workbench_not_legacy() -> None:
    assert "agent-workbench" in _CHAT_MCP_SERVER_NAMES
    assert "pr-evidence" not in _CHAT_MCP_SERVER_NAMES
    assert "agent-memory" not in _CHAT_MCP_SERVER_NAMES


def test_mcp_yaml_targets_mounted_workbench() -> None:
    configs = {config.name: config for config in load_mcp_configs(_REPO_ROOT / "mcp_servers")}
    for name in ("agent-workbench", "pr-evidence", "agent-memory"):
        assert name in configs
        url = configs[name].url
        assert _MOUNTED in url
        assert not any(legacy in url for legacy in _UNMOUNTED)


def test_repo_mcp_json_points_at_mounted_workbench() -> None:
    data = json.loads((_REPO_ROOT / ".mcp.json").read_text())
    servers = data["mcpServers"]
    assert "neura-agent-workbench" in servers
    assert "neura-pr-evidence" not in servers
    assert "neura-agent-memory" not in servers
    urls = [
        str(entry.get("url") or "") for name, entry in servers.items() if name.startswith("neura-")
    ]
    assert urls
    assert all(_MOUNTED in url for url in urls)
    assert not any(legacy in url for url in urls for legacy in _UNMOUNTED)
