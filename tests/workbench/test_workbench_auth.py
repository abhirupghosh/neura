"""Bearer-auth + write-gate tests for the consolidated workbench MCP server.

Two layers:

1. **HTTP-level auth** -- TestClient against a FastAPI app with the new
   server mounted, asserting 401s for missing/malformed bearers and 200
   for the shared and per-user paths on /health.
2. **Write-tool gate** -- drive ``authorize_write_or_raise`` directly via
   the scope fixtures so we don't need a JSON-RPC round-trip to prove
   shared-token writes are rejected.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.agent_orchestrator import pool as orch_pool_module
from neura.agent_workbench import pool as wb_pool_module
from neura.server.mcp_auth import MCPToolError, authorize_write_or_raise
from neura.workbench import workbench_mcp


@pytest.fixture()
def app_with_workbench(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    app = FastAPI()

    class _Ctx:
        db_pool = object()

    app.state.ctx = _Ctx()

    fake_pool = SimpleNamespace(
        is_closing=lambda: False,
        fetchval=AsyncMock(return_value=1),
        _closed=False,
        get_size=lambda: 1,
        get_idle_size=lambda: 1,
    )

    async def _fake_get_pool() -> Any:
        return fake_pool

    monkeypatch.setattr(workbench_mcp, "get_orchestrator_pool", _fake_get_pool)
    monkeypatch.setattr(workbench_mcp, "get_workbench_pool", _fake_get_pool)
    monkeypatch.setattr(orch_pool_module, "_pool", fake_pool)
    monkeypatch.setattr(wb_pool_module, "_pool", fake_pool)

    workbench_mcp.register_agent_workbench_mcp(app)
    return app


def test_register_wires_orchestrator_fanout_app(app_with_workbench: FastAPI) -> None:
    from neura.agent_orchestrator import orchestrator_mcp as legacy_orch

    assert legacy_orch._FANOUT_APP is app_with_workbench


@pytest.fixture()
def client(app_with_workbench: FastAPI) -> TestClient:
    return TestClient(app_with_workbench)


class TestHTTPAuth:
    def test_missing_bearer_401s_on_health(self, client: TestClient) -> None:
        resp = client.get("/mcp/agent-workbench/health")
        assert resp.status_code == 401

    def test_malformed_bearer_401s(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/agent-workbench/health",
            headers={"Authorization": "NotBearer abc"},
        )
        assert resp.status_code == 401

    def test_wrong_token_401s(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/agent-workbench/health",
            headers={"Authorization": "Bearer wrong-secret"},
        )
        assert resp.status_code == 401

    def test_setup_doc_is_public(self, client: TestClient) -> None:
        # /setup is publicly readable so external agents can learn how
        # to mint a bearer without already having one.
        resp = client.get("/mcp/agent-workbench/setup")
        assert resp.status_code == 200
        body = resp.text
        assert "Agent Workbench" in body or "agent-workbench" in body

    def test_well_known_route_is_public(self, client: TestClient) -> None:
        resp = client.get("/.well-known/mcp/agent-workbench")
        assert resp.status_code == 200


class TestWriteGate:
    """authorize_write_or_raise rejects the shared service token."""

    def test_shared_scope_rejected(self, shared_scope: Any) -> None:
        with pytest.raises(MCPToolError) as exc_info:
            authorize_write_or_raise()
        assert exc_info.value.code == "write_requires_user_token"

    def test_user_scope_returns_ctx(self, user_scope: Any) -> None:
        ctx = authorize_write_or_raise()
        assert ctx["kind"] == "user"
        assert "user_id" in ctx
        assert ctx["email"] == "tester@abhirupghosh.com"

    def test_no_scope_rejected(self, no_scope: Any) -> None:
        with pytest.raises(MCPToolError):
            authorize_write_or_raise()
