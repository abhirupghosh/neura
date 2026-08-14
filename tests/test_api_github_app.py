"""Tests for the GitHub App API endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_github_app import github_app_router


@dataclass
class MockUser:
    id: str = "admin-user"
    role: str = "admin"
    is_active: bool = True


def _client(*, is_active: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(github_app_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = MockUser(is_active=is_active)
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    return TestClient(app)


def test_create_manifest_includes_valid_hook_and_supported_events() -> None:
    client = _client()

    with patch("neura.server.api_github_app._redis_setex", new=AsyncMock()):
        response = client.post(
            "/api/github-app/admin/manifest",
            json={
                "name": "Neura Test",
                "url": "https://neura.abhirupghosh.com",
                "redirect_url": (
                    "https://neura-api.up.railway.app"
                    "/api/github-app/manifest/callback"
                ),
            },
        )

    assert response.status_code == 200
    manifest = response.json()["manifest"]
    assert (
        manifest["setup_url"]
        == "https://neura-api.up.railway.app/api/github-app/install/callback"
    )
    assert manifest["setup_on_update"] is True
    assert manifest["hook_attributes"] == {
        "url": "https://neura-api.up.railway.app/webhook/github",
        "active": True,
    }
    assert "installation" not in manifest["default_events"]
    assert "installation_repositories" not in manifest["default_events"]
    assert "pull_request" in manifest["default_events"]
    assert "push" not in manifest["default_events"]
    assert "check_suite" in manifest["default_events"]


def test_create_manifest_honors_explicit_hook_url() -> None:
    client = _client()

    with patch("neura.server.api_github_app._redis_setex", new=AsyncMock()):
        response = client.post(
            "/api/github-app/admin/manifest",
            json={
                "name": "Neura Test",
                "url": "https://neura.abhirupghosh.com",
                "redirect_url": (
                    "https://neura-api.up.railway.app"
                    "/api/github-app/manifest/callback"
                ),
                "hook_url": "https://hooks.example.com/webhook/github",
            },
        )

    assert response.status_code == 200
    manifest = response.json()["manifest"]
    assert manifest["hook_attributes"]["url"] == "https://hooks.example.com/webhook/github"


def test_create_manifest_rejects_inactive_admin() -> None:
    client = _client(is_active=False)

    response = client.post(
        "/api/github-app/admin/manifest",
        json={
            "name": "Neura Test",
            "url": "https://neura.abhirupghosh.com",
            "redirect_url": (
                "https://neura-api.up.railway.app/api/github-app/manifest/callback"
            ),
        },
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Admin account is inactive"
