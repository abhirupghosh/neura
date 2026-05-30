"""Block Kit renderer + action vocabulary for the to-do confirm loop (project 016).

Spec §Capture flow step 6 (confirm-everything): once capture lands a
``todos(status=suggested)`` row, Neura DMs the owner a Block Kit prompt with
three buttons — **Add** (confirm → ``active``), **Edit due** (set a due date),
and **Dismiss** (drop). Clicking a button POSTs an interactivity callback that
:mod:`neura.server.todo_confirm` verifies + dispatches.

This module is the *render + parse* half (no I/O): it builds the prompt blocks
and owns the canonical ``action_id`` / ``value`` vocabulary so the renderer and
the webhook handler can never drift on the wire contract. The ``todo_id`` rides
in each button's ``value`` (a button ``value`` is the only owner-controllable
field Slack echoes back verbatim on ``block_actions``).

The "Edit due" button opens a date-picker modal whose ``private_metadata``
carries the ``todo_id`` + the action tag, so the modal submission round-trips
the same identifiers the buttons do.
"""

from __future__ import annotations

import json
from typing import Any

# Canonical action vocabulary. The handler dispatches on these exact strings;
# keeping them here (the single render site) makes the wire contract one edit.
ACTION_CONFIRM = "todo_confirm_add"
ACTION_EDIT_DUE = "todo_confirm_edit_due"
ACTION_DISMISS = "todo_confirm_dismiss"

# Modal callback_id for the "Edit due" date-picker submission.
EDIT_DUE_CALLBACK_ID = "todo_confirm_edit_due_modal"

# All action_ids this surface owns — the handler uses this set to decide
# whether an inbound callback is a to-do confirm callback at all (vs some
# other interactive surface sharing the endpoint).
TODO_CONFIRM_ACTION_IDS = frozenset({ACTION_CONFIRM, ACTION_EDIT_DUE, ACTION_DISMISS})


def build_confirm_blocks(*, todo_id: str, title: str, due_hint: str | None = None) -> list[dict]:
    """Build the confirm-everything Block Kit prompt for one suggested to-do.

    ``todo_id`` is embedded in every button ``value`` so the callback handler
    can resolve the row without trusting any other (model- or user-supplied)
    field. ``title`` is the suggested to-do's title; ``due_hint`` (when the
    extractor inferred one) is surfaced as context so the owner can sanity-check
    before confirming.
    """
    context_text = f"Suggested to-do · {due_hint}" if due_hint else "Suggested to-do"
    return [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*{_escape(title)}*"},
        },
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": _escape(context_text)}],
        },
        {
            "type": "actions",
            "block_id": f"todo_confirm:{todo_id}",
            "elements": [
                {
                    "type": "button",
                    "action_id": ACTION_CONFIRM,
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "Add"},
                    "value": todo_id,
                },
                {
                    "type": "button",
                    "action_id": ACTION_EDIT_DUE,
                    "text": {"type": "plain_text", "text": "Edit due"},
                    "value": todo_id,
                },
                {
                    "type": "button",
                    "action_id": ACTION_DISMISS,
                    "style": "danger",
                    "text": {"type": "plain_text", "text": "Dismiss"},
                    "value": todo_id,
                },
            ],
        },
    ]


def build_edit_due_modal(*, todo_id: str, title: str) -> dict[str, Any]:
    """Build the date-picker modal opened by the "Edit due" button.

    ``private_metadata`` carries the ``todo_id`` so the ``view_submission``
    callback resolves the same row the button referenced.
    """
    return {
        "type": "modal",
        "callback_id": EDIT_DUE_CALLBACK_ID,
        "private_metadata": json.dumps({"todo_id": todo_id}),
        "title": {"type": "plain_text", "text": "Set due date"},
        "submit": {"type": "plain_text", "text": "Save"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*{_escape(title)}*"},
            },
            {
                "type": "input",
                "block_id": "due_date",
                "label": {"type": "plain_text", "text": "Due date"},
                "element": {
                    "type": "datepicker",
                    "action_id": "due_date_value",
                },
            },
        ],
    }


def _escape(text: str) -> str:
    """Escape the three characters Slack mrkdwn treats specially."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


__all__ = [
    "ACTION_CONFIRM",
    "ACTION_DISMISS",
    "ACTION_EDIT_DUE",
    "EDIT_DUE_CALLBACK_ID",
    "TODO_CONFIRM_ACTION_IDS",
    "build_confirm_blocks",
    "build_edit_due_modal",
]
