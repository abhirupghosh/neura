"""Tests for persistent chat API routes."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server.api_chats import chat_router


class FakeRepo:
    def __init__(self) -> None:
        self.conversations: dict[int, dict[str, Any]] = {}
        self.messages: dict[int, list[dict[str, Any]]] = {}

    async def create(self, user_id: str, project_id: str | None, title: str) -> dict[str, Any]:
        row = {
            "id": len(self.conversations) + 1,
            "user_id": user_id,
            "project_id": project_id,
            "title": title,
        }
        self.conversations[row["id"]] = row
        self.messages[row["id"]] = []
        return row

    async def get(self, conversation_id: int) -> dict[str, Any] | None:
        return self.conversations.get(conversation_id)

    async def list_for_user(self, user_id: str, **_: Any) -> list[dict[str, Any]]:
        return [row for row in self.conversations.values() if row["user_id"] == user_id]

    async def list_for_project(self, project_id: str, **_: Any) -> list[dict[str, Any]]:
        return [row for row in self.conversations.values() if row["project_id"] == project_id]

    async def list_messages(self, conversation_id: int, **_: Any) -> list[dict[str, Any]]:
        return self.messages.get(conversation_id, [])

    async def update_title(self, conversation_id: int, title: str) -> None:
        self.conversations[conversation_id]["title"] = title

    async def update_project_id(self, conversation_id: int, project_id: str | None) -> None:
        self.conversations[conversation_id]["project_id"] = project_id

    async def delete(self, conversation_id: int) -> None:
        self.conversations.pop(conversation_id, None)


class UserMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user_id: str = "u1") -> None:
        super().__init__(app)
        self.user_id = user_id

    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = User(
            id=self.user_id,
            email=f"{self.user_id}@example.com",
            name=f"User {self.user_id}",
            password_hash="x",
            api_token=None,
            role="agent",
            agent_slot=None,
            is_active=True,
            created_at=None,  # type: ignore[arg-type]
            updated_at=None,  # type: ignore[arg-type]
        )
        return await call_next(request)


def _client(repo: FakeRepo, user_id: str = "u1") -> TestClient:
    app = FastAPI()
    app.state.ctx = type("Ctx", (), {"conversation_repo": repo})()
    app.add_middleware(UserMiddleware, user_id=user_id)
    app.include_router(chat_router)
    return TestClient(app)


def test_create_and_list_conversations() -> None:
    repo = FakeRepo()
    client = _client(repo)

    created = client.post("/api/chats", json={"title": "Plan", "project_id": "p1"})

    assert created.status_code == 201
    assert created.json()["title"] == "Plan"
    listed = client.get("/api/chats?project_id=p1")
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == created.json()["id"]


def test_patch_and_delete_conversation() -> None:
    repo = FakeRepo()
    client = _client(repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()

    patched = client.patch(f"/api/chats/{created['id']}", json={"title": "Renamed"})
    deleted = client.delete(f"/api/chats/{created['id']}")

    assert patched.status_code == 200
    assert patched.json()["title"] == "Renamed"
    assert deleted.status_code == 204


def test_project_conversation_list_filters_to_current_user() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": "p1", "title": "Mine"}
    repo.conversations[2] = {"id": 2, "user_id": "u2", "project_id": "p1", "title": "Theirs"}
    client = _client(repo, user_id="u1")

    listed = client.get("/api/chats?project_id=p1")

    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [1]


def test_project_conversation_access_requires_creator() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u2", "project_id": "p1", "title": "Theirs"}
    client = _client(repo, user_id="u1")

    response = client.get("/api/chats/1")

    assert response.status_code == 403


def test_patch_can_unset_project_id() -> None:
    repo = FakeRepo()
    client = _client(repo)
    created = client.post("/api/chats", json={"title": "Plan", "project_id": "p1"}).json()

    patched = client.patch(f"/api/chats/{created['id']}", json={"project_id": None})

    assert patched.status_code == 200
    assert patched.json()["project_id"] is None
