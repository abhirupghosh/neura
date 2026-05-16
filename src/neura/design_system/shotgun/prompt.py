"""Prompt builder for the shotgun engine.

Two pure entry points:

- :func:`build_prompt_context` snapshots the design context for one block
  (the block's prose, its composed sub-blocks, the active token palette,
  and the parent block when one exists) into a JSON-serialisable dict.
  The dict is persisted on ``prototype_runs.prompt_context`` so a run can
  be replayed against a different model.

- :func:`render_prompt` deterministically renders one variant's prompt
  string keyed on ``variant_seed``. Five variant directives cycle through
  the seed space so a 5-image run produces five visually distinct
  framings of the same block.

Keep the rendered prompt comfortably below 3000 characters so the model
context isn't blown out by an over-eager token dump.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg

from neura.design_system.models import BlockKind

# Variant directives cycle through these five shapes. They map to
# `variant_seed % 5`, so a run with N=5 produces one of each. The list
# order is the canonical one — re-ordering it would change every
# previously-rendered variant's interpretation, so freeze it once.
_VARIANT_DIRECTIVES: tuple[str, ...] = (
    "emphasise a compact layout with tight vertical rhythm",
    "go high-contrast and graphical, with bold framing of the primary element",
    "render maximalist — rich texture, layered surfaces, generous spacing",
    "render minimalist — generous whitespace, single accent color, restrained typography",
    "use an asymmetric composition with off-center primary affordance",
)

_PROMPT_TAIL = "Render as a clean UI mockup, no annotations, no captions."

# Truncate long prose snapshots to keep the rendered prompt bounded.
# These caps land us well under the ~3000 character target even with a
# fully-populated context.
_PROSE_CAP = 480
_SUB_SUMMARY_CAP = 120
_TOKEN_VALUES_PER_FAMILY = 6


def variant_directive_for(seed: int) -> str:
    """Public helper: which directive index ``seed`` maps onto.

    Exposed so tests can assert the cycling behaviour without
    re-implementing the modulo math.
    """
    return _VARIANT_DIRECTIVES[seed % len(_VARIANT_DIRECTIVES)]


async def build_prompt_context(
    *,
    target_kind: BlockKind,
    target_id: UUID,
    pool: asyncpg.Pool,
) -> dict[str, Any]:
    """Snapshot the design context the engine will prompt against.

    Returns a dict with the four keys: ``block`` (the block row's prose
    + identity), ``sub_components`` (composition resolution for
    section/screen), ``parent_block`` (when the kind has one), and
    ``tokens`` (the approved token palette grouped by family).

    Designed to be called inside the engine's run-start step before the
    background task is scheduled — the persisted snapshot then drives
    rendering even if the underlying rows mutate during the run.
    """
    async with pool.acquire() as conn:
        block = await _fetch_block(conn, kind=target_kind, target_id=target_id)
        if block is None:
            return {
                "block": None,
                "sub_components": [],
                "parent_block": None,
                "tokens": {},
            }
        sub_components = await _fetch_sub_components(conn, kind=target_kind, target_id=target_id)
        parent_block = await _fetch_parent_block(conn, kind=target_kind, block=block)
        tokens = await _fetch_token_palette(conn)
    return {
        "block": block,
        "sub_components": sub_components,
        "parent_block": parent_block,
        "tokens": tokens,
    }


async def _fetch_block(
    conn: asyncpg.Connection, *, kind: str, target_id: UUID
) -> dict[str, Any] | None:
    """Pull the per-kind identity + prose fields for the target block."""
    # Flows don't carry the four prose fields; the SELECT widens to
    # NULL columns for parity so the caller can read a stable shape.
    if kind == "flow":
        sql = (
            "SELECT slug, name, 'flow' AS kind, status, "
            "NULL::text AS when_used, NULL::text AS how_behaves, "
            "NULL::text AS interactions, NULL::text AS information "
            "FROM flows WHERE id = $1"
        )
    elif kind == "component":
        sql = (
            "SELECT slug, name, 'component' AS kind, status, "
            "when_used, how_behaves, interactions, information "
            "FROM components WHERE id = $1"
        )
    elif kind == "section":
        sql = (
            "SELECT slug, name, 'section' AS kind, status, "
            "when_used, how_behaves, interactions, information "
            "FROM sections WHERE id = $1"
        )
    elif kind == "screen":
        sql = (
            "SELECT slug, name, 'screen' AS kind, status, "
            "when_used, how_behaves, interactions, information "
            "FROM screens WHERE id = $1"
        )
    elif kind == "page":
        sql = (
            "SELECT slug, name, 'page' AS kind, status, "
            "when_used, how_behaves, interactions, information "
            "FROM pages WHERE id = $1"
        )
    else:
        return None
    row = await conn.fetchrow(sql, target_id)
    return dict(row) if row else None


async def _fetch_sub_components(
    conn: asyncpg.Connection, *, kind: str, target_id: UUID
) -> list[dict[str, Any]]:
    """Resolve composition one level deep so the model knows the parts.

    Sections list their components; screens list their sections;
    everything else returns ``[]``. We don't recurse — one hop is
    enough for the model to place primitives correctly.
    """
    if kind == "section":
        rows = await conn.fetch(
            "SELECT c.slug, c.name, c.when_used "
            "FROM section_components sc "
            "JOIN components c ON c.id = sc.component_id "
            "WHERE sc.section_id = $1 "
            "ORDER BY sc.position ASC",
            target_id,
        )
    elif kind == "screen":
        rows = await conn.fetch(
            "SELECT s.slug, s.name, s.when_used "
            "FROM screen_sections ss "
            "JOIN sections s ON s.id = ss.section_id "
            "WHERE ss.screen_id = $1 "
            "ORDER BY ss.position ASC",
            target_id,
        )
    else:
        rows = []
    return [dict(r) for r in rows]


async def _fetch_parent_block(
    conn: asyncpg.Connection, *, kind: str, block: dict[str, Any]
) -> dict[str, Any] | None:
    """Resolve the immediate parent block, when one exists for this kind."""
    if kind == "screen":
        page_id = await conn.fetchval(
            "SELECT page_id FROM screens WHERE slug = $1", block.get("slug")
        )
        if page_id is None:
            return None
        row = await conn.fetchrow(
            "SELECT slug, name, 'page' AS kind, when_used FROM pages WHERE id = $1",
            page_id,
        )
        return dict(row) if row else None
    return None


async def _fetch_token_palette(conn: asyncpg.Connection) -> dict[str, list[dict[str, Any]]]:
    """Group approved tokens by family.

    Tokens are append-only (no ``status`` column), so the palette here
    is always "everything seeded". We trim each family to the first
    handful so a large palette doesn't blow out the prompt.
    """
    rows = await conn.fetch(
        "SELECT family::text AS family, name, value "
        "FROM design_tokens "
        "ORDER BY family ASC, name ASC"
    )
    palette: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        family = row["family"]
        bucket = palette.setdefault(family, [])
        if len(bucket) >= _TOKEN_VALUES_PER_FAMILY:
            continue
        bucket.append({"name": row["name"], "value": row["value"]})
    return palette


def render_prompt(
    *,
    context: dict[str, Any],
    focus_prompt: str | None,
    variant_seed: int,
) -> str:
    """Render one variant prompt from the snapshot context.

    The output is deterministic for a given (context, focus_prompt,
    variant_seed) triple. Length stays under ~3000 chars by capping
    prose and tokens (see ``_PROSE_CAP`` and
    ``_TOKEN_VALUES_PER_FAMILY``).
    """
    lines: list[str] = []

    block = context.get("block") or {}
    kind = block.get("kind") or "block"
    name = block.get("name") or "(unnamed)"
    slug = block.get("slug") or "(no-slug)"
    lines.append(
        f"Design a {kind} UI mockup named '{name}' (slug={slug}). "
        "It belongs to the Neura design system."
    )

    for field, label in (
        ("when_used", "When used"),
        ("how_behaves", "Behavior"),
        ("interactions", "Interactions"),
        ("information", "Information"),
    ):
        text = block.get(field)
        if text:
            lines.append(f"{label}: {_clip(text, _PROSE_CAP)}")

    parent = context.get("parent_block") or {}
    if parent:
        parent_summary = _clip(parent.get("when_used") or "", _SUB_SUMMARY_CAP)
        if parent_summary:
            lines.append(
                f"Lives inside {parent.get('kind', 'parent')} "
                f"'{parent.get('name', '?')}' ({parent_summary})."
            )

    subs = context.get("sub_components") or []
    if subs:
        rendered_subs = []
        for sub in subs:
            sub_summary = _clip(sub.get("when_used") or "", _SUB_SUMMARY_CAP)
            rendered_subs.append(
                f"  - {sub.get('name', '?')} ({sub.get('slug', '?')}): {sub_summary}"
            )
        lines.append("Composed of:\n" + "\n".join(rendered_subs))

    tokens = context.get("tokens") or {}
    if tokens:
        token_lines: list[str] = []
        # Emphasise the three families most useful for an image render.
        for family in ("color", "typography", "spacing"):
            entries = tokens.get(family) or []
            if not entries:
                continue
            preview = ", ".join(_token_preview(e) for e in entries)
            token_lines.append(f"  - {family}: {preview}")
        if token_lines:
            lines.append("Design tokens to honour:\n" + "\n".join(token_lines))

    if focus_prompt:
        lines.append(f"Designer focus: {_clip(focus_prompt, _PROSE_CAP)}")

    directive = variant_directive_for(variant_seed)
    lines.append(f"Variant direction (seed {variant_seed}): {directive}.")

    lines.append(_PROMPT_TAIL)
    return "\n\n".join(lines)


def _clip(text: str, max_len: int) -> str:
    """Trim ``text`` to ``max_len`` chars, adding an ellipsis when clipped."""
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def _token_preview(entry: dict[str, Any]) -> str:
    """Format a token row as ``name=<short value>`` for the prompt."""
    name = entry.get("name") or "?"
    value = entry.get("value")
    # Token values are jsonb dicts; show the primary key when present.
    if isinstance(value, dict):
        primary = value.get("value") or value.get("hex") or value.get("rgba") or value
        return f"{name}={primary}"
    return f"{name}={value}"
