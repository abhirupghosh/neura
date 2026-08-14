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
from neura.agent_orchestrator.repositories import TicketQuestionRepository
from neura.agent_workbench.pool import get_pool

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


async def _open_answer_modal(
    request: Request, payload: dict[str, Any], question_id: str
) -> Response:
    """Open the free-text answer modal. Never persist the Reply label."""
    trigger_id = payload.get("trigger_id")
    ctx = getattr(request.app.state, "ctx", None)
    slack = getattr(ctx, "slack_client", None) if ctx else None
    opener = getattr(slack, "open_view", None)
    if not isinstance(trigger_id, str) or not trigger_id or not callable(opener):
        logger.warning(
            "slack_interactivity.modal_open_skipped",
            question_id=question_id,
            has_trigger=bool(trigger_id),
            has_slack=callable(opener),
        )
        return Response(status_code=200)
    opened = await opener(trigger_id, _answer_modal_view(question_id))
    if not opened:
        logger.warning("slack_interactivity.modal_open_failed", question_id=question_id)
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


async def _lookup_neura_user_id_for_slack_user(
    pool: Any,
    slack_user_id: str,
) -> str | None:
    """Resolve a Neura ``users.id`` from a Slack user id.

    After the per-user Slack OAuth flow was retired, the only Slack ↔
    Neura mapping source is the static ``SLACK_USER_MAP`` env var
    (handled by :func:`neura.slack.thread_store.resolve_slack_user`).
    We resolve the answerer's email through that map, then look up the
    matching ``users.id`` by email.
    """
    if not slack_user_id:
        return None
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

        answerer_user_id = await _lookup_neura_user_id_for_slack_user(pool, slack_user_id)
        # Fall back to the asker when the Slack user is not mapped — keeps
        # the FK satisfied (``answered_by_user_id`` is NOT NULL).
        if answerer_user_id is None:
            answerer_user_id = existing.asker_user_id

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
                "answered_by": str(updated.answered_by_user_id or answerer_user_id),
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
