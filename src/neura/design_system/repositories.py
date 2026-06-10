"""Read-only repositories over the design-system Postgres.

Each repo accepts either an :class:`asyncpg.Pool` or an
:class:`asyncpg.Connection`. Queries are **always parameterised** —
never string-concatenated — and only use ``SELECT`` (this module is
backed by the ``design_system_reader`` role, but defence-in-depth lives
in this file too).

Pydantic models are constructed from ``asyncpg.Record`` mappings via
``model_validate``. JSONB columns arrive as Python ``dict`` already
(thanks to asyncpg's codecs once we register them — see
:func:`_register_json_codec`).

Schema reference (May 2026 — the live ``design_system`` Postgres). Update
this block whenever schema migrations land and re-run the integration
suite in ``tests/design_system/test_repositories_schema_parity.py``:

::

    flows:          id, slug, name, description, user_persona, (NO surface — dropped v2.3),
                    success_criteria, design_principles, anti_patterns,
                    use_cases, actions_summary, canonical_prototype_id,
                    embedding, status, version, created_by, created_at,
                    updated_at
                    (NO when_used / how_behaves / interactions /
                     information / feature_area)
    pages:          id, slug, name, description, route_path, purpose,
                    when_used, how_behaves, interactions, information,
                    canonical_prototype_id, embedding, status, version,
                    created_by, created_at, updated_at
                    (NO surface, NO parent_page_id)
    screens:        id, slug, name, description, page_id,
                    position_in_screen, is_default_screen, when_used,
                    how_behaves, interactions, information, purpose,
                    storybook_ref, canonical_prototype_id, embedding,
                    status, version, created_by, created_at, updated_at
                    (column is ``position_in_screen``, not
                     ``screen_position``; NO ``surface``)
    components:     id, slug, name, when_used, how_behaves, interactions,
                    information, storybook_ref, component_path,
                    props_schema, default_props, canonical_prototype_id,
                    category, tags, embedding, status, version,
                    created_by, created_at, updated_at, description
    sections:       id, slug, name, parent_section_id, when_used,
                    how_behaves, interactions, information, shell_area,
                    layout_config, storybook_ref, canonical_prototype_id,
                    embedding, status, version, created_by, created_at,
                    updated_at, description
    design_tokens:  id, family, name, value, description, usage_notes,
                    alias_of, canonical_prototype_id, embedding,
                    created_at, updated_at
                    (NO status, NO version — append-only registry)
    action_sequences:
                    id, slug, name, description, feature_area,
                    starts_on_kind, starts_on_id, ends_on_kind,
                    ends_on_id, when_used, user_goal, preconditions,
                    expected_outcome, emits_signals,
                    canonical_prototype_id, embedding, status, version,
                    created_by, created_at, updated_at
    prototypes:     id, target_kind, target_id, source, image_url,
                    video_url, thumbnail_url, is_live_rendition, prompt,
                    model, parent_id, notes, created_by, created_at,
                    run_id, variant_index
                    (``run_id`` + ``variant_index`` added in migration
                     008 to link shotgun variants back to their run;
                     both nullable for legacy rows)
    block_code:     id, target_kind, target_id, language, source,
                    version, is_current, status, parent_id, created_by,
                    created_at
                    (migration 007 — versioned source-of-truth code for
                     blocks; partial unique index enforces at most one
                     ``is_current`` row per (target, language))
    prototype_runs: id, target_kind, target_id, model, count,
                    focus_prompt, prompt_context, status, parent_run_id,
                    error, created_by, created_at, started_at,
                    completed_at
                    (migration 008 — one row per shotgun batch; ``model``
                     is free-text so we can use ``gpt-image-1`` without
                     widening the ``prototype_model`` enum)
    prototype_feedback:
                    id, prototype_id, user_id, vote, rank, comment,
                    created_at, updated_at
                    (migration 008 — UNIQUE (prototype_id, user_id) for
                     upsert semantics)
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

import asyncpg

from neura.design_system.models import (
    Action,
    ActionSequence,
    BlockCode,
    Component,
    ComponentFull,
    Flow,
    FlowFull,
    Page,
    PageFull,
    Prototype,
    PrototypeFeedback,
    PrototypeRun,
    PrototypeRunWithVariants,
    Screen,
    ScreenFull,
    Section,
    SectionFull,
    SequenceStep,
    Token,
)

# A handle to either a pool (which we acquire from) or a live connection.
ConnLike = asyncpg.Pool | asyncpg.Connection


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


async def _register_json_codec(conn: asyncpg.Connection) -> None:
    """Decode jsonb/json columns into Python dicts/lists transparently.

    asyncpg returns JSONB as ``str`` by default; registering this codec
    saves every call site from doing ``json.loads(...)``.
    """
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )
    await conn.set_type_codec(
        "json",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


async def _acquire(conn_or_pool: ConnLike) -> tuple[asyncpg.Connection, bool]:
    """Yield a connection; return ``(conn, must_release)``."""
    if isinstance(conn_or_pool, asyncpg.Pool):
        conn = await conn_or_pool.acquire()
        # Already-registered codec on this connection is fine; suppress.
        with contextlib.suppress(asyncpg.exceptions.DuplicateObjectError, ValueError):
            await _register_json_codec(conn)
        return conn, True
    return conn_or_pool, False


async def _release(pool_or_conn: ConnLike, conn: asyncpg.Connection, must_release: bool) -> None:
    if must_release and isinstance(pool_or_conn, asyncpg.Pool):
        await pool_or_conn.release(conn)


def _rows_to_models[T](rows: Iterable[asyncpg.Record], model: type[T]) -> list[T]:
    return [model.model_validate(dict(r)) for r in rows]  # type: ignore[attr-defined]


# Accepted shapes for the ``status`` filter on every block repo.
# - ``None``     → no filter (caller wants every row regardless of status).
# - ``str``      → exact match: ``status = $N``.
# - ``list[str]`` → membership: ``status = ANY($N::text[])``.
StatusFilter = str | list[str] | None


def _build_status_clause(status: StatusFilter, params: list[Any]) -> str | None:
    """Build a single WHERE clause for the ``status`` filter, or ``None``.

    Appends the parameter(s) onto ``params`` and returns the SQL fragment.
    Returns ``None`` when no filter should be applied. Centralised so
    every repo widens to ``include_drafts`` the same way.

    The empty-list case is treated as "no filter" deliberately: callers
    composing a filter list shouldn't accidentally hide every row by
    handing in ``[]``. Loud opt-in via ``None`` is the supported way to
    skip the gate.
    """
    if status is None:
        return None
    if isinstance(status, str):
        params.append(status)
        return f"status = ${len(params)}"
    if not status:
        # Empty list → treat as "no filter" rather than "no rows".
        return None
    params.append(list(status))
    # The ``status`` column is an enum (``block_status``). Cast each
    # element of the parameter array to ``block_status`` so the ``ANY``
    # comparison resolves; without the cast Postgres errors with
    # ``operator does not exist: block_status = text``. The cast is safe
    # — invalid values would have failed long before they reached SQL
    # (the model uses a ``Literal`` for status).
    return f"status = ANY(${len(params)}::block_status[])"


# ---------------------------------------------------------------------------
# Block repos
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Inlined ``*_full`` view bodies for ``get_<block>(slug)``.
#
# The matching materialized views (``component_full`` / ``section_full`` /
# ``screen_full`` / ``page_full`` / ``flow_full``) are eventually consistent
# — they only see new rows after ``REFRESH MATERIALIZED VIEW``. To honour
# the documented contract that ``get_<kind>(slug)`` reads fresh state
# (HEALTH_TODO §"Materialized view refresh"), each ``.full(slug)`` method
# below executes the matview body as an ad-hoc query against the base
# tables. ``list_*`` keeps using the matview for paginated reads.
#
# Each constant has a single ``{slug_predicate}`` placeholder so the repo
# can wire ``WHERE <alias>.slug = $1`` at call time.
# ---------------------------------------------------------------------------

_COMPONENT_FULL_SELECT = """
SELECT
  c.id, c.slug, c.name, c.category, c.status, c.version,
  to_jsonb(c.*) AS component,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'component' AND bs.owner_id = c.id) AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'component' AND pt.target_id = c.id) AS prototypes,
  (SELECT jsonb_agg(to_jsonb(ac.*)) FROM actions ac
     WHERE ac.owner_kind = 'component' AND ac.owner_id = c.id) AS actions,
  (SELECT jsonb_agg(jsonb_build_object('binding', to_jsonb(ba.*), 'animation', to_jsonb(an.*)))
     FROM block_animations ba JOIN animations an ON an.id = ba.animation_id
     WHERE ba.owner_kind = 'component' AND ba.owner_id = c.id) AS animations,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'component' AND r.target_id = c.id) AS revisions
FROM components c
WHERE c.slug = $1
LIMIT 1
"""

_SECTION_FULL_SELECT = """
SELECT
  s.id, s.slug, s.name, s.shell_area, s.status, s.version,
  to_jsonb(s.*) AS section,
  COALESCE((SELECT jsonb_agg(jsonb_build_object(
            'id',             sc.id,
            'position',       sc.position,
            'slot_name',      sc.slot_name,
            'props_override', sc.props_override,
            'agent_notes',    sc.agent_notes,
            'component',      to_jsonb(c.*))
          ORDER BY sc.position)
     FROM section_components sc JOIN components c ON c.id = sc.component_id
     WHERE sc.section_id = s.id), '[]'::jsonb) AS components,
  -- Recursive sub-section tree. Each entry in nested_sections is itself a
  -- full section payload (components + recursive nested_sections), so the
  -- renderer can walk arbitrarily deep without re-querying. Mirrors
  -- section_full matview body (see migration 011). Field name matches the
  -- legacy matview body so existing consumers keep working.
  COALESCE((SELECT jsonb_agg(section_tree_jsonb(child.id) ORDER BY child.position)
     FROM sections child
     WHERE child.parent_section_id = s.id), '[]'::jsonb) AS nested_sections,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'section' AND bs.owner_id = s.id) AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'section' AND pt.target_id = s.id) AS prototypes,
  (SELECT jsonb_agg(to_jsonb(ac.*)) FROM actions ac
     WHERE ac.owner_kind = 'section' AND ac.owner_id = s.id) AS actions,
  (SELECT jsonb_agg(jsonb_build_object('binding', to_jsonb(ba.*), 'animation', to_jsonb(an.*)))
     FROM block_animations ba JOIN animations an ON an.id = ba.animation_id
     WHERE ba.owner_kind = 'section' AND ba.owner_id = s.id) AS animations,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'section' AND r.target_id = s.id) AS revisions
FROM sections s
WHERE s.slug = $1
LIMIT 1
"""

_SCREEN_FULL_SELECT = """
SELECT
  sc.id, sc.slug, sc.name, sc.page_id, sc.position_in_screen, sc.is_default_screen,
  sc.status, sc.version,
  to_jsonb(sc.*) AS screen,
  (SELECT jsonb_agg(jsonb_build_object(
            'id',              ss.id,
            'position',        ss.position,
            'shell_area',      ss.shell_area,
            'slot_name',       ss.slot_name,
            'config_override', ss.config_override,
            'props_override',  ss.props_override,
            'section',         to_jsonb(sec.*))
          ORDER BY ss.position)
     FROM screen_sections ss JOIN sections sec ON sec.id = ss.section_id
     WHERE ss.screen_id = sc.id) AS sections,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'screen' AND bs.owner_id = sc.id) AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'screen' AND pt.target_id = sc.id) AS prototypes,
  (SELECT jsonb_agg(to_jsonb(ac.*)) FROM actions ac
     WHERE ac.owner_kind = 'screen' AND ac.owner_id = sc.id) AS actions,
  (SELECT jsonb_agg(jsonb_build_object('binding', to_jsonb(ba.*), 'animation', to_jsonb(an.*)))
     FROM block_animations ba JOIN animations an ON an.id = ba.animation_id
     WHERE ba.owner_kind = 'screen' AND ba.owner_id = sc.id) AS animations,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'screen' AND r.target_id = sc.id) AS revisions
FROM screens sc
WHERE sc.slug = $1
LIMIT 1
"""

_PAGE_FULL_SELECT = """
SELECT
  p.id, p.slug, p.name, p.route_path, p.purpose,
  to_jsonb(p.*) AS page,
  (SELECT jsonb_agg(
            jsonb_build_object(
              'screen',             to_jsonb(s.*),
              'position_in_screen', s.position_in_screen,
              'is_default_screen',  s.is_default_screen,
              'sections', (
                SELECT jsonb_agg(
                         jsonb_build_object('section', to_jsonb(sec.*), 'position', ss.position)
                         ORDER BY ss.position)
                FROM screen_sections ss JOIN sections sec ON sec.id = ss.section_id
                WHERE ss.screen_id = s.id),
              'states', (
                SELECT jsonb_agg(to_jsonb(bs.*))
                FROM block_states bs
                WHERE bs.owner_kind = 'screen' AND bs.owner_id = s.id))
            ORDER BY s.is_default_screen DESC, s.position_in_screen)
     FROM screens s WHERE s.page_id = p.id) AS screens,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'page' AND bs.owner_id = p.id) AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'page' AND pt.target_id = p.id) AS prototypes,
  (SELECT jsonb_agg(to_jsonb(ac.*)) FROM actions ac
     WHERE ac.owner_kind = 'page' AND ac.owner_id = p.id) AS actions,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'page' AND r.target_id = p.id) AS revisions
FROM pages p
WHERE p.slug = $1
LIMIT 1
"""

_FLOW_FULL_SELECT = """
SELECT
  f.id, f.slug, f.name, f.user_persona,
  to_jsonb(f.*) AS flow,
  (SELECT jsonb_agg(jsonb_build_object(
            'id',        fp.id,
            'position',  fp.position,
            'is_entry',  fp.is_entry,
            'is_exit',   fp.is_exit,
            'page',      to_jsonb(p.*))
          ORDER BY fp.position)
     FROM flow_pages fp JOIN pages p ON p.id = fp.page_id
     WHERE fp.flow_id = f.id) AS pages,
  (SELECT jsonb_agg(jsonb_build_object(
            'id',           ff.id,
            'branch_label', ff.branch_label,
            'position',     ff.position,
            'child',        to_jsonb(c.*))
          ORDER BY ff.branch_label NULLS FIRST, ff.position)
     FROM flow_flows ff JOIN flows c ON c.id = ff.child_id
     WHERE ff.parent_id = f.id) AS child_flows,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'flow' AND bs.owner_id = f.id) AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'flow' AND pt.target_id = f.id) AS prototypes,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'flow' AND r.target_id = f.id) AS revisions
FROM flows f
WHERE f.slug = $1
LIMIT 1
"""


_COMPONENT_COLUMNS = (
    "id, slug, name, when_used, how_behaves, interactions, information, "
    "category, tags, component_path, props_schema, default_props, "
    "storybook_ref, description, status, version, created_by, created_at, "
    "updated_at, canonical_prototype_id"
)


class ComponentsRepo:
    """Read access over the ``components`` table."""

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(
        self,
        *,
        status: StatusFilter = None,
        category: str | None = None,
        search: str | None = None,
    ) -> list[Component]:
        clauses: list[str] = []
        params: list[Any] = []
        status_clause = _build_status_clause(status, params)
        if status_clause is not None:
            clauses.append(status_clause)
        if category:
            params.append(category)
            clauses.append(f"category = ${len(params)}")
        if search:
            params.append(f"%{search}%")
            idx = len(params)
            clauses.append(
                f"(name ILIKE ${idx} OR slug ILIKE ${idx} "
                f"OR when_used ILIKE ${idx} OR information ILIKE ${idx})"
            )
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_COMPONENT_COLUMNS} FROM components {where} ORDER BY slug"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Component)

    async def get(self, slug: str) -> Component | None:
        sql = f"SELECT {_COMPONENT_COLUMNS} FROM components WHERE slug = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return Component.model_validate(dict(row)) if row else None

    async def full(self, slug: str) -> ComponentFull | None:
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(_COMPONENT_FULL_SELECT, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return ComponentFull.model_validate(dict(row)) if row else None


_SECTION_COLUMNS = (
    "id, slug, name, when_used, how_behaves, interactions, information, "
    "shell_area, layout_config, parent_section_id, storybook_ref, description, "
    "status, version, created_by, created_at, updated_at, canonical_prototype_id"
)


class SectionsRepo:
    """Read access over the ``sections`` table.

    .. deprecated:: 2026 (composition system retired)
        The ``sections`` composition surface is no longer served over HTTP
        or MCP. This repo is retained because other modules / matview build
        paths still reference it — do NOT delete. New code should not add
        callers of the composition repos.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(
        self,
        *,
        status: StatusFilter = None,
        search: str | None = None,
    ) -> list[Section]:
        clauses: list[str] = []
        params: list[Any] = []
        status_clause = _build_status_clause(status, params)
        if status_clause is not None:
            clauses.append(status_clause)
        if search:
            params.append(f"%{search}%")
            idx = len(params)
            clauses.append(f"(name ILIKE ${idx} OR slug ILIKE ${idx})")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_SECTION_COLUMNS} FROM sections {where} ORDER BY slug"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Section)

    async def get(self, slug: str) -> Section | None:
        sql = f"SELECT {_SECTION_COLUMNS} FROM sections WHERE slug = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return Section.model_validate(dict(row)) if row else None

    async def full(self, slug: str) -> SectionFull | None:
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(_SECTION_FULL_SELECT, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return SectionFull.model_validate(dict(row)) if row else None


_SCREEN_COLUMNS = (
    "id, slug, name, when_used, how_behaves, interactions, information, "
    "position_in_screen, page_id, is_default_screen, description, "
    "storybook_ref, purpose, status, version, created_by, created_at, "
    "updated_at, canonical_prototype_id"
)


class ScreensRepo:
    """Read access over the ``screens`` table.

    .. deprecated:: 2026 (composition system retired)
        The ``screens`` composition surface is no longer served over HTTP
        or MCP. Retained for matview / infra paths (e.g. ``_resolve_block_id``
        still uses it to map slug→UUID for block_code / shotgun) — do NOT
        delete.

    ``screens`` does NOT have a ``surface`` column — surface is a property
    of the parent page, not the screen. The ``surface`` keyword on
    :meth:`list` is retained for API back-compat but is silently ignored;
    callers that need surface-based filtering should join through pages.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(
        self,
        *,
        status: StatusFilter = None,
        surface: str | None = None,  # noqa: ARG002 — kept for API back-compat
        search: str | None = None,
    ) -> list[Screen]:
        clauses: list[str] = []
        params: list[Any] = []
        status_clause = _build_status_clause(status, params)
        if status_clause is not None:
            clauses.append(status_clause)
        # ``surface`` is intentionally ignored — see class docstring.
        if search:
            params.append(f"%{search}%")
            idx = len(params)
            clauses.append(f"(name ILIKE ${idx} OR slug ILIKE ${idx})")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_SCREEN_COLUMNS} FROM screens {where} ORDER BY slug"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Screen)

    async def get(self, slug: str) -> Screen | None:
        sql = f"SELECT {_SCREEN_COLUMNS} FROM screens WHERE slug = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return Screen.model_validate(dict(row)) if row else None

    async def full(self, slug: str) -> ScreenFull | None:
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(_SCREEN_FULL_SELECT, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return ScreenFull.model_validate(dict(row)) if row else None


_PAGE_COLUMNS = (
    "id, slug, name, when_used, how_behaves, interactions, information, "
    "route_path, purpose, description, "
    "status, version, created_by, created_at, updated_at, canonical_prototype_id"
)


class PagesRepo:
    """Read access over the ``pages`` table.

    .. deprecated:: 2026 (composition system retired)
        The ``pages`` composition surface is no longer served over HTTP or
        MCP. Retained for matview / infra paths (``_resolve_block_id``) —
        do NOT delete.

    ``pages`` has no ``surface`` or ``parent_page_id`` column in the
    production schema; the ``surface`` kwarg on :meth:`list` is kept for
    API back-compat but silently ignored. Use flows' ``surface`` if you
    need product-line filtering.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(
        self,
        *,
        status: StatusFilter = None,
        surface: str | None = None,  # noqa: ARG002 — kept for API back-compat
        search: str | None = None,
    ) -> list[Page]:
        clauses: list[str] = []
        params: list[Any] = []
        status_clause = _build_status_clause(status, params)
        if status_clause is not None:
            clauses.append(status_clause)
        # ``surface`` ignored — see class docstring.
        if search:
            params.append(f"%{search}%")
            idx = len(params)
            clauses.append(f"(name ILIKE ${idx} OR slug ILIKE ${idx})")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_PAGE_COLUMNS} FROM pages {where} ORDER BY slug"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Page)

    async def get(self, slug: str) -> Page | None:
        sql = f"SELECT {_PAGE_COLUMNS} FROM pages WHERE slug = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return Page.model_validate(dict(row)) if row else None

    async def full(self, slug: str) -> PageFull | None:
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(_PAGE_FULL_SELECT, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return PageFull.model_validate(dict(row)) if row else None


_FLOW_COLUMNS = (
    "id, slug, name, description, user_persona, success_criteria, "
    "design_principles, anti_patterns, use_cases, actions_summary, "
    "status, version, created_by, created_at, updated_at, canonical_prototype_id"
)


class FlowsRepo:
    """Read access over the ``flows`` table.

    .. deprecated:: 2026 (composition system retired)
        The ``flows`` composition surface is no longer served over HTTP or
        MCP. Retained for matview / infra paths (``_resolve_block_id``) —
        do NOT delete.

    v2.3 (migration 003) dropped ``flows.surface``. The ``surface`` kwarg
    on :meth:`list` is kept for API back-compat (silent-ignore) so existing
    callers in ``router.py`` don't have to be touched in lock-step.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(
        self,
        *,
        status: StatusFilter = None,
        surface: str | None = None,  # noqa: ARG002 — kept for API back-compat
        search: str | None = None,
    ) -> list[Flow]:
        clauses: list[str] = []
        params: list[Any] = []
        status_clause = _build_status_clause(status, params)
        if status_clause is not None:
            clauses.append(status_clause)
        # ``surface`` ignored — dropped from flows in v2.3.
        if search:
            params.append(f"%{search}%")
            idx = len(params)
            clauses.append(f"(name ILIKE ${idx} OR slug ILIKE ${idx})")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_FLOW_COLUMNS} FROM flows {where} ORDER BY slug"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Flow)

    async def get(self, slug: str) -> Flow | None:
        sql = f"SELECT {_FLOW_COLUMNS} FROM flows WHERE slug = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return Flow.model_validate(dict(row)) if row else None

    async def full(self, slug: str) -> FlowFull | None:
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(_FLOW_FULL_SELECT, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return FlowFull.model_validate(dict(row)) if row else None


# ---------------------------------------------------------------------------
# Tokens, sequences, prototypes, health
# ---------------------------------------------------------------------------


_TOKEN_COLUMNS = (
    "id, family, name, value, description, usage_notes, alias_of, "
    "canonical_prototype_id, created_at, updated_at"
)


class TokensRepo:
    """Read access over ``design_tokens``."""

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list_families(self) -> list[str]:
        sql = "SELECT DISTINCT family::text AS family FROM design_tokens ORDER BY family"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql)
        finally:
            await _release(self._conn, conn, must_release)
        return [r["family"] for r in rows]

    async def list_by_family(self, family: str) -> list[Token]:
        sql = (
            f"SELECT {_TOKEN_COLUMNS} FROM design_tokens "
            "WHERE family = $1::token_family ORDER BY name"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, family)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Token)

    async def get(self, family: str, name: str) -> Token | None:
        sql = (
            f"SELECT {_TOKEN_COLUMNS} FROM design_tokens "
            "WHERE family = $1::token_family AND name = $2 LIMIT 1"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, family, name)
        finally:
            await _release(self._conn, conn, must_release)
        return Token.model_validate(dict(row)) if row else None

    async def get_by_id(self, token_id: UUID) -> Token | None:
        """Fetch a single token by its UUID. ``None`` on miss.

        Used by ``GET /api/design-system/tokens/{token_id}`` so the
        Inspector can resolve a binding (``component_tokens.token_id``)
        back to a typed token row without scanning the family index.
        """
        sql = f"SELECT {_TOKEN_COLUMNS} FROM design_tokens WHERE id = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, token_id)
        finally:
            await _release(self._conn, conn, must_release)
        return Token.model_validate(dict(row)) if row else None


_SEQUENCE_COLUMNS = (
    "id, slug, name, description, feature_area, starts_on_kind, starts_on_id, "
    "ends_on_kind, ends_on_id, when_used, user_goal, preconditions, "
    "expected_outcome, emits_signals, canonical_prototype_id, "
    "status, version, created_by, created_at, updated_at"
)

_STEP_COLUMNS = (
    "id, sequence_id, parent_step_id, branch_label, position, action_id, "
    "on_kind, on_id, precondition_state_id, postcondition_state_id, "
    "branch_condition, emits_signal, input_example, notes, created_at"
)


class SequencesRepo:
    """Read access over ``action_sequences`` + ``sequence_steps``.

    .. deprecated:: 2026 (composition system retired)
        The sequences composition surface is no longer served over HTTP or
        MCP. Retained because other modules may reference it — do NOT
        delete. The junction reads (:meth:`steps`) are part of the retired
        surface.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(self, *, status: StatusFilter = None) -> list[ActionSequence]:
        clauses: list[str] = []
        params: list[Any] = []
        status_clause = _build_status_clause(status, params)
        if status_clause is not None:
            clauses.append(status_clause)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_SEQUENCE_COLUMNS} FROM action_sequences {where} ORDER BY slug"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, ActionSequence)

    async def get(self, slug: str) -> ActionSequence | None:
        sql = f"SELECT {_SEQUENCE_COLUMNS} FROM action_sequences WHERE slug = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return ActionSequence.model_validate(dict(row)) if row else None

    async def steps(self, sequence_id: UUID) -> list[SequenceStep]:
        # DEPRECATED (composition system retired 2026): the sequence_steps
        # junction read is part of the retired composition surface. Kept for
        # back-compat; not exposed over HTTP/MCP.
        sql = (
            f"SELECT {_STEP_COLUMNS} FROM sequence_steps "
            "WHERE sequence_id = $1 "
            "ORDER BY COALESCE(parent_step_id::text, ''), position"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, sequence_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, SequenceStep)


_ACTION_COLUMNS = (
    "id, owner_kind, owner_id, name, kind, description, event_name, "
    "destination_screen, destination_page, payload_schema, created_at"
)


class ActionsRepo:
    """Read access over the polymorphic ``actions`` table.

    .. deprecated:: 2026 (composition system retired)
        The actions surface (event vocabulary for sequence_steps /
        state_transitions) is no longer served over HTTP or MCP. Retained
        for matview / infra paths — do NOT delete.

    Actions live at the bottom of the satellite stack — they're the named
    event vocabulary referenced by ``sequence_steps.action_id`` and
    ``state_transitions.action_id``. They attach polymorphically via
    ``(owner_kind, owner_id)`` and have NO ``slug`` column; the natural
    key is ``(owner_kind, owner_id, name)``.

    The repo deliberately keeps the surface narrow — list + get by id +
    find by ``(owner_kind, owner_slug, name)``. Seed flows commonly want
    "did the action I'm about to reference already exist?", so the
    ``find`` accessor is the load-bearing one.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list(
        self,
        *,
        owner_kind: str | None = None,
        owner_id: UUID | None = None,
    ) -> list[Action]:
        """List actions, optionally filtered to one owner.

        Pass both ``owner_kind`` and ``owner_id`` to scope to a single
        block; pass neither for the full table (use with care — the
        actions table grows linearly with the design system).
        """
        clauses: list[str] = []
        params: list[Any] = []
        if owner_kind is not None:
            params.append(owner_kind)
            clauses.append(f"owner_kind = ${len(params)}::block_kind")
        if owner_id is not None:
            params.append(owner_id)
            clauses.append(f"owner_id = ${len(params)}")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT {_ACTION_COLUMNS} FROM actions {where} ORDER BY owner_kind, owner_id, name"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Action)

    async def get(self, action_id: UUID) -> Action | None:
        """Look up a single action by primary key."""
        sql = f"SELECT {_ACTION_COLUMNS} FROM actions WHERE id = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, action_id)
        finally:
            await _release(self._conn, conn, must_release)
        return Action.model_validate(dict(row)) if row else None

    async def find(self, *, owner_kind: str, owner_id: UUID, name: str) -> Action | None:
        """Look up an action by its natural key.

        Returns ``None`` on miss — the MCP tool layer translates that into
        ``client:not_found`` if the caller's contract requires the row
        to exist. Most seed pipelines treat the miss as a sentinel and
        fall through to ``create_action``.
        """
        sql = (
            f"SELECT {_ACTION_COLUMNS} FROM actions "
            "WHERE owner_kind = $1::block_kind AND owner_id = $2 AND name = $3 "
            "LIMIT 1"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, owner_kind, owner_id, name)
        finally:
            await _release(self._conn, conn, must_release)
        return Action.model_validate(dict(row)) if row else None


_PROTOTYPE_COLUMNS = (
    "id, target_kind, target_id, source, image_url, video_url, thumbnail_url, "
    "is_live_rendition, prompt, model, parent_id, notes, created_by, created_at, "
    "run_id, variant_index"
)


class PrototypesRepo:
    """Read access over the polymorphic ``prototypes`` table."""

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list_for(self, target_kind: str, target_id: UUID) -> list[Prototype]:
        sql = (
            f"SELECT {_PROTOTYPE_COLUMNS} FROM prototypes "
            "WHERE target_kind = $1::block_kind AND target_id = $2 "
            "ORDER BY is_live_rendition DESC, created_at DESC NULLS LAST"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, target_kind, target_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Prototype)

    async def canonical(self, target_kind: str, target_id: UUID) -> Prototype | None:
        sql = (
            f"SELECT {_PROTOTYPE_COLUMNS} FROM prototypes "
            "WHERE target_kind = $1::block_kind AND target_id = $2 "
            "  AND is_live_rendition = TRUE "
            "LIMIT 1"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, target_kind, target_id)
        finally:
            await _release(self._conn, conn, must_release)
        return Prototype.model_validate(dict(row)) if row else None

    async def list_canonical(
        self,
        target_kind: str,
        target_id: UUID,
    ) -> list[Prototype]:
        """Every row currently flagged ``is_live_rendition=TRUE`` for one block.

        The DB schema does not constrain "at most one canonical per
        block" — the writer is the one that enforces the swap. This
        helper exists so callers (notably the promote-to-canonical
        router and its tests) can assert the invariant after a write
        without re-implementing the SELECT.
        """
        sql = (
            f"SELECT {_PROTOTYPE_COLUMNS} FROM prototypes "
            "WHERE target_kind = $1::block_kind AND target_id = $2 "
            "  AND is_live_rendition = TRUE "
            "ORDER BY created_at DESC NULLS LAST"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, target_kind, target_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, Prototype)

    async def get(self, prototype_id: UUID) -> Prototype | None:
        """Look up one prototype by primary key, or None."""
        sql = f"SELECT {_PROTOTYPE_COLUMNS} FROM prototypes WHERE id = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, prototype_id)
        finally:
            await _release(self._conn, conn, must_release)
        return Prototype.model_validate(dict(row)) if row else None


# ---------------------------------------------------------------------------
# Block code (migration 007)
# ---------------------------------------------------------------------------


_BLOCK_CODE_COLUMNS = (
    "id, target_kind, target_id, language, source, version, is_current, "
    "status, parent_id, created_by, created_at"
)


# Conceptual kinds the block_code table accepts: the DB enum (``block_kind``)
# is wider (it includes ``token`` / ``animation`` / ``sequence``), but only
# the five hierarchy kinds (component, section, screen, page, flow) carry
# implementation code in practice.


class BlockCodeRepo:
    """Read access over the ``block_code`` table (migration 007).

    The table stores versioned source code (TSX, HTML, CSS, Tailwind…)
    for any block. The renderer cares about the ``is_current=true`` row;
    older versions are kept via ``parent_id`` for diff / restore.

    All reads go through this repo — the partial unique index
    (``WHERE is_current``) means we never need to do client-side
    de-duping on the ``current`` accessor.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list_for(
        self,
        target_kind: str,
        target_id: UUID,
        language: str | None = None,
    ) -> list[BlockCode]:
        """All versions for a (block, [language]) pair, newest first.

        Pass ``language`` to scope to one language; omit it to get every
        version across every language for the block. Ordering is by
        ``language ASC, version DESC`` so the caller can group on
        language without re-sorting.
        """
        params: list[Any] = [target_kind, target_id]
        sql = (
            f"SELECT {_BLOCK_CODE_COLUMNS} FROM block_code "
            "WHERE target_kind = $1::block_kind AND target_id = $2"
        )
        if language is not None:
            params.append(language)
            sql += f" AND language = ${len(params)}"
        sql += " ORDER BY language ASC, version DESC, created_at DESC"
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, *params)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, BlockCode)

    async def current(
        self,
        target_kind: str,
        target_id: UUID,
        language: str,
    ) -> BlockCode | None:
        """Return the ``is_current=true`` row for one (block, language), or None.

        The partial unique index guarantees at most one match.
        """
        sql = (
            f"SELECT {_BLOCK_CODE_COLUMNS} FROM block_code "
            "WHERE target_kind = $1::block_kind "
            "  AND target_id = $2 "
            "  AND language = $3 "
            "  AND is_current = TRUE "
            "LIMIT 1"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, target_kind, target_id, language)
        finally:
            await _release(self._conn, conn, must_release)
        return BlockCode.model_validate(dict(row)) if row else None

    async def get_by_id(self, code_id: UUID) -> BlockCode | None:
        """Look up one block_code row by primary key."""
        sql = f"SELECT {_BLOCK_CODE_COLUMNS} FROM block_code WHERE id = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, code_id)
        finally:
            await _release(self._conn, conn, must_release)
        return BlockCode.model_validate(dict(row)) if row else None

    async def list_current_for_block(
        self,
        target_kind: str,
        target_id: UUID,
    ) -> list[BlockCode]:
        """Every ``is_current`` row for a block, one per language.

        Drives the "Code tab" in the inspector: a single block can carry
        a current TSX and a current Tailwind row at the same time; this
        method returns both in one query.
        """
        sql = (
            f"SELECT {_BLOCK_CODE_COLUMNS} FROM block_code "
            "WHERE target_kind = $1::block_kind "
            "  AND target_id = $2 "
            "  AND is_current = TRUE "
            "ORDER BY language ASC"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, target_kind, target_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, BlockCode)


# ---------------------------------------------------------------------------
# Prototype runs + feedback (migration 008)
# ---------------------------------------------------------------------------


_PROTOTYPE_RUN_COLUMNS = (
    "id, target_kind, target_id, model, count, focus_prompt, prompt_context, "
    "status, parent_run_id, error, created_by, created_at, started_at, completed_at"
)


_PROTOTYPE_FEEDBACK_COLUMNS = (
    "id, prototype_id, user_id, vote, rank, comment, created_at, updated_at"
)


class PrototypeRunsRepo:
    """Read access over the ``prototype_runs`` table (migration 008)."""

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def get(self, run_id: UUID) -> PrototypeRun | None:
        """Single run row by id, or ``None`` on miss."""
        sql = f"SELECT {_PROTOTYPE_RUN_COLUMNS} FROM prototype_runs WHERE id = $1 LIMIT 1"
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, run_id)
        finally:
            await _release(self._conn, conn, must_release)
        return PrototypeRun.model_validate(dict(row)) if row else None

    async def list_for_block(self, target_kind: str, target_id: UUID) -> list[PrototypeRun]:
        """Every run targeting a block, newest first.

        Drives the "Shotgun history" rail on the block inspector — the
        UI groups runs by ``parent_run_id`` to show iteration lineage.
        """
        sql = (
            f"SELECT {_PROTOTYPE_RUN_COLUMNS} FROM prototype_runs "
            "WHERE target_kind = $1::block_kind AND target_id = $2 "
            "ORDER BY created_at DESC"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, target_kind, target_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, PrototypeRun)

    async def get_with_variants(self, run_id: UUID) -> PrototypeRunWithVariants | None:
        """One run plus its variants + every reviewer's feedback per variant.

        Three reads in one acquire so the caller gets a consistent
        snapshot. We don't wrap in a transaction — these are simple
        SELECTs and the cost of a transaction begin/commit isn't worth
        the marginal isolation gain.
        """
        conn, must_release = await _acquire(self._conn)
        try:
            run_row = await conn.fetchrow(
                f"SELECT {_PROTOTYPE_RUN_COLUMNS} FROM prototype_runs WHERE id = $1",
                run_id,
            )
            if run_row is None:
                return None
            variant_rows = await conn.fetch(
                f"SELECT {_PROTOTYPE_COLUMNS} FROM prototypes "
                "WHERE run_id = $1 "
                "ORDER BY variant_index ASC NULLS LAST, created_at ASC",
                run_id,
            )
            # Join feedback to variants via prototype_id. We could JOIN
            # in SQL but a separate fetch keeps the variant query
            # narrower and the per-variant feedback list cleanly typed.
            feedback_rows = await conn.fetch(
                f"SELECT {_PROTOTYPE_FEEDBACK_COLUMNS} FROM prototype_feedback "
                "WHERE prototype_id = ANY("
                "  SELECT id FROM prototypes WHERE run_id = $1"
                ") ORDER BY created_at ASC",
                run_id,
            )
        finally:
            await _release(self._conn, conn, must_release)

        variants = _rows_to_models(variant_rows, Prototype)
        feedback = _rows_to_models(feedback_rows, PrototypeFeedback)
        feedback_by_prototype: dict[UUID, list[PrototypeFeedback]] = {}
        for fb in feedback:
            feedback_by_prototype.setdefault(fb.prototype_id, []).append(fb)
        run = PrototypeRun.model_validate(dict(run_row))
        return PrototypeRunWithVariants.model_validate(
            {
                **run.model_dump(),
                "variants": [v.model_dump() for v in variants],
                "feedback_by_prototype": {
                    str(k): [fb.model_dump() for fb in v] for k, v in feedback_by_prototype.items()
                },
            }
        )


class PrototypeFeedbackRepo:
    """Read access over the ``prototype_feedback`` table (migration 008)."""

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def get_for_prototype(self, prototype_id: UUID) -> list[PrototypeFeedback]:
        """Every reviewer's verdict on one variant, oldest first."""
        sql = (
            f"SELECT {_PROTOTYPE_FEEDBACK_COLUMNS} FROM prototype_feedback "
            "WHERE prototype_id = $1 ORDER BY created_at ASC"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, prototype_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, PrototypeFeedback)

    async def get_for_user_and_prototype(
        self, user_id: str, prototype_id: UUID
    ) -> PrototypeFeedback | None:
        """The active verdict for one reviewer on one variant, or ``None``."""
        sql = (
            f"SELECT {_PROTOTYPE_FEEDBACK_COLUMNS} FROM prototype_feedback "
            "WHERE prototype_id = $1 AND user_id = $2 LIMIT 1"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, prototype_id, user_id)
        finally:
            await _release(self._conn, conn, must_release)
        return PrototypeFeedback.model_validate(dict(row)) if row else None

    async def list_for_run(self, run_id: UUID) -> list[PrototypeFeedback]:
        """Every feedback row that targets any variant of a run."""
        sql = (
            f"SELECT {_PROTOTYPE_FEEDBACK_COLUMNS} FROM prototype_feedback "
            "WHERE prototype_id = ANY("
            "  SELECT id FROM prototypes WHERE run_id = $1"
            ") ORDER BY created_at ASC"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, run_id)
        finally:
            await _release(self._conn, conn, must_release)
        return _rows_to_models(rows, PrototypeFeedback)


# Tables we report counts for in the health endpoint. Ordered so the UI
# can render them in hierarchy order.
_COUNT_TABLES: Sequence[str] = (
    "components",
    "sections",
    "screens",
    "pages",
    "flows",
    "prototypes",
    "action_sequences",
    "sequence_steps",
    "design_tokens",
)


class HealthRepo:
    """Lightweight liveness + row-count probe."""

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def row_counts(self) -> dict[str, int]:
        # One ``count(*)`` per table is fine at this scale (≤ a few thousand
        # rows per table). We deliberately do **not** parameterise the
        # table name — it comes from a closed allow-list above.
        conn, must_release = await _acquire(self._conn)
        try:
            counts: dict[str, int] = {}
            for table in _COUNT_TABLES:
                # Defensive: table name is a literal from _COUNT_TABLES; never
                # taken from user input.
                assert table.isidentifier(), f"unsafe table name: {table}"
                row = await conn.fetchrow(f"SELECT count(*)::int AS c FROM {table}")
                counts[table] = int(row["c"]) if row else 0
            return counts
        finally:
            await _release(self._conn, conn, must_release)


# ---------------------------------------------------------------------------
# Component → token bindings (NEURA-545: drag-to-bind junction)
# ---------------------------------------------------------------------------


_COMPONENT_TOKEN_COLUMNS = (
    "ct.component_id, ct.token_id, ct.prop_name, ct.created_at, "
    "dt.family::text AS token_family, dt.name AS token_name"
)


class ComponentTokensRepo:
    """Read access over the ``component_tokens`` junction (migration 009).

    Bindings denormalise ``token_family`` / ``token_name`` via a join on
    ``design_tokens`` so the workbench Inspector can render a readable
    label without a second fetch per row.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def list_for_component(self, component_id: UUID) -> list[dict[str, Any]]:
        """All bindings for a component, ordered by prop_name."""
        sql = (
            f"SELECT {_COMPONENT_TOKEN_COLUMNS} FROM component_tokens ct "
            "JOIN design_tokens dt ON dt.id = ct.token_id "
            "WHERE ct.component_id = $1 ORDER BY ct.prop_name"
        )
        conn, must_release = await _acquire(self._conn)
        try:
            rows = await conn.fetch(sql, component_id)
        finally:
            await _release(self._conn, conn, must_release)
        return [dict(r) for r in rows]


class ComponentTokensWriter:
    """Upsert / delete component → token bindings (migration 009).

    Bindings are leaf metadata — no ``status`` workflow, no
    ``revisions`` audit row, no ``soft_deprecate``. The writer is a
    thin wrapper over two SQL statements so it composes cleanly with
    the existing per-route transaction pattern.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def upsert(
        self,
        *,
        component_id: UUID,
        prop_name: str,
        token_id: UUID,
    ) -> dict[str, Any] | None:
        """Insert-or-update a binding. Returns the joined row.

        Raises :class:`asyncpg.ForeignKeyViolationError` when either FK
        doesn't resolve; the router translates that to a 404.
        """
        upsert_sql = (
            "INSERT INTO component_tokens (component_id, prop_name, token_id) "
            "VALUES ($1, $2, $3) "
            "ON CONFLICT (component_id, prop_name) "
            "DO UPDATE SET token_id = EXCLUDED.token_id"
        )
        await self._conn.execute(upsert_sql, component_id, prop_name, token_id)
        joined_sql = (
            f"SELECT {_COMPONENT_TOKEN_COLUMNS} FROM component_tokens ct "
            "JOIN design_tokens dt ON dt.id = ct.token_id "
            "WHERE ct.component_id = $1 AND ct.prop_name = $2 LIMIT 1"
        )
        row = await self._conn.fetchrow(joined_sql, component_id, prop_name)
        return dict(row) if row else None

    async def delete(self, *, component_id: UUID, prop_name: str) -> bool:
        """Remove a binding. Returns ``True`` when a row was removed."""
        sql = (
            "DELETE FROM component_tokens "
            "WHERE component_id = $1 AND prop_name = $2 "
            "RETURNING component_id"
        )
        row = await self._conn.fetchrow(sql, component_id, prop_name)
        return row is not None


# ---------------------------------------------------------------------------
# Schema introspection (NEURA-544: workbench schema-row tab)
# ---------------------------------------------------------------------------


# Closed allow-list of tables the schema-row endpoint can introspect.
# Keep this in lock-step with ``router._SCHEMA_ROW_KINDS`` — adding a new
# block kind requires updating both maps.
_SCHEMA_ROW_TABLES: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
}


class SchemaRowRepo:
    """Read the raw canonical row + column metadata for a block.

    Powers ``GET /api/design-system/{plural}/{slug}/schema-row``. Returns
    the row exactly as Postgres has it (all columns, JSONB raw, no
    Pydantic coercion) plus a column-by-column introspection so the
    frontend can render a typed inspector without re-parsing Postgres
    types itself.
    """

    def __init__(self, conn_or_pool: ConnLike) -> None:
        self._conn = conn_or_pool

    async def fetch_row(self, kind: str, slug: str) -> dict[str, Any] | None:
        """Return the canonical row for ``(kind, slug)`` or ``None``."""
        table = _SCHEMA_ROW_TABLES.get(kind)
        if table is None:
            return None
        # Defensive: ``table`` is a literal from the closed allow-list above.
        assert table.isidentifier(), f"unsafe table name: {table}"
        sql = f"SELECT * FROM {table} WHERE slug = $1 LIMIT 1"  # noqa: S608
        conn, must_release = await _acquire(self._conn)
        try:
            row = await conn.fetchrow(sql, slug)
        finally:
            await _release(self._conn, conn, must_release)
        return dict(row) if row else None

    async def introspect_columns(self, kind: str) -> list[dict[str, Any]]:
        """Return ``[{name, type, nullable, is_jsonb, fk_to}]`` for one table.

        Resolved from ``information_schema.columns`` (names, types,
        nullability) joined against ``information_schema`` key-usage
        views (FKs). The output is column-ordered (``ordinal_position``)
        so the workbench renders a stable schema view.
        """
        table = _SCHEMA_ROW_TABLES.get(kind)
        if table is None:
            return []
        assert table.isidentifier(), f"unsafe table name: {table}"
        cols_sql = """
            SELECT column_name AS name,
                   data_type   AS type,
                   is_nullable = 'YES' AS nullable
              FROM information_schema.columns
             WHERE table_schema = current_schema()
               AND table_name = $1
             ORDER BY ordinal_position
        """
        fks_sql = """
            SELECT kcu.column_name AS column_name,
                   ccu.table_name  AS fk_table
              FROM information_schema.table_constraints tc
              JOIN information_schema.key_column_usage  kcu
                ON tc.constraint_name = kcu.constraint_name
               AND tc.table_schema = kcu.table_schema
              JOIN information_schema.constraint_column_usage ccu
                ON ccu.constraint_name = tc.constraint_name
               AND ccu.table_schema = tc.table_schema
             WHERE tc.constraint_type = 'FOREIGN KEY'
               AND tc.table_schema = current_schema()
               AND tc.table_name = $1
        """
        conn, must_release = await _acquire(self._conn)
        try:
            col_rows = await conn.fetch(cols_sql, table)
            fk_rows = await conn.fetch(fks_sql, table)
        finally:
            await _release(self._conn, conn, must_release)
        fks: dict[str, str] = {r["column_name"]: r["fk_table"] for r in fk_rows}
        return [
            {
                "name": r["name"],
                "type": r["type"],
                "nullable": bool(r["nullable"]),
                "is_jsonb": str(r["type"]).lower() == "jsonb",
                "fk_to": fks.get(r["name"]),
            }
            for r in col_rows
        ]
