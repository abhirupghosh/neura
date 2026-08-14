"""Unit tests for ask_user Slack Reply / option-button answer extraction."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient

from neura.agent_orchestrator.models import TicketQuestion
from neura.server import slack_interactivity as si
from neura.server.slack_interactivity import (
    SLACK_INTERACTIVITY_PATH,
    register_slack_interactivity,
)

_SIGNING_SECRET = "test-slack-signing-secret"


class _FakeAcquire:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self._conn

    async def __aexit__(self, *_exc: object) -> bool:
        return False


class _FakeConn:
    def __init__(self, rows: dict[str, dict[str, Any] | None]) -> None:
        self.rows = rows
        self.queries: list[str] = []

    async def fetchrow(self, sql: str, *_args: object) -> dict[str, Any] | None:
        self.queries.append(sql)
        if "user_identity_links" in sql:
            return self.rows.get("identity")
        if "FROM users" in sql:
            return self.rows.get("users")
        return None


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self.conn)


class _FakeIdentity:
    def __init__(self, link: dict[str, Any] | None) -> None:
        self.link = link
        self.calls: list[tuple[str, str]] = []

    async def lookup_by_external(self, provider: str, external_id: str) -> dict[str, Any] | None:
        self.calls.append((provider, external_id))
        return self.link


def _make_request(app: FastAPI) -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 123),
        "server": ("test", 80),
        "app": app,
    }

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive)


def test_extract_answer_uses_option_value_not_label() -> None:
    payload = {
        "type": "block_actions",
        "actions": [
            {
                "action_id": "answer_option_0",
                "value": "qid-1:ship it",
                "text": {"type": "plain_text", "text": "ship it"},
            }
        ],
    }
    assert si._extract_answer(payload) == "ship it"


def test_extract_answer_ignores_reply_button_label() -> None:
    payload = {
        "type": "block_actions",
        "actions": [
            {
                "action_id": "open_answer_modal",
                "value": "qid-1",
                "text": {"type": "plain_text", "text": "Reply"},
            }
        ],
    }
    assert si._is_open_answer_modal(payload) is True
    assert si._extract_answer(payload) is None


@pytest.mark.asyncio
async def test_open_answer_modal_does_not_persist_reply() -> None:
    opened = AsyncMock(return_value={"ok": True})
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=SimpleNamespace(open_view=opened))
    payload = {
        "type": "block_actions",
        "trigger_id": "trig.1",
        "actions": [{"action_id": "open_answer_modal", "value": "qid-9"}],
    }
    resp = await si._open_answer_modal(_make_request(app), payload, "qid-9")
    assert resp.status_code == 200
    opened.assert_awaited_once()
    view = opened.await_args.args[1]
    assert view["private_metadata"]
    assert "qid-9" in view["private_metadata"]


@pytest.mark.asyncio
async def test_open_answer_modal_missing_trigger_id_is_error() -> None:
    opened = AsyncMock(return_value={"ok": True})
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=SimpleNamespace(open_view=opened))
    payload = {
        "type": "block_actions",
        "actions": [{"action_id": "open_answer_modal", "value": "qid-9"}],
    }
    resp = await si._open_answer_modal(_make_request(app), payload, "qid-9")
    assert resp.status_code == 400
    assert resp.body and b"missing trigger_id" in resp.body
    opened.assert_not_awaited()


@pytest.mark.asyncio
async def test_open_answer_modal_missing_slack_client_is_error() -> None:
    app = FastAPI()
    payload = {
        "type": "block_actions",
        "trigger_id": "trig.1",
        "actions": [{"action_id": "open_answer_modal", "value": "qid-9"}],
    }
    resp = await si._open_answer_modal(_make_request(app), payload, "qid-9")
    assert resp.status_code == 503
    assert resp.body and b"slack client unavailable" in resp.body


@pytest.mark.asyncio
async def test_open_answer_modal_views_open_failure_is_error() -> None:
    opened = AsyncMock(return_value=None)
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=SimpleNamespace(open_view=opened))
    payload = {
        "type": "block_actions",
        "trigger_id": "trig.1",
        "actions": [{"action_id": "open_answer_modal", "value": "qid-9"}],
    }
    resp = await si._open_answer_modal(_make_request(app), payload, "qid-9")
    assert resp.status_code == 502
    assert resp.body and b"could not open answer modal" in resp.body
    opened.assert_awaited_once()


@pytest.mark.asyncio
async def test_open_answer_modal_views_open_ok_false_is_error() -> None:
    opened = AsyncMock(return_value={"ok": False, "error": "expired_trigger_id"})
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=SimpleNamespace(open_view=opened))
    payload = {
        "type": "block_actions",
        "trigger_id": "trig.1",
        "actions": [{"action_id": "open_answer_modal", "value": "qid-9"}],
    }
    resp = await si._open_answer_modal(_make_request(app), payload, "qid-9")
    assert resp.status_code == 502
    opened.assert_awaited_once()


@pytest.mark.asyncio
async def test_lookup_prefers_verified_identity_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = _FakeIdentity({"user_id": "user-from-link", "verified_at": datetime.now(UTC)})
    monkeypatch.setattr(
        "neura.slack.thread_store.resolve_slack_user",
        AsyncMock(return_value="mapped@example.com"),
    )
    conn = _FakeConn({"users": {"id": "user-from-email"}})
    result = await si._lookup_neura_user_id_for_slack_user(
        _FakePool(conn), "U123", identity_repo=identity
    )
    assert result == "user-from-link"
    assert identity.calls == [("slack", "U123")]
    assert conn.queries == []


@pytest.mark.asyncio
async def test_lookup_skips_unverified_link_and_uses_user_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity = _FakeIdentity({"user_id": "user-from-link", "verified_at": None})
    monkeypatch.setattr(
        "neura.slack.thread_store.resolve_slack_user",
        AsyncMock(return_value="mapped@example.com"),
    )
    conn = _FakeConn({"users": {"id": "user-from-email"}})
    result = await si._lookup_neura_user_id_for_slack_user(
        _FakePool(conn), "U123", identity_repo=identity
    )
    assert result == "user-from-email"


@pytest.mark.asyncio
async def test_lookup_queries_identity_links_when_repo_absent() -> None:
    conn = _FakeConn({"identity": {"user_id": "user-sql", "verified_at": datetime.now(UTC)}})
    result = await si._lookup_neura_user_id_for_slack_user(_FakePool(conn), "U123")
    assert result == "user-sql"
    assert any("user_identity_links" in sql for sql in conn.queries)


@pytest.mark.asyncio
async def test_lookup_returns_none_when_unmapped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "neura.slack.thread_store.resolve_slack_user",
        AsyncMock(return_value=None),
    )
    result = await si._lookup_neura_user_id_for_slack_user(
        _FakePool(_FakeConn({})), "U_UNKNOWN", identity_repo=_FakeIdentity(None)
    )
    assert result is None


def _sign(secret: str, *, body: str, timestamp: str) -> str:
    base = f"v0:{timestamp}:{body}".encode()
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return f"v0={digest}"


async def _post_signed(client: AsyncClient, payload: dict[str, Any]) -> Any:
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


def _reply_payload(*, question_id: str, trigger_id: str | None = "trig.1") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "block_actions",
        "user": {"id": "U_REPLIER"},
        "actions": [
            {
                "action_id": "open_answer_modal",
                "value": question_id,
                "text": {"type": "plain_text", "text": "Reply"},
            }
        ],
    }
    if trigger_id is not None:
        payload["trigger_id"] = trigger_id
    return payload


def _button_payload(*, question_id: str, answer: str = "yes") -> dict[str, Any]:
    return {
        "type": "block_actions",
        "user": {"id": "U_TESTBOT"},
        "actions": [
            {
                "action_id": "answer_option_0",
                "value": f"{question_id}:{answer}",
                "text": {"type": "plain_text", "text": answer},
            }
        ],
    }


def _existing_question(*, asker: str = "asker-uuid") -> TicketQuestion:
    return TicketQuestion(
        id="row-1",
        question_id="qid-signed",
        ticket_id="NEU-1",
        asker_user_id=asker,
        prompt="?",
        created_at=datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_signed_reply_skips_update_and_opens_view() -> None:
    opened = AsyncMock(return_value={"ok": True})
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=SimpleNamespace(open_view=opened))
    register_slack_interactivity(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post_signed(client, _reply_payload(question_id="qid-signed"))
    assert resp.status_code == 200
    opened.assert_awaited_once()
    assert "qid-signed" in opened.await_args.args[1]["private_metadata"]


@pytest.mark.asyncio
async def test_signed_reply_surfaces_open_failure_without_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened = AsyncMock(return_value=None)
    answer = AsyncMock()
    monkeypatch.setattr(si, "TicketQuestionRepository", MagicMock())
    si.TicketQuestionRepository.return_value.answer = answer
    app = FastAPI()
    app.state.ctx = SimpleNamespace(slack_client=SimpleNamespace(open_view=opened))
    register_slack_interactivity(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post_signed(client, _reply_payload(question_id="qid-signed"))
    assert resp.status_code == 502
    assert resp.json()["error"] == "could not open answer modal"
    opened.assert_awaited_once()
    answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_signed_button_uses_identity_link_not_asker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = _existing_question()
    updated = existing.model_copy(
        update={
            "answer": "yes",
            "answered_by_user_id": "linked-user",
            "answered_at": datetime.now(UTC),
        }
    )
    repo = SimpleNamespace(
        get=AsyncMock(return_value=existing),
        answer=AsyncMock(return_value=updated),
    )
    monkeypatch.setattr(si, "get_pool", AsyncMock(return_value=object()))
    monkeypatch.setattr(si, "TicketQuestionRepository", MagicMock(return_value=repo))

    class _Identity:
        async def lookup_by_external(
            self, provider: str, external_id: str
        ) -> dict[str, Any] | None:
            assert provider == "slack"
            assert external_id == "U_TESTBOT"
            return {"user_id": "linked-user", "verified_at": datetime.now(UTC)}

    app = FastAPI()
    app.state.ctx = SimpleNamespace(
        slack_client=None,
        user_identity_link_repo=_Identity(),
    )
    register_slack_interactivity(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post_signed(client, _button_payload(question_id="qid-signed"))
    assert resp.status_code == 200
    repo.answer.assert_awaited_once()
    assert repo.answer.await_args.kwargs["answered_by_user_id"] == "linked-user"


@pytest.mark.asyncio
async def test_signed_button_unmapped_user_does_not_stamp_asker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = _existing_question()
    updated = existing.model_copy(update={"answer": "yes", "answered_at": datetime.now(UTC)})
    repo = SimpleNamespace(
        get=AsyncMock(return_value=existing),
        answer=AsyncMock(return_value=updated),
    )
    monkeypatch.setattr(si, "get_pool", AsyncMock(return_value=object()))
    monkeypatch.setattr(si, "TicketQuestionRepository", MagicMock(return_value=repo))
    monkeypatch.setattr(
        si,
        "_lookup_neura_user_id_for_slack_user",
        AsyncMock(return_value=None),
    )
    app = FastAPI()
    register_slack_interactivity(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await _post_signed(client, _button_payload(question_id="qid-signed"))
    assert resp.status_code == 200
    assert repo.answer.await_args.kwargs["answered_by_user_id"] is None
    assert repo.answer.await_args.kwargs["answered_by_user_id"] != existing.asker_user_id
