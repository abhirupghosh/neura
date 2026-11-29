"""Mesh Reply button and modal on the Slack interactivity webhook."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from neura.server.slack_interactivity import (
    SLACK_INTERACTIVITY_PATH,
    register_slack_interactivity,
)

pytestmark = pytest.mark.asyncio

_SIGNING_SECRET = "test-slack-signing-secret"


def _sign(secret: str, *, body: str, timestamp: str) -> str:
    base = f"v0:{timestamp}:{body}".encode()
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return f"v0={digest}"


async def _post(client: AsyncClient, payload: dict[str, Any]) -> Any:
    body = "payload=" + json.dumps(payload)
    ts = str(int(time.time()))
    return await client.post(
        SLACK_INTERACTIVITY_PATH,
        content=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts,
            "X-Slack-Signature": _sign(_SIGNING_SECRET, body=body, timestamp=ts),
        },
    )


class _MeshRepo:
    def __init__(self, parent: dict, session: dict) -> None:
        self.parent = parent
        self.session = session
        self.inserted: dict | None = None

    async def get_message(self, message_id: object, **_kwargs: object) -> dict | None:
        if message_id == self.parent["id"]:
            return self.parent
        return None

    async def get_session(self, session_id: object, **_kwargs: object) -> dict | None:
        if session_id == self.session["id"]:
            return self.session
        return None

    async def get_dnd_until(self, _user_id: str, **_kwargs: object) -> None:
        return None

    async def count_wakes_since(
        self, _session_id: object, _since: object, **_kwargs: object
    ) -> int:
        return 0

    async def insert_message_with_deliveries(
        self, message: dict, deliveries: list[dict], **_kwargs: object
    ) -> dict:
        stored = {
            **message,
            "deliveries": [{**item, "status": "pending"} for item in deliveries],
        }
        self.inserted = stored
        return stored


def _app(repo: _MeshRepo, *, opener: Any | None = None) -> FastAPI:
    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        db_pool=SimpleNamespace(pool=object()),
        user_repo=SimpleNamespace(),
        claim_repo=SimpleNamespace(),
        user_identity_link_repo=None,
        slack_client=SimpleNamespace(open_view=opener or AsyncMock(return_value={"ok": True})),
    )
    register_slack_interactivity(app, _SIGNING_SECRET)
    return app


def _enable_mesh(monkeypatch: pytest.MonkeyPatch, enabled: bool = True) -> None:
    from neura.config import Settings

    settings = Settings(
        _env_file=None, GITHUB_WEBHOOK_SECRET="test-secret", AGENT_MESH_ENABLED=enabled
    )
    monkeypatch.setattr("neura.config.get_settings", lambda: settings)


def _parents() -> tuple[dict, dict, str]:
    session_id = uuid4()
    message_id = uuid4()
    sender_id = "sender-user"
    session = {
        "id": session_id,
        "user_id": sender_id,
        "state": "idle",
        "reach": "next_turn",
        "host_id": uuid4(),
        "host_last_seen_at": datetime.now(UTC),
    }
    parent = {
        "id": message_id,
        "thread_id": uuid4(),
        "depth": 0,
        "from_session_id": session_id,
        "from_user_id": sender_id,
        "from_type": "agent",
    }
    return parent, session, sender_id


async def test_reply_button_opens_the_modal(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_mesh(monkeypatch, True)
    parent, session, _sender = _parents()
    repo = _MeshRepo(parent, session)
    opened = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(
        "neura.server.api_agent_mesh_messages.AgentMeshMessageRepository",
        lambda _pool: repo,
    )
    app = _app(repo, opener=opened)
    message_id = str(parent["id"])
    payload = {
        "type": "block_actions",
        "user": {"id": "U_REPLIER"},
        "trigger_id": "trig.mesh",
        "actions": [
            {
                "type": "button",
                "action_id": "mesh_open_reply_modal",
                "value": message_id,
                "text": {"type": "plain_text", "text": "Reply"},
            }
        ],
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post(client, payload)
    assert resp.status_code == 200
    opened.assert_awaited_once()
    trigger, view = opened.await_args.args
    assert trigger == "trig.mesh"
    assert view["callback_id"] == "mesh_reply_modal"
    assert view["private_metadata"] == message_id
    assert len(view["blocks"]) == 1
    assert view["blocks"][0]["element"]["multiline"] is True
    assert repo.inserted is None


async def test_submission_replies_to_the_sender_session(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_mesh(monkeypatch, True)
    parent, session, sender_id = _parents()
    repo = _MeshRepo(parent, session)
    replier = "replier-user"
    monkeypatch.setattr(
        "neura.server.api_agent_mesh_messages.AgentMeshMessageRepository",
        lambda _pool: repo,
    )

    async def _pool() -> object:
        return object()

    async def _lookup(
        pool: object, slack_user_id: str, *, identity_repo: object = None
    ) -> str | None:
        del pool, identity_repo
        return replier if slack_user_id == "U_KNOWN" else None

    monkeypatch.setattr("neura.server.slack_interactivity.get_pool", _pool)
    monkeypatch.setattr(
        "neura.server.slack_interactivity._lookup_neura_user_id_for_slack_user",
        _lookup,
    )
    app = _app(repo)
    payload = {
        "type": "view_submission",
        "user": {"id": "U_KNOWN"},
        "view": {
            "callback_id": "mesh_reply_modal",
            "private_metadata": str(parent["id"]),
            "state": {
                "values": {
                    "reply_block": {
                        "reply_input": {"type": "plain_text_input", "value": "Ship the migration."},
                    }
                }
            },
        },
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post(client, payload)
    assert resp.status_code == 200
    assert resp.json()["response_action"] == "clear"
    stored = repo.inserted
    assert stored is not None
    assert stored["kind"] == "reply"
    assert stored["body"] == "Ship the migration."
    assert stored["from_type"] == "human"
    assert stored["from_user_id"] == replier
    assert stored["from_session_id"] is None
    assert stored["reply_to"] == parent["id"]
    assert stored["to_type"] == "session"
    assert stored["to_ref"] == str(session["id"])
    delivery = stored["deliveries"][0]
    assert delivery["session_id"] == session["id"]
    assert delivery["recipient_user_id"] == sender_id


async def test_unknown_slack_user_returns_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _enable_mesh(monkeypatch, True)
    parent, session, _sender = _parents()
    repo = _MeshRepo(parent, session)
    monkeypatch.setattr(
        "neura.server.api_agent_mesh_messages.AgentMeshMessageRepository",
        lambda _pool: repo,
    )

    async def _pool() -> object:
        return object()

    async def _lookup(pool: object, slack_user_id: str, *, identity_repo: object = None) -> None:
        del pool, slack_user_id, identity_repo
        return None

    monkeypatch.setattr("neura.server.slack_interactivity.get_pool", _pool)
    monkeypatch.setattr(
        "neura.server.slack_interactivity._lookup_neura_user_id_for_slack_user",
        _lookup,
    )
    app = _app(repo)
    payload = {
        "type": "view_submission",
        "user": {"id": "U_UNKNOWN"},
        "view": {
            "callback_id": "mesh_reply_modal",
            "private_metadata": str(parent["id"]),
            "state": {
                "values": {
                    "reply_block": {
                        "reply_input": {"type": "plain_text_input", "value": "hello"},
                    }
                }
            },
        },
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post(client, payload)
    assert resp.status_code == 200
    assert resp.json()["response_action"] == "errors"
    assert "reply_block" in resp.json()["errors"]
    assert repo.inserted is None


async def test_mesh_slack_handlers_return_404_when_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_mesh(monkeypatch, False)
    parent, session, _sender = _parents()
    repo = _MeshRepo(parent, session)
    app = _app(repo)
    payload = {
        "type": "block_actions",
        "user": {"id": "U_REPLIER"},
        "trigger_id": "trig.mesh",
        "actions": [
            {
                "type": "button",
                "action_id": "mesh_open_reply_modal",
                "value": str(parent["id"]),
            }
        ],
    }
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post(client, payload)
    assert resp.status_code == 404
