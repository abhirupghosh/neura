"""Tests for ``/webhooks/slack/interactivity`` (NEU-5).

Builds a bare FastAPI app, mounts the interactivity router with a
known signing secret, and POSTs signed/unsigned button and modal
payloads through ``httpx.AsyncClient``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from neura.agent_orchestrator import pool as orch_pool
from neura.agent_orchestrator import question_waiter
from neura.server.slack_interactivity import (
    SLACK_INTERACTIVITY_PATH,
    register_slack_interactivity,
)

from .conftest import requires_pg

pytestmark = [pytest.mark.asyncio, requires_pg]


_SIGNING_SECRET = "test-slack-signing-secret"
_USER = str(uuid.UUID("55555555-5555-5555-5555-555555555555"))


def _sign(secret: str, *, body: str, timestamp: str) -> str:
    base = f"v0:{timestamp}:{body}".encode()
    digest = hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()
    return f"v0={digest}"


def _make_button_payload(*, question_id: str, answer: str = "shipit") -> dict[str, Any]:
    return {
        "type": "block_actions",
        "user": {"id": "U_TESTBOT"},
        "actions": [
            {
                "type": "button",
                "action_id": "answer_option_0",
                "block_id": f"question:{question_id}",
                "value": f"{question_id}:{answer}",
                "text": {"type": "plain_text", "text": answer},
            }
        ],
    }


def _make_modal_payload(*, question_id: str, answer: str = "modal-answer") -> dict[str, Any]:
    return {
        "type": "view_submission",
        "user": {"id": "U_MODAL"},
        "view": {
            "private_metadata": json.dumps({"question_id": question_id}),
            "state": {
                "values": {
                    "answer_block": {
                        "answer_input": {"type": "plain_text_input", "value": answer},
                    }
                }
            },
        },
    }


def _make_reply_payload(*, question_id: str, trigger_id: str | None = "trig.1") -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "block_actions",
        "user": {"id": "U_REPLIER"},
        "actions": [
            {
                "type": "button",
                "action_id": "open_answer_modal",
                "block_id": f"question:{question_id}",
                "value": question_id,
                "text": {"type": "plain_text", "text": "Reply"},
            }
        ],
    }
    if trigger_id is not None:
        payload["trigger_id"] = trigger_id
    return payload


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


async def _question_answer_state(pg_pool: asyncpg.Pool, question_id: str) -> asyncpg.Record:
    async with pg_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT answer, answered_at, answered_by_user_id "
            "FROM agent_orchestrator.ticket_question "
            "WHERE question_id = $1::uuid",
            question_id,
        )
    assert row is not None
    return row


@pytest_asyncio.fixture()
async def app_client(
    monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
) -> AsyncIterator[AsyncClient]:
    """Build a FastAPI app with the interactivity endpoint mounted."""
    # Patch the production import — ask_user/wait_for_answer use this pool.
    monkeypatch.setattr(orch_pool, "_pool", pg_pool)
    question_waiter._reset_for_tests()

    app = FastAPI()
    register_slack_interactivity(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    question_waiter._reset_for_tests()


async def _seed_question(pg_pool: asyncpg.Pool, *, ticket_id: str) -> str:
    qid = str(uuid.uuid4())
    async with pg_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_orchestrator.ticket_question "
            "(question_id, ticket_id, asker_user_id, prompt) "
            "VALUES ($1::uuid, $2, $3::uuid, $4)",
            qid,
            ticket_id,
            _USER,
            "Sample question",
        )
    return qid


class TestSignatureVerification:
    async def test_invalid_signature_rejected(self, app_client: AsyncClient) -> None:
        body = "payload=" + json.dumps({"type": "block_actions"})
        resp = await app_client.post(
            SLACK_INTERACTIVITY_PATH,
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": str(int(time.time())),
                "X-Slack-Signature": "v0=deadbeef",
            },
        )
        assert resp.status_code == 401


class TestButtonResolution:
    async def test_button_resolves_question(
        self, app_client: AsyncClient, pg_pool: asyncpg.Pool
    ) -> None:
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-1")
        payload = _make_button_payload(question_id=qid, answer="yes")
        body = "payload=" + json.dumps(payload)
        ts = str(int(time.time()))
        resp = await app_client.post(
            SLACK_INTERACTIVITY_PATH,
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": _sign(_SIGNING_SECRET, body=body, timestamp=ts),
            },
        )
        assert resp.status_code == 200
        # Verify the row got the answer.
        async with pg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT answer, answered_at FROM agent_orchestrator.ticket_question "
                "WHERE question_id = $1::uuid",
                qid,
            )
        assert row["answer"] == "yes"
        assert row["answered_at"] is not None
        # Verify the in-process waiter saw the resolution.
        assert question_waiter.get_pending_answer(qid) is not None


class TestModalResolution:
    async def test_modal_resolves_question(
        self, app_client: AsyncClient, pg_pool: asyncpg.Pool
    ) -> None:
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-2")
        payload = _make_modal_payload(question_id=qid, answer="modal said yes")
        body = "payload=" + json.dumps(payload)
        ts = str(int(time.time()))
        resp = await app_client.post(
            SLACK_INTERACTIVITY_PATH,
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": _sign(_SIGNING_SECRET, body=body, timestamp=ts),
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["response_action"] == "clear"
        async with pg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT answer FROM agent_orchestrator.ticket_question "
                "WHERE question_id = $1::uuid",
                qid,
            )
        assert row["answer"] == "modal said yes"


class TestUnknownQuestion:
    async def test_unknown_question_returns_404(self, app_client: AsyncClient) -> None:
        ghost = str(uuid.uuid4())
        payload = _make_button_payload(question_id=ghost)
        body = "payload=" + json.dumps(payload)
        ts = str(int(time.time()))
        resp = await app_client.post(
            SLACK_INTERACTIVITY_PATH,
            content=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Slack-Request-Timestamp": ts,
                "X-Slack-Signature": _sign(_SIGNING_SECRET, body=body, timestamp=ts),
            },
        )
        assert resp.status_code == 404


class TestRegistrationGate:
    async def test_no_signing_secret_skips_mount(self) -> None:
        app = FastAPI()
        register_slack_interactivity(app, "")
        # No route should have been added.
        paths = {route.path for route in app.routes}
        assert SLACK_INTERACTIVITY_PATH not in paths


class TestReplyModal:
    async def test_reply_skips_update_and_opens_view(
        self, monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
    ) -> None:
        monkeypatch.setattr(orch_pool, "_pool", pg_pool)
        question_waiter._reset_for_tests()
        opened = AsyncMock(return_value={"ok": True})
        app = FastAPI()
        app.state.ctx = SimpleNamespace(
            slack_client=SimpleNamespace(open_view=opened),
            user_identity_link_repo=None,
        )
        register_slack_interactivity(app, _SIGNING_SECRET)
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-REPLY-1")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await _post_signed(client, _make_reply_payload(question_id=qid))
        assert resp.status_code == 200
        opened.assert_awaited_once()
        trigger, view = opened.await_args.args
        assert trigger == "trig.1"
        assert qid in view["private_metadata"]
        row = await _question_answer_state(pg_pool, qid)
        assert row["answer"] is None
        assert row["answered_at"] is None
        assert question_waiter.get_pending_answer(qid) is None
        question_waiter._reset_for_tests()

    async def test_reply_surfaces_views_open_failure(
        self, monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
    ) -> None:
        monkeypatch.setattr(orch_pool, "_pool", pg_pool)
        question_waiter._reset_for_tests()
        opened = AsyncMock(return_value=None)
        app = FastAPI()
        app.state.ctx = SimpleNamespace(
            slack_client=SimpleNamespace(open_view=opened),
            user_identity_link_repo=None,
        )
        register_slack_interactivity(app, _SIGNING_SECRET)
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-REPLY-2")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await _post_signed(client, _make_reply_payload(question_id=qid))
        assert resp.status_code == 502
        assert resp.json()["error"] == "could not open answer modal"
        opened.assert_awaited_once()
        row = await _question_answer_state(pg_pool, qid)
        assert row["answer"] is None
        assert row["answered_at"] is None
        assert question_waiter.get_pending_answer(qid) is None
        question_waiter._reset_for_tests()

    async def test_reply_missing_trigger_id_does_not_update(
        self, monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
    ) -> None:
        monkeypatch.setattr(orch_pool, "_pool", pg_pool)
        question_waiter._reset_for_tests()
        opened = AsyncMock(return_value={"ok": True})
        app = FastAPI()
        app.state.ctx = SimpleNamespace(
            slack_client=SimpleNamespace(open_view=opened),
            user_identity_link_repo=None,
        )
        register_slack_interactivity(app, _SIGNING_SECRET)
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-REPLY-3")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await _post_signed(client, _make_reply_payload(question_id=qid, trigger_id=None))
        assert resp.status_code == 400
        assert resp.json()["error"] == "missing trigger_id"
        opened.assert_not_awaited()
        row = await _question_answer_state(pg_pool, qid)
        assert row["answer"] is None
        question_waiter._reset_for_tests()


class TestAnswererResolution:
    async def test_identity_link_stamps_answerer_not_asker(
        self, monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
    ) -> None:
        monkeypatch.setattr(orch_pool, "_pool", pg_pool)
        question_waiter._reset_for_tests()
        answerer = str(uuid.uuid4())

        class _Identity:
            async def lookup_by_external(
                self, provider: str, external_id: str
            ) -> dict[str, Any] | None:
                if provider == "slack" and external_id == "U_TESTBOT":
                    return {"user_id": answerer, "verified_at": datetime.now(UTC)}
                return None

        app = FastAPI()
        app.state.ctx = SimpleNamespace(
            slack_client=None,
            user_identity_link_repo=_Identity(),
        )
        register_slack_interactivity(app, _SIGNING_SECRET)
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-ANS-1")
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await _post_signed(client, _make_button_payload(question_id=qid, answer="yes"))
        assert resp.status_code == 200
        row = await _question_answer_state(pg_pool, qid)
        assert row["answer"] == "yes"
        assert str(row["answered_by_user_id"]) == answerer
        assert str(row["answered_by_user_id"]) != _USER
        question_waiter._reset_for_tests()

    async def test_unmapped_slack_user_leaves_answerer_null(
        self, app_client: AsyncClient, pg_pool: asyncpg.Pool
    ) -> None:
        qid = await _seed_question(pg_pool, ticket_id="NEU-SLACK-ANS-2")
        resp = await _post_signed(app_client, _make_button_payload(question_id=qid, answer="yes"))
        assert resp.status_code == 200
        row = await _question_answer_state(pg_pool, qid)
        assert row["answer"] == "yes"
        assert row["answered_by_user_id"] is None
        assert str(row["answered_by_user_id"] or "") != _USER
