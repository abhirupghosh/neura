"""Block Kit action vocabulary for the to-do daily-brief Slack DM (project 016).

Spec ``docs/projects/016-neura-todo-layer/spec.md`` §"Backend — Slack delivery":
the ``TodoDailyBrief`` automation, after rendering its brief, DMs the owner a
Slack message where each open commitment carries three buttons — **Done**
(complete), **Snooze** (defer), and **Open in Neura** (deep-link). Done/Snooze
POST a Slack interactivity callback to the same signed ``/slack/interactivity``
endpoint the confirm loop uses (reuse, not a new surface); the server half in
:mod:`neura.server.todo_confirm` verifies + dispatches them to the owner-scoped
:class:`~neura.db.repositories.todo_repo.TodoRepository`. **Open in Neura** is a
plain URL button — no callback, no server round-trip.

This module is the *render + parse* half (no I/O): it owns the canonical
``action_id`` / ``value`` vocabulary so the brief renderer and the webhook
handler can never drift on the wire contract. The ``todo_id`` rides in each
button's ``value`` — the only owner-controllable field Slack echoes back
verbatim on ``block_actions`` — exactly as the confirm loop does.

Action ids are namespaced ``todo_brief_*`` so they never collide with the
confirm loop's ``todo_confirm_*`` ids on the shared endpoint.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

# Canonical action vocabulary for the brief surface. The handler dispatches on
# these exact strings; keeping them at the single render site makes the wire
# contract one edit. Namespaced ``todo_brief_*`` to stay disjoint from the
# confirm loop's ``todo_confirm_*`` ids on the shared interactivity endpoint.
ACTION_DONE = "todo_brief_done"
ACTION_SNOOZE = "todo_brief_snooze"
# "Open in Neura" is a URL button (no callback) — declared for symmetry/tests.
ACTION_OPEN = "todo_brief_open"

# Every callback-bearing action_id this surface owns. The handler uses this set
# to decide whether an inbound callback is a brief callback at all. ``OPEN`` is
# intentionally excluded: a URL button never POSTs back.
TODO_BRIEF_ACTION_IDS = frozenset({ACTION_DONE, ACTION_SNOOZE})

# Default snooze horizon (hours) for the button-only v1. The brief's Snooze
# button is a one-tap "not today" — natural-language "snooze to Friday" stays
# in-app for v1 (spec: Slack is read + buttons; full reply-to-act is in-app).
DEFAULT_SNOOZE_HOURS = 24


def build_todo_action_elements(*, todo_id: str, open_url: str | None = None) -> list[dict]:
    """Build the Done / Snooze / Open button row for one brief item.

    ``todo_id`` is embedded in each callback button's ``value`` so the handler
    resolves the row without trusting any other (model- or user-supplied)
    field. ``open_url``, when provided, becomes a URL button that deep-links
    into Neura; omitted when no app origin is configured (the brief still ships
    with Done/Snooze rather than rendering a dead link).
    """
    elements: list[dict] = [
        {
            "type": "button",
            "action_id": ACTION_DONE,
            "style": "primary",
            "text": {"type": "plain_text", "text": "Done"},
            "value": todo_id,
        },
        {
            "type": "button",
            "action_id": ACTION_SNOOZE,
            "text": {"type": "plain_text", "text": "Snooze"},
            "value": todo_id,
        },
    ]
    if open_url:
        elements.append(
            {
                "type": "button",
                "action_id": ACTION_OPEN,
                "text": {"type": "plain_text", "text": "Open in Neura"},
                "url": open_url,
                # A URL button still echoes a ``value`` on click; carry the id
                # for symmetry, but the handler never dispatches on OPEN.
                "value": todo_id,
            }
        )
    return elements


def make_item_actions(*, base_url: str | None = None) -> Any:
    """Build the ``item_actions`` hook for :func:`render_brief_blocks`.

    The returned ``(block, item) -> actions block | None`` callable reads the
    ``todo_id`` off each brief item and emits the Done / Snooze / Open button
    row for it. Items without a ``todo_id`` (a malformed or non-to-do block)
    yield ``None`` so the renderer simply omits buttons for them — never a
    button that can't be dispatched. ``base_url`` (the Neura app origin) drives
    the optional "Open in Neura" URL button; when unset, only Done/Snooze ship.
    """

    def _hook(_block: Any, item: Any) -> dict | None:
        todo_id = _read(item, "todo_id")
        if not isinstance(todo_id, str) or not todo_id:
            return None
        open_url = build_open_url(base_url=base_url or "", todo_id=todo_id)
        return {
            "type": "actions",
            "block_id": f"todo_brief:{todo_id}",
            "elements": build_todo_action_elements(todo_id=todo_id, open_url=open_url),
        }

    return _hook


def _read(obj: Any, field: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(field)
    return getattr(obj, field, None)


def build_open_url(*, base_url: str, todo_id: str) -> str | None:
    """Build the deep-link URL for the "Open in Neura" button.

    Returns ``None`` when no app origin is configured so the renderer drops the
    button rather than emit a relative/broken link. The ``todo_id`` is
    URL-encoded defensively even though it is a server-minted UUID.
    """
    origin = (base_url or "").strip().rstrip("/")
    if not origin:
        return None
    return f"{origin}/todos/{quote(todo_id, safe='')}"


__all__ = [
    "ACTION_DONE",
    "ACTION_OPEN",
    "ACTION_SNOOZE",
    "DEFAULT_SNOOZE_HOURS",
    "TODO_BRIEF_ACTION_IDS",
    "build_open_url",
    "build_todo_action_elements",
    "make_item_actions",
]
