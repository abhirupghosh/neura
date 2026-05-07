"""Tests for artifact API routes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server.api_artifacts import ARTIFACT_CONTENT_MAX_LENGTH, artifact_router
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency


def _user(user_id: str = "u1") -> User:
    return User(
        id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        password_hash="x",
        api_token=None,
        role="agent",
        agent_slot=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


class FakeArtifactRepo:
    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {
            1: {
                "id": 1,
                "scope": "user",
                "owner_user_id": "u1",
                "project_id": None,
                "kind": "prompt",
                "name": "Review",
                "content": "Review this",
                "metadata": None,
                "created_at": "2026-05-07T00:00:00",
                "updated_at": "2026-05-07T00:00:00",
            }
        }
        self.next_id = 2
        self.references: list[int] = []

    async def list_for_user(self, owner_user_id: str, kind: str | None = None) -> list[dict]:
        return [
            row
            for row in self.rows.values()
            if row["scope"] == "user"
            and row["owner_user_id"] == owner_user_id
            and (kind is None or row["kind"] == kind)
        ]

    async def list_for_project(self, project_id: str, kind: str | None = None) -> list[dict]:
        return [
            row
            for row in self.rows.values()
            if row["scope"] == "project"
            and row["project_id"] == project_id
            and (kind is None or row["kind"] == kind)
        ]

    async def create(self, **kwargs: Any) -> dict:
        row = {"id": self.next_id, **kwargs}
        self.rows[self.next_id] = row
        self.next_id += 1
        return row

    async def get(self, artifact_id: int) -> dict | None:
        return self.rows.get(artifact_id)

    async def update(self, artifact_id: int, **kwargs: Any) -> dict | None:
        row = self.rows.get(artifact_id)
        if not row:
            return None
        row.update({key: value for key, value in kwargs.items() if value is not None})
        return row

    async def copy_with_scope(self, artifact_id: int, **kwargs: Any) -> dict | None:
        source = self.rows.get(artifact_id)
        if not source:
            return None
        return await self.create(
            scope=kwargs["scope"],
            owner_user_id=kwargs["owner_user_id"],
            project_id=kwargs["project_id"],
            kind=source["kind"],
            name=source["name"],
            content=source["content"],
            metadata=source.get("metadata"),
        )

    async def referenced_conversation_ids(self, artifact_id: int) -> list[int]:
        return self.references if artifact_id in self.rows else []

    async def delete(self, artifact_id: int) -> None:
        self.rows.pop(artifact_id, None)


class FakeMemberRepo:
    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return "editor" if project_id == "p1" and user_id in {"u1", "u2"} else None


class UserMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = _user(request.headers.get("x-test-user-id", "u1"))
        return await call_next(request)


def _client(repo: FakeArtifactRepo) -> TestClient:
    app = FastAPI()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "artifact_repo": repo,
            "project_member_repo": FakeMemberRepo(),
        },
    )()
    app.include_router(artifact_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.add_middleware(UserMiddleware)
    return TestClient(app)


def test_list_user_artifacts_filters_to_owner() -> None:
    client = _client(FakeArtifactRepo())

    response = client.get("/api/artifacts?scope=user")

    assert response.status_code == 200
    assert response.json()[0]["name"] == "Review"


def test_create_project_artifact_requires_editor() -> None:
    repo = FakeArtifactRepo()
    client = _client(repo)

    response = client.post(
        "/api/artifacts",
        json={
            "scope": "project",
            "project_id": "p1",
            "kind": "file",
            "name": "spec.md",
            "content": "Spec",
        },
    )

    assert response.status_code == 201
    assert response.json()["scope"] == "project"


def test_promote_user_to_project_copy_semantics() -> None:
    repo = FakeArtifactRepo()
    client = _client(repo)

    response = client.patch(
        "/api/artifacts/1",
        json={"scope": "project", "project_id": "p1"},
    )

    assert response.status_code == 200
    assert response.json()["id"] != 1
    assert response.json()["scope"] == "project"
    assert repo.rows[1]["scope"] == "user"

    personal = client.get("/api/artifacts?scope=user&kind=prompt")
    project = client.get("/api/artifacts?scope=project&project_id=p1&kind=prompt")

    assert personal.status_code == 200
    assert project.status_code == 200
    assert [artifact["id"] for artifact in personal.json()] == [1]
    assert [artifact["id"] for artifact in project.json()] == [response.json()["id"]]


def test_delete_rejected_when_referenced() -> None:
    repo = FakeArtifactRepo()
    repo.references = [42]
    client = _client(repo)

    response = client.delete("/api/artifacts/1")

    assert response.status_code == 409
    assert response.json()["detail"]["referenced_in_chat_ids"] == [42]
    assert 1 in repo.rows


def test_non_owner_patch_is_hidden_as_not_found() -> None:
    client = _client(FakeArtifactRepo())

    existing = client.patch(
        "/api/artifacts/1",
        headers={"x-test-user-id": "u2"},
        json={"name": "Mine now"},
    )
    missing = client.patch(
        "/api/artifacts/999",
        headers={"x-test-user-id": "u2"},
        json={"name": "Mine now"},
    )

    assert existing.status_code == 404
    assert missing.status_code == 404


def test_non_owner_delete_is_hidden_as_not_found() -> None:
    repo = FakeArtifactRepo()
    client = _client(repo)

    response = client.delete("/api/artifacts/1", headers={"x-test-user-id": "u2"})

    assert response.status_code == 404
    assert 1 in repo.rows


def test_project_editor_can_patch_artifact_owned_by_removed_member() -> None:
    repo = FakeArtifactRepo()
    repo.rows[2] = {
        "id": 2,
        "scope": "project",
        "owner_user_id": "former-owner",
        "project_id": "p1",
        "kind": "file",
        "name": "spec.md",
        "content": "Spec",
        "metadata": None,
        "created_at": "2026-05-07T00:00:00",
        "updated_at": "2026-05-07T00:00:00",
    }
    client = _client(repo)

    response = client.patch(
        "/api/artifacts/2",
        headers={"x-test-user-id": "u2"},
        json={"name": "updated.md"},
    )

    assert response.status_code == 200
    assert response.json()["name"] == "updated.md"


def test_project_editor_can_delete_artifact_owned_by_removed_member() -> None:
    repo = FakeArtifactRepo()
    repo.rows[2] = {
        "id": 2,
        "scope": "project",
        "owner_user_id": "former-owner",
        "project_id": "p1",
        "kind": "file",
        "name": "spec.md",
        "content": "Spec",
        "metadata": None,
        "created_at": "2026-05-07T00:00:00",
        "updated_at": "2026-05-07T00:00:00",
    }
    client = _client(repo)

    response = client.delete("/api/artifacts/2", headers={"x-test-user-id": "u2"})

    assert response.status_code == 204
    assert 2 not in repo.rows


def test_create_rejects_oversized_content() -> None:
    client = _client(FakeArtifactRepo())

    response = client.post(
        "/api/artifacts",
        json={
            "scope": "user",
            "kind": "prompt",
            "name": "Huge",
            "content": "x" * (ARTIFACT_CONTENT_MAX_LENGTH + 1),
        },
    )

    assert response.status_code == 422


def test_patch_rejects_oversized_content() -> None:
    client = _client(FakeArtifactRepo())

    response = client.patch(
        "/api/artifacts/1",
        json={"content": "x" * (ARTIFACT_CONTENT_MAX_LENGTH + 1)},
    )

    assert response.status_code == 422
