from __future__ import annotations
import pytest
"""End-to-end sharing tests across project, member, and chat routers."""


import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_chats import chat_router
from neura.server.api_projects import project_router
from neura.server.api_projects_members import project_members_router


def _user(user_id: str, email: str, name: str) -> User:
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


class FakeUserRepo:
    def __init__(self) -> None:
        self.users = {
            "user-a": _user("user-a", "a@example.com", "User A"),
            "user-b": _user("user-b", "b@example.com", "User B"),
            "user-c": _user("user-c", "c@example.com", "User C"),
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
        self.roles: dict[tuple[str, str], str] = {}
        self.added_by: dict[tuple[str, str], str] = {}

    async def add_member(
        self,
        *,
        project_id: str,
        user_id: str,
        role: str,
        added_by: str,
    ) -> dict[str, Any]:
        self.roles[(project_id, user_id)] = role
        self.added_by[(project_id, user_id)] = added_by
        return {
            "project_id": project_id,
            "user_id": user_id,
            "role": role,
            "added_by": added_by,
            "added_at": datetime.now(UTC),
        }

    async def add_member_if_not_last_owner(
        self,
        *,
        project_id: str,
        user_id: str,
        role: str,
        added_by: str,
    ) -> dict[str, Any] | None:
        return await self.add_member(
            project_id=project_id,
            user_id=user_id,
            role=role,
            added_by=added_by,
        )

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.roles.get((project_id, user_id))

    async def list_members(self, project_id: str) -> list[dict[str, Any]]:
        return [
            {
                "project_id": project_id,
                "user_id": user_id,
                "role": role,
                "added_by": self.added_by.get((project_id, user_id)),
                "added_at": datetime.now(UTC),
                "email": f"{user_id}@example.com",
                "name": user_id,
            }
            for (pid, user_id), role in self.roles.items()
            if pid == project_id
        ]

    async def list_project_ids_for_user(self, user_id: str) -> list[str]:
        return [project_id for (project_id, uid), _role in self.roles.items() if uid == user_id]


class FakeProjectRepo:
    def __init__(self, member_repo: FakeMemberRepo) -> None:
        self.member_repo = member_repo
        self.projects: dict[str, dict[str, Any]] = {}
        self.next_id = 1

    async def get_by_slug(self, project_slug: str) -> dict[str, Any] | None:
        return next(
            (
                project
                for project in self.projects.values()
                if project["project_slug"] == project_slug
            ),
            None,
        )

    async def create_with_integrations(
        self,
        *,
        project_slug: str,
        name: str,
        description: str,
        linear_project_id: str,
        linear_team_id: str,
        workspace_root: str,
        branch_name: str,
        integrations: list[tuple[str, str]],
        owner_user_id: str | None = None,
    ) -> str:
        del integrations
        project_id = f"p{self.next_id}"
        self.next_id += 1
        self.projects[project_id] = {
            "project_id": project_id,
            "project_slug": project_slug,
            "name": name,
            "description": description,
            "linear_project_id": linear_project_id,
            "linear_team_id": linear_team_id,
            "workspace_root": workspace_root,
            "branch_name": branch_name,
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
        if owner_user_id:
            await self.member_repo.add_member(
                project_id=project_id,
                user_id=owner_user_id,
                role="owner",
                added_by=owner_user_id,
            )
        return project_id

    async def get(self, project_id: str) -> dict[str, Any] | None:
        return self.projects.get(project_id)

    async def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        project_ids = await self.member_repo.list_project_ids_for_user(user_id)
        return [project for pid, project in self.projects.items() if pid in project_ids]


class FakeIntegrationRepo:
    def __init__(self) -> None:
        self.integrations: dict[str, list[dict[str, Any]]] = {}

    async def get_by_project(self, project_id: str) -> list[dict[str, Any]]:
        return self.integrations.setdefault(
            project_id,
            [
                {
                    "id": f"{project_id}-linear",
                    "project_id": project_id,
                    "integration_type": "linear",
                    "config": json.dumps(
                        {
                            "type": "linear",
                            "linear_project_id": "lp1",
                            "linear_team_id": "lt1",
                        }
                    ),
                },
                {
                    "id": f"{project_id}-github",
                    "project_id": project_id,
                    "integration_type": "github",
                    "config": json.dumps(
                        {
                            "type": "github",
                            "repo_full_name": "abhirupghosh/demo",
                            "repo_id": 123,
                            "default_branch": "main",
                        }
                    ),
                },
            ],
        )

    async def get_by_project_ids(self, project_ids: list[str]) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for project_id in project_ids:
            rows.extend(await self.get_by_project(project_id))
        return rows


class FakeConversationRepo:
    def __init__(self) -> None:
        self.conversations: dict[int, dict[str, Any]] = {}
        self.next_id = 1

    async def create(self, user_id: str, project_id: str | None, title: str) -> dict[str, Any]:
        row = {
            "id": self.next_id,
            "user_id": user_id,
            "project_id": project_id,
            "title": title,
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
        self.next_id += 1
        self.conversations[row["id"]] = row
        return row

    async def get(self, conversation_id: int) -> dict[str, Any] | None:
        return self.conversations.get(conversation_id)

    async def list_for_project(self, project_id: str, **_: Any) -> list[dict[str, Any]]:
        return [
            conversation
            for conversation in self.conversations.values()
            if conversation["project_id"] == project_id
        ]

    async def list_for_user(self, user_id: str, **_: Any) -> list[dict[str, Any]]:
        return [
            conversation
            for conversation in self.conversations.values()
            if conversation["user_id"] == user_id
        ]


class UserMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable):
        user_id = request.headers.get("x-test-user-id", "user-a")
        request.state.user = request.app.state.ctx.user_repo.users[user_id]
        return await call_next(request)


def _client() -> TestClient:
    member_repo = FakeMemberRepo()
    project_repo = FakeProjectRepo(member_repo)
    app = FastAPI()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "project_repo": project_repo,
            "project_member_repo": member_repo,
            "project_integration_repo": FakeIntegrationRepo(),
            "conversation_repo": FakeConversationRepo(),
            "user_repo": FakeUserRepo(),
        },
    )()
    app.include_router(project_router)
    app.include_router(project_members_router)
    app.include_router(chat_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.add_middleware(UserMiddleware)
    return TestClient(app)


@pytest.mark.skip(reason="Linear client removed Phase D")
async def test_e2e_user_added_as_editor_sees_same_project_chat() -> None:
    client = _client()
    linear_client = AsyncMock()
    linear_client.create_project.return_value = {
        "success": True,
        "project": {"id": "lp1"},
    }

    with patch("neura.server.api_projects._get_linear_client", return_value=linear_client):
        created_project = client.post(
            "/api/projects/",
            headers={"x-test-user-id": "user-a"},
            json={
                "project_slug": "shared-project",
                "name": "Shared Project",
                "linear_binding_mode": "create",
                "linear_team_id": "lt1",
                "github_repo_full_name": "abhirupghosh/demo",
                "github_repo_id": 123,
            },
        )

    assert created_project.status_code == 201
    project_id = created_project.json()["project_id"]

    added_member = client.post(
        f"/api/projects/{project_id}/members",
        headers={"x-test-user-id": "user-a"},
        json={"email": "b@example.com", "role": "editor"},
    )
    assert added_member.status_code == 201

    created_chat = client.post(
        "/api/chats",
        headers={"x-test-user-id": "user-a"},
        json={"project_id": project_id, "title": "Shared handoff"},
    )
    assert created_chat.status_code == 201

    user_b_chats = client.get(
        f"/api/chats?project_id={project_id}",
        headers={"x-test-user-id": "user-b"},
    )
    assert user_b_chats.status_code == 200
    assert user_b_chats.json() == [created_chat.json()]

    user_c_chats = client.get(
        f"/api/chats?project_id={project_id}",
        headers={"x-test-user-id": "user-c"},
    )
    assert user_c_chats.status_code == 404
