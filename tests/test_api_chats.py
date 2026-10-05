"""Tests for persistent chat API routes."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.agents.gateway_chat import DoneEvent
from neura.db.models.user import User
from neura.llm.models import LUNA, SOL
from neura.server import api_chats
from neura.server.api_auth import api_auth_dependency, get_rate_limiter


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """These routes share the module-level 100/60s limiter with every other API test file.

    Reset it around each test so this file's request volume can't 429 a later file.
    """
    get_rate_limiter().reset()
    yield
    get_rate_limiter().reset()


class FakeRepo:
    def __init__(self) -> None:
        self.conversations: dict[int, dict[str, Any]] = {}
        self.messages: dict[int, list[dict[str, Any]]] = {}
        self.feedback: list[dict[str, Any]] = []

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

    async def list_personal_for_user(self, user_id: str, **_: Any) -> list[dict[str, Any]]:
        return [
            row
            for row in self.conversations.values()
            if row["user_id"] == user_id and row["project_id"] is None
        ]

    async def list_for_project(self, project_id: str, **_: Any) -> list[dict[str, Any]]:
        return [row for row in self.conversations.values() if row["project_id"] == project_id]

    async def list_messages(self, conversation_id: int, **_: Any) -> list[dict[str, Any]]:
        return self.messages.get(conversation_id, [])

    async def get_message(self, message_id: int) -> dict[str, Any] | None:
        for messages in self.messages.values():
            for message in messages:
                if message["id"] == message_id:
                    return message
        return None

    async def record_message_feedback(self, **kwargs: Any) -> dict[str, Any]:
        row = {"id": len(self.feedback) + 1, **kwargs, "created_at": None}
        self.feedback.append(row)
        return row

    async def update_title(self, conversation_id: int, title: str) -> None:
        self.conversations[conversation_id]["title"] = title

    async def update_project_id(self, conversation_id: int, project_id: str | None) -> None:
        self.conversations[conversation_id]["project_id"] = project_id

    async def delete(self, conversation_id: int) -> None:
        self.conversations.pop(conversation_id, None)


class FakeUserRepo:
    def __init__(
        self,
        prefs: dict[str, Any] | None = None,
        *,
        fail_get: bool = False,
        fail_set: bool = False,
    ) -> None:
        self.prefs = prefs or {}
        self.saved: dict[str, Any] | None = None
        self.fail_get = fail_get
        self.fail_set = fail_set

    async def get_model_reasoning_prefs(self, user_id: str) -> dict[str, Any]:
        assert user_id == "u1"
        if self.fail_get:
            raise RuntimeError("preference read failed")
        return dict(self.prefs)

    async def set_model_reasoning_prefs(self, user_id: str, prefs: dict[str, Any]) -> None:
        assert user_id == "u1"
        if self.fail_set:
            raise RuntimeError("preference write failed")
        self.saved = prefs


class FakeMemberRepo:
    def __init__(self, role: str | None = "owner") -> None:
        self.role = role

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        assert project_id == "p1"
        assert user_id == "u1"
        return self.role


class FakeArtifactRepo:
    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {
            1: {
                "id": 1,
                "scope": "user",
                "owner_user_id": "u1",
                "project_id": None,
                "kind": "prompt",
                "name": "Review prompt",
                "content": "Review this",
                "metadata": {"size_bytes": 11},
            },
            2: {
                "id": 2,
                "scope": "project",
                "owner_user_id": "u1",
                "project_id": "p1",
                "kind": "file",
                "name": "spec.md",
                "content": "Spec",
                "metadata": {"size_bytes": 4},
            },
        }

    async def get(self, artifact_id: int) -> dict[str, Any] | None:
        return self.rows.get(artifact_id)


class FakeUsageRepo:
    async def summarize_for_user(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        assert args[0] == "u1"
        assert kwargs["group_by"] == "model"
        return [
            {
                "bucket": SOL,
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "reasoning_tokens": 2,
                "cached_tokens": 3,
                "cache_write_tokens": 1,
                "total_tokens": 15,
                "cost_credits": 0.002,
            }
        ]

    async def summarize_for_conversation(self, conversation_id: int) -> dict[str, Any]:
        assert conversation_id == 1
        return {
            "prompt_tokens": 20,
            "completion_tokens": 10,
            "reasoning_tokens": 4,
            "cached_tokens": 0,
            "cache_write_tokens": 0,
            "total_tokens": 30,
            "cost_credits": 0.004,
        }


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


def _client(
    repo: FakeRepo,
    user_repo: FakeUserRepo | None = None,
    member_repo: FakeMemberRepo | None = None,
    artifact_repo: FakeArtifactRepo | None = None,
    usage_repo: FakeUsageRepo | None = None,
    user_id: str = "u1",
) -> TestClient:
    app = FastAPI()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "conversation_repo": repo,
            "user_repo": user_repo,
            "project_member_repo": member_repo or FakeMemberRepo(),
            "artifact_repo": artifact_repo,
            "llm_usage_repo": usage_repo,
        },
    )()
    app.add_middleware(UserMiddleware, user_id=user_id)
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    app.include_router(api_chats.chat_router)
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


def test_personal_conversation_list_excludes_project_conversations() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Personal"}
    repo.conversations[2] = {"id": 2, "user_id": "u1", "project_id": "p1", "title": "Project"}
    client = _client(repo)

    listed = client.get("/api/chats?personal_only=true")

    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [1]


def test_patch_and_delete_conversation() -> None:
    repo = FakeRepo()
    client = _client(repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()

    patched = client.patch(f"/api/chats/{created['id']}", json={"title": "Renamed"})
    deleted = client.delete(f"/api/chats/{created['id']}")

    assert patched.status_code == 200
    assert patched.json()["title"] == "Renamed"
    assert deleted.status_code == 204


def test_project_viewer_cannot_send_message(monkeypatch) -> None:
    repo = FakeRepo()
    client = _client(repo, member_repo=FakeMemberRepo(role="viewer"))
    created = client.post("/api/chats", json={"title": "Plan", "project_id": "p1"})

    assert created.status_code == 404

    repo.conversations[1] = {
        "id": 1,
        "user_id": "u2",
        "project_id": "p1",
        "title": "Project chat",
    }

    class FakeChatAgent:
        def __init__(self, **_: Any) -> None:
            pass

        async def run_chat_turn(self, **_: Any):
            yield DoneEvent(message_id="m1", model=SOL)

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)
    response = client.post("/api/chats/1/messages", json={"message": "hello"})

    assert response.status_code == 404


def test_chat_defaults_returns_backend_defaults() -> None:
    client = _client(FakeRepo())

    response = client.get("/api/chats/defaults")

    assert response.status_code == 200
    assert response.json() == {
        "default_model": api_chats.DEFAULT_CHAT_MODEL,
        "default_reasoning_effort": api_chats.DEFAULT_REASONING_EFFORT,
    }


def test_chat_defaults_returns_sticky_preferences() -> None:
    user_repo = FakeUserRepo(
        {
            "default_model": LUNA,
            "reasoning_by_model": {
                "anthropic/claude-sonnet-4.5": "medium",
                LUNA: "high",
            },
        }
    )
    client = _client(FakeRepo(), user_repo)

    response = client.get("/api/chats/defaults")

    assert response.status_code == 200
    assert response.json() == {
        "default_model": LUNA,
        "default_reasoning_effort": "high",
    }


def test_chat_defaults_falls_back_when_saved_model_is_retired() -> None:
    user_repo = FakeUserRepo(
        {
            "default_model": "z-ai/glm-4.7:nitro",
            "reasoning_by_model": {"z-ai/glm-4.7:nitro": "low"},
        }
    )
    client = _client(FakeRepo(), user_repo)

    response = client.get("/api/chats/defaults")

    assert response.status_code == 200
    assert response.json() == {
        "default_model": SOL,
        "default_reasoning_effort": "medium",
    }


def test_chat_defaults_falls_back_when_pref_load_fails() -> None:
    client = _client(FakeRepo(), FakeUserRepo(fail_get=True))

    response = client.get("/api/chats/defaults")

    assert response.status_code == 200
    assert response.json() == {
        "default_model": api_chats.DEFAULT_CHAT_MODEL,
        "default_reasoning_effort": api_chats.DEFAULT_REASONING_EFFORT,
    }


def test_user_usage_summary_endpoint() -> None:
    client = _client(FakeRepo(), usage_repo=FakeUsageRepo())

    response = client.get("/api/chats/usage/me?group_by=model")

    assert response.status_code == 200
    assert response.json() == [
        {
            "bucket": SOL,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "reasoning_tokens": 2,
            "cached_tokens": 3,
            "cache_write_tokens": 1,
            "total_tokens": 15,
            "cost_credits": 0.002,
        }
    ]


def test_conversation_usage_summary_endpoint_requires_access() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Mine"}
    client = _client(repo, usage_repo=FakeUsageRepo())

    response = client.get("/api/chats/1/usage")

    assert response.status_code == 200
    assert response.json()["total_tokens"] == 30


def test_messages_expose_graph_grounding_metadata() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Mine"}
    repo.messages[1] = [
        {
            "id": 10,
            "conversation_id": 1,
            "role": "assistant",
            "content": "Grounded answer",
            "status": "complete",
            "tool_calls": [
                {
                    "type": "tool.result",
                    "tool_name": "graph.grounding",
                    "result": {
                        "type": "graph.grounding",
                        "cited_entity_ids": ["person-sapna-g"],
                        "source_pills": [
                            {
                                "id": "linear-sapna",
                                "label": "Linear",
                                "source_system": "linear",
                                "excerpt": "Sapna accepted Postgres with rollback gates.",
                            }
                        ],
                        "graph_context": {
                            "entities": [
                                {
                                    "id": "person-sapna-g",
                                    "type": "person",
                                    "label": "Sapna G",
                                }
                            ],
                            "trace": [],
                        },
                        "per_asker_addenda": [
                            {"id": "personal", "text": "Visible only to this asker."}
                        ],
                        "suggested_followups": ["Trace Sapna's comments"],
                    },
                }
            ],
        }
    ]
    client = _client(repo)

    response = client.get("/api/chats/1/messages")

    assert response.status_code == 200
    message = response.json()[0]
    assert message["cited_entity_ids"] == ["person-sapna-g"]
    assert message["source_pills"][0]["id"] == "linear-sapna"
    assert message["graph_context"]["entities"][0]["label"] == "Sapna G"
    assert message["per_asker_addenda"][0]["text"] == "Visible only to this asker."
    assert message["suggested_followups"] == ["Trace Sapna's comments"]


def test_messages_expose_content_blocks() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Mine"}
    blocks = [
        {"type": "text", "text": "Let me check."},
        {
            "type": "tool_call",
            "call_id": "c1",
            "tool_name": "linear_search",
            "arguments": {"query": "bug"},
            "result": {"results": ["NEURA-1"]},
            "error": None,
        },
        {"type": "text", "text": "Found it."},
    ]
    repo.messages[1] = [
        {
            "id": 10,
            "conversation_id": 1,
            "role": "assistant",
            "content": "Let me check.Found it.",
            "status": "complete",
            "content_blocks": blocks,
        }
    ]
    client = _client(repo)

    response = client.get("/api/chats/1/messages")

    assert response.status_code == 200
    assert response.json()[0]["content_blocks"] == blocks


def test_messages_content_blocks_null_for_legacy_messages() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Mine"}
    repo.messages[1] = [
        {
            "id": 10,
            "conversation_id": 1,
            "role": "assistant",
            "content": "Legacy answer",
            "status": "complete",
        }
    ]
    client = _client(repo)

    response = client.get("/api/chats/1/messages")

    assert response.status_code == 200
    assert response.json()[0]["content_blocks"] is None


def test_submit_message_feedback_records_row_and_langfuse_score(monkeypatch) -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Mine"}
    repo.messages[1] = [
        {
            "id": 10,
            "conversation_id": 1,
            "role": "assistant",
            "content": "Answer",
            "status": "complete",
            "langfuse_trace_id": "trace-1",
            "langfuse_observation_id": "obs-1",
        }
    ]
    submitted: list[dict[str, Any]] = []
    monkeypatch.setattr(
        api_chats,
        "submit_langfuse_user_thumbs_score",
        lambda **kwargs: submitted.append(kwargs) or True,
    )
    client = _client(repo)

    response = client.post("/api/chats/1/messages/10/feedback", json={"value": "thumbs_down"})

    assert response.status_code == 201
    assert response.json()["value"] == "thumbs_down"
    assert response.json()["score"] == -1
    assert repo.feedback[0]["source"] == "neura_chat"
    assert repo.feedback[0]["user_id"] == "u1"
    assert repo.feedback[0]["langfuse_trace_id"] == "trace-1"
    assert submitted[0]["trace_id"] == "trace-1"
    assert submitted[0]["observation_id"] == "obs-1"
    assert submitted[0]["value"] == "thumbs_down"


def test_submit_message_feedback_rejects_user_message() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": None, "title": "Mine"}
    repo.messages[1] = [
        {
            "id": 10,
            "conversation_id": 1,
            "role": "user",
            "content": "Question",
            "status": "complete",
        }
    ]
    client = _client(repo)

    response = client.post("/api/chats/1/messages/10/feedback", json={"value": "thumbs_up"})

    assert response.status_code == 400


def test_send_message_persists_selected_model_reasoning(monkeypatch) -> None:
    repo = FakeRepo()
    user_repo = FakeUserRepo(
        {
            "default_model": "anthropic/claude-sonnet-4.5",
            "reasoning_by_model": {"anthropic/claude-sonnet-4.5": "medium", LUNA: "low"},
        }
    )
    client = _client(repo, user_repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls: list[dict[str, Any]] = []

    class FakeChatAgent:
        def __init__(self, **_: Any) -> None:
            pass

        async def run_chat_turn(self, **kwargs: Any):
            calls.append(kwargs)
            yield DoneEvent(message_id="m1", model=kwargs["model"])

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={
            "message": "Compare the risks",
            "model": SOL,
            "reasoning_effort": "high",
        },
    )

    assert response.status_code == 200
    assert "event: done" in response.text
    assert calls[0]["model"] == SOL
    assert calls[0]["reasoning_effort"] == "high"
    # Retired models are pruned from the saved per-model efforts on write-back.
    assert user_repo.saved == {
        "default_model": SOL,
        "reasoning_by_model": {LUNA: "low", SOL: "high"},
    }


def test_send_message_uses_sticky_model_reasoning(monkeypatch) -> None:
    repo = FakeRepo()
    user_repo = FakeUserRepo(
        {
            "default_model": LUNA,
            "reasoning_by_model": {LUNA: "low"},
        }
    )
    client = _client(repo, user_repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls: list[dict[str, Any]] = []

    class FakeChatAgent:
        def __init__(self, **_: Any) -> None:
            pass

        async def run_chat_turn(self, **kwargs: Any):
            calls.append(kwargs)
            yield DoneEvent(message_id="m1", model=kwargs["model"])

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={"message": "Use my saved defaults"},
    )

    assert response.status_code == 200
    assert calls[0]["model"] == LUNA
    assert calls[0]["reasoning_effort"] == "low"
    assert user_repo.saved is None


def _capture_agent(monkeypatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    class FakeChatAgent:
        def __init__(self, **_: Any) -> None:
            pass

        async def run_chat_turn(self, **kwargs: Any):
            calls.append(kwargs)
            yield DoneEvent(message_id="m1", model=kwargs["model"])

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)
    return calls


def test_send_message_retired_saved_model_falls_back_to_default(monkeypatch) -> None:
    user_repo = FakeUserRepo(
        {
            "default_model": "deepseek/deepseek-v4-pro",
            "reasoning_by_model": {"deepseek/deepseek-v4-pro": "high"},
        }
    )
    client = _client(FakeRepo(), user_repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls = _capture_agent(monkeypatch)

    response = client.post(f"/api/chats/{created['id']}/messages", json={"message": "hi"})

    assert response.status_code == 200
    assert calls[0]["model"] == api_chats.DEFAULT_CHAT_MODEL
    assert calls[0]["reasoning_effort"] == "medium"
    assert user_repo.saved is None


@pytest.mark.parametrize("model", ["openai/gpt-5.5", "z-ai/glm-4.7:nitro", "openai/gpt-6-sol"])
def test_send_message_rejects_model_outside_catalog(monkeypatch, model: str) -> None:
    user_repo = FakeUserRepo()
    client = _client(FakeRepo(), user_repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls = _capture_agent(monkeypatch)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={"message": "hi", "model": model},
    )

    assert response.status_code == 422
    assert "Unsupported model" in response.text
    assert calls == []
    assert user_repo.saved is None


def test_send_message_rejects_unknown_reasoning_effort(monkeypatch) -> None:
    client = _client(FakeRepo(), FakeUserRepo())
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls = _capture_agent(monkeypatch)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={"message": "hi", "model": SOL, "reasoning_effort": "max"},
    )

    assert response.status_code == 422
    assert calls == []


def test_send_message_continues_when_pref_load_fails(monkeypatch) -> None:
    repo = FakeRepo()
    user_repo = FakeUserRepo(fail_get=True)
    client = _client(repo, user_repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls: list[dict[str, Any]] = []

    class FakeChatAgent:
        def __init__(self, **_: Any) -> None:
            pass

        async def run_chat_turn(self, **kwargs: Any):
            calls.append(kwargs)
            yield DoneEvent(message_id="m1", model=kwargs["model"])

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={"message": "Use defaults"},
    )

    assert response.status_code == 200
    assert calls[0]["model"] == api_chats.DEFAULT_CHAT_MODEL
    assert calls[0]["reasoning_effort"] == api_chats.DEFAULT_REASONING_EFFORT


def test_send_message_continues_when_pref_save_fails(monkeypatch) -> None:
    repo = FakeRepo()
    user_repo = FakeUserRepo(fail_set=True)
    client = _client(repo, user_repo)
    created = client.post("/api/chats", json={"title": "Plan"}).json()
    calls: list[dict[str, Any]] = []

    class FakeChatAgent:
        def __init__(self, **_: Any) -> None:
            pass

        async def run_chat_turn(self, **kwargs: Any):
            calls.append(kwargs)
            yield DoneEvent(message_id="m1", model=kwargs["model"])

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={
            "message": "Use selected model",
            "model": SOL,
            "reasoning_effort": "high",
        },
    )

    assert response.status_code == 200
    assert calls[0]["model"] == SOL
    assert calls[0]["reasoning_effort"] == "high"


def test_send_message_normalizes_artifact_attachments(monkeypatch) -> None:
    repo = FakeRepo()
    client = _client(repo, artifact_repo=FakeArtifactRepo())
    created = client.post("/api/chats", json={"title": "Plan", "project_id": "p1"}).json()
    calls: list[dict[str, Any]] = []

    class FakeChatAgent:
        def __init__(self, **kwargs: Any) -> None:
            calls.append({"init": kwargs})

        async def run_chat_turn(self, **kwargs: Any):
            calls.append(kwargs)
            yield DoneEvent(message_id="m1", model=kwargs["model"])

    monkeypatch.setattr(api_chats, "ChatAgent", FakeChatAgent)

    response = client.post(
        f"/api/chats/{created['id']}/messages",
        json={
            "message": "Use these",
            "attachments": [{"artifact_id": 1}, {"artifact_id": 2}],
        },
    )

    assert response.status_code == 200
    assert calls[1]["attachments"] == [
        {
            "artifact_id": 1,
            "kind": "prompt",
            "name": "Review prompt",
            "size_bytes": 11,
        },
        {"artifact_id": 2, "kind": "file", "name": "spec.md", "size_bytes": 4},
    ]
    assert calls[0]["init"]["artifact_repo"] is not None


def test_project_conversation_list_includes_project_member_conversations() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u1", "project_id": "p1", "title": "Mine"}
    repo.conversations[2] = {"id": 2, "user_id": "u2", "project_id": "p1", "title": "Theirs"}
    client = _client(repo, user_id="u1")

    listed = client.get("/api/chats?project_id=p1")

    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [1, 2]


def test_project_conversation_access_allows_project_member() -> None:
    repo = FakeRepo()
    repo.conversations[1] = {"id": 1, "user_id": "u2", "project_id": "p1", "title": "Theirs"}
    client = _client(repo, user_id="u1")

    response = client.get("/api/chats/1")

    assert response.status_code == 200


def test_patch_can_unset_project_id() -> None:
    repo = FakeRepo()
    client = _client(repo)
    created = client.post("/api/chats", json={"title": "Plan", "project_id": "p1"}).json()

    patched = client.patch(f"/api/chats/{created['id']}", json={"project_id": None})

    assert patched.status_code == 200
    assert patched.json()["project_id"] is None
