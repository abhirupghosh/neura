"""Send, read, and deliver agent-mesh messages. No Slack calls."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import structlog

from neura.mesh.models import (
    AckItem,
    AckResponse,
    DeliveryView,
    DndResponse,
    Envelope,
    EnvelopeFrom,
    FromSession,
    InboxDelivery,
    MessagesResponse,
    MessageTo,
    MessageView,
    SendMessageRequest,
    SendMessageResponse,
)
from neura.mesh.routing import MeshError, choose_route, plan_thread, trust_for

log = structlog.get_logger(__name__)
_WINDOW = timedelta(minutes=10)
_STALE = timedelta(seconds=120)


def _now() -> datetime:
    return datetime.now(UTC)


def _name(profile: Any) -> str:
    if profile is None:
        return ""
    raw = profile.get("name") if isinstance(profile, dict) else getattr(profile, "name", None)
    return raw or ""


def _view(row: dict) -> DeliveryView:
    return DeliveryView(
        delivery_id=row["id"],
        recipient_user_id=row["recipient_user_id"],
        session_id=row.get("session_id"),
        route=row["route"],
        status=row["status"],
        escalated_at=row.get("escalated_at"),
    )


def _sent(message: dict) -> SendMessageResponse:
    return SendMessageResponse(
        message_id=message["id"],
        thread_id=message["thread_id"],
        deliveries=[_view(item) for item in message["deliveries"]],
    )


def _message(row: dict) -> MessageView:
    payload = {**row, "deliveries": [_view(item) for item in row["deliveries"]]}
    return MessageView.model_validate(payload)


def build_envelope(
    message: dict, delivery: dict, sender_profile: Any, sender_session: dict | None
) -> Envelope:
    human = message["from_type"] == "human"
    sender = sender_session or {}
    owner = delivery.get("recipient_user_id") if delivery.get("session_id") else None
    return Envelope(
        delivery_id=delivery.get("delivery_id") or delivery["id"],
        message_id=message.get("message_id") or message["id"],
        thread_id=message["thread_id"],
        kind=message["kind"],
        trust=trust_for(
            from_type=message["from_type"],
            from_user_id=message["from_user_id"],
            session_user_id=owner,
        ),
        from_=EnvelopeFrom(
            type=message["from_type"],
            user_id=message["from_user_id"],
            display_name=_name(sender_profile),
            tool=None if human else sender.get("tool"),
            session_id=None if human else message.get("from_session_id"),
            ticket_id=None if human else (sender.get("ticket_id") or None),
        ),
        body=message["body"],
        sent_at=message["created_at"],
    )


def _slack(user_id: str) -> dict:
    return {"recipient_user_id": user_id, "session_id": None, "host_id": None, "route": "slack"}


def _spec(session: dict, route: str) -> dict:
    return {
        "recipient_user_id": session["user_id"],
        "session_id": session["id"],
        "host_id": session["host_id"],
        "route": route,
    }


def _stale(session: dict, now: datetime) -> bool:
    seen = session.get("host_last_seen_at")
    return seen is None or now - seen > _STALE


async def _route_for(repo: Any, session: dict, wake: bool, now: datetime) -> str:
    host_stale = _stale(session, now)
    reach, state = session["reach"], session["state"]
    if host_stale or reach == "notify_only" or state in ("unknown", "gone"):
        return "slack"
    if not (wake and reach == "wake" and state == "idle"):
        return "hook"
    until = await repo.get_dnd_until(session["user_id"])
    recent = await repo.count_wakes_since(session["id"], now - _WINDOW)
    return choose_route(
        session=session,
        host_stale=host_stale,
        wake_requested=wake,
        dnd_active=until is not None and until > now,
        recent_wakes=recent,
    )


async def _user(user_repo: Any, ref: str) -> Any:
    found = await user_repo.get_by_id(ref)
    return found if found is not None else await user_repo.get_by_email(ref)


def _uid(row: Any, key: str) -> str:
    return row[key] if isinstance(row, dict) else getattr(row, key)


async def _reply_target(repo: Any, parent: dict) -> MessageTo:
    session_id = parent.get("from_session_id")
    if session_id is not None:
        session = await repo.get_session(session_id)
        if session is not None and session["state"] != "gone":
            return MessageTo(session_id=session_id)
    return MessageTo(user=parent["from_user_id"])


async def _recipients(
    *,
    repo: Any,
    claims_repo: Any,
    user_repo: Any,
    target: MessageTo,
    from_session_id: UUID | None,
    wake: bool,
    now: datetime,
) -> tuple[str, str, list[dict]]:
    if target.session_id is not None:
        session = await repo.get_session(target.session_id)
        if session is None or session["state"] == "gone":
            raise MeshError("unknown_session", 404)
        route = await _route_for(repo, session, wake, now)
        return "session", str(target.session_id), [_spec(session, route)]
    if target.ticket_id is not None:
        specs = []
        for session in await repo.live_sessions_for_ticket(target.ticket_id):
            if from_session_id is not None and session["id"] == from_session_id:
                continue
            specs.append(_spec(session, await _route_for(repo, session, wake, now)))
        if specs:
            return "ticket", target.ticket_id, specs
        claim = await claims_repo.get_active_for_issue(target.ticket_id)
        if claim is None:
            raise MeshError("no_recipient", 422)
        user_id = _uid(claim, "claimed_by_user_id")
        return "ticket", target.ticket_id, [_slack(user_id)]
    person = await _user(user_repo, target.user or "")
    if person is None:
        raise MeshError("no_recipient", 422)
    return "user", _uid(person, "id"), [_slack(_uid(person, "id"))]


async def send_message(
    *,
    repo: Any,
    claims_repo: Any,
    user_repo: Any,
    caller_user_id: str,
    request: SendMessageRequest,
    response: Any = None,
) -> SendMessageResponse:
    idempotency_key = request.idempotency_key or None
    if idempotency_key:
        prior = await repo.get_by_idempotency_key(caller_user_id, idempotency_key)
        if prior is not None:
            if response is not None:
                response.status_code = 200
            return _sent(prior)
    from_session = None
    if request.from_session is not None:
        from_session = await repo.find_session_by_external(
            caller_user_id,
            request.from_session.tool,
            request.from_session.external_session_id,
        )
        if from_session is None:
            raise MeshError("unknown_from_session", 422)
    from_type = "agent" if request.from_session is not None else "human"
    parent = None
    if request.reply_to is not None:
        parent = await repo.get_message(request.reply_to)
        if parent is None:
            raise MeshError("unknown_reply_to", 404)
    thread_id, depth = plan_thread(parent, from_type)
    if request.to is not None:
        target = request.to
    else:
        target = await _reply_target(repo, parent)
    now = _now()
    to_type, to_ref, specs = await _recipients(
        repo=repo,
        claims_repo=claims_repo,
        user_repo=user_repo,
        target=target,
        from_session_id=None if from_session is None else from_session["id"],
        wake=request.wake,
        now=now,
    )
    if from_type == "agent":
        sent = await repo.count_agent_messages_since(caller_user_id, now - _WINDOW)
        if sent >= 30:
            raise MeshError("sender_rate_limited", 429)
    message = {
        "id": uuid4(),
        "thread_id": thread_id or uuid4(),
        "reply_to": request.reply_to,
        "depth": depth,
        "kind": request.kind,
        "body": request.body,
        "from_type": from_type,
        "from_user_id": caller_user_id,
        "from_session_id": None if from_session is None else from_session["id"],
        "to_type": to_type,
        "to_ref": to_ref,
        "wake_requested": request.wake,
        "idempotency_key": idempotency_key,
        "created_at": now,
    }
    stored = await repo.insert_message_with_deliveries(
        message, [{**spec, "id": uuid4()} for spec in specs]
    )
    if stored["id"] != message["id"]:
        if response is not None:
            response.status_code = 200
        return _sent(stored)
    log.info(
        "agent_mesh.message_sent",
        message_id=str(stored["id"]),
        from_user_id=caller_user_id,
        deliveries=len(stored["deliveries"]),
    )
    return _sent(stored)


async def read_messages(
    *,
    repo: Any,
    thread_id: UUID | None = None,
    session_id: UUID | None = None,
    message_id: UUID | None = None,
    limit: int = 50,
) -> MessagesResponse:
    rows = await repo.list_messages(
        thread_id=thread_id, session_id=session_id, message_id=message_id, limit=limit
    )
    return MessagesResponse(messages=[_message(row) for row in rows])


async def take_inbox(*, repo: Any, user_repo: Any, host_id: UUID) -> list[InboxDelivery]:
    profiles: dict[str, Any] = {}
    deliveries: list[InboxDelivery] = []
    for row in await repo.claim_inbox(host_id):
        log.info(
            "agent_mesh.delivery_dispatched",
            delivery_id=str(row["delivery_id"]),
            host_id=str(host_id),
            route=row["route"],
        )
        user_id = row["from_user_id"]
        if user_id not in profiles:
            profiles[user_id] = await user_repo.get_by_id(user_id)
        sender = None
        if row.get("from_session_id") is not None:
            sender = {"tool": row.get("sender_tool"), "ticket_id": row.get("sender_ticket_id")}
        deliveries.append(
            InboxDelivery(
                delivery_id=row["delivery_id"],
                route=row["route"],
                session=FromSession(
                    tool=row["session_tool"], external_session_id=row["session_external_id"]
                ),
                envelope=build_envelope(row, row, profiles[user_id], sender),
            )
        )
    return deliveries


async def acknowledge(*, repo: Any, caller_user_id: str, acks: list[AckItem]) -> AckResponse:
    accepted = await repo.apply_acks(caller_user_id, [item.model_dump() for item in acks])
    for row in accepted:
        log.info(
            "agent_mesh.delivery_acked",
            delivery_id=str(row["id"]),
            status=row["ack_status"],
            via=row.get("via"),
        )
    return AckResponse(accepted=len(accepted))


async def get_preference(*, repo: Any, caller_user_id: str) -> DndResponse:
    until = await repo.get_dnd_until(caller_user_id)
    if until is not None and until <= _now():
        until = None
    return DndResponse(dnd_until=until)


async def set_preference(*, repo: Any, caller_user_id: str, minutes: int) -> DndResponse:
    until = None if minutes == 0 else _now() + timedelta(minutes=minutes)
    return DndResponse(dnd_until=await repo.set_dnd(caller_user_id, until))
