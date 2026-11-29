"""Slack interactivity webhook for ``ask_user_question`` modal/button responses.

ADR-0018 §Decision 2 + project 013 PR 4. Slack POSTs a URL-encoded
``payload`` form field on every interactive callback (button click,
modal submission). This endpoint verifies the
``x-slack-signature`` HMAC, decodes the payload, looks up the
``ticket_question`` row by ``question_id`` (carried in the action's
``value`` for buttons or ``private_metadata`` for modals), persists the
answer, and resolves the in-process
:func:`question_waiter.register_waiter` event so any blocked
``ask_user_question`` tool call unblocks.

Answers are written through ``agent_orchestrator.pool`` — the same
pool ``ask_user`` / ``wait_for_answer`` use for ``ticket_question``.

The endpoint is mounted only when ``SLACK_SIGNING_SECRET`` is set. The
500 ms verification deadline matches Slack's "respond within 3s"
contract — we settle the DB write and event signal synchronously, then
return ``200 OK`` with an empty body for buttons or
``response_action=clear`` for modals.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import structlog
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from slack_sdk.signature import SignatureVerifier

from neura.agent_orchestrator import question_waiter
from neura.agent_orchestrator.errors import QuestionAlreadyAnsweredError
from neura.agent_orchestrator.pool import get_pool
from neura.agent_orchestrator.repositories import TicketQuestionRepository

logger = structlog.get_logger(__name__)


SLACK_INTERACTIVITY_PATH = "/webhooks/slack/interactivity"


def _extract_question_id(payload: dict[str, Any]) -> str | None:
    """Pull the question_id out of a Slack button or modal payload."""
    ptype = payload.get("type")
    if ptype == "block_actions":
        actions = payload.get("actions") or []
        for action in actions:
            value = action.get("value")
            if isinstance(value, str):
                # Buttons can carry either a bare question_id or a
                # ``question_id:answer`` pair so a single Block Kit
                # message can offer multiple options as separate
                # buttons.
                qid, _, _ = value.partition(":")
                if qid:
                    return qid
            block_id = action.get("block_id")
            if isinstance(block_id, str) and block_id.startswith("question:"):
                return block_id.split(":", 1)[1]
    elif ptype == "view_submission":
        view = payload.get("view") or {}
        meta = view.get("private_metadata")
        if isinstance(meta, str) and meta:
            try:
                parsed = json.loads(meta)
            except json.JSONDecodeError:
                # Tolerate a bare ``question_id`` string.
                return meta
            if isinstance(parsed, dict):
                qid = parsed.get("question_id")
                if isinstance(qid, str):
                    return qid
    return None


def _is_open_answer_modal(payload: dict[str, Any]) -> bool:
    """True when the human clicked the free-text Reply button."""
    if payload.get("type") != "block_actions":
        return False
    for action in payload.get("actions") or []:
        if not isinstance(action, dict):
            continue
        if action.get("action_id") == "open_answer_modal":
            return True
    return False


def _answer_modal_view(question_id: str) -> dict[str, Any]:
    """Slack modal whose submission is handled by ``_extract_answer``."""
    return {
        "type": "modal",
        "callback_id": "ask_user_answer",
        "private_metadata": json.dumps({"question_id": question_id}),
        "title": {"type": "plain_text", "text": "Answer"},
        "submit": {"type": "plain_text", "text": "Send"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "answer_block",
                "label": {"type": "plain_text", "text": "Your answer"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": "answer_input",
                    "multiline": True,
                },
            }
        ],
    }


def _mesh_button_message_id(payload: dict[str, Any]) -> str | None:
    """Message id from a mesh Reply button, or None when this is not that action."""
    if payload.get("type") != "block_actions":
        return None
    for action in payload.get("actions") or []:
        if not isinstance(action, dict):
            continue
        if action.get("action_id") != "mesh_open_reply_modal":
            continue
        value = action.get("value")
        return value if isinstance(value, str) else ""
    return None


def _mesh_submission_message_id(payload: dict[str, Any]) -> str | None:
    """Message id from a mesh reply modal, or None when this is not that view."""
    if payload.get("type") != "view_submission":
        return None
    view = payload.get("view") or {}
    if view.get("callback_id") != "mesh_reply_modal":
        return None
    meta = view.get("private_metadata")
    return meta if isinstance(meta, str) else ""


def _mesh_reply_view(message_id: str) -> dict[str, Any]:
    """Modal whose submission calls ``send_message`` with ``kind="reply"``."""
    return {
        "type": "modal",
        "callback_id": "mesh_reply_modal",
        "private_metadata": message_id,
        "title": {"type": "plain_text", "text": "Reply"},
        "submit": {"type": "plain_text", "text": "Send"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "reply_block",
                "label": {"type": "plain_text", "text": "Reply"},
                "element": {
                    "type": "plain_text_input",
                    "action_id": "reply_input",
                    "multiline": True,
                    "max_length": 8000,
                },
            }
        ],
    }


async def _open_mesh_reply_modal(
    request: Request, payload: dict[str, Any], message_id: str
) -> Response:
    """Open the mesh reply modal. Does not write a message."""
    from neura.config import get_settings

    if not get_settings().AGENT_MESH_ENABLED:
        return JSONResponse(status_code=404, content={"error": "agent mesh disabled"})
    trigger_id = payload.get("trigger_id")
    ctx = getattr(request.app.state, "ctx", None)
    slack = getattr(ctx, "slack_client", None) if ctx else None
    opener = getattr(slack, "open_view", None)
    if not isinstance(trigger_id, str) or not trigger_id:
        return _modal_open_failed(message_id, status_code=400, error="missing trigger_id")
    if not callable(opener):
        return _modal_open_failed(message_id, status_code=503, error="slack client unavailable")
    try:
        opened = await opener(trigger_id, _mesh_reply_view(message_id))
    except Exception as exc:  # noqa: BLE001 — surface to Slack, do not 200
        logger.warning(
            "slack_interactivity.mesh_modal_open_raised",
            message_id=message_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return _modal_open_failed(message_id, status_code=502, error="could not open reply modal")
    if not _view_open_succeeded(opened):
        return _modal_open_failed(message_id, status_code=502, error="could not open reply modal")
    return Response(status_code=200)


async def _submit_mesh_reply(
    request: Request, payload: dict[str, Any], message_id: str
) -> Response:
    """Turn a mesh modal submission into a human reply to the original session."""
    from uuid import UUID

    from pydantic import ValidationError

    from neura.config import get_settings
    from neura.mesh.models import SendMessageRequest
    from neura.mesh.routing import MeshError
    from neura.mesh.service import send_message
    from neura.server.api_agent_mesh_messages import _deps

    if not get_settings().AGENT_MESH_ENABLED:
        return JSONResponse(status_code=404, content={"error": "agent mesh disabled"})

    answer = _extract_answer(payload)
    if not answer:
        return JSONResponse(
            status_code=200,
            content={"response_action": "errors", "errors": {"reply_block": "Empty reply"}},
        )
    try:
        reply_to = UUID(message_id)
    except ValueError:
        return JSONResponse(
            status_code=200,
            content={"response_action": "errors", "errors": {"reply_block": "Unknown message"}},
        )

    ctx = getattr(request.app.state, "ctx", None)
    identity_repo = getattr(ctx, "user_identity_link_repo", None) if ctx else None
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    raw_pool = getattr(db_pool, "pool", None)
    if raw_pool is None:
        try:
            raw_pool = await get_pool()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "slack_interactivity.pool_unavailable",
                error=f"{type(exc).__name__}: {exc}",
            )
            return JSONResponse(status_code=503, content={"error": "db unavailable"})

    caller = await _lookup_neura_user_id_for_slack_user(
        raw_pool,
        _extract_answerer_user_id(payload) or "",
        identity_repo=identity_repo,
    )
    if not caller:
        logger.warning("slack_interactivity.unknown_slack_user", message_id=message_id)
        return JSONResponse(
            status_code=200,
            content={
                "response_action": "errors",
                "errors": {"reply_block": "Your Slack account is not linked to a Neura user."},
            },
        )

    view_id = (payload.get("view") or {}).get("id")
    idem_key = f"slack-view:{view_id}" if isinstance(view_id, str) and view_id else None
    try:
        req = SendMessageRequest(
            kind="reply", body=answer, reply_to=reply_to, idempotency_key=idem_key
        )
    except ValidationError:
        return JSONResponse(
            status_code=200,
            content={
                "response_action": "errors",
                "errors": {"reply_block": "Reply must be between 1 and 8000 characters."},
            },
        )

    try:
        repo, users, claims = _deps(request)
        await send_message(
            repo=repo,
            claims_repo=claims,
            user_repo=users,
            caller_user_id=caller,
            request=req,
        )
    except MeshError as exc:
        logger.warning(
            "slack_interactivity.mesh_reply_rejected",
            message_id=message_id,
            error=exc.code,
        )
        return JSONResponse(
            status_code=200,
            content={"response_action": "errors", "errors": {"reply_block": exc.code}},
        )

    logger.info("slack_interactivity.mesh_reply_sent", message_id=message_id, user_id=caller)
    return JSONResponse(content={"response_action": "clear"})


def _modal_open_failed(question_id: str, *, status_code: int, error: str) -> JSONResponse:
    """Surface a Reply-button failure so Slack does not silently succeed."""
    logger.warning(
        "slack_interactivity.modal_open_failed",
        question_id=question_id,
        status_code=status_code,
        error=error,
    )
    return JSONResponse(status_code=status_code, content={"error": error})


def _view_open_succeeded(opened: Any) -> bool:
    """True when ``views.open`` returned a successful Slack payload."""
    if not opened:
        return False
    return not (isinstance(opened, dict) and opened.get("ok") is False)


async def _open_answer_modal(
    request: Request, payload: dict[str, Any], question_id: str
) -> Response:
    """Open the free-text answer modal. Never persist the Reply label."""
    trigger_id = payload.get("trigger_id")
    ctx = getattr(request.app.state, "ctx", None)
    slack = getattr(ctx, "slack_client", None) if ctx else None
    opener = getattr(slack, "open_view", None)
    if not isinstance(trigger_id, str) or not trigger_id:
        return _modal_open_failed(question_id, status_code=400, error="missing trigger_id")
    if not callable(opener):
        return _modal_open_failed(question_id, status_code=503, error="slack client unavailable")
    try:
        opened = await opener(trigger_id, _answer_modal_view(question_id))
    except Exception as exc:  # noqa: BLE001 — surface to Slack, do not 200
        logger.warning(
            "slack_interactivity.modal_open_raised",
            question_id=question_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return _modal_open_failed(question_id, status_code=502, error="could not open answer modal")
    if not _view_open_succeeded(opened):
        return _modal_open_failed(question_id, status_code=502, error="could not open answer modal")
    return Response(status_code=200)


def _extract_answer(payload: dict[str, Any]) -> str | None:
    """Pull the answer text out of a Slack button or modal payload."""
    ptype = payload.get("type")
    if ptype == "block_actions":
        actions = payload.get("actions") or []
        for action in actions:
            value = action.get("value")
            if isinstance(value, str) and ":" in value:
                _, _, answer = value.partition(":")
                if answer:
                    return answer
        return None
    if ptype == "view_submission":
        view = payload.get("view") or {}
        state = view.get("state") or {}
        values = state.get("values") or {}
        # Walk the state.values dict and grab the first plain_text_input
        # we find. The modal posted by ``ask_user_question`` only ever
        # contains one input block.
        for _block_id, block in values.items():
            if not isinstance(block, dict):
                continue
            for _action_id, field in block.items():
                if not isinstance(field, dict):
                    continue
                value = field.get("value")
                if isinstance(value, str) and value.strip():
                    return value
        return None
    return None


def _extract_answerer_user_id(payload: dict[str, Any]) -> str | None:
    """Pull the Slack user id of the human who answered."""
    user = payload.get("user")
    if isinstance(user, dict):
        uid = user.get("id")
        if isinstance(uid, str):
            return uid
    return None


async def _lookup_identity_link_user_id(
    slack_user_id: str,
    *,
    identity_repo: Any | None,
    pool: Any,
) -> str | None:
    """Resolve via ``user_identity_links`` (``provider='slack'``).

    Matches todo capture: :meth:`UserIdentityLinkRepository.lookup_by_external`
    and only honor a verified link. When the repo is not on ``ctx``, fall
    through to a direct query on the orchestrator pool (same OLTP DB).
    """
    if identity_repo is not None:
        try:
            link = await identity_repo.lookup_by_external("slack", slack_user_id)
        except Exception:  # noqa: BLE001 — unresolved, never guess
            logger.warning(
                "slack_interactivity.identity_lookup_failed",
                slack_user_id=slack_user_id,
            )
            return None
        if not link or link.get("verified_at") is None:
            return None
        user_id = link.get("user_id")
        return str(user_id) if user_id else None

    try:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT user_id FROM user_identity_links "
                "WHERE provider = 'slack' AND external_id = $1 "
                "  AND verified_at IS NOT NULL LIMIT 1",
                slack_user_id,
            )
    except Exception:  # noqa: BLE001 — table may be absent in unit tests
        return None
    if row is None or not row["user_id"]:
        return None
    return str(row["user_id"])


async def _lookup_neura_user_id_for_slack_user(
    pool: Any,
    slack_user_id: str,
    *,
    identity_repo: Any | None = None,
) -> str | None:
    """Resolve a Neura ``users.id`` from a Slack user id.

    Prefer ``user_identity_links`` (the Slack ids identity OAuth writes).
    Fall back to the static ``SLACK_USER_MAP`` email map. Return ``None``
    when unmapped — ``answered_by_user_id`` is nullable and has no users
    FK, so guessing the asker would silently stamp the wrong person.
    """
    if not slack_user_id:
        return None

    linked = await _lookup_identity_link_user_id(
        slack_user_id, identity_repo=identity_repo, pool=pool
    )
    if linked:
        return linked

    try:
        from neura.slack.thread_store import resolve_slack_user

        email = await resolve_slack_user(slack_user_id)
        if not email:
            return None
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id FROM users WHERE LOWER(email) = LOWER($1) AND is_active = TRUE LIMIT 1",
                email,
            )
    except Exception:  # noqa: BLE001 — defensive
        return None
    if row is None:
        return None
    return str(row["id"])


def _build_router(signing_secret: str) -> APIRouter:
    """Construct the FastAPI router bound to ``signing_secret``."""
    verifier = SignatureVerifier(signing_secret=signing_secret)
    router = APIRouter()

    @router.post(SLACK_INTERACTIVITY_PATH, include_in_schema=False)
    async def slack_interactivity(request: Request) -> Response:
        raw_body = await request.body()
        timestamp = request.headers.get("x-slack-request-timestamp", "")
        signature = request.headers.get("x-slack-signature", "")
        if not verifier.is_valid(
            body=raw_body.decode("utf-8", errors="replace"),
            timestamp=timestamp,
            signature=signature,
        ):
            logger.warning("slack_interactivity.invalid_signature")
            return JSONResponse(
                status_code=401,
                content={"error": "invalid signature"},
            )

        parsed = parse_qs(raw_body.decode("utf-8", errors="replace"))
        payload_blob = parsed.get("payload", [""])[0]
        try:
            payload = json.loads(payload_blob)
        except json.JSONDecodeError:
            logger.warning("slack_interactivity.malformed_payload")
            return JSONResponse(status_code=400, content={"error": "malformed payload"})

        from neura.server.pr_merge_notifications import handle_merge_button

        merge_response = await handle_merge_button(payload)
        if merge_response is not None:
            return JSONResponse(status_code=200, content=merge_response)

        mesh_message_id = _mesh_button_message_id(payload)
        if mesh_message_id is not None:
            if not mesh_message_id:
                return JSONResponse(status_code=400, content={"error": "missing message_id"})
            return await _open_mesh_reply_modal(request, payload, mesh_message_id)

        mesh_reply_id = _mesh_submission_message_id(payload)
        if mesh_reply_id is not None:
            if not mesh_reply_id:
                return JSONResponse(status_code=400, content={"error": "missing message_id"})
            return await _submit_mesh_reply(request, payload, mesh_reply_id)

        question_id = _extract_question_id(payload)
        if not question_id:
            logger.warning(
                "slack_interactivity.missing_question_id",
                payload_type=payload.get("type"),
            )
            return JSONResponse(
                status_code=400,
                content={"error": "missing question_id"},
            )

        if _is_open_answer_modal(payload):
            return await _open_answer_modal(request, payload, question_id)

        answer = _extract_answer(payload)
        if not answer:
            logger.warning(
                "slack_interactivity.empty_answer",
                question_id=question_id,
            )
            return JSONResponse(
                status_code=400,
                content={
                    "response_action": "errors",
                    "errors": {"answer": "Empty answer"},
                },
            )

        slack_user_id = _extract_answerer_user_id(payload) or ""

        try:
            pool = await get_pool()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "slack_interactivity.pool_unavailable",
                error=f"{type(exc).__name__}: {exc}",
            )
            return JSONResponse(status_code=503, content={"error": "db unavailable"})

        # Look up the question first so we can surface ``unknown question``
        # without an UPDATE.
        repo = TicketQuestionRepository(pool)
        existing = await repo.get(question_id)
        if existing is None:
            logger.warning("slack_interactivity.unknown_question_id", question_id=question_id)
            return JSONResponse(status_code=404, content={"error": "unknown question_id"})

        ctx = getattr(request.app.state, "ctx", None)
        identity_repo = getattr(ctx, "user_identity_link_repo", None) if ctx else None
        # Unmapped Slack users stay NULL. The column is nullable and has
        # no users FK — falling back to asker_user_id would stamp the
        # wrong person with no constraint to catch it.
        answerer_user_id = await _lookup_neura_user_id_for_slack_user(
            pool,
            slack_user_id,
            identity_repo=identity_repo,
        )

        try:
            updated = await repo.answer(
                question_id,
                answer=answer,
                answered_by_user_id=answerer_user_id,
            )
        except QuestionAlreadyAnsweredError:
            # Idempotent — second answer click is a no-op but we still
            # re-fire the waiter event with the existing answer so a
            # late ``ask_user_question`` blocker resolves cleanly.
            updated = existing

        # Resolve the in-process event (if any) so the blocked tool wakes
        # up. Safe to call even when no waiter is registered.
        question_waiter.resolve(
            question_id,
            {
                "answer": updated.answer or answer,
                "answered_at": (updated.answered_at.isoformat() if updated.answered_at else None),
                "answered_by": str(updated.answered_by_user_id or answerer_user_id or ""),
            },
        )

        logger.info(
            "slack_interactivity.resolved",
            question_id=question_id,
            payload_type=payload.get("type"),
        )

        if payload.get("type") == "view_submission":
            return JSONResponse(content={"response_action": "clear"})
        return Response(status_code=200)

    return router


def register_slack_interactivity(app: FastAPI, signing_secret: str) -> None:
    """Mount the Slack interactivity webhook onto ``app``.

    No-op when ``signing_secret`` is falsy — the endpoint stays
    unregistered so Slack cannot trigger an unverified handler.
    """
    if not signing_secret:
        logger.info("slack_interactivity.disabled", reason="no_signing_secret")
        return
    router = _build_router(signing_secret)
    app.include_router(router)
    logger.info("slack_interactivity.mounted", path=SLACK_INTERACTIVITY_PATH)


__all__ = [
    "SLACK_INTERACTIVITY_PATH",
    "register_slack_interactivity",
]
