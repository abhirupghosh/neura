"""Tests for project member API routes."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_projects_members import project_members_router


def _user(user_id: str, email: str, name: str = "User") -> User:
    return User(
        id=user_id,
        email=email,
        name=name,
        password_hash="x",
        api_token=None,
        role="agent",
        agent_slot=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


class FakeProjectRepo:
    async def get(self, project_id: str) -> dict[str, str] | None:
        return {"project_id": project_id, "project_slug": "proj"} if project_id == "p1" else None


class FakeUserRepo:
    def __init__(self) -> None:
        self.users = {
            "owner": _user("owner", "owner@example.com", "Owner"),
            "editor": _user("editor", "editor@example.com", "Editor"),
        }

    async def get_by_id(self, user_id: str) -> User | None:
        return self.users.get(user_id)

    async def get_by_email(self, email: str) -> User | None:
        return next((user for user in self.users.values() if user.email == email), None)

    async def search_active(self, query: str = "", limit: int = 20) -> list[dict[str, Any]]:
        del limit
        return [
            {"id": user.id, "email": user.email, "name": user.name, "role": user.role}
            for user in self.users.values()
            if not query or query in user.email or query in user.name
        ]


class FakeMemberRepo:
    def __init__(self) -> None:
        self.roles = {("p1", "owner"): "owner", ("p1", "editor"): "editor"}
        self.removed: tuple[str, str] | None = None
        self.count_owners_called = False

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.roles.get((project_id, user_id))

    async def list_members(self, project_id: str) -> list[dict[str, Any]]:
        return [
            {
                "project_id": project_id,
                "user_id": "owner",
                "role": "owner",
                "added_by": "owner",
                "added_at": "2026-05-07T00:00:00",
                "email": "owner@example.com",
                "name": "Owner",
            }
        ]

    async def add_member(
        self,
        *,
        project_id: str,
        user_id: str,
        role: str,
        added_by: str,
    ) -> dict[str, Any]:
        self.roles[(project_id, user_id)] = role
        return {
            "project_id": project_id,
            "user_id": user_id,
            "role": role,
            "added_by": added_by,
        }

    async def add_member_if_not_last_owner(
        self,
        *,
        project_id: str,
        user_id: str,
        role: str,
        added_by: str,
    ) -> dict[str, Any] | None:
        current_role = self.roles.get((project_id, user_id))
        if current_role == "owner" and role != "owner":
            owner_count = len(
                [
                    current_role
                    for (pid, _), current_role in self.roles.items()
                    if pid == project_id and current_role == "owner"
                ]
            )
            if owner_count <= 1:
                return None
        return await self.add_member(
            project_id=project_id,
            user_id=user_id,
            role=role,
            added_by=added_by,
        )

    async def count_owners(self, project_id: str) -> int:
        self.count_owners_called = True
        return len(
            [role for (pid, _), role in self.roles.items() if pid == project_id and role == "owner"]
        )

    async def remove_member_if_not_last_owner(self, project_id: str, user_id: str) -> bool:
        role = await self.get_role(project_id, user_id)
        if not role:
            return False
        if role == "owner":
            owner_count = len(
                [
                    current_role
                    for (pid, _), current_role in self.roles.items()
                    if pid == project_id and current_role == "owner"
                ]
            )
            if owner_count <= 1:
                return False
        await self.remove_member(project_id, user_id)
        return True

    async def remove_member(self, project_id: str, user_id: str) -> None:
        self.removed = (project_id, user_id)
        self.roles.pop((project_id, user_id), None)


class UserMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user_id: str = "owner") -> None:
        super().__init__(app)
        self.user_id = user_id

    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = _user(self.user_id, f"{self.user_id}@example.com", self.user_id)
        return await call_next(request)


def _client(member_repo: FakeMemberRepo, user_id: str = "owner") -> TestClient:
    app = FastAPI()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "project_repo": FakeProjectRepo(),
            "project_member_repo": member_repo,
            "user_repo": FakeUserRepo(),
        },
    )()
    app.include_router(project_members_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.add_middleware(UserMiddleware, user_id=user_id)
    return TestClient(app)


def test_list_members_requires_viewer_and_returns_members() -> None:
    client = _client(FakeMemberRepo(), user_id="editor")

    response = client.get("/api/projects/p1/members")

    assert response.status_code == 200
    assert response.json()[0]["email"] == "owner@example.com"


def test_member_candidates_requires_owner() -> None:
    client = _client(FakeMemberRepo(), user_id="editor")

    response = client.get("/api/projects/p1/member-candidates?q=editor")

    assert response.status_code == 404


def test_owner_adds_member_by_email() -> None:
    repo = FakeMemberRepo()
    client = _client(repo)

    response = client.post(
        "/api/projects/p1/members",
        json={"email": "editor@example.com", "role": "editor"},
    )

    assert response.status_code == 201
    assert response.json()["user_id"] == "editor"
    assert repo.roles[("p1", "editor")] == "editor"


def test_last_owner_demotion_protection_409() -> None:
    client = _client(FakeMemberRepo())

    response = client.post(
        "/api/projects/p1/members",
        json={"user_id": "owner", "role": "editor"},
    )

    assert response.status_code == 409


def test_last_owner_protection_409() -> None:
    client = _client(FakeMemberRepo())

    response = client.delete("/api/projects/p1/members/owner")

    assert response.status_code == 409


def test_self_removal_allowed_for_non_owner() -> None:
    repo = FakeMemberRepo()
    client = _client(repo, user_id="editor")

    response = client.delete("/api/projects/p1/members/editor")

    assert response.status_code == 204
    assert repo.removed == ("p1", "editor")


def test_delete_member_uses_atomic_last_owner_guard() -> None:
    repo = FakeMemberRepo()
    repo.roles[("p1", "other-owner")] = "owner"
    client = _client(repo)

    response = client.delete("/api/projects/p1/members/other-owner")

    assert response.status_code == 204
    assert repo.removed == ("p1", "other-owner")
    assert repo.count_owners_called is False
