"""Bearer-auth + write-gate tests for the agent-workbench MCP servers.

Three layers:

1. **HTTP-level auth** — TestClient against a FastAPI app with both
   MCP servers mounted, asserting 401s for missing / malformed / wrong
   bearer + 200 for the shared and per-user paths on /health.
2. **Write-tool gate** — drive ``authorize_write_or_raise`` directly via
   the scope fixtures so we don't need a JSON-RPC round-trip to prove
   shared-token writes are rejected.
3. **Public routes** — ``/setup`` and ``/.well-known/mcp/<server>`` are
   reachable without a bearer.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.agent_workbench import evidence_mcp, memory_mcp
from neura.agent_workbench import pool as pool_module
from neura.server.mcp_auth import (
    MCPToolError,
    authorize_write_or_raise,
)

# ---------------------------------------------------------------------------
# App factory with both MCP servers mounted
# ---------------------------------------------------------------------------


@pytest.fixture()
def app_with_both_mcps(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """Fresh FastAPI app with both pr-evidence and agent-memory mounted."""
    app = FastAPI()

    # Bootstrap context — present so the per-user lookup has a pool slot.
    class _Ctx:
        db_pool = object()

    app.state.ctx = _Ctx()

    # Stub the workbench pool so /health doesn't try to dial real Postgres.
    # ``pool_status`` reads ``_closed`` / ``get_size`` / ``get_idle_size``
    # so we plumb those minimally.
    fake_pool = SimpleNamespace(
        is_closing=lambda: False,
        fetchval=AsyncMock(return_value=1),
        _closed=False,
        get_size=lambda: 1,
        get_idle_size=lambda: 1,
    )

    async def _fake_get_pool() -> Any:
        return fake_pool

    monkeypatch.setattr(evidence_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(memory_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(pool_module, "_pool", fake_pool)

    evidence_mcp.register_pr_evidence_mcp(app)
    memory_mcp.register_agent_memory_mcp(app)
    return app


@pytest.fixture()
def client(app_with_both_mcps: FastAPI) -> TestClient:
    return TestClient(app_with_both_mcps)


# ---------------------------------------------------------------------------
# HTTP-level auth
# ---------------------------------------------------------------------------


class TestNoBearer:
    """Routes under /mcp/pr-evidence and /mcp/agent-memory require a bearer."""

    def test_pr_evidence_health_401_without_bearer(self, client: TestClient) -> None:
        resp = client.get("/mcp/pr-evidence/health")
        assert resp.status_code == 401
        body = resp.json()
        assert body["error"]["category"] == "client"
        assert body["error"]["code"] == "unauthorized"
        assert "Bearer" in resp.headers.get("WWW-Authenticate", "")

    def test_agent_memory_health_401_without_bearer(self, client: TestClient) -> None:
        resp = client.get("/mcp/agent-memory/health")
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "unauthorized"

    def test_pr_evidence_mount_401_without_bearer(self, client: TestClient) -> None:
        resp = client.post("/mcp/pr-evidence/", json={})
        assert resp.status_code == 401

    def test_agent_memory_mount_401_without_bearer(self, client: TestClient) -> None:
        resp = client.post("/mcp/agent-memory/", json={})
        assert resp.status_code == 401


class TestMalformedBearer:
    """Malformed Authorization headers fall in the ``malformed`` bucket."""

    def test_empty_bearer_token_rejected(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/pr-evidence/health",
            headers={"Authorization": "Bearer "},
        )
        assert resp.status_code == 401

    def test_non_bearer_scheme_rejected(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/pr-evidence/health",
            headers={"Authorization": "Basic dGVzdDp0ZXN0"},
        )
        assert resp.status_code == 401

    def test_wrong_token_rejected(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/pr-evidence/health",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401


class TestSharedTokenAccepted:
    """The shared ``API_AUTH_TOKEN`` opens read-only doors."""

    def test_pr_evidence_health_with_shared_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/pr-evidence/health",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["transport"] == "streamable_http"
        assert body["tool_count"] == 7

    def test_agent_memory_health_with_shared_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/agent-memory/health",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        assert resp.status_code == 200
        assert resp.json()["tool_count"] == 6


class TestPublicRoutes:
    """``/setup`` and ``/.well-known/mcp/<server>`` are unauthenticated."""

    def test_pr_evidence_setup_public(self, client: TestClient) -> None:
        resp = client.get("/mcp/pr-evidence/setup")
        # 200 if the on-disk doc is present; 503 if it isn't. Either way
        # the auth gate does NOT fire.
        assert resp.status_code in (200, 503)

    def test_agent_memory_setup_public(self, client: TestClient) -> None:
        resp = client.get("/mcp/agent-memory/setup")
        assert resp.status_code in (200, 503)

    def test_pr_evidence_well_known_public(self, client: TestClient) -> None:
        resp = client.get("/.well-known/mcp/pr-evidence")
        assert resp.status_code in (200, 503)

    def test_agent_memory_well_known_public(self, client: TestClient) -> None:
        resp = client.get("/.well-known/mcp/agent-memory")
        assert resp.status_code in (200, 503)


# ---------------------------------------------------------------------------
# Write-tool authorization gate
# ---------------------------------------------------------------------------


class TestAuthorizeWriteOrRaise:
    """The shared-token + no-scope branches must raise structured errors."""

    def test_user_scope_returns_context(self, user_scope: dict[str, Any]) -> None:
        ctx = authorize_write_or_raise()
        assert ctx["kind"] == "user"
        assert ctx["email"] == "tester@abhirupghosh.com"

    def test_shared_scope_rejected(self, shared_scope: dict[str, Any]) -> None:
        with pytest.raises(MCPToolError) as ei:
            authorize_write_or_raise()
        err = ei.value
        assert err.category == "client"
        assert err.code == "write_requires_user_token"

    def test_no_scope_rejected(self, no_scope: None) -> None:
        with pytest.raises(MCPToolError) as ei:
            authorize_write_or_raise()
        err = ei.value
        assert err.category == "client"
        assert err.code == "write_requires_user_token"

    def test_user_scope_missing_email_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A 'user' kind but with no email → still rejected (defence-in-depth)."""
        from neura.server import mcp_auth

        broken_scope: dict[str, Any] = {
            mcp_auth.SCOPE_KEY_AUTH: {
                "kind": "user",
                "client_id": "user:abc",
                "user_id": "abc",
                # email intentionally omitted
            }
        }
        token = mcp_auth.current_scope_var.set(broken_scope)
        try:
            with pytest.raises(MCPToolError) as ei:
                authorize_write_or_raise()
            assert ei.value.code == "write_requires_user_token"
        finally:
            mcp_auth.current_scope_var.reset(token)


# ---------------------------------------------------------------------------
# classify_bearer behaviour (direct, no HTTP)
# ---------------------------------------------------------------------------


class TestClassifyBearer:
    async def test_missing_header_returns_missing(self) -> None:
        from neura.server.mcp_auth import classify_bearer

        outcome, ctx = await classify_bearer({"type": "http", "headers": []})
        assert outcome == "missing"
        assert ctx is None

    async def test_non_bearer_scheme_malformed(self) -> None:
        from neura.server.mcp_auth import classify_bearer

        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Basic abc")],
        }
        outcome, _ = await classify_bearer(scope)
        assert outcome == "malformed"

    async def test_shared_token_classified_as_ok_shared(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from neura.config import get_settings
        from neura.server.mcp_auth import classify_bearer

        monkeypatch.setenv("API_AUTH_TOKEN", "shared-tok")
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
        get_settings.cache_clear()
        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer shared-tok")],
        }
        outcome, ctx = await classify_bearer(scope)
        assert outcome == "ok_shared"
        assert ctx is not None
        assert ctx["kind"] == "shared"
        assert ctx["client_id"].startswith("tok:")

    async def test_user_token_classified_as_ok_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.server.mcp_auth import classify_bearer

        user = SimpleNamespace(id="user-x", email="x@abhirupghosh.com", is_active=True)

        async def _lookup(_scope: Any, token: str) -> Any:
            if token == "user-tok":
                return user
            return None

        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer user-tok")],
        }
        outcome, ctx = await classify_bearer(scope, lookup_user_by_token=_lookup)
        assert outcome == "ok_user"
        assert ctx is not None
        assert ctx["kind"] == "user"
        assert ctx["user_id"] == "user-x"
        assert ctx["email"] == "x@abhirupghosh.com"

    async def test_inactive_user_rejected(self) -> None:
        from neura.server.mcp_auth import classify_bearer

        user = SimpleNamespace(id="u", email="x@abhirupghosh.com", is_active=False)

        async def _lookup(_scope: Any, token: str) -> Any:
            return user

        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer any-token")],
        }
        outcome, ctx = await classify_bearer(scope, lookup_user_by_token=_lookup)
        assert outcome == "invalid"
        assert ctx is None

    async def test_unknown_token_rejected(self) -> None:
        from neura.server.mcp_auth import classify_bearer

        async def _lookup(_scope: Any, _token: str) -> Any:
            return None

        scope: dict[str, Any] = {
            "type": "http",
            "headers": [(b"authorization", b"Bearer ghost-token")],
        }
        outcome, _ = await classify_bearer(scope, lookup_user_by_token=_lookup)
        assert outcome == "invalid"


# ---------------------------------------------------------------------------
# MCPToolError helper coverage
# ---------------------------------------------------------------------------


class TestMCPToolError:
    def test_to_response_minimal(self) -> None:
        err = MCPToolError(category="client", code="x", message="m")
        payload = err.to_response()
        assert payload["error"]["category"] == "client"
        assert payload["error"]["code"] == "x"
        assert payload["error"]["message"] == "m"
        assert "retry_after_s" not in payload["error"]
        assert "correlation_id" not in payload["error"]

    def test_to_response_with_correlation_and_retry(self) -> None:
        err = MCPToolError(
            category="external",
            code="db_unavailable",
            message="m",
            retry_after_s=10,
        )
        payload = err.to_response(correlation_id="abc123")
        assert payload["error"]["retry_after_s"] == 10
        assert payload["error"]["correlation_id"] == "abc123"

    def test_to_response_with_details_splat(self) -> None:
        err = MCPToolError(
            category="client",
            code="payload_too_large",
            message="m",
            details={"max_bytes": 1024, "actual_bytes": 2048},
        )
        payload = err.to_response()
        # Details are splatted into the error envelope.
        assert payload["error"]["max_bytes"] == 1024
        assert payload["error"]["actual_bytes"] == 2048
