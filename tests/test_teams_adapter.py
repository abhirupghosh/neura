"""Tests for the Microsoft Teams ingest adapter."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.ingest.models import IngestEventDraft
from neura.server.adapters.teams import (
    build_teams_ingest_event,
    parse_teams_notification,
    record_teams_ingest_event,
)
from neura.server.app import router as webhook_router


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


class AppContext:
    def __init__(self, repo: RecordingIngestRepository) -> None:
        self.ingest_event_repo = repo
        self.db_pool = None


def _enable_graph_client_state(monkeypatch) -> str:
    get_settings.cache_clear()
    monkeypatch.setenv("MICROSOFT_GRAPH_WEBHOOK_CLIENT_STATE", "test-client-state")
    return "test-client-state"


def test_parse_channel_message_notification_keeps_channel_visibility() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "tenantId": "ms-tenant-1",
        "resource": "teams('team-1')/channels('channel-1')/messages('message-1')",
        "resourceData": {
            "@odata.type": "#Microsoft.Graph.chatMessage",
            "id": "message-1",
        },
    }

    event = parse_teams_notification(notification)

    assert event.source == "teams"
    assert event.event_type == "chat_message"
    assert event.action == "created"
    assert event.repo_owner == "ms-tenant-1"
    assert event.repo_name == "team/team-1/channel/channel-1"
    assert event.payload["team_id"] == "team-1"
    assert event.payload["channel_id"] == "channel-1"
    assert event.payload["message_id"] == "message-1"
    assert event.payload["visibility_scope"] == {
        "scope": "teams_channel",
        "source": "teams",
        "team_id": "team-1",
        "channel_id": "channel-1",
        "membership_type": "unknown",
        "restricted": True,
    }


def test_parse_chat_message_notification_never_defaults_to_workspace_visibility() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "updated",
        "tenantId": "ms-tenant-1",
        "resource": "chats('chat-1')/messages('message-1')",
        "resourceData": {
            "@odata.type": "#Microsoft.Graph.chatMessage",
            "id": "message-1",
        },
    }

    event = parse_teams_notification(notification)

    assert event.payload["chat_id"] == "chat-1"
    assert event.payload["visibility_scope"] == {
        "scope": "teams_chat",
        "source": "teams",
        "chat_id": "chat-1",
        "restricted": True,
    }


def test_build_teams_ingest_event_wraps_normalized_event_and_provenance() -> None:
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "resource": "chats('chat-1')/messages('message-1')",
        "resourceData": {"id": "message-1", "@odata.type": "#Microsoft.Graph.chatMessage"},
    }

    row = build_teams_ingest_event(notification)

    assert row.tenant_id == "platform"
    assert row.source == "teams"
    assert row.event_type == "chat_message"
    assert row.source_event_id == (
        "teams:sub-1:created:chats('chat-1')/messages('message-1'):message-1"
    )
    assert row.payload["normalized_event"]["source"] == "teams"
    assert row.payload["raw_event"] is notification
    assert row.provenance["adapter"] == "teams"
    assert row.provenance["visibility_scope"]["scope"] == "teams_chat"


async def test_record_teams_ingest_event_uses_repository() -> None:
    repo = RecordingIngestRepository()
    notification = {
        "subscriptionId": "sub-1",
        "changeType": "created",
        "resource": "chats('chat-1')/messages('message-1')",
        "resourceData": {"id": "message-1"},
    }

    await record_teams_ingest_event(notification, repo)

    assert len(repo.rows) == 1
    assert repo.rows[0].source == "teams"


def test_teams_webhook_validation_token_returns_plain_text() -> None:
    app = FastAPI()
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post("/webhook/teams?validationToken=abc123")

    assert response.status_code == 200
    assert response.text == "abc123"
    assert response.headers["content-type"].startswith("text/plain")


def test_teams_webhook_queues_each_notification(monkeypatch) -> None:
    client_state = _enable_graph_client_state(monkeypatch)
    repo = RecordingIngestRepository()
    app = FastAPI()
    app.state.ctx = AppContext(repo)
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post(
        "/webhook/teams",
        json={
            "value": [
                {
                    "subscriptionId": "sub-1",
                    "clientState": client_state,
                    "changeType": "created",
                    "resource": "chats('chat-1')/messages('message-1')",
                    "resourceData": {"id": "message-1"},
                },
                {
                    "subscriptionId": "sub-2",
                    "clientState": client_state,
                    "changeType": "created",
                    "resource": "teams('team-1')/channels('channel-1')/messages('message-2')",
                    "resourceData": {"id": "message-2"},
                },
            ]
        },
    )

    assert response.status_code == 200
    assert response.json() == {"status": "accepted", "source": "teams", "queued": 2}
    assert [row.source for row in repo.rows] == ["teams", "teams"]
    assert repo.rows[0].provenance["visibility_scope"]["scope"] == "teams_chat"
    assert repo.rows[1].provenance["visibility_scope"]["scope"] == "teams_channel"


def test_teams_webhook_rejects_invalid_client_state(monkeypatch) -> None:
    _enable_graph_client_state(monkeypatch)
    repo = RecordingIngestRepository()
    app = FastAPI()
    app.state.ctx = AppContext(repo)
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post(
        "/webhook/teams",
        json={
            "value": [
                {
                    "subscriptionId": "sub-1",
                    "clientState": "wrong",
                    "changeType": "created",
                    "resource": "chats('chat-1')/messages('message-1')",
                    "resourceData": {"id": "message-1"},
                }
            ]
        },
    )

    assert response.status_code == 401
    assert repo.rows == []


def test_teams_webhook_rejects_missing_notifications(monkeypatch) -> None:
    _enable_graph_client_state(monkeypatch)
    repo = RecordingIngestRepository()
    app = FastAPI()
    app.state.ctx = AppContext(repo)
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post("/webhook/teams", json={"value": []})

    assert response.status_code == 400
    assert repo.rows == []


def test_teams_webhook_rejects_malformed_notification(monkeypatch) -> None:
    _enable_graph_client_state(monkeypatch)
    repo = RecordingIngestRepository()
    app = FastAPI()
    app.state.ctx = AppContext(repo)
    app.include_router(webhook_router)
    client = TestClient(app)

    response = client.post("/webhook/teams", json={"value": ["not-a-notification"]})

    assert response.status_code == 400
    assert repo.rows == []
