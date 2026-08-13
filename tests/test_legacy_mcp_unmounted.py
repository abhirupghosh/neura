"""Legacy MCP mounts are no longer registered on the FastAPI app."""

from __future__ import annotations

from fastapi.testclient import TestClient

from neura.main import create_app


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
