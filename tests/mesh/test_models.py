"""Accept and reject cases for the agent mesh wire models."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel, ValidationError

from neura.mesh.models import (
    AckRequest,
    AckResponse,
    DndRequest,
    DndResponse,
    Envelope,
    HostReportRequest,
    HostReportResponse,
    InboxResponse,
    MessagesResponse,
    MessageTo,
    SendMessageRequest,
    SendMessageResponse,
    SessionsResponse,
)

_HOST = "11111111-1111-1111-1111-111111111111"
_SESSION = "22222222-2222-2222-2222-222222222222"
_MESSAGE = "33333333-3333-3333-3333-333333333333"
_THREAD = "44444444-4444-4444-4444-444444444444"
_DELIVERY = "55555555-5555-5555-5555-555555555555"
_REPLY = "66666666-6666-6666-6666-666666666666"
_SID = "0b0c7c2e-5d0e-4f0e-9a6e-1f2d3c4b5a69"
_TICKET = "abhirupghosh/neura#418"

# Contract section 3.1 request, copied from contracts.md. Placeholders in the
# other examples are U+2026, which is not a legal session id or UUID, so those
# round-trips fill only the redacted ids.
_HOST_REPORT = {
    "contract": 1,
    "hostname": "abhirup-devbox",
    "os": "linux",
    "daemon_version": "0.10.0",
    "capabilities": ["hook-inbox", "wake:t3", "wake:claude-bg", "wake:codex", "tmux"],
    "sessions": [
        {
            "tool": "claude",
            "external_session_id": _SID,
            "surface": "terminal",
            "state": "idle",
            "reach": "next_turn",
            "name": "billing schema fix",
            "repo": "abhirupghosh/neura",
            "branch": "feat/418-billing-schema",
            "ticket_id": _TICKET,
            "started_at": "2026-11-28T09:12:03Z",
            "last_activity_at": "2026-11-28T09:40:11Z",
        }
    ],
}


def _round_trip(model: type[BaseModel], payload: dict[str, Any]) -> BaseModel:
    parsed = model.model_validate(payload)
    again = model.model_validate(parsed.model_dump(mode="json", by_alias=True))
    assert again == parsed
    return parsed


def _session(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "tool": "claude",
        "external_session_id": _SID,
        "surface": "terminal",
        "state": "idle",
        "reach": "next_turn",
    }
    payload.update(overrides)
    return payload


def _host(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "contract": 1,
        "hostname": "abhirup-devbox",
        "os": "linux",
        "daemon_version": "0.10.0",
        "capabilities": ["hook-inbox"],
        "sessions": [],
    }
    payload.update(overrides)
    return payload


def test_host_report_round_trip() -> None:
    parsed = _round_trip(HostReportRequest, _HOST_REPORT)
    assert isinstance(parsed, HostReportRequest)
    assert parsed.contract == 1
    assert parsed.sessions[0].ticket_id == _TICKET
    assert parsed.sessions[0].external_session_id == _SID


def test_host_report_response_round_trip() -> None:
    parsed = _round_trip(
        HostReportResponse,
        {
            "host_id": _HOST,
            "sessions": [{"tool": "claude", "external_session_id": _SID, "session_id": _SESSION}],
            "poll_after_seconds": 10,
        },
    )
    assert isinstance(parsed, HostReportResponse)
    assert parsed.poll_after_seconds == 10


def test_send_message_round_trip() -> None:
    parsed = _round_trip(
        SendMessageRequest,
        {
            "to": {"session_id": _SESSION},
            "kind": "question",
            "body": "What does the new Foo endpoint return for an empty order?",
            "reply_to": None,
            "wake": True,
            "from_session": {"tool": "codex", "external_session_id": "codex-session-1"},
            "idempotency_key": "idem-1",
        },
    )
    assert isinstance(parsed, SendMessageRequest)
    assert parsed.to is not None
    assert parsed.to.session_id == UUID(_SESSION)
    response = _round_trip(
        SendMessageResponse,
        {
            "message_id": _MESSAGE,
            "thread_id": _THREAD,
            "deliveries": [
                {
                    "delivery_id": _DELIVERY,
                    "recipient_user_id": "user-1",
                    "session_id": _SESSION,
                    "route": "hook",
                    "status": "pending",
                }
            ],
        },
    )
    assert isinstance(response, SendMessageResponse)
    assert response.deliveries[0].route == "hook"


def test_envelope_round_trip() -> None:
    parsed = _round_trip(
        Envelope,
        {
            "delivery_id": _DELIVERY,
            "message_id": _MESSAGE,
            "thread_id": _THREAD,
            "kind": "question",
            "trust": "peer",
            "from": {
                "type": "agent",
                "user_id": "user-1",
                "display_name": "Jordan",
                "tool": "codex",
                "session_id": _SESSION,
                "ticket_id": "abhirupghosh/neura#420",
            },
            "body": "What does the new Foo endpoint return for an empty order?",
            "sent_at": "2026-11-28T09:41:00Z",
        },
    )
    assert isinstance(parsed, Envelope)
    dumped = parsed.model_dump(mode="json", by_alias=True)
    assert dumped["from"]["display_name"] == "Jordan"
    assert "from_" not in dumped


def test_ticket_id_pattern() -> None:
    HostReportRequest.model_validate(_host(sessions=[_session(ticket_id=_TICKET)]))
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(sessions=[_session(ticket_id="owner/repo")]))


def test_external_session_id_pattern() -> None:
    HostReportRequest.model_validate(_host(sessions=[_session(external_session_id="a" * 128)]))
    HostReportRequest.model_validate(
        _host(
            sessions=[
                _session(
                    tool="antigravity",
                    surface="t3",
                    reach="wake",
                    external_session_id="mcp:launch:84df3cb12040fbcfefbd9cca41ae675a",
                )
            ]
        )
    )
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(sessions=[_session(external_session_id="a" * 129)]))
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(
            _host(sessions=[_session(external_session_id="has/slash")])
        )


def test_body_length() -> None:
    SendMessageRequest.model_validate(
        {"to": {"session_id": _SESSION}, "kind": "note", "body": "a" * 8000}
    )
    with pytest.raises(ValidationError):
        SendMessageRequest.model_validate(
            {"to": {"session_id": _SESSION}, "kind": "note", "body": ""}
        )
    with pytest.raises(ValidationError):
        SendMessageRequest.model_validate(
            {"to": {"session_id": _SESSION}, "kind": "note", "body": "a" * 8001}
        )


def test_host_report_bounds() -> None:
    HostReportRequest.model_validate(
        _host(sessions=[_session(external_session_id=f"sid-{i}") for i in range(200)])
    )
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(
            _host(sessions=[_session(external_session_id=f"sid-{i}") for i in range(201)])
        )
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(contract=2))
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(hostname=""))
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(sessions=[_session(), _session()]))
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(sessions=[_session(state="gone")]))
    with pytest.raises(ValidationError):
        HostReportRequest.model_validate(_host(sessions=[_session(repo="not-a-repo")]))


def test_message_to_exactly_one_target() -> None:
    MessageTo.model_validate({"session_id": _SESSION})
    MessageTo.model_validate({"ticket_id": _TICKET})
    MessageTo.model_validate({"user": "ada@abhirupghosh.com"})
    with pytest.raises(ValidationError):
        MessageTo.model_validate({})
    with pytest.raises(ValidationError):
        MessageTo.model_validate({"session_id": _SESSION, "ticket_id": _TICKET})


def test_send_omits_to_only_with_reply_to() -> None:
    SendMessageRequest.model_validate({"kind": "reply", "body": "done", "reply_to": _REPLY})
    SendMessageRequest.model_validate(
        {"to": {"user": "ada@abhirupghosh.com"}, "kind": "note", "body": "hi", "reply_to": _REPLY}
    )
    with pytest.raises(ValidationError):
        SendMessageRequest.model_validate({"kind": "note", "body": "hi"})


def test_dnd_minutes_bounds() -> None:
    assert DndRequest.model_validate({"minutes": 0}).minutes == 0
    assert DndRequest.model_validate({"minutes": 1440}).minutes == 1440
    with pytest.raises(ValidationError):
        DndRequest.model_validate({"minutes": -1})
    with pytest.raises(ValidationError):
        DndRequest.model_validate({"minutes": 1441})


def test_remaining_response_shapes() -> None:
    sessions = SessionsResponse.model_validate(
        {
            "hosts": [
                {
                    "host_id": _HOST,
                    "hostname": "abhirup-devbox",
                    "kind": "daemon",
                    "os": "linux",
                    "owner": {"user_id": "user-1", "email": "ada@abhirupghosh.com", "name": "Ada"},
                    "daemon_status": "online",
                    "last_seen_at": "2026-11-28T09:40:11Z",
                    "capabilities": ["hook-inbox"],
                    "sessions": [
                        {
                            "session_id": _SESSION,
                            "tool": "claude",
                            "external_session_id": _SID,
                            "surface": "terminal",
                            "state": "idle",
                            "reach": "next_turn",
                            "name": "billing schema fix",
                            "repo": "abhirupghosh/neura",
                            "branch": "feat/418-billing-schema",
                            "ticket_id": _TICKET,
                            "started_at": "2026-11-28T09:12:03Z",
                            "last_activity_at": "2026-11-28T09:40:11Z",
                            "pending_messages": 0,
                        }
                    ],
                }
            ]
        }
    )
    assert sessions.hosts[0].daemon_status == "online"
    inbox = InboxResponse.model_validate(
        {
            "deliveries": [
                {
                    "delivery_id": _DELIVERY,
                    "route": "hook",
                    "session": {"tool": "claude", "external_session_id": _SID},
                    "envelope": {
                        "delivery_id": _DELIVERY,
                        "message_id": _MESSAGE,
                        "thread_id": _THREAD,
                        "kind": "note",
                        "trust": "owner",
                        "from": {
                            "type": "human",
                            "user_id": "user-1",
                            "display_name": "Abhirup",
                        },
                        "body": "Stop and rebase on main first.",
                        "sent_at": "2026-11-28T09:41:00Z",
                    },
                }
            ]
        }
    )
    assert inbox.deliveries[0].envelope.from_.tool is None
    messages = MessagesResponse.model_validate(
        {
            "messages": [
                {
                    "id": _MESSAGE,
                    "tenant_id": "platform",
                    "thread_id": _THREAD,
                    "reply_to": None,
                    "depth": 0,
                    "kind": "note",
                    "body": "hello",
                    "from_type": "human",
                    "from_user_id": "user-1",
                    "from_session_id": None,
                    "to_type": "session",
                    "to_ref": _SESSION,
                    "wake_requested": True,
                    "idempotency_key": None,
                    "created_at": "2026-11-28T09:41:00Z",
                    "deliveries": [],
                }
            ]
        }
    )
    assert messages.messages[0].depth == 0
    ack = AckRequest.model_validate(
        {"acks": [{"delivery_id": _DELIVERY, "status": "delivered", "via": "hook", "detail": None}]}
    )
    assert ack.acks[0].status == "delivered"
    assert AckResponse.model_validate({"accepted": 1}).accepted == 1
    assert DndResponse.model_validate({"dnd_until": None}).dnd_until is None
