"""HTTP surface for the session registry."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.config import Settings
from neura.server.api_agent_mesh import agent_mesh_router
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from tests.mesh.test_registry import USER_A, FakeDatabase, report, session

_SID = "0b0c7c2e-5d0e-4f0e-9a6e-1f2d3c4b5a69"


def _client(monkeypatch: pytest.MonkeyPatch, *, enabled: bool, user_id: str | None) -> TestClient:
    settings = Settings(
        _env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", AGENT_MESH_ENABLED=enabled
    )
    monkeypatch.setattr("neura.mesh.deps.get_settings", lambda: settings)
    db = FakeDatabase()
    db.store.profiles[USER_A] = {"name": "Ada", "email": "a@abhirupghosh.com"}
    app = FastAPI()
    app.include_router(agent_mesh_router)
    app.state.ctx = type("Ctx", (), {"db_pool": db})()

    async def auth(request: Request) -> str:
        if user_id is not None:
            request.state.user = {"id": user_id}
        return user_id or "shared"

    app.dependency_overrides[api_auth_dependency] = auth
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    return TestClient(app)


def test_flag_off_and_shared_token(monkeypatch: pytest.MonkeyPatch) -> None:
    off = _client(monkeypatch, enabled=False, user_id=USER_A)
    assert off.get("/api/agent-mesh/sessions").status_code == 404
    assert off.post("/api/agent-mesh/hosts/report", json={}).status_code == 404
    anon = _client(monkeypatch, enabled=True, user_id=None)
    assert anon.get("/api/agent-mesh/sessions").status_code == 401


def test_report_rejects_201_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, enabled=True, user_id=USER_A)
    one = session("s0").model_dump(mode="json")
    body = report("box", [session("s0")]).model_dump(mode="json")
    body["sessions"] = [{**one, "external_session_id": f"s{i}"} for i in range(201)]
    assert client.post("/api/agent-mesh/hosts/report", json=body).status_code == 422


def test_report_then_list_returns_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client(monkeypatch, enabled=True, user_id=USER_A)
    posted = client.post(
        "/api/agent-mesh/hosts/report",
        json=report(
            "abhirup-devbox",
            [
                session(
                    _SID,
                    name="billing schema fix",
                    repo="abhirupghosh/neura",
                    branch="feat/418-billing-schema",
                    ticket_id="abhirupghosh/neura#418",
                    started_at="2026-11-28T09:12:03Z",
                    last_activity_at="2026-11-28T09:40:11Z",
                ),
                session("codex-1", tool="codex", state="busy"),
            ],
        ).model_dump(mode="json"),
    )
    assert posted.status_code == 200
    payload = posted.json()
    assert payload["poll_after_seconds"] == 10 and payload["sessions"][0]["session_id"]
    listed = client.get("/api/agent-mesh/sessions").json()["hosts"][0]
    assert listed["host_id"] == payload["host_id"]
    assert listed["owner"]["email"] == "a@abhirupghosh.com"
    assert listed["sessions"][0]["pending_messages"] == 0
    narrowed = client.get("/api/agent-mesh/sessions", params={"tool": "codex"}).json()
    assert narrowed["hosts"][0]["sessions"][0]["external_session_id"] == "codex-1"
    assert client.get("/api/agent-mesh/sessions", params={"tool": "bogus"}).status_code == 422
    assert client.get("/api/agent-mesh/sessions", params={"state": "bogus"}).status_code == 422
