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
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from neura.agent_orchestrator import pool as agent_workbench_pool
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


@pytest_asyncio.fixture()
async def app_client(
    monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
) -> AsyncIterator[AsyncClient]:
    """Build a FastAPI app with the interactivity endpoint mounted."""
    monkeypatch.setattr(agent_workbench_pool, "_pool", pg_pool)

    async def _fake_get_pool() -> asyncpg.Pool:
        return pg_pool

    from neura.server import slack_interactivity as si

    monkeypatch.setattr(si, "get_pool", _fake_get_pool)
    question_waiter._reset_for_tests()

    app = FastAPI()
    register_slack_interactivity(app, _SIGNING_SECRET)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    question_waiter._reset_for_tests()


async def _seed_question(pg_pool: asyncpg.Pool, *, linear_issue_id: str) -> str:
    qid = str(uuid.uuid4())
    async with pg_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_orchestrator.ticket_question "
            "(question_id, linear_issue_id, asker_user_id, prompt) "
            "VALUES ($1::uuid, $2, $3::uuid, $4)",
            qid,
            linear_issue_id,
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
        qid = await _seed_question(pg_pool, linear_issue_id="NEU-SLACK-1")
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
        qid = await _seed_question(pg_pool, linear_issue_id="NEU-SLACK-2")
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
