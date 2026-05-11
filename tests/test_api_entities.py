"""Tests for org-brain entity API reads."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.entities.models import EntityReadRecord
from neura.server.api import api_router
from neura.server.api_auth import get_rate_limiter

AUTH_HEADER = {"Authorization": "Bearer test-api-token"}


@dataclass
class FakeEntityReadRepo:
    entity: EntityReadRecord | None
    calls: list[tuple[str, str, str | None]] = field(default_factory=list)

    async def get_entity(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        asker_user_id: str | None = None,
    ) -> EntityReadRecord | None:
        self.calls.append((tenant_id, entity_id, asker_user_id))
        return self.entity


@pytest.fixture(autouse=True)
def _mock_auth() -> None:
    get_rate_limiter().reset()
    with patch("neura.server.api_auth._get_api_auth_token", return_value="test-api-token"):
        yield


@dataclass
class MockUser:
    id: str = "user-1"
    email: str = "viewer@abhirupghosh.com"
    role: str = "viewer"
    is_active: bool = True


def _client(
    repo: Any | None = None,
    *,
    with_user: bool = True,
    is_active: bool = True,
    tenant_id: str = "platform",
) -> TestClient:
    app = FastAPI()
    if repo is not None:
        app.state.ctx = SimpleNamespace(entity_read_repo=repo)
    app.include_router(api_router)
    if with_user:

        class InjectUserMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = MockUser(is_active=is_active)
                request.state.tenant_id = tenant_id
                return await call_next(request)

        app.add_middleware(InjectUserMiddleware)
    return TestClient(app)


def test_get_entity_returns_compiled_truth_state() -> None:
    refreshed_at = datetime(2026, 5, 10, 12, 0, tzinfo=UTC)
    repo = FakeEntityReadRepo(
        EntityReadRecord(
            id="entity-1",
            tenant_id="platform",
            entity_type="person",
            slug="sapna-g",
            display_name="Sapna G",
            aliases=("sapna",),
            properties={"title": "CEO", "per_asker_addenda": ["private note"]},
            compiled_truth_dirty=True,
            last_refresh_at=refreshed_at,
        )
    )

    response = _client(repo, tenant_id="tenant-from-state").get(
        "/api/entities/entity-1?tenant_id=tenant-from-query",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == "entity-1"
    assert data["properties"] == {"title": "CEO"}
    assert data["compiled_truth_dirty"] is True
    assert data["last_refresh_at"] == "2026-05-10T12:00:00Z"
    assert repo.calls == [("tenant-from-state", "entity-1", "user-1")]


def test_get_entity_omits_acl_filtered_profile_state_buckets() -> None:
    repo = FakeEntityReadRepo(
        EntityReadRecord(
            id="entity-1",
            tenant_id="platform",
            entity_type="person",
            slug="sapna-g",
            display_name="Sapna G",
            properties={
                "title": "CEO",
                "per_asker_addenda": ["Private channel says Sapna owns the acquisition thread."],
                "visibility_scoped_facts": [
                    {
                        "visibility_scope": "slack_channel:C-private-x",
                        "text": "Private channel says Sapna owns the acquisition thread.",
                    }
                ],
            },
        )
    )

    response = _client(repo).get(
        "/api/entities/entity-1",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 200
    assert response.json()["properties"] == {"title": "CEO"}
    assert repo.calls == [("platform", "entity-1", "user-1")]


def test_get_entity_requires_authenticated_user_context() -> None:
    response = _client(FakeEntityReadRepo(None), with_user=False).get(
        "/api/entities/entity-1",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 401


def test_get_entity_rejects_inactive_user_context() -> None:
    response = _client(FakeEntityReadRepo(None), is_active=False).get(
        "/api/entities/entity-1",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Account is inactive"


def test_get_entity_returns_404_when_missing() -> None:
    response = _client(FakeEntityReadRepo(None)).get(
        "/api/entities/missing",
        headers=AUTH_HEADER,
    )

    assert response.status_code == 404


def test_get_entity_returns_503_without_repository() -> None:
    response = _client().get("/api/entities/entity-1", headers=AUTH_HEADER)

    assert response.status_code == 503
