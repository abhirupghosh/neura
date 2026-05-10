"""Tests for Slack OAuth API routes."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_slack_oauth import slack_oauth_router


@dataclass
class MockUser:
    id: str = "admin-user"
    role: str = "admin"
    is_active: bool = True


def _client(*, is_active: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(slack_oauth_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = MockUser(is_active=is_active)
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    return TestClient(app)


def test_get_admin_config_rejects_inactive_admin() -> None:
    client = _client(is_active=False)

    response = client.get("/api/slack/admin/config")

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin account is inactive"
