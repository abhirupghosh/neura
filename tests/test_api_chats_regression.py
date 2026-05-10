"""Regression tests for legacy chat API compatibility."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server import api
from neura.server.api_auth import api_auth_dependency


class LegacyRepo:
    def __init__(self) -> None:
        self.conversations: dict[int, dict[str, Any]] = {}
        self.messages: dict[int, list[dict[str, Any]]] = {}

    async def get_by_legacy_session_id(self, session_id: str) -> dict[str, Any] | None:
        return next(
            (
                row
                for row in self.conversations.values()
                if row.get("legacy_session_id") == session_id
            ),
            None,
        )

    async def create(
        self,
        user_id: str,
        project_id: str | None,
        title: str,
        legacy_session_id: str | None = None,
    ) -> dict[str, Any]:
        conversation_id = len(self.conversations) + 1
        row = {
            "id": conversation_id,
            "user_id": user_id,
            "project_id": project_id,
            "legacy_session_id": legacy_session_id,
            "title": title,
            "created_at": datetime.now(UTC),
            "updated_at": datetime.now(UTC),
        }
        self.conversations[conversation_id] = row
        self.messages[conversation_id] = []
        return row

    async def append_message(
        self,
        conversation_id: int,
        role: str,
        content: str,
        author_user_id: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        row = {
            "id": len(self.messages[conversation_id]) + 1,
            "conversation_id": conversation_id,
            "author_user_id": author_user_id,
            "role": role,
            "content": content,
            "model": model,
            "created_at": datetime.now(UTC),
        }
        self.messages[conversation_id].append(row)
        return row

    async def list_legacy_for_user(self, user_id: str) -> list[dict[str, Any]]:
        rows = [
            {
                **row,
                "message_count": len(self.messages[row["id"]]),
            }
            for row in self.conversations.values()
            if row["user_id"] == user_id and row.get("legacy_session_id")
        ]
        return sorted(rows, key=lambda row: row["updated_at"], reverse=True)

    async def list_messages(self, conversation_id: int) -> list[dict[str, Any]]:
        return list(self.messages.get(conversation_id, []))


class UserMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = User(
            id="u1",
            email="u1@example.com",
            name="User One",
            password_hash="x",
            api_token=None,
            role="agent",
            agent_slot=None,
            is_active=True,
            created_at=None,  # type: ignore[arg-type]
            updated_at=None,  # type: ignore[arg-type]
        )
        return await call_next(request)


def _client(repo: LegacyRepo) -> TestClient:
    app = FastAPI()
    app.state.ctx = type("Ctx", (), {"conversation_repo": repo})()
    app.add_middleware(UserMiddleware)
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    app.include_router(api.api_router)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _mock_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    api._chat_messages.clear()
    api._chat_sessions.clear()

    async def fake_run_agent_for_chat(session_id: str, user_message: str, **_: object) -> str:
        return f"reply to {session_id}: {user_message}"

    monkeypatch.setattr(api, "_run_agent_for_chat", fake_run_agent_for_chat)


def test_legacy_post_chat_response_shape_unchanged() -> None:
    client = _client(LegacyRepo())

    response = client.post(
        "/api/chat",
        json={"session_id": "legacy-1", "message": "hello"},
    )

    assert response.status_code == 201
    payload = response.json()
    assert set(payload) == {"session_id", "message"}
    assert payload["session_id"] == "legacy-1"
    assert set(payload["message"]) == {
        "id",
        "session_id",
        "role",
        "content",
        "timestamp",
        "source",
    }
    assert payload["message"]["session_id"] == "legacy-1"
    assert payload["message"]["role"] == "assistant"
    assert payload["message"]["source"] == "chat"


def test_legacy_chat_session_persists_across_app_restart() -> None:
    repo = LegacyRepo()
    first_client = _client(repo)
    created = first_client.post(
        "/api/chat",
        json={"session_id": "legacy-2", "message": "persist me"},
    )
    assert created.status_code == 201

    restarted_client = _client(repo)
    messages = restarted_client.get("/api/chat/legacy-2/messages")

    assert messages.status_code == 200
    assert [message["role"] for message in messages.json()] == ["user", "assistant"]
    assert messages.json()[0]["content"] == "persist me"
    assert messages.json()[1]["content"] == "reply to legacy-2: persist me"


def test_legacy_chat_rebuilds_in_memory_history_for_existing_agent_runner() -> None:
    client = _client(LegacyRepo())

    first = client.post("/api/chat", json={"session_id": "legacy-3", "message": "first"})
    second = client.post("/api/chat", json={"session_id": "legacy-3", "message": "second"})

    assert first.status_code == 201
    assert second.status_code == 201
    assert [message.role for message in api._chat_messages["legacy-3"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
