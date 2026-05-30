"""Slack interactivity webhook for the to-do confirm loop (project 016).

Spec §Capture flow step 6 + §CONSTITUTION-equivalent / Trust boundary: after
capture lands ``todos(status=suggested)`` rows, Neura DMs the owner a Block Kit
prompt (built by :mod:`neura.slack.todo_confirm`) with **Add / Edit due /
Dismiss** buttons. Clicking one POSTs a Slack interactivity callback to
``POST /slack/interactivity``; this module is the receiving half.

Trust boundary (the load-bearing requirement): Slack is an untrusted network
peer, so EVERY request is HMAC-verified with the signing secret BEFORE any
parse or DB touch — an unsigned / mis-signed / stale-timestamp request is
rejected with 401 and never reaches the dispatch. The endpoint is mounted only
when ``SLACK_SIGNING_SECRET`` is set, so an unverifiable handler can't exist.

The SAME signed endpoint also receives the **daily-brief** button callbacks
(:mod:`neura.slack.todo_brief`, spec §"Backend — Slack delivery": "reuse the
signed callback from the Confirm phase"). Confirm-loop and brief actions carry
disjoint, namespaced action_ids (``todo_confirm_*`` vs ``todo_brief_*``) so the
one handler routes both without ambiguity. "Open in Neura" is a URL button and
never POSTs back.

Each action folds into the event-sourced commitment model in ONE transaction
via :class:`TodoRepository` (which the repo enforces, not this layer): **Add**
→ ``confirmed`` event + projection ``active``; **Edit due** → ``edited`` event
+ ``due_at`` set; **Dismiss** → ``dismissed`` event + projection ``dismissed``;
**Done** → ``completed`` event + projection ``done``; **Snooze** → ``snoozed``
event + ``defer_until`` one window out.

Owner scoping (privacy premise #5): the clicking Slack user is resolved to a
Neura ``users`` row, and the repo mutation is gated on that ``owner_user_id``.
A click from a user who does not own the referenced to-do finds no row (the
repo returns ``None``) and is reported back as "not found" — there is no
cross-owner write path.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import structlog
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from slack_sdk.signature import SignatureVerifier

from neura.slack.todo_brief import (
    ACTION_DONE,
    ACTION_SNOOZE,
    DEFAULT_SNOOZE_HOURS,
    TODO_BRIEF_ACTION_IDS,
)
from neura.slack.todo_confirm import (
    ACTION_CONFIRM,
    ACTION_DISMISS,
    ACTION_EDIT_DUE,
    EDIT_DUE_CALLBACK_ID,
    TODO_CONFIRM_ACTION_IDS,
)

# Every callback action this endpoint dispatches: confirm-loop ids + daily-brief
# ids. Both surfaces share the one signed ``/slack/interactivity`` endpoint
# (spec §"Backend — Slack delivery": "reuse the signed callback from the Confirm
# phase"), distinguished only by their disjoint, namespaced action_ids.
_ALL_BUTTON_ACTION_IDS = TODO_CONFIRM_ACTION_IDS | TODO_BRIEF_ACTION_IDS

logger = structlog.get_logger(__name__)

# The spec's literal path. Distinct from the ask_user_question surface at
# ``/webhooks/slack/interactivity`` (:mod:`neura.server.slack_interactivity`).
TODO_INTERACTIVITY_PATH = "/slack/interactivity"


def _extract_action(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return ``(action_id, todo_id)`` from a ``block_actions`` payload.

    The ``todo_id`` rides in the button ``value`` (the only owner-controllable
    field Slack echoes verbatim). Only the FIRST action whose ``action_id`` is
    one of ours is honored.
    """
    actions = payload.get("actions") or []
    for action in actions:
        if not isinstance(action, dict):
            continue
        action_id = action.get("action_id")
        if action_id in _ALL_BUTTON_ACTION_IDS:
            value = action.get("value")
            return action_id, value if isinstance(value, str) and value else None
    return None, None


def _extract_modal_submission(payload: dict[str, Any]) -> tuple[str | None, datetime | None]:
    """Return ``(todo_id, due_at)`` from the Edit-due modal ``view_submission``.

    ``todo_id`` comes from the view's ``private_metadata`` (set by the renderer,
    not user-editable); the date comes from the datepicker input. A Slack
    datepicker yields a bare ``YYYY-MM-DD``, interpreted as UTC midnight.
    """
    view = payload.get("view") or {}
    if view.get("callback_id") != EDIT_DUE_CALLBACK_ID:
        return None, None
    todo_id: str | None = None
    meta = view.get("private_metadata")
    if isinstance(meta, str) and meta:
        try:
            parsed = json.loads(meta)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            tid = parsed.get("todo_id")
            if isinstance(tid, str) and tid:
                todo_id = tid
    due_at: datetime | None = None
    state = (view.get("state") or {}).get("values") or {}
    for block in state.values():
        if not isinstance(block, dict):
            continue
        for field in block.values():
            if not isinstance(field, dict):
                continue
            selected = field.get("selected_date")
            if isinstance(selected, str) and selected:
                try:
                    due_at = datetime.strptime(selected, "%Y-%m-%d").replace(tzinfo=UTC)
                except ValueError:
                    due_at = None
                break
        if due_at is not None:
            break
    return todo_id, due_at


def _extract_slack_user_id(payload: dict[str, Any]) -> str | None:
    user = payload.get("user")
    if isinstance(user, dict):
        uid = user.get("id")
        if isinstance(uid, str) and uid:
            return uid
    return None


async def _resolve_owner_user_id(db_pool: Any, slack_user_id: str) -> str | None:
    """Resolve a Slack user id → Neura ``users.id`` (owner-scoping anchor).

    The Slack ↔ Neura mapping source is ``SLACK_USER_MAP`` (resolved by
    :func:`neura.slack.thread_store.resolve_slack_user` to an email), then a
    ``users`` lookup by email. Returns ``None`` when the Slack user maps to no
    active Neura user — the click is then rejected rather than guessed onto
    some other owner.
    """
    if not slack_user_id:
        return None
    try:
        from neura.slack.thread_store import resolve_slack_user

        email = await resolve_slack_user(slack_user_id)
    except Exception:  # noqa: BLE001 — defensive; a mapping failure is "unresolved"
        return None
    if not email:
        return None
    rows = await db_pool.execute(
        "SELECT id FROM users WHERE LOWER(email) = LOWER(%s) AND is_active = TRUE LIMIT 1",
        (email,),
    )
    if not rows:
        return None
    return str(rows[0]["id"])


def _build_router(signing_secret: str) -> APIRouter:
    """Construct the FastAPI router bound to ``signing_secret``."""
    verifier = SignatureVerifier(signing_secret=signing_secret)
    router = APIRouter()

    @router.post(TODO_INTERACTIVITY_PATH, include_in_schema=False)
    async def todo_interactivity(request: Request) -> Response:
        raw_body = await request.body()
        timestamp = request.headers.get("x-slack-request-timestamp", "")
        signature = request.headers.get("x-slack-signature", "")
        # Trust boundary: verify BEFORE any parse or DB touch. A missing /
        # malformed timestamp makes ``SignatureVerifier.is_valid`` raise
        # (``int('')``); treat ANY verifier failure as an invalid signature so
        # a crafted request can never crash past the gate into a 500.
        try:
            valid = verifier.is_valid(
                body=raw_body.decode("utf-8", errors="replace"),
                timestamp=timestamp,
                signature=signature,
            )
        except Exception:  # noqa: BLE001 — any verifier error ⇒ reject
            valid = False
        if not valid:
            logger.warning("todo_confirm.invalid_signature")
            return JSONResponse(status_code=401, content={"error": "invalid signature"})

        parsed = parse_qs(raw_body.decode("utf-8", errors="replace"))
        payload_blob = parsed.get("payload", [""])[0]
        try:
            payload = json.loads(payload_blob)
        except json.JSONDecodeError:
            logger.warning("todo_confirm.malformed_payload")
            return JSONResponse(status_code=400, content={"error": "malformed payload"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "malformed payload"})

        ptype = payload.get("type")
        slack_user_id = _extract_slack_user_id(payload) or ""

        # Resolve action + target up front so a callback that is not ours is a
        # clean no-op (a shared endpoint may receive other interactive types).
        if ptype == "block_actions":
            action_id, todo_id = _extract_action(payload)
            due_at = None
        elif ptype == "view_submission":
            todo_id, due_at = _extract_modal_submission(payload)
            action_id = ACTION_EDIT_DUE if todo_id is not None else None
        else:
            return Response(status_code=200)

        if action_id is None:
            # Not a to-do confirm callback — acknowledge without acting.
            return Response(status_code=200)
        if not todo_id:
            logger.warning("todo_confirm.missing_todo_id", action_id=action_id)
            return JSONResponse(status_code=400, content={"error": "missing todo_id"})

        ctx = getattr(request.app.state, "ctx", None)
        db_pool = getattr(ctx, "db_pool", None) if ctx else None
        if db_pool is None:
            logger.warning("todo_confirm.db_unavailable")
            return JSONResponse(status_code=503, content={"error": "db unavailable"})

        owner_user_id = await _resolve_owner_user_id(db_pool, slack_user_id)
        if owner_user_id is None:
            logger.warning("todo_confirm.unresolved_owner", slack_user_id=slack_user_id)
            return JSONResponse(status_code=403, content={"error": "unresolved owner"})

        from neura.db.repositories.todo_repo import TodoRepository

        repo = getattr(ctx, "todo_repo", None) or TodoRepository(db_pool)

        # Dispatch. The repo gates every mutation on ``owner_user_id``; a
        # non-owner (or stale) target returns ``None`` → reported as not found.
        if action_id == ACTION_CONFIRM:
            result = await repo.confirm(
                todo_id, owner_user_id=owner_user_id, actor_user_id=owner_user_id
            )
            outcome = "confirmed"
        elif action_id == ACTION_DISMISS:
            result = await repo.dismiss(
                todo_id,
                owner_user_id=owner_user_id,
                actor="user",
                actor_user_id=owner_user_id,
            )
            outcome = "dismissed"
        elif action_id == ACTION_EDIT_DUE:
            if ptype == "block_actions":
                # The button only signals intent — the actual due date arrives
                # via the modal submission. A real deployment opens the modal
                # here (views.open); we acknowledge so Slack does not error.
                logger.info("todo_confirm.edit_due_intent", todo_id=todo_id)
                return Response(status_code=200)
            if due_at is None:
                return JSONResponse(
                    status_code=200,
                    content={
                        "response_action": "errors",
                        "errors": {"due_date": "Pick a due date"},
                    },
                )
            result = await repo.edit_due(
                todo_id,
                owner_user_id=owner_user_id,
                actor_user_id=owner_user_id,
                due_at=due_at,
            )
            outcome = "edited"
        elif action_id == ACTION_DONE:
            # Daily-brief "Done" → complete the commitment (``completed`` event
            # + projection ``done``), owner-gated by the repo.
            result = await repo.complete(
                todo_id,
                owner_user_id=owner_user_id,
                actor="user",
                actor_user_id=owner_user_id,
            )
            outcome = "completed"
        elif action_id == ACTION_SNOOZE:
            # Daily-brief "Snooze" → defer one window (button-only v1; natural-
            # language "snooze to Friday" stays in-app). ``defer_until`` is
            # computed server-side, never trusted from the click.
            result = await repo.snooze(
                todo_id,
                owner_user_id=owner_user_id,
                actor_user_id=owner_user_id,
                defer_until=datetime.now(UTC) + timedelta(hours=DEFAULT_SNOOZE_HOURS),
            )
            outcome = "snoozed"
        else:  # pragma: no cover — guarded by _ALL_BUTTON_ACTION_IDS
            return Response(status_code=200)

        if result is None:
            logger.warning(
                "todo_confirm.not_found_or_not_owner",
                todo_id=todo_id,
                owner_user_id=owner_user_id,
                action_id=action_id,
            )
            return JSONResponse(status_code=404, content={"error": "todo not found"})

        logger.info("todo_confirm.applied", todo_id=todo_id, outcome=outcome)
        if ptype == "view_submission":
            return JSONResponse(content={"response_action": "clear"})
        return Response(status_code=200)

    return router


def register_todo_confirm(app: FastAPI, signing_secret: str) -> None:
    """Mount the to-do confirm interactivity webhook onto ``app``.

    No-op when ``signing_secret`` is falsy — without a way to verify Slack's
    signature the endpoint stays unmounted (trust boundary: never expose an
    unverifiable handler).
    """
    if not signing_secret:
        logger.info("todo_confirm.disabled", reason="no_signing_secret")
        return
    app.include_router(_build_router(signing_secret))
    logger.info("todo_confirm.mounted", path=TODO_INTERACTIVITY_PATH)


__all__ = [
    "TODO_INTERACTIVITY_PATH",
    "register_todo_confirm",
]
