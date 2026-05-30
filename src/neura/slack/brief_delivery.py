"""Generic Slack Block Kit delivery for Automation briefs (projects 014/016).

A thin, **brief-agnostic** renderer over :func:`neura.slack.markdown.md_to_slack`:
it folds any :class:`~neura.automations.types.Brief` into Markdown (via the
shared :func:`neura.automations.brief_markdown.render_brief_markdown`), runs
that through ``md_to_slack``, and emits Slack ``section`` blocks — then DMs the
result to an owner. This is the deliberate step toward project 014's deferred
*generic Slack delivery* (spec ``docs/projects/016-neura-todo-layer/spec.md``
§"Backend — Slack delivery"): the ``TodoDailyBrief`` kind calls this renderer
rather than carrying a one-off Slack renderer of its own.

The to-do-specific bit — per-item **Done / Snooze / Open** buttons — is injected
through the optional ``item_actions`` hook, so the renderer itself stays
kind-agnostic. The hook is handed each block + item and returns a Block Kit
``actions`` block (or ``None``); the to-do kind supplies one that builds the
buttons from :mod:`neura.slack.todo_brief`.

Owner-scoping note: this module only *delivers* a brief that was already built
by the owner-scoped kind; it never reads to-do storage. The DB owner gate lives
in the kind (read) and the interactivity handler (write).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import structlog

from neura.automations.brief_markdown import block_items, read_field
from neura.automations.types import Brief
from neura.slack.markdown import md_to_slack

logger = structlog.get_logger(__name__)

# Slack hard-caps a single ``section`` text at 3000 chars and a message at 50
# blocks. We render one section per block headline + one per item so a brief
# can interleave action buttons; the cap keeps a runaway backlog from
# overflowing the 50-block ceiling (the kind already caps items per list).
_MAX_BLOCKS = 50
_SECTION_CHAR_LIMIT = 2900

# Type of the optional per-item action hook: (block, item) -> actions block | None.
ItemActions = Callable[[Any, Any], dict | None]


def render_brief_blocks(
    brief: Brief,
    *,
    item_actions: ItemActions | None = None,
) -> list[dict]:
    """Render a :class:`Brief` to a list of Slack Block Kit blocks.

    Each block's headline (when present) becomes a ``section`` (mrkdwn, via
    ``md_to_slack``); each item becomes its own ``section`` so an optional
    ``actions`` block from ``item_actions`` can sit directly beneath it. The
    output is capped at :data:`_MAX_BLOCKS` Slack blocks; a brief that would
    overflow is truncated with a trailing context note rather than rejected by
    Slack.
    """
    blocks: list[dict] = []
    for block in brief.blocks:
        _render_block_into(blocks, block, item_actions=item_actions)
        if len(blocks) >= _MAX_BLOCKS:
            break

    # Slack rejects a message whose blocks repeat a ``block_id``. The same
    # to-do legitimately appears under more than one list (e.g. an overdue item
    # is also in the open list), so its per-item ``actions`` block would
    # otherwise collide. Stamp a positional, unique ``block_id`` on every
    # emitted ``actions`` block here — the generic renderer owns the invariant
    # so no per-kind hook has to. (The interactivity handler dispatches on
    # ``action_id`` + button ``value``, never on ``block_id``, so rewriting it
    # is safe.)
    for index, blk in enumerate(blocks):
        if blk.get("type") == "actions":
            base = blk.get("block_id") or "actions"
            blk["block_id"] = f"{base}#{index}"

    if len(blocks) >= _MAX_BLOCKS:
        # Reserve the last slot for an honest "truncated" note.
        blocks = blocks[: _MAX_BLOCKS - 1]
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": "_Brief truncated — open Neura for the full list._"}
                ],
            }
        )
    return blocks


def _render_block_into(
    blocks: list[dict],
    block: Any,
    *,
    item_actions: ItemActions | None,
) -> None:
    """Append the Slack blocks for one brief block to ``blocks`` in place."""
    headline = _first_headline(block)
    if headline:
        blocks.append(_section(md_to_slack(f"*{headline}*")))

    for item in block_items(block):
        title = _item_title(item)
        if not title:
            continue
        blocks.append(_section(md_to_slack(_item_line(item, title))))
        if item_actions is not None:
            actions = item_actions(block, item)
            if actions is not None:
                blocks.append(actions)
        if len(blocks) >= _MAX_BLOCKS:
            return


def _item_line(item: Any, title: str) -> str:
    """One-line Markdown for an item, mirroring the chat brief's bullet."""
    ordinal = read_field(item, "ordinal")
    prefix = f"*#{ordinal}* " if isinstance(ordinal, int) else ""
    return f"{prefix}{title}"


def _first_headline(block: Any) -> str:
    for field in ("headline", "title", "summary"):
        value = read_field(block, field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _item_title(item: Any) -> str:
    for field in ("title", "headline", "name", "text"):
        value = read_field(item, field)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    return ""


def _section(text: str) -> dict:
    """A Slack ``section`` block, defensively truncated to Slack's limit."""
    if len(text) > _SECTION_CHAR_LIMIT:
        text = text[: _SECTION_CHAR_LIMIT - 1] + "…"
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


async def deliver_brief_dm(
    *,
    slack_client: Any,
    owner_slack_user_id: str,
    brief: Brief,
    fallback_text: str,
    item_actions: ItemActions | None = None,
) -> dict[str, Any] | None:
    """DM a rendered brief to the owner's Slack user.

    Opens (or reuses) a DM channel for ``owner_slack_user_id`` and posts the
    Block Kit brief. ``fallback_text`` is the notification/preview text Slack
    shows where blocks can't render. Returns the Slack API response, or
    ``None`` when the DM channel can't be opened (logged, not raised — a
    delivery failure must not crash the automation run).
    """
    channel = await slack_client.open_dm(owner_slack_user_id)
    if not channel:
        logger.warning("brief_delivery.dm_open_failed", slack_user_id=owner_slack_user_id)
        return None

    blocks = render_brief_blocks(brief, item_actions=item_actions)
    try:
        return await slack_client.post_blocks(
            channel=channel,
            text=fallback_text,
            blocks=blocks,
        )
    except Exception:  # noqa: BLE001 — a Slack delivery failure is non-fatal
        logger.warning(
            "brief_delivery.post_failed",
            slack_user_id=owner_slack_user_id,
            exc_info=True,
        )
        return None


__all__ = [
    "ItemActions",
    "deliver_brief_dm",
    "render_brief_blocks",
]
