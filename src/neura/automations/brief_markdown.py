"""Brief-agnostic Markdown renderer for Automation briefs (projects 014/016).

A :class:`~neura.automations.types.Brief` is a typed list of
:class:`~neura.automations.base.BriefBlock` instances whose concrete shapes are
declared per-kind. The in-app surface (run-is-a-chat, ADR-0019) and the Slack
DM surface both need to turn that structured payload into human-readable text;
the Slack path additionally runs the result through
:func:`neura.slack.markdown.md_to_slack` and wraps it in Block Kit.

This module is the **shared, kind-agnostic** half: it folds an arbitrary brief
into standard Markdown by walking each block's well-known optional fields
(``headline`` / ``items`` / ``title`` …) without importing any specific kind.
It is the deliberate step toward project 014's deferred *generic Slack
delivery* — a brief-agnostic renderer the kind calls rather than a one-off per
kind (spec ``docs/projects/016-neura-todo-layer/spec.md`` §"Backend — Slack
delivery").

No I/O, no Slack import: this is a pure transform so it is trivially testable
and reusable from both the chat renderer and the Slack delivery path.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from neura.automations.types import Brief

# Block field names this renderer understands. Anything outside this set is
# ignored (a kind can carry extra structured fields the frontend reads without
# bloating the text render). Kept explicit so the markdown contract is legible.
_HEADLINE_FIELDS = ("headline", "title", "summary")
_ITEM_LIST_FIELDS = ("items",)
# Per-item fields, in render order.
_ITEM_TITLE_FIELDS = ("title", "headline", "name", "text")


def render_brief_markdown(brief: Brief) -> str:
    """Fold a :class:`Brief` into standard Markdown.

    Each block becomes a section: a leading ``###`` headline (when the block
    exposes one of :data:`_HEADLINE_FIELDS`) followed by a bullet per item in
    an ``items`` list (when present). Empty item lists render the headline
    only; a block with neither a headline nor items is skipped so a brief never
    emits a blank section. The output is plain Markdown — the Slack path passes
    it through ``md_to_slack`` downstream; the in-app path renders it directly.
    """
    sections: list[str] = []
    for block in brief.blocks:
        rendered = _render_block(block)
        if rendered:
            sections.append(rendered)
    return "\n\n".join(sections)


def _render_block(block: Any) -> str:
    """Render one block to a Markdown section (``""`` when nothing to show)."""
    headline = _first_str(block, _HEADLINE_FIELDS)
    items = block_items(block)

    lines: list[str] = []
    if headline:
        lines.append(f"### {headline}")
    for item in items:
        bullet = _render_item(item)
        if bullet:
            lines.append(f"- {bullet}")
    return "\n".join(lines)


def _render_item(item: Any) -> str:
    """Render a single list item to a one-line Markdown bullet body."""
    title = _first_str(item, _ITEM_TITLE_FIELDS)
    if not title:
        return ""
    ordinal = read_field(item, "ordinal")
    due = read_field(item, "due_at")
    prefix = f"*#{ordinal}* " if isinstance(ordinal, int) else ""
    suffix = ""
    if isinstance(due, datetime):
        # ``YYYY-MM-DD`` is the stable, locale-free date form; the brief never
        # promises a time-of-day, so we render the date only.
        suffix = f" _(due {due.date().isoformat()})_"
    return f"{prefix}{_escape_md(title)}{suffix}"


def block_items(block: Any) -> list[Any]:
    """Return a block's ``items`` list (``[]`` when it has none)."""
    for field in _ITEM_LIST_FIELDS:
        value = read_field(block, field)
        if isinstance(value, list):
            return value
    return []


def _first_str(obj: Any, fields: tuple[str, ...]) -> str:
    """Return the first non-empty string value among ``fields`` on ``obj``."""
    for field in fields:
        value = read_field(obj, field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def read_field(obj: Any, field: str) -> Any:
    """Read ``field`` off a Pydantic model OR a plain dict, uniformly."""
    if isinstance(obj, dict):
        return obj.get(field)
    return getattr(obj, field, None)


def _escape_md(text: str) -> str:
    """Neutralize the leading Markdown control chars that would mis-render.

    Only the characters that start a *line-level* construct matter for a
    one-line bullet body; we collapse newlines so a multi-line title cannot
    smuggle extra bullets/sections into the brief.
    """
    return " ".join(text.split())


__all__ = ["block_items", "read_field", "render_brief_markdown"]
