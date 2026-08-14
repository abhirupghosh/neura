"""Unit tests for ask_user Slack Reply / option-button answer extraction."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, Request

from neura.server import slack_interactivity as si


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

    request = Request(scope, receive)
    payload = {
        "type": "block_actions",
        "trigger_id": "trig.1",
        "actions": [{"action_id": "open_answer_modal", "value": "qid-9"}],
    }
    resp = await si._open_answer_modal(request, payload, "qid-9")
    assert resp.status_code == 200
    opened.assert_awaited_once()
    view = opened.await_args.args[1]
    assert view["private_metadata"]
    assert "qid-9" in view["private_metadata"]
