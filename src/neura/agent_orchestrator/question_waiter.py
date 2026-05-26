"""In-process registry of ``asyncio.Event`` waiters keyed by ``question_id``.

Bridges :func:`ask_user_question` (which awaits an event) and
:mod:`neura.server.slack_interactivity` (which resolves the event when
the human submits the modal/button). Single-process — when the API
process restarts, in-flight waiters die; the bounded-wait
:func:`wait_for_answer` fallback recovers by polling the DB row's
``answered_at`` column.

The registry stores both the event AND the resolved answer payload so
``wait_for_answer`` can pick up the answer even if it raced past the
event signal. Resolution is idempotent — a second :func:`resolve` call
on the same id replaces the cached payload but only re-fires already-set
events (no-op).
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


_waiters: dict[str, asyncio.Event] = {}
_answers: dict[str, dict[str, Any]] = {}


def register_waiter(question_id: str) -> asyncio.Event:
    """Return the :class:`asyncio.Event` associated with ``question_id``.

    Creates a fresh event on first call; returns the same event on
    subsequent calls so multiple concurrent waiters (e.g. an
    ``ask_user_question`` blocker and a ``wait_for_answer`` poller)
    share one signal.
    """
    event = _waiters.get(question_id)
    if event is None:
        event = asyncio.Event()
        _waiters[question_id] = event
    return event


def resolve(question_id: str, answer_payload: dict[str, Any]) -> None:
    """Fire any registered event and stash the answer payload.

    Idempotent — subsequent calls overwrite the cached payload but only
    re-set the already-set event. If no waiter exists yet, the answer is
    stashed and the next :func:`register_waiter` + :func:`get_pending_answer`
    pair picks it up.
    """
    _answers[question_id] = dict(answer_payload)
    event = _waiters.get(question_id)
    if event is not None:
        event.set()
    logger.info(
        "question_waiter.resolved",
        question_id=question_id,
        had_waiter=event is not None,
    )


def get_pending_answer(question_id: str) -> dict[str, Any] | None:
    """Read the resolved payload for ``question_id`` without consuming it."""
    payload = _answers.get(question_id)
    return dict(payload) if payload is not None else None


def discard(question_id: str) -> None:
    """Drop the in-memory state for ``question_id``.

    Called by the long-blocking tool after it returns its answer so the
    process doesn't accrete event/payload entries for every resolved
    question. Idempotent.
    """
    _waiters.pop(question_id, None)
    _answers.pop(question_id, None)


def _reset_for_tests() -> None:
    """Wipe all registry state — TEST USE ONLY."""
    _waiters.clear()
    _answers.clear()


__all__ = [
    "discard",
    "get_pending_answer",
    "register_waiter",
    "resolve",
]
