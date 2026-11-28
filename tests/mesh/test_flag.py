"""The mesh HTTP surface is absent unless AGENT_MESH_ENABLED is on."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from neura.config import Settings
from neura.mesh.deps import require_mesh_enabled
from neura.server.api_agent_mesh import agent_mesh_router
from neura.server.api_agent_mesh_messages import agent_mesh_messages_router
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", **overrides)


def test_flag_defaults_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_MESH_ENABLED", raising=False)
    assert _settings().AGENT_MESH_ENABLED is False


def test_require_mesh_enabled_404_when_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("neura.mesh.deps.get_settings", lambda: _settings())
    with pytest.raises(HTTPException) as raised:
        require_mesh_enabled()
    assert raised.value.status_code == 404


def test_require_mesh_enabled_passes_when_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "neura.mesh.deps.get_settings",
        lambda: _settings(AGENT_MESH_ENABLED=True),
    )
    require_mesh_enabled()


def test_sessions_404_when_flag_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_MESH_ENABLED", raising=False)
    monkeypatch.setattr("neura.config.get_settings", lambda: _settings())
    from neura.main import create_app

    create_app()
    app = FastAPI()
    app.include_router(agent_mesh_router)
    app.include_router(agent_mesh_messages_router)
    response = TestClient(app).get("/api/agent-mesh/sessions")
    assert response.status_code == 404


def test_routers_carry_the_gate_and_no_routes() -> None:
    for router in (agent_mesh_router, agent_mesh_messages_router):
        assert router.prefix == "/api/agent-mesh"
        assert router.routes == []
        calls = [dependency.dependency for dependency in router.dependencies]
        assert calls == [rate_limit_dependency, api_auth_dependency, require_mesh_enabled]
