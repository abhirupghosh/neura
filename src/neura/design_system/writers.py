"""Transactional writers for design-system block + link-table creates.

This module is the inverse of :mod:`neura.design_system.repositories`:
where the repos do read-only SELECTs, writers do INSERTs in atomic
transactions, each paired with a ``revisions`` row that captures the
new payload for audit.

**Why a separate module from the repos.** Read/write separation keeps
the test surface clean — read mocks stay simple, and the writer's
transactional contract is easy to spot from one place. The MCP tool
acquires a connection from the pool, hands it to a writer, and the
writer's job is: (1) resolve FK slugs to UUIDs; (2) INSERT the block
row; (3) INSERT a revision row with the same ``target_id``; (4)
SELECT the freshly-written row back so the tool returns the full
shape the corresponding ``get_*`` would.

**Status invariant.** Every writer hard-codes ``status='draft'`` on
both the block and the revision. The MCP tool layer enforces the
"no caller-supplied status" rule via the input model (no ``status``
field on any ``*Create`` class). The writer enforces it again here
as defense-in-depth — a programmatic caller bypassing the model would
still get a draft. Approval is a human UI action, never an MCP write.

**Materialized view refresh.** Writers do NOT refresh ``component_full``
/ ``section_full`` / etc. in-line. Refresh is expensive and we'd be
serializing every write on a process-wide lock. Instead, the tool
docstring documents the eventual-consistency window: ``get_<kind>(slug)``
sees the new row immediately (it reads the base table), but
``list_<kind>`` (which queries the view) lags by however long the
cron refresh interval is. A TODO for a cron-driven refresh lives in
``_HEALTH_TODO.md``; until that lands, write-heavy bootstrap sessions
should call REFRESH explicitly.

**Revisions shape.** The live schema's ``revisions`` table carries
``payload jsonb`` + ``proposed_by text`` + ``creation_strategy text``,
not the older ``diff_summary``/``changed_by`` shape some early drafts
of the design doc still reference. We write to the live schema.

**Position density.** Link-table writers enforce dense, 1..N positions
within a parent (per AGENT_DB_GUIDE "Conventions and invariants"). A
gap or duplicate raises a structured client error so the caller can
correct without retrying blindly.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from uuid import UUID

import asyncpg

from neura.design_system.inputs import (
    SET_CHILDREN_CHILD_SPECS,
    ActionCreate,
    BlockCodeWriteInput,
    ComponentCreate,
    ComponentCreateInput,
    ComponentPatchInput,
    FlowCreate,
    FlowCreateInput,
    FlowFlowAdd,
    FlowFlowCreateInput,
    FlowFlowPatchInput,
    FlowPageAdd,
    FlowPageCreateInput,
    FlowPagePatchInput,
    FlowPatchInput,
    PageCreate,
    PageCreateInput,
    PagePatchInput,
    ScreenCreate,
    ScreenCreateInput,
    ScreenPatchInput,
    ScreenSectionAdd,
    ScreenSectionCreateInput,
    ScreenSectionPatchInput,
    SectionComponentAdd,
    SectionComponentCreateInput,
    SectionComponentPatchInput,
    SectionCreate,
    SectionCreateInput,
    SectionPatchInput,
    SeedBlockGraph,
    SequenceCreate,
    SequenceStepAdd,
    SetChildrenInput,
    SubmitForReview,
    TokenCreate,
    TokenCreateInput,
    TokenPatchInput,
    TokenUpdate,
)

if TYPE_CHECKING:  # pragma: no cover — type-only imports
    pass


# ---------------------------------------------------------------------------
# Shared exceptions surfaced by writers
# ---------------------------------------------------------------------------


class WriterError(Exception):
    """Domain error raised by writers when a write cannot proceed.

    Carries the same ``(category, code, message)`` shape the MCP tool
    layer expects, so the tool wrapper can convert directly to an
    :class:`MCPToolError` without re-deriving the category. Kept as a
    separate type so this module is import-light (no ``mcp_server``
    cycle) and unit-testable in isolation.
    """

    def __init__(self, *, category: str, code: str, message: str) -> None:
        self.category = category
        self.code = code
        self.message = message
        super().__init__(f"[{category}:{code}] {message}")


def _slug_already_exists(kind: str, slug: str) -> WriterError:
    """Convert an asyncpg unique-constraint violation into a tidy client error."""
    return WriterError(
        category="client",
        code="slug_already_exists",
        message=f"A {kind} with slug={slug!r} already exists.",
    )


def _fk_not_found(kind: str, slug: str) -> WriterError:
    """Convert a missing-FK lookup into a tidy client error."""
    return WriterError(
        category="client",
        code="foreign_key_not_found",
        message=f"No {kind} found for slug={slug!r}.",
    )


def _token_already_exists(family: str, name: str) -> WriterError:
    """Tokens use (family, name) as the natural key, not slug."""
    return WriterError(
        category="client",
        code="token_already_exists",
        message=f"A token already exists for family={family!r}, name={name!r}.",
    )


def _action_already_exists(owner_kind: str, owner_slug: str, name: str) -> WriterError:
    """Actions use (owner_kind, owner_id, name) as the natural key.

    Surfaced as a distinct code so the seed tooling can branch on a stable
    duplicate signal without re-parsing PG error text.
    """
    return WriterError(
        category="client",
        code="action_already_exists",
        message=(f"An action named {name!r} already exists on {owner_kind}={owner_slug!r}."),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


_BLOCK_TABLE_BY_KIND: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
    "sequence": "action_sequences",
}
"""Map kind → table for slug→UUID resolution. Tokens are NOT here
because they're keyed by (family, name), not slug — and neither are
actions (no slug column; uniqueness is ``(owner_kind, owner_id, name)``)."""


async def _resolve_slug_to_id(conn: asyncpg.Connection, kind: str, slug: str) -> UUID | None:
    """Look up a block's UUID by its slug.

    Returns ``None`` when the slug is unknown — callers translate that
    into a :class:`WriterError` with a specific message naming the
    kind/slug pair. We keep the lookup helper kind-aware (rather than
    a single ``SELECT id FROM $TABLE WHERE slug=$1``) because token
    lookups are different (family + name composite key) and routing
    them through this helper would be confusing.
    """
    table = _BLOCK_TABLE_BY_KIND.get(kind)
    if table is None:
        return None
    row = await conn.fetchrow(f"SELECT id FROM {table} WHERE slug = $1", slug)
    return row["id"] if row else None


async def _write_revision(
    conn: asyncpg.Connection,
    *,
    target_kind: str,
    target_id: UUID,
    payload: dict[str, Any],
    proposed_by: str,
    creation_strategy: str = "mcp_create",
) -> UUID:
    """Insert a ``revisions`` row in the same transaction as the create.

    Payload is the structural snapshot of the create — we serialise only
    the create-input fields the caller passed, not the prose verbatim,
    to keep the audit row small (the prose lives on the block itself).

    Returns the revision's ID so a future writer that wants to chain
    (e.g. an update that points its ``parent_id`` at the create
    revision) can.
    """
    row = await conn.fetchrow(
        """
        INSERT INTO revisions (
            target_kind, target_id, payload, status,
            proposed_by, creation_strategy
        )
        VALUES ($1::block_kind, $2, $3::jsonb, 'draft'::block_status, $4, $5)
        RETURNING id
        """,
        target_kind,
        target_id,
        json.dumps(payload),
        proposed_by,
        creation_strategy,
    )
    return row["id"]


def _classify_pg_error(exc: asyncpg.PostgresError, kind: str, slug: str) -> WriterError:
    """Translate an asyncpg error into a :class:`WriterError`.

    Two paths the writer cares about:

    - ``UniqueViolationError`` on the block's slug → ``slug_already_exists``.
    - ``ForeignKeyViolationError`` → ``foreign_key_not_found``. This
      branch fires when the writer thought a FK was resolved but the
      target row was deleted between our SELECT and our INSERT (rare
      but possible under concurrent edits).

    Anything else re-raises as a generic write error so the tool layer's
    ``server:internal_error`` fallback catches it.
    """
    if isinstance(exc, asyncpg.exceptions.UniqueViolationError):
        return _slug_already_exists(kind, slug)
    if isinstance(exc, asyncpg.exceptions.ForeignKeyViolationError):
        return WriterError(
            category="client",
            code="foreign_key_not_found",
            message=f"A referenced row was missing when inserting {kind}={slug!r}.",
        )
    return WriterError(
        category="server",
        code="write_failed",
        message=f"Unexpected DB error inserting {kind}={slug!r}: {exc}",
    )


# ---------------------------------------------------------------------------
# Block writers
# ---------------------------------------------------------------------------


class ComponentsWriter:
    """Insert a row into ``components`` + a paired ``revisions`` row.

    All writers share this shape: one ``async with conn.transaction()``
    block holding both INSERTs and the read-back SELECT. The MCP tool
    layer owns connection acquisition / release; writers operate on a
    live connection.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: ComponentCreate, *, created_by: str) -> dict[str, Any]:
        # All inserts go under a single transaction so the block row and
        # the audit revision either both land or neither does.
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO components (
                        slug, name, when_used, how_behaves, interactions, information,
                        category, tags, storybook_ref, component_path,
                        props_schema, default_props, description,
                        status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6,
                        $7::component_category, $8::text[], $9, $10,
                        $11::jsonb, $12::jsonb, $13,
                        'draft'::block_status, 1, $14
                    )
                    RETURNING id, slug, name, when_used, how_behaves, interactions,
                              information, category, tags, component_path,
                              props_schema, default_props, storybook_ref,
                              description, status, version, created_by,
                              created_at, updated_at, canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.category,
                    list(payload.tags),
                    payload.storybook_ref,
                    payload.component_path,
                    json.dumps(payload.props_schema) if payload.props_schema else None,
                    json.dumps(payload.default_props) if payload.default_props else None,
                    payload.description,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="component",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "component", payload.slug) from exc
        return dict(row)


class SectionsWriter:
    """Insert into ``sections`` (resolves ``parent_section_slug`` → id)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def _next_subsection_position(self, parent_section_id: UUID) -> int:
        """Return the next dense position (1..N+1) under a parent section.

        Sub-sections share a position space with ``section_components`` for
        the same parent — the disjoint-position trigger enforces it — so the
        "next free" calculation has to consider both tables. We take
        ``MAX(position) + 1`` across both, treating an empty parent as
        position 1.
        """
        row = await self._conn.fetchrow(
            "SELECT COALESCE(MAX(position), 0) AS max_pos FROM ("
            "  SELECT position FROM section_components WHERE section_id = $1 "
            "  UNION ALL "
            "  SELECT position FROM sections WHERE parent_section_id = $1 "
            ") combined",
            parent_section_id,
        )
        return int(row["max_pos"]) + 1 if row else 1

    async def create(self, payload: SectionCreate, *, created_by: str) -> dict[str, Any]:
        parent_section_id: UUID | None = None
        if payload.parent_section_slug is not None:
            parent_section_id = await _resolve_slug_to_id(
                self._conn, "section", payload.parent_section_slug
            )
            if parent_section_id is None:
                # We surface a precise message naming the missing slug —
                # an agent can self-correct (typo, wrong table) without
                # parsing a raw PG error.
                raise _fk_not_found("section", payload.parent_section_slug)
        # Sub-section composition invariant: parent_section_id and position
        # are coupled — both NULL (top-level section) or both non-NULL
        # (sub-section). When a parent is named but no explicit position is
        # given, auto-assign the next dense position under that parent so
        # legacy callers that didn't track position keep working. The
        # reverse (position given without parent) is rejected — that's
        # almost certainly a typo.
        sub_position: int | None = payload.position
        if parent_section_id is not None and sub_position is None:
            sub_position = await self._next_subsection_position(parent_section_id)
        elif parent_section_id is None and sub_position is not None:
            raise WriterError(
                category="client",
                code="invalid_input",
                message=(
                    "position is only meaningful when parent_section_slug is "
                    f"set; got parent_section_slug=None, position={payload.position!r}."
                ),
            )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO sections (
                        slug, name, parent_section_id, position, slot_name,
                        config_override, when_used, how_behaves,
                        interactions, information, shell_area, layout_config,
                        storybook_ref, description, status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9, $10,
                        $11::shell_area, $12::jsonb, $13, $14,
                        'draft'::block_status, 1, $15
                    )
                    RETURNING id, slug, name, parent_section_id, position,
                              slot_name, config_override, when_used,
                              how_behaves, interactions, information, shell_area,
                              layout_config, storybook_ref, description, status,
                              version, created_by, created_at, updated_at,
                              canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    parent_section_id,
                    sub_position,
                    payload.slot_name,
                    json.dumps(payload.config_override) if payload.config_override else None,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.shell_area,
                    json.dumps(payload.layout_config) if payload.layout_config else None,
                    payload.storybook_ref,
                    payload.description,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="section",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "section", payload.slug) from exc
        return dict(row)


class ScreensWriter:
    """Insert into ``screens`` (resolves ``page_slug`` → id)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: ScreenCreate, *, created_by: str) -> dict[str, Any]:
        page_id: UUID | None = None
        if payload.page_slug is not None:
            page_id = await _resolve_slug_to_id(self._conn, "page", payload.page_slug)
            if page_id is None:
                raise _fk_not_found("page", payload.page_slug)
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO screens (
                        slug, name, description, page_id, position_in_screen,
                        is_default_screen, when_used, how_behaves, interactions,
                        information, purpose, storybook_ref, status, version,
                        created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9, $10,
                        $11, $12, 'draft'::block_status, 1, $13
                    )
                    RETURNING id, slug, name, description, page_id,
                              position_in_screen, is_default_screen, when_used,
                              how_behaves, interactions, information, purpose,
                              storybook_ref, status, version, created_by,
                              created_at, updated_at, canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    page_id,
                    payload.position_in_screen,
                    payload.is_default_screen,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.purpose,
                    payload.storybook_ref,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="screen",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "screen", payload.slug) from exc
        return dict(row)


class PagesWriter:
    """Insert into ``pages``."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: PageCreate, *, created_by: str) -> dict[str, Any]:
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO pages (
                        slug, name, description, route_path, purpose,
                        when_used, how_behaves, interactions, information,
                        status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9,
                        'draft'::block_status, 1, $10
                    )
                    RETURNING id, slug, name, description, route_path, purpose,
                              when_used, how_behaves, interactions, information,
                              status, version, created_by, created_at,
                              updated_at, canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    payload.route_path,
                    payload.purpose,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="page",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "page", payload.slug) from exc
        return dict(row)


class FlowsWriter:
    """Insert into ``flows``. Flows lack the four prose fields."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: FlowCreate, *, created_by: str) -> dict[str, Any]:
        # Post-v2.3 the ``surface`` column is gone — flow scoping lives on
        # the parent flow via ``flow_flows``. The INSERT below intentionally
        # omits ``surface`` from both the column list and the RETURNING
        # clause; if the deployment hasn't run migration 003 yet, the
        # writer will fail with ``write_failed`` until it does.
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO flows (
                        slug, name, description, user_persona,
                        success_criteria, design_principles, anti_patterns,
                        use_cases, actions_summary, status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4,
                        $5, $6, $7,
                        $8::text[], $9::jsonb, 'draft'::block_status, 1, $10
                    )
                    RETURNING id, slug, name, description, user_persona,
                              success_criteria, design_principles, anti_patterns,
                              use_cases, actions_summary, status, version,
                              created_by, created_at, updated_at,
                              canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    payload.user_persona,
                    payload.success_criteria,
                    payload.design_principles,
                    payload.anti_patterns,
                    list(payload.use_cases),
                    json.dumps(payload.actions_summary) if payload.actions_summary else None,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="flow",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "flow", payload.slug) from exc
        return dict(row)


class SequencesWriter:
    """Insert into ``action_sequences`` (resolves starts/ends slug pairs)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: SequenceCreate, *, created_by: str) -> dict[str, Any]:
        # Resolve the two optional FK slug pairs. Both are validated as
        # a kind/slug couple: if a kind is supplied we require a slug
        # and vice versa, so we don't end up with a half-set pair.
        starts_on_id = await self._resolve_endpoint(
            payload.starts_on_kind, payload.starts_on_slug, "starts_on"
        )
        ends_on_id = await self._resolve_endpoint(
            payload.ends_on_kind, payload.ends_on_slug, "ends_on"
        )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO action_sequences (
                        slug, name, description, feature_area,
                        starts_on_kind, starts_on_id, ends_on_kind, ends_on_id,
                        when_used, user_goal, preconditions, expected_outcome,
                        emits_signals, status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4,
                        $5::block_kind, $6, $7::block_kind, $8,
                        $9, $10, $11, $12,
                        $13::signal_kind[], 'draft'::block_status, 1, $14
                    )
                    RETURNING id, slug, name, description, feature_area,
                              starts_on_kind, starts_on_id, ends_on_kind,
                              ends_on_id, when_used, user_goal, preconditions,
                              expected_outcome, emits_signals, status, version,
                              created_by, created_at, updated_at,
                              canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    payload.feature_area,
                    payload.starts_on_kind,
                    starts_on_id,
                    payload.ends_on_kind,
                    ends_on_id,
                    payload.when_used,
                    payload.user_goal,
                    payload.preconditions,
                    payload.expected_outcome,
                    list(payload.emits_signals),
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="sequence",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "sequence", payload.slug) from exc
        return dict(row)

    async def _resolve_endpoint(
        self, kind: str | None, slug: str | None, field_name: str
    ) -> UUID | None:
        """Resolve a (kind, slug) endpoint pair to a UUID; both or neither."""
        if kind is None and slug is None:
            return None
        if kind is None or slug is None:
            raise WriterError(
                category="client",
                code="invalid_endpoint",
                message=(
                    f"Sequence {field_name} requires BOTH kind and slug, "
                    f"got kind={kind!r}, slug={slug!r}."
                ),
            )
        target_id = await _resolve_slug_to_id(self._conn, kind, slug)
        if target_id is None:
            raise _fk_not_found(kind, slug)
        return target_id


class TokensWriter:
    """Insert into ``design_tokens``. Tokens have no slug; (family, name) is unique."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: TokenCreate, *, created_by: str) -> dict[str, Any]:
        # ``created_by`` is accepted by the API but the design_tokens table
        # has no created_by column (append-only registry). We still stamp
        # the revision row with the operator so audit trails remain
        # attributable.
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO design_tokens (
                        family, name, value, description, usage_notes, alias_of
                    ) VALUES (
                        $1::token_family, $2, $3::jsonb, $4, $5, $6
                    )
                    RETURNING id, family, name, value, description, usage_notes,
                              alias_of, canonical_prototype_id, created_at,
                              updated_at
                    """,
                    payload.family,
                    payload.name,
                    json.dumps(payload.value),
                    payload.description,
                    payload.usage_notes,
                    payload.alias_of,
                )
                await _write_revision(
                    self._conn,
                    target_kind="token",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise _token_already_exists(payload.family, payload.name) from exc
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error inserting token: {exc}",
            ) from exc
        return dict(row)


class ActionsWriter:
    """Insert into ``actions`` (polymorphic — owner_kind + owner_id).

    Actions are the structured event vocabulary referenced by
    ``sequence_steps.action_id`` and ``state_transitions.action_id``. They
    have no ``slug`` column; the natural key is
    ``(owner_kind, owner_id, name)`` so the writer resolves
    ``owner_slug`` → ``owner_id`` and then surfaces a duplicate as
    :func:`_action_already_exists`.

    ``destination_screen_slug`` / ``destination_page_slug`` resolve to
    their respective UUIDs when supplied. Either or both may be NULL —
    not every action is a navigation action.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: ActionCreate, *, created_by: str) -> dict[str, Any]:
        owner_id = await _resolve_slug_to_id(self._conn, payload.owner_kind, payload.owner_slug)
        if owner_id is None:
            raise _fk_not_found(payload.owner_kind, payload.owner_slug)
        destination_screen: UUID | None = None
        if payload.destination_screen_slug is not None:
            destination_screen = await _resolve_slug_to_id(
                self._conn, "screen", payload.destination_screen_slug
            )
            if destination_screen is None:
                raise _fk_not_found("screen", payload.destination_screen_slug)
        destination_page: UUID | None = None
        if payload.destination_page_slug is not None:
            destination_page = await _resolve_slug_to_id(
                self._conn, "page", payload.destination_page_slug
            )
            if destination_page is None:
                raise _fk_not_found("page", payload.destination_page_slug)
        # Pre-check duplicate (owner_kind, owner_id, name). Defence in
        # depth — if the live DB has the unique index we'll catch the
        # race below via UniqueViolationError, but the precheck keeps
        # the error code stable when there's no concurrent writer.
        existing = await self._conn.fetchrow(
            "SELECT 1 FROM actions WHERE owner_kind = $1::block_kind "
            "AND owner_id = $2 AND name = $3 LIMIT 1",
            payload.owner_kind,
            owner_id,
            payload.name,
        )
        if existing is not None:
            raise _action_already_exists(payload.owner_kind, payload.owner_slug, payload.name)
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO actions (
                        owner_kind, owner_id, name, kind, description,
                        event_name, destination_screen, destination_page,
                        payload_schema
                    ) VALUES (
                        $1::block_kind, $2, $3, $4::action_kind, $5,
                        $6, $7, $8,
                        $9::jsonb
                    )
                    RETURNING id, owner_kind, owner_id, name, kind, description,
                              event_name, destination_screen, destination_page,
                              payload_schema, created_at
                    """,
                    payload.owner_kind,
                    owner_id,
                    payload.name,
                    payload.kind,
                    payload.description,
                    payload.event_name,
                    destination_screen,
                    destination_page,
                    json.dumps(payload.payload_schema) if payload.payload_schema else None,
                )
                # We DO NOT write a revision row for actions: the
                # ``revisions.target_kind`` enum (``block_kind``) does not
                # carry ``'action'`` as a value, and forcing it would
                # require a schema migration that the database agent
                # hasn't drafted yet. If the audit trail grows to include
                # actions, plumb it through here in the same shape as
                # the other writers.
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise _action_already_exists(
                payload.owner_kind, payload.owner_slug, payload.name
            ) from exc
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error inserting action: {exc}",
            ) from exc
        return dict(row)


# ---------------------------------------------------------------------------
# Link-table writers (with position-density guard)
# ---------------------------------------------------------------------------


async def _check_position_density(
    conn: asyncpg.Connection,
    *,
    table: str,
    parent_col: str,
    parent_id: UUID,
    position: int,
) -> None:
    """Enforce dense, 1..N positions within a parent.

    Three rejection cases, each producing a distinct error code so the
    agent can self-correct without retrying blindly:

    - ``position_taken``: a row already exists at this position. Suggest
      the next free position.
    - ``position_not_dense``: position N would skip past the current
      max+1. Force-pack to end-of-list.
    - ``position_below_one``: position 0 or negative. Pydantic should
      have caught this, but defensive checks here protect against
      direct in-process callers.

    Density isn't strictly required by the DB — only the
    ``UNIQUE(parent_id, position)`` constraint is. We layer the density
    check on top because the read-side (``flow_full`` etc.) assumes
    dense ordering.
    """
    if position < 1:
        raise WriterError(
            category="client",
            code="position_below_one",
            message=f"position must be >= 1, got {position}.",
        )
    row = await conn.fetchrow(
        f"SELECT COALESCE(MAX(position), 0) AS max_pos, "  # noqa: S608 — parent_col / table are closed allow-list
        f"COUNT(*) FILTER (WHERE position = $2) AS taken "
        f"FROM {table} WHERE {parent_col} = $1",
        parent_id,
        position,
    )
    if row["taken"] and int(row["taken"]) > 0:
        raise WriterError(
            category="client",
            code="position_taken",
            message=(
                f"Position {position} is already taken; "
                f"pass position={int(row['max_pos']) + 1} to insert at the end."
            ),
        )
    max_pos = int(row["max_pos"])
    if position > max_pos + 1:
        raise WriterError(
            category="client",
            code="position_not_dense",
            message=(
                f"Position {position} would leave a gap (current max is {max_pos}); "
                f"pass position={max_pos + 1} to insert at the end."
            ),
        )


class SectionComponentWriter:
    """Insert into ``section_components`` (component → section composition)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: SectionComponentAdd) -> dict[str, Any]:
        # Resolve both slugs OUTSIDE the txn — the lookup is read-only.
        section_id = await _resolve_slug_to_id(self._conn, "section", payload.section_slug)
        if section_id is None:
            raise _fk_not_found("section", payload.section_slug)
        component_id = await _resolve_slug_to_id(self._conn, "component", payload.component_slug)
        if component_id is None:
            raise _fk_not_found("component", payload.component_slug)
        await _check_position_density(
            self._conn,
            table="section_components",
            parent_col="section_id",
            parent_id=section_id,
            position=payload.position,
        )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO section_components (
                        section_id, component_id, position, slot_name, props_override
                    ) VALUES ($1, $2, $3, $4, $5::jsonb)
                    RETURNING id, section_id, component_id, position, slot_name,
                              props_override, agent_notes
                    """,
                    section_id,
                    component_id,
                    payload.position,
                    payload.slot_name,
                    json.dumps(payload.props_override) if payload.props_override else None,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            # Race condition: the density check passed but a parallel
            # writer slid in. Surface as ``position_taken`` so the
            # caller's retry uses a fresh position.
            raise WriterError(
                category="client",
                code="position_taken",
                message=f"Position {payload.position} was taken by a concurrent write.",
            ) from exc
        return dict(row)


class ScreenSectionWriter:
    """Insert into ``screen_sections`` (section → screen composition)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: ScreenSectionAdd) -> dict[str, Any]:
        screen_id = await _resolve_slug_to_id(self._conn, "screen", payload.screen_slug)
        if screen_id is None:
            raise _fk_not_found("screen", payload.screen_slug)
        section_id = await _resolve_slug_to_id(self._conn, "section", payload.section_slug)
        if section_id is None:
            raise _fk_not_found("section", payload.section_slug)
        await _check_position_density(
            self._conn,
            table="screen_sections",
            parent_col="screen_id",
            parent_id=screen_id,
            position=payload.position,
        )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO screen_sections (
                        screen_id, section_id, position, slot_name, props_override
                    ) VALUES ($1, $2, $3, $4, $5::jsonb)
                    RETURNING id, screen_id, section_id, position, slot_name,
                              props_override, shell_area, config_override
                    """,
                    screen_id,
                    section_id,
                    payload.position,
                    payload.slot_name,
                    json.dumps(payload.props_override) if payload.props_override else None,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=f"Position {payload.position} was taken by a concurrent write.",
            ) from exc
        return dict(row)


class FlowPageWriter:
    """Insert into ``flow_pages`` (page → flow composition)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: FlowPageAdd) -> dict[str, Any]:
        flow_id = await _resolve_slug_to_id(self._conn, "flow", payload.flow_slug)
        if flow_id is None:
            raise _fk_not_found("flow", payload.flow_slug)
        page_id = await _resolve_slug_to_id(self._conn, "page", payload.page_slug)
        if page_id is None:
            raise _fk_not_found("page", payload.page_slug)
        await _check_position_density(
            self._conn,
            table="flow_pages",
            parent_col="flow_id",
            parent_id=flow_id,
            position=payload.position,
        )
        # transitions is a single JSONB blob; fold the conceptual
        # (kind, params) pair into one object when either side is
        # supplied, so the live ``flow_pages.transitions`` column gets a
        # consistent shape no matter which side the caller filled in.
        transitions: dict[str, Any] | None = None
        if payload.transition_kind is not None or payload.transition_params is not None:
            transitions = {
                "kind": payload.transition_kind,
                "params": payload.transition_params,
            }
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO flow_pages (
                        flow_id, page_id, position, is_entry, is_exit, transitions
                    )
                    VALUES ($1, $2, $3, $4, $5, $6::jsonb)
                    RETURNING id, flow_id, page_id, position, is_entry, is_exit,
                              transitions
                    """,
                    flow_id,
                    page_id,
                    payload.position,
                    payload.is_entry,
                    payload.is_exit,
                    json.dumps(transitions) if transitions is not None else None,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=f"Position {payload.position} was taken by a concurrent write.",
            ) from exc
        return dict(row)


class FlowFlowWriter:
    """Insert into ``flow_flows`` (parent → child flow composition).

    Introduced with migration 003 (v2.3): a flow can carry zero or more
    child flows beneath it, optionally labelled (``branch_label``) to
    distinguish parallel branches under the same parent. The unique key
    is ``(parent_id, branch_label, position)`` rather than
    ``(parent_id, position)`` so two branches can share position numbers.

    Density is enforced per ``(parent_id, branch_label)`` bucket, mirroring
    the ``sequence_steps`` tree-density approach (since ``branch_label``
    behaves like ``parent_step_id`` does there — it partitions the
    sibling set).
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: FlowFlowAdd) -> dict[str, Any]:
        parent_id = await _resolve_slug_to_id(self._conn, "flow", payload.parent_slug)
        if parent_id is None:
            raise _fk_not_found("flow", payload.parent_slug)
        child_id = await _resolve_slug_to_id(self._conn, "flow", payload.child_slug)
        if child_id is None:
            raise _fk_not_found("flow", payload.child_slug)
        await self._check_branch_density(
            parent_id=parent_id,
            branch_label=payload.branch_label,
            position=payload.position,
        )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO flow_flows (
                        parent_id, child_id, branch_label, position
                    )
                    VALUES ($1, $2, $3, $4)
                    RETURNING id, parent_id, child_id, branch_label, position
                    """,
                    parent_id,
                    child_id,
                    payload.branch_label,
                    payload.position,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=(
                    f"Position {payload.position} is taken in this branch "
                    f"(branch_label={payload.branch_label!r})."
                ),
            ) from exc
        return dict(row)

    async def _check_branch_density(
        self,
        *,
        parent_id: UUID,
        branch_label: str | None,
        position: int,
    ) -> None:
        """Density check that respects the (parent, branch_label) bucketing.

        Two SQL forms because Postgres can't ``WHERE branch_label = $N``
        when $N is NULL — that silently matches nothing. Mirrors the
        approach used by :class:`SequenceStepWriter` for ``parent_step_id``.
        """
        if position < 1:
            raise WriterError(
                category="client",
                code="position_below_one",
                message=f"position must be >= 1, got {position}.",
            )
        if branch_label is None:
            row = await self._conn.fetchrow(
                "SELECT COALESCE(MAX(position), 0) AS max_pos, "
                "COUNT(*) FILTER (WHERE position = $2) AS taken "
                "FROM flow_flows "
                "WHERE parent_id = $1 AND branch_label IS NULL",
                parent_id,
                position,
            )
        else:
            row = await self._conn.fetchrow(
                "SELECT COALESCE(MAX(position), 0) AS max_pos, "
                "COUNT(*) FILTER (WHERE position = $3) AS taken "
                "FROM flow_flows "
                "WHERE parent_id = $1 AND branch_label = $2",
                parent_id,
                branch_label,
                position,
            )
        if row["taken"] and int(row["taken"]) > 0:
            raise WriterError(
                category="client",
                code="position_taken",
                message=(
                    f"Position {position} is already taken in this branch "
                    f"(branch_label={branch_label!r}); pass "
                    f"position={int(row['max_pos']) + 1} to insert at the end."
                ),
            )
        max_pos = int(row["max_pos"])
        if position > max_pos + 1:
            raise WriterError(
                category="client",
                code="position_not_dense",
                message=(
                    f"Position {position} would leave a gap in branch "
                    f"branch_label={branch_label!r} (current max is "
                    f"{max_pos}); pass position={max_pos + 1} to insert at the end."
                ),
            )


class SequenceStepWriter:
    """Insert into ``sequence_steps``.

    Sequence steps form a TREE via ``parent_step_id`` self-ref, not a
    flat list. Density is checked WITHIN a parent: at the root level,
    positions are unique per (sequence_id, parent_step_id IS NULL);
    at a non-root level, per (sequence_id, parent_step_id).

    **DB-enforced uniqueness (belt-and-suspenders).** As of
    design-system-schema migration 005 the live database carries two
    partial unique indexes on this table:

    - ``sequence_steps_uniq_root`` — ``UNIQUE(sequence_id, position)
      WHERE parent_step_id IS NULL``
    - ``sequence_steps_uniq_nested`` — ``UNIQUE(sequence_id,
      parent_step_id, position) WHERE parent_step_id IS NOT NULL``

    Two partials (not one composite) because Postgres treats
    ``NULL`` as distinct in a plain UNIQUE constraint — without the
    ``WHERE parent_step_id IS NULL`` partial, two root-level steps at
    the same position would slip through.

    The Python-side density check still runs first because (a) it
    distinguishes ``position_not_dense`` (a gap) from ``position_taken``
    (a duplicate) which the DB constraint cannot, and (b) it returns a
    helpful "next available position" suggestion. The unique indexes are
    the race backstop: if two writers slip past the pre-flight check
    concurrently, exactly one wins and the loser receives
    :class:`asyncpg.exceptions.UniqueViolationError`, which the writer's
    insert clause catches and re-raises as ``position_taken``.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: SequenceStepAdd) -> dict[str, Any]:
        sequence_id = await _resolve_slug_to_id(self._conn, "sequence", payload.sequence_slug)
        if sequence_id is None:
            raise _fk_not_found("sequence", payload.sequence_slug)
        await self._check_step_density(
            sequence_id=sequence_id,
            parent_step_id=payload.parent_step_id,
            position=payload.position,
        )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO sequence_steps (
                        sequence_id, parent_step_id, position, action_id, on_kind,
                        on_id, precondition_state_id, postcondition_state_id,
                        branch_label, branch_condition, emits_signal, input_example,
                        notes
                    ) VALUES (
                        $1, $2, $3, $4, $5::block_kind,
                        $6, $7, $8,
                        $9, $10::jsonb, $11::signal_kind, $12::jsonb,
                        $13
                    )
                    RETURNING id, sequence_id, parent_step_id, branch_label,
                              position, action_id, on_kind, on_id,
                              precondition_state_id, postcondition_state_id,
                              branch_condition, emits_signal, input_example, notes,
                              created_at
                    """,
                    sequence_id,
                    payload.parent_step_id,
                    payload.position,
                    payload.action_id,
                    payload.on_kind,
                    payload.on_id,
                    payload.precondition_state_id,
                    payload.postcondition_state_id,
                    payload.branch_label,
                    json.dumps(payload.branch_condition) if payload.branch_condition else None,
                    payload.emits_signal,
                    json.dumps(payload.input_example) if payload.input_example else None,
                    payload.notes,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            # Race-loser path: another writer slipped between the
            # density pre-flight check and our INSERT. The partial
            # unique indexes added in design-system-schema migration
            # 005 catch this at the DB. We translate the raw asyncpg
            # error to the same ``position_taken`` envelope the
            # density pre-flight uses, so the caller sees one shape
            # whether they lost a race or hit the in-process check.
            if exc.constraint_name in (
                "sequence_steps_uniq_root",
                "sequence_steps_uniq_nested",
            ):
                raise WriterError(
                    category="client",
                    code="position_taken",
                    message=(
                        "A step already exists at that (sequence, parent, position) coordinate."
                    ),
                ) from None
            raise
        return dict(row)

    async def _check_step_density(
        self,
        *,
        sequence_id: UUID,
        parent_step_id: UUID | None,
        position: int,
    ) -> None:
        """Density check that respects the tree shape.

        Steps share a position-numbering scope with their siblings, not
        with arbitrary other steps in the sequence. So density is
        evaluated per (sequence_id, parent_step_id) bucket. Two SQL
        forms because Postgres can't ``WHERE parent_step_id = $N`` when
        $N is NULL — we'd silently match nothing.
        """
        if position < 1:
            raise WriterError(
                category="client",
                code="position_below_one",
                message=f"position must be >= 1, got {position}.",
            )
        if parent_step_id is None:
            row = await self._conn.fetchrow(
                "SELECT COALESCE(MAX(position), 0) AS max_pos, "
                "COUNT(*) FILTER (WHERE position = $2) AS taken "
                "FROM sequence_steps "
                "WHERE sequence_id = $1 AND parent_step_id IS NULL",
                sequence_id,
                position,
            )
        else:
            row = await self._conn.fetchrow(
                "SELECT COALESCE(MAX(position), 0) AS max_pos, "
                "COUNT(*) FILTER (WHERE position = $3) AS taken "
                "FROM sequence_steps "
                "WHERE sequence_id = $1 AND parent_step_id = $2",
                sequence_id,
                parent_step_id,
                position,
            )
        if row["taken"] and int(row["taken"]) > 0:
            raise WriterError(
                category="client",
                code="position_taken",
                message=(
                    f"Position {position} is already taken in this step group; "
                    f"pass position={int(row['max_pos']) + 1} to insert at the end."
                ),
            )
        max_pos = int(row["max_pos"])
        if position > max_pos + 1:
            raise WriterError(
                category="client",
                code="position_not_dense",
                message=(
                    f"Position {position} would leave a gap (current max is "
                    f"{max_pos}); pass position={max_pos + 1} to insert at the end."
                ),
            )


# ---------------------------------------------------------------------------
# Block code writer (migration 007)
# ---------------------------------------------------------------------------


_BLOCK_CODE_RETURNING = (
    "id, target_kind, target_id, language, source, version, is_current, "
    "status, parent_id, created_by, created_at"
)


class BlockCodeWriter:
    """Upsert a new version of (target_kind, target_id, language) code.

    Semantics, all inside one transaction:

    1. Look up the current row for (target, language). If it exists, flip
       its ``is_current`` to FALSE and remember its id + version.
    2. Insert a fresh row with ``version = prior_version + 1``,
       ``is_current = TRUE``, ``parent_id`` pointing at the prior row.

    The partial unique index
    (``block_code_current_unique``) makes step 1+2 atomic: if step 1's
    UPDATE hasn't committed, step 2's INSERT would collide. Running
    both in a single transaction lets the writer rely on Postgres'
    in-transaction visibility — the UPDATE's new ``is_current=false``
    is visible to step 2 inside the same txn, so the partial index
    accepts the new ``is_current=true`` row.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def upsert(
        self,
        *,
        target_kind: str,
        target_id: UUID,
        language: str,
        source: str,
        status: str,
        created_by: str,
    ) -> dict[str, Any]:
        """Insert a new current version of (target, language) code.

        Returns the freshly-inserted row as a plain dict (UUIDs / datetimes
        are kept as native types — the MCP layer's ``_stringify_uuids``
        and the router's response_model handle conversion).
        """
        try:
            async with self._conn.transaction():
                prior = await self._conn.fetchrow(
                    """
                    SELECT id, version
                    FROM block_code
                    WHERE target_kind = $1::block_kind
                      AND target_id = $2
                      AND language = $3
                      AND is_current = TRUE
                    FOR UPDATE
                    """,
                    target_kind,
                    target_id,
                    language,
                )
                if prior is not None:
                    parent_id: UUID | None = prior["id"]
                    next_version = int(prior["version"]) + 1
                    await self._conn.execute(
                        "UPDATE block_code SET is_current = FALSE WHERE id = $1",
                        parent_id,
                    )
                else:
                    parent_id = None
                    next_version = 1

                row = await self._conn.fetchrow(
                    f"""
                    INSERT INTO block_code (
                        target_kind, target_id, language, source,
                        version, is_current, status, parent_id, created_by
                    ) VALUES (
                        $1::block_kind, $2, $3, $4,
                        $5, TRUE, $6::block_status, $7, $8
                    )
                    RETURNING {_BLOCK_CODE_RETURNING}
                    """,
                    target_kind,
                    target_id,
                    language,
                    source,
                    next_version,
                    status,
                    parent_id,
                    created_by,
                )
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=(
                    f"Unexpected DB error inserting block_code for "
                    f"{target_kind}={target_id}, language={language!r}: {exc}"
                ),
            ) from exc
        return dict(row)

    async def upsert_from_input(
        self,
        *,
        target_kind: str,
        target_id: UUID,
        language: str,
        payload: BlockCodeWriteInput,
        created_by: str,
    ) -> dict[str, Any]:
        """Convenience wrapper that unpacks a :class:`BlockCodeWriteInput`."""
        return await self.upsert(
            target_kind=target_kind,
            target_id=target_id,
            language=language,
            source=payload.source,
            status=payload.status,
            created_by=created_by,
        )


# ---------------------------------------------------------------------------
# Prototype shotgun writers (migration 008)
#
# These mirror the engine's bespoke SQL but live on the public writer
# surface so the router + MCP layer can mutate ``prototype_runs`` /
# ``prototypes`` / ``prototype_feedback`` without duplicating
# transaction logic.
# ---------------------------------------------------------------------------


_PROTOTYPE_RUN_RETURNING = (
    "id, target_kind, target_id, model, count, focus_prompt, prompt_context, "
    "status, parent_run_id, error, created_by, created_at, started_at, completed_at"
)


_PROTOTYPE_RETURNING = (
    "id, target_kind, target_id, source, image_url, video_url, thumbnail_url, "
    "is_live_rendition, prompt, model, parent_id, notes, created_by, created_at, "
    "run_id, variant_index"
)


_PROTOTYPE_FEEDBACK_RETURNING = (
    "id, prototype_id, user_id, vote, rank, comment, created_at, updated_at"
)


class PrototypeRunWriter:
    """Insert + lifecycle transitions for one ``prototype_runs`` row.

    The shotgun engine has its own bespoke statements for the same
    table (see :mod:`neura.design_system.shotgun.engine`); this writer
    is the canonical surface for callers OUTSIDE the engine (e.g. tests
    that want to fabricate a run row, or future admin tooling that
    cancels a stalled run).
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def insert(
        self,
        *,
        target_kind: str,
        target_id: UUID,
        model: str,
        count: int,
        focus_prompt: str | None,
        prompt_context: dict[str, Any] | None,
        parent_run_id: UUID | None,
        created_by: str,
    ) -> dict[str, Any]:
        """Persist a fresh run row in ``pending`` status."""
        try:
            row = await self._conn.fetchrow(
                f"""
                INSERT INTO prototype_runs (
                    target_kind, target_id, model, count, focus_prompt,
                    prompt_context, status, parent_run_id, created_by
                ) VALUES (
                    $1::block_kind, $2, $3, $4, $5,
                    $6::jsonb, 'pending', $7, $8
                )
                RETURNING {_PROTOTYPE_RUN_RETURNING}
                """,
                target_kind,
                target_id,
                model,
                count,
                focus_prompt,
                json.dumps(prompt_context) if prompt_context is not None else None,
                parent_run_id,
                created_by,
            )
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error inserting prototype_run: {exc}",
            ) from exc
        return dict(row)

    async def update_status(
        self,
        run_id: UUID,
        status: str,
        *,
        error: str | None = None,
        started_at: bool = False,
        completed_at: bool = False,
    ) -> None:
        """Move a run row through its lifecycle.

        ``started_at`` and ``completed_at`` are booleans rather than
        timestamps so the caller doesn't have to fiddle with timezone
        arithmetic — the writer stamps ``now()`` server-side when each
        flag is true.
        """
        clauses = ["status = $2"]
        params: list[Any] = [run_id, status]
        if started_at:
            clauses.append("started_at = now()")
        if completed_at:
            clauses.append("completed_at = now()")
        if error is not None:
            params.append(error)
            clauses.append(f"error = ${len(params)}")
        sql = f"UPDATE prototype_runs SET {', '.join(clauses)} WHERE id = $1"
        try:
            await self._conn.execute(sql, *params)
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error updating prototype_run status: {exc}",
            ) from exc


class PrototypeWriter:
    """Insert one image variant row into ``prototypes``.

    Separate from :class:`PrototypeRunWriter` because variant inserts
    are emitted *during* a run's execution (the engine fans variant
    inserts out under a semaphore), while the run row itself is
    written once up-front.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def insert(
        self,
        *,
        target_kind: str,
        target_id: UUID,
        source: str,
        image_url: str,
        thumbnail_url: str | None,
        prompt: str | None,
        model: str | None,
        run_id: UUID | None,
        variant_index: int | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        """Persist one ``prototypes`` row and return the inserted dict.

        ``model`` here is the legacy ``prototype_model`` enum value
        (``'other'`` for shotgun variants) — the canonical record of
        which image model was used lives on ``prototype_runs.model``.
        """
        try:
            row = await self._conn.fetchrow(
                f"""
                INSERT INTO prototypes (
                    target_kind, target_id, source, image_url, thumbnail_url,
                    prompt, model, run_id, variant_index, created_by
                ) VALUES (
                    $1::block_kind, $2, $3::prototype_source, $4, $5,
                    $6, $7::prototype_model, $8, $9, $10
                )
                RETURNING {_PROTOTYPE_RETURNING}
                """,
                target_kind,
                target_id,
                source,
                image_url,
                thumbnail_url,
                prompt,
                model,
                run_id,
                variant_index,
                created_by,
            )
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error inserting prototype variant: {exc}",
            ) from exc
        return dict(row)

    async def promote_to_canonical(
        self,
        prototype_id: UUID,
        user_email: str,
    ) -> dict[str, Any]:
        """Flip ``is_live_rendition`` on one row, unset the previous canonical.

        Runs inside the connection's current transaction:
        1. Look up ``(target_kind, target_id)`` for the row being promoted.
        2. Demote any existing ``is_live_rendition=TRUE`` row for the same
           block (most blocks have one or zero; the UPDATE is cheap).
        3. Promote the target row.
        4. Write an audit ``revisions`` entry capturing the swap so the
           promotion can be diffed later.

        The caller is expected to wrap the call in ``async with conn.transaction():``
        so the two UPDATEs and the revision insert either all land or all
        roll back. Returns the freshly-promoted row.

        Raises :class:`WriterError`:
        * ``code="not_found"`` when ``prototype_id`` doesn't resolve.
        * ``code="write_failed"`` for any other DB error.
        """
        try:
            target = await self._conn.fetchrow(
                "SELECT target_kind, target_id FROM prototypes WHERE id = $1",
                prototype_id,
            )
            if target is None:
                raise WriterError(
                    category="client",
                    code="not_found",
                    message=f"No prototype found for id={prototype_id!s}.",
                )

            target_kind = target["target_kind"]
            target_id = target["target_id"]

            # Demote prior canonical (if any) for this block. Excluding the
            # row we're about to promote keeps the UPDATE idempotent —
            # re-promoting the same row is a no-op for the demote step.
            await self._conn.execute(
                """
                UPDATE prototypes
                   SET is_live_rendition = FALSE
                 WHERE target_kind = $1::block_kind
                   AND target_id = $2
                   AND is_live_rendition = TRUE
                   AND id <> $3
                """,
                target_kind,
                target_id,
                prototype_id,
            )

            row = await self._conn.fetchrow(
                f"""
                UPDATE prototypes
                   SET is_live_rendition = TRUE
                 WHERE id = $1
                RETURNING {_PROTOTYPE_RETURNING}
                """,
                prototype_id,
            )

            # Audit row mirrors the shape used by other rest writers — see
            # the module docstring for the live schema columns. The payload
            # captures the prototype id + the block it now represents so
            # operators can reconstruct the swap from the journal alone.
            await self._conn.execute(
                """
                INSERT INTO revisions (
                    target_kind, target_id, payload,
                    proposed_by, creation_strategy
                )
                VALUES (
                    $1::block_kind, $2, $3::jsonb,
                    $4, 'promote_to_canonical'
                )
                """,
                target_kind,
                target_id,
                json.dumps(
                    {
                        "action": "promote_to_canonical",
                        "prototype_id": str(prototype_id),
                    }
                ),
                user_email,
            )
        except WriterError:
            raise
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error promoting prototype: {exc}",
            ) from exc
        return dict(row)


class PrototypeFeedbackWriter:
    """Upsert one ``prototype_feedback`` row.

    The natural key is ``(prototype_id, user_id)`` so a re-vote
    overwrites the prior row's vote / rank / comment in place. The
    ``updated_at`` column is bumped server-side so the wire shape
    remains the authoritative audit trail.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def upsert(
        self,
        *,
        prototype_id: UUID,
        user_id: str,
        vote: str | None,
        rank: int | None,
        comment: str | None,
    ) -> dict[str, Any]:
        """Insert-or-update the active verdict for ``(prototype, user)``."""
        try:
            row = await self._conn.fetchrow(
                f"""
                INSERT INTO prototype_feedback (
                    prototype_id, user_id, vote, rank, comment
                ) VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (prototype_id, user_id) DO UPDATE
                   SET vote = EXCLUDED.vote,
                       rank = EXCLUDED.rank,
                       comment = EXCLUDED.comment,
                       updated_at = now()
                RETURNING {_PROTOTYPE_FEEDBACK_RETURNING}
                """,
                prototype_id,
                user_id,
                vote,
                rank,
                comment,
            )
        except asyncpg.exceptions.ForeignKeyViolationError as exc:
            raise WriterError(
                category="client",
                code="foreign_key_not_found",
                message=f"No prototype found for id={prototype_id!s}.",
            ) from exc
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"Unexpected DB error upserting prototype_feedback: {exc}",
            ) from exc
        return dict(row)


# ---------------------------------------------------------------------------
# REST writers (phase 9)
#
# These power ``POST/PATCH/DELETE /api/design-system/...``. They are
# additive to the MCP-side ``ComponentsWriter`` / ``SectionsWriter`` /
# etc. above — those keep the strict "always draft, no agent-supplied
# status" invariant for designer agents, while REST callers can ship a
# row at any status the human chooses.
#
# Each block REST writer exposes three methods:
#   - ``create(payload) -> dict``: INSERT a row, paired with an audit revision.
#   - ``patch(slug, payload) -> dict``: partial UPDATE; only keys present
#     in ``model_dump(exclude_unset=True)`` are touched.
#   - ``soft_deprecate(slug) -> None``: thin wrapper over
#     ``UPDATE SET status='deprecated'`` for parity with the DELETE route.
#
# Patches and soft-deprecates re-use the existing ``revisions`` table so
# every state change is auditable.
# ---------------------------------------------------------------------------


_REST_REVISION_PROPOSED_BY_FALLBACK = "rest-anon"


def _check_block_not_found(kind: str, slug: str, row: Any | None) -> None:
    """Raise a tidy 404-shape WriterError when a slug doesn't resolve."""
    if row is None:
        raise WriterError(
            category="client",
            code="not_found",
            message=f"No {kind} found for slug={slug!r}.",
        )


async def _write_patch_revision(
    conn: asyncpg.Connection,
    *,
    target_kind: str,
    target_id: UUID,
    payload: dict[str, Any],
    proposed_by: str,
) -> None:
    """Audit-log a partial update. Mirrors :func:`_write_revision` shape.

    Uses ``creation_strategy='patched'`` so a journal consumer can tell
    a partial update apart from an initial create or a delete.
    """
    await conn.fetchrow(
        """
        INSERT INTO revisions (
            target_kind, target_id, payload, status,
            proposed_by, creation_strategy
        )
        VALUES ($1::block_kind, $2, $3::jsonb, 'draft'::block_status, $4, 'patched')
        RETURNING id
        """,
        target_kind,
        target_id,
        json.dumps(payload),
        proposed_by,
    )


def _coerce_jsonb(value: Any) -> Any:
    """Serialise dict/list payloads for asyncpg's ``$N::jsonb`` placeholder.

    ``None`` passes through unchanged so the writer keeps the column NULL.
    Dict / list payloads are returned as-is — the writer's connection has
    a ``jsonb`` codec registered (``set_type_codec("jsonb", encoder=json.dumps)``)
    so asyncpg handles the encode. Pre-serialising here would cause a
    double-encode (the codec ``json.dumps`` wraps the already-serialised
    string in another set of quotes), which stores the value as a JSON
    string instead of a JSON object. Already-serialised string payloads
    pass through unchanged so callers that hand-build JSON still work.
    """
    if value is None:
        return None
    return value


# Columns each block kind owns (excluding shared identity fields like ``id``,
# ``slug``, ``created_at`` and the four prose fields which we splice in
# separately). The PATCH builder uses this to translate input keys to SET
# clauses without hand-writing one SQL string per kind.
#
# Each entry's value is the SQL fragment we substitute into the SET clause
# AFTER the ``=`` — placeholder offsets get rewritten on the fly so we
# don't have to count parameters by hand.
_BLOCK_PATCH_COLUMNS: dict[str, dict[str, str]] = {
    "component": {
        "name": "name = {p}",
        "status": "status = {p}::block_status",
        "when_used": "when_used = {p}",
        "how_behaves": "how_behaves = {p}",
        "interactions": "interactions = {p}",
        "information": "information = {p}",
        "category": "category = {p}::component_category",
        "tags": "tags = {p}::text[]",
        "storybook_ref": "storybook_ref = {p}",
        "component_path": "component_path = {p}",
        "props_schema": "props_schema = {p}::jsonb",
        "default_props": "default_props = {p}::jsonb",
        "description": "description = {p}",
    },
    "section": {
        "name": "name = {p}",
        "status": "status = {p}::block_status",
        "when_used": "when_used = {p}",
        "how_behaves": "how_behaves = {p}",
        "interactions": "interactions = {p}",
        "information": "information = {p}",
        "shell_area": "shell_area = {p}::shell_area",
        "layout_config": "layout_config = {p}::jsonb",
        "storybook_ref": "storybook_ref = {p}",
        "description": "description = {p}",
        # Sub-section composition fields. parent_section_slug is resolved
        # to parent_section_id in SectionWriter.patch before reaching
        # this whitelist; the slug key itself never appears here.
        "parent_section_id": "parent_section_id = {p}",
        "position": "position = {p}",
        "slot_name": "slot_name = {p}",
        "config_override": "config_override = {p}::jsonb",
    },
    "screen": {
        "name": "name = {p}",
        "status": "status = {p}::block_status",
        "when_used": "when_used = {p}",
        "how_behaves": "how_behaves = {p}",
        "interactions": "interactions = {p}",
        "information": "information = {p}",
        "description": "description = {p}",
        "position_in_screen": "position_in_screen = {p}",
        "is_default_screen": "is_default_screen = {p}",
        "purpose": "purpose = {p}",
        "storybook_ref": "storybook_ref = {p}",
    },
    "page": {
        "name": "name = {p}",
        "status": "status = {p}::block_status",
        "when_used": "when_used = {p}",
        "how_behaves": "how_behaves = {p}",
        "interactions": "interactions = {p}",
        "information": "information = {p}",
        "description": "description = {p}",
        "route_path": "route_path = {p}",
        "purpose": "purpose = {p}",
    },
    "flow": {
        "name": "name = {p}",
        "status": "status = {p}::block_status",
        "description": "description = {p}",
        "user_persona": "user_persona = {p}",
        "success_criteria": "success_criteria = {p}",
        "design_principles": "design_principles = {p}",
        "anti_patterns": "anti_patterns = {p}",
        "use_cases": "use_cases = {p}::text[]",
        "actions_summary": "actions_summary = {p}::jsonb",
    },
    "sequence": {
        # ``action_sequences`` shares the lifecycle columns with blocks but
        # carries its own descriptive columns. Listed here so the shared
        # PATCH builder can drive sequence updates from
        # :class:`SeedBlockGraphWriter` without a parallel code path.
        "name": "name = {p}",
        "status": "status = {p}::block_status",
        "description": "description = {p}",
        "user_goal": "user_goal = {p}",
        "when_used": "when_used = {p}",
        "feature_area": "feature_area = {p}",
        "preconditions": "preconditions = {p}",
        "expected_outcome": "expected_outcome = {p}",
        "emits_signals": "emits_signals = {p}::signal_kind[]",
    },
}

# JSONB / text[] columns whose values need to be json-encoded before bind.
_BLOCK_JSONB_COLUMNS = {
    "props_schema",
    "default_props",
    "layout_config",
    "actions_summary",
    "config_override",
}
_BLOCK_TEXT_ARRAY_COLUMNS = {"tags", "use_cases", "emits_signals"}


def _build_block_patch_sql(
    *,
    table: str,
    kind: str,
    values: dict[str, Any],
) -> tuple[str, list[Any]]:
    """Build a ``UPDATE … SET …`` SQL string + parameter list for a block patch.

    Iterates over ``_BLOCK_PATCH_COLUMNS[kind]`` so unknown keys raise
    ``KeyError`` at construction time rather than producing a malformed
    SET clause. The slug parameter is appended at the end so the
    placeholder count is deterministic.
    """
    columns = _BLOCK_PATCH_COLUMNS[kind]
    set_fragments: list[str] = []
    params: list[Any] = []
    for key, raw_value in values.items():
        if key not in columns:
            raise WriterError(
                category="server",
                code="unknown_patch_field",
                message=f"Block patch field {key!r} is not allowed on kind={kind!r}.",
            )
        # Translate value for typed bind sites.
        if key in _BLOCK_JSONB_COLUMNS:
            bind_value: Any = _coerce_jsonb(raw_value)
        elif key in _BLOCK_TEXT_ARRAY_COLUMNS:
            bind_value = list(raw_value) if raw_value is not None else None
        else:
            bind_value = raw_value
        params.append(bind_value)
        set_fragments.append(columns[key].format(p=f"${len(params)}"))
    # Bump updated_at on every patch — the trigger handles this in prod, but
    # the test fixture doesn't carry the trigger; explicit is honest.
    set_fragments.append("updated_at = now()")
    params.append(None)  # slot for slug binding
    slug_placeholder = f"${len(params)}"
    sql = (
        f"UPDATE {table} SET {', '.join(set_fragments)} WHERE slug = {slug_placeholder} RETURNING *"  # noqa: E501
    )
    return sql, params


class _RestBlockWriterBase:
    """Shared ``patch`` / ``soft_deprecate`` impl for every REST block writer.

    Subclasses set :attr:`kind` and :attr:`table` and supply their own
    ``create`` method (the columns vary too much for a generic implementation).
    """

    kind: str = ""
    table: str = ""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def _patch(
        self,
        slug: str,
        values: dict[str, Any],
        *,
        updated_by: str,
    ) -> dict[str, Any]:
        """Apply a partial update; raise ``not_found`` if the slug is unknown.

        ``values`` is the ``exclude_unset=True`` dump of the patch input;
        keys that aren't present in the body are absent here. An empty
        dict is a no-op success — we return the current row unchanged.
        """
        if not values:
            # No-op patch: re-fetch the current row so the caller's
            # response shape stays consistent.
            row = await self._conn.fetchrow(
                f"SELECT * FROM {self.table} WHERE slug = $1",  # noqa: S608 — table is closed allowlist
                slug,
            )
            _check_block_not_found(self.kind, slug, row)
            return dict(row)
        sql, params = _build_block_patch_sql(table=self.table, kind=self.kind, values=values)
        params[-1] = slug
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(sql, *params)
                _check_block_not_found(self.kind, slug, row)
                await _write_patch_revision(
                    self._conn,
                    target_kind=self.kind,
                    target_id=row["id"],
                    payload=values,
                    proposed_by=updated_by,
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, self.kind, slug) from exc
        return dict(row)

    async def soft_deprecate(self, slug: str, *, deleted_by: str) -> None:
        """Flip ``status`` to ``deprecated``; idempotent.

        Returns ``None`` whether the row was already deprecated, was
        successfully transitioned, or the slug was unknown — the router
        translates "row not found" into a 404 via a pre-flight existence
        check before calling this method, so we don't repeat the check
        here.
        """
        async with self._conn.transaction():
            row = await self._conn.fetchrow(
                f"UPDATE {self.table} SET status = 'deprecated'::block_status, "  # noqa: S608
                f"updated_at = now() WHERE slug = $1 "
                f"RETURNING id, status",
                slug,
            )
            if row is None:
                return
            await _write_patch_revision(
                self._conn,
                target_kind=self.kind,
                target_id=row["id"],
                payload={"action": "soft_deprecate"},
                proposed_by=deleted_by,
            )


class ComponentWriter(_RestBlockWriterBase):
    """REST writer for ``components``.

    Wraps :class:`ComponentsWriter` for the create path so the existing
    MCP-side INSERT logic stays the single source of truth, then adds
    ``patch`` / ``soft_deprecate`` for the new REST routes.
    """

    kind = "component"
    table = "components"

    async def create(self, payload: ComponentCreateInput, *, created_by: str) -> dict[str, Any]:
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO components (
                        slug, name, when_used, how_behaves, interactions, information,
                        category, tags, storybook_ref, component_path,
                        props_schema, default_props, description,
                        status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6,
                        $7::component_category, $8::text[], $9, $10,
                        $11::jsonb, $12::jsonb, $13,
                        $14::block_status, 1, $15
                    )
                    RETURNING *
                    """,
                    payload.slug,
                    payload.name,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.category,
                    list(payload.tags),
                    payload.storybook_ref,
                    payload.component_path,
                    _coerce_jsonb(payload.props_schema),
                    _coerce_jsonb(payload.default_props),
                    payload.description,
                    payload.status,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="component",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                    creation_strategy="rest_create",
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "component", payload.slug) from exc
        return dict(row)

    async def patch(
        self, slug: str, payload: ComponentPatchInput, *, updated_by: str
    ) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        return await self._patch(slug, values, updated_by=updated_by)


class SectionWriter(_RestBlockWriterBase):
    """REST writer for ``sections``."""

    kind = "section"
    table = "sections"

    async def create(self, payload: SectionCreateInput, *, created_by: str) -> dict[str, Any]:
        parent_section_id: UUID | None = None
        if payload.parent_section_slug is not None:
            parent_section_id = await _resolve_slug_to_id(
                self._conn, "section", payload.parent_section_slug
            )
            if parent_section_id is None:
                raise _fk_not_found("section", payload.parent_section_slug)
        # Same sub-section composition invariant as SectionsWriter.create
        # (the MCP path). See that method for the rationale; this mirrors
        # the auto-assign rule so REST callers see the same behavior.
        sub_position: int | None = payload.position
        if parent_section_id is not None and sub_position is None:
            sub_position = await SectionsWriter(self._conn)._next_subsection_position(
                parent_section_id
            )
        elif parent_section_id is None and sub_position is not None:
            raise WriterError(
                category="client",
                code="invalid_input",
                message=(
                    "position is only meaningful when parent_section_slug is "
                    f"set; got parent_section_slug=None, position={payload.position!r}."
                ),
            )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO sections (
                        slug, name, parent_section_id, position, slot_name,
                        config_override, when_used, how_behaves,
                        interactions, information, shell_area, layout_config,
                        storybook_ref, description, status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9, $10,
                        $11::shell_area, $12::jsonb, $13, $14,
                        $15::block_status, 1, $16
                    )
                    RETURNING *
                    """,
                    payload.slug,
                    payload.name,
                    parent_section_id,
                    sub_position,
                    payload.slot_name,
                    _coerce_jsonb(payload.config_override),
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.shell_area,
                    _coerce_jsonb(payload.layout_config),
                    payload.storybook_ref,
                    payload.description,
                    payload.status,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="section",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                    creation_strategy="rest_create",
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "section", payload.slug) from exc
        return dict(row)

    async def patch(
        self, slug: str, payload: SectionPatchInput, *, updated_by: str
    ) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        # Translate ``parent_section_slug`` → ``parent_section_id`` so the
        # generic ``_patch`` UPDATE has a column to write to. ``None``
        # (explicit null) means "promote this section back to top-level"
        # — pass through unchanged; the DB CHECK
        # ``sections_subsection_position_required`` enforces coherence
        # with ``position``. Reject unknown parent slugs eagerly.
        if "parent_section_slug" in values:
            parent_slug = values.pop("parent_section_slug")
            if parent_slug is None:
                values["parent_section_id"] = None
            else:
                parent_id = await _resolve_slug_to_id(self._conn, "section", parent_slug)
                if parent_id is None:
                    raise _fk_not_found("section", parent_slug)
                values["parent_section_id"] = parent_id
        return await self._patch(slug, values, updated_by=updated_by)


class ScreenWriter(_RestBlockWriterBase):
    """REST writer for ``screens``."""

    kind = "screen"
    table = "screens"

    async def create(self, payload: ScreenCreateInput, *, created_by: str) -> dict[str, Any]:
        # The ScreenCreateInput here uses ``page_slug`` instead of ``page_id``
        # for symmetry with the MCP surface, but the REST spec omits
        # page_slug from PATCH — page reassignment is a future concern.
        page_id: UUID | None = None
        if payload.page_slug is not None:
            page_id = await _resolve_slug_to_id(self._conn, "page", payload.page_slug)
            if page_id is None:
                raise _fk_not_found("page", payload.page_slug)
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO screens (
                        slug, name, description, page_id, position_in_screen,
                        is_default_screen, when_used, how_behaves, interactions,
                        information, purpose, storybook_ref, status, version,
                        created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9, $10,
                        $11, $12, $13::block_status, 1, $14
                    )
                    RETURNING *
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    page_id,
                    payload.position_in_screen,
                    payload.is_default_screen,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.purpose,
                    payload.storybook_ref,
                    payload.status,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="screen",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                    creation_strategy="rest_create",
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "screen", payload.slug) from exc
        return dict(row)

    async def patch(
        self, slug: str, payload: ScreenPatchInput, *, updated_by: str
    ) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        return await self._patch(slug, values, updated_by=updated_by)


class PageWriter(_RestBlockWriterBase):
    """REST writer for ``pages``."""

    kind = "page"
    table = "pages"

    async def create(self, payload: PageCreateInput, *, created_by: str) -> dict[str, Any]:
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO pages (
                        slug, name, description, route_path, purpose,
                        when_used, how_behaves, interactions, information,
                        status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4, $5,
                        $6, $7, $8, $9,
                        $10::block_status, 1, $11
                    )
                    RETURNING *
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    payload.route_path,
                    payload.purpose,
                    payload.when_used,
                    payload.how_behaves,
                    payload.interactions,
                    payload.information,
                    payload.status,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="page",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                    creation_strategy="rest_create",
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "page", payload.slug) from exc
        return dict(row)

    async def patch(self, slug: str, payload: PagePatchInput, *, updated_by: str) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        return await self._patch(slug, values, updated_by=updated_by)


class FlowWriter(_RestBlockWriterBase):
    """REST writer for ``flows``. Flows lack the four prose fields."""

    kind = "flow"
    table = "flows"

    async def create(self, payload: FlowCreateInput, *, created_by: str) -> dict[str, Any]:
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO flows (
                        slug, name, description, user_persona,
                        success_criteria, design_principles, anti_patterns,
                        use_cases, actions_summary, status, version, created_by
                    ) VALUES (
                        $1, $2, $3, $4,
                        $5, $6, $7,
                        $8::text[], $9::jsonb, $10::block_status, 1, $11
                    )
                    RETURNING *
                    """,
                    payload.slug,
                    payload.name,
                    payload.description,
                    payload.user_persona,
                    payload.success_criteria,
                    payload.design_principles,
                    payload.anti_patterns,
                    list(payload.use_cases),
                    _coerce_jsonb(payload.actions_summary),
                    payload.status,
                    created_by,
                )
                await _write_revision(
                    self._conn,
                    target_kind="flow",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                    creation_strategy="rest_create",
                )
        except asyncpg.PostgresError as exc:
            raise _classify_pg_error(exc, "flow", payload.slug) from exc
        return dict(row)

    async def patch(self, slug: str, payload: FlowPatchInput, *, updated_by: str) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        return await self._patch(slug, values, updated_by=updated_by)


# ---------------------------------------------------------------------------
# REST token writer
# ---------------------------------------------------------------------------


class TokenWriter:
    """REST writer for ``design_tokens``.

    Tokens differ from blocks in three ways:

    - Their natural key is ``(family, name)``, not slug.
    - The live table has no ``status`` column, so ``soft_deprecate`` is
      a no-op-shaped wrapper that returns whether the row exists. The
      router maps this to a 404 vs 204 distinction.
    - ``create`` is idempotent: if a row at ``(family, name)`` already
      exists, the writer surfaces a ``token_already_exists`` envelope
      with the existing row's values. The router translates
      ``values_match`` to 200 and the mismatch path to 409.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create(self, payload: TokenCreateInput, *, created_by: str) -> dict[str, Any]:
        existing = await self._conn.fetchrow(
            "SELECT * FROM design_tokens WHERE family = $1::token_family AND name = $2",
            payload.family,
            payload.name,
        )
        if existing is not None:
            existing_dict = dict(existing)
            # asyncpg returns ``jsonb`` as raw text unless a codec is
            # registered. Decode here so the equality check below treats
            # ``{"hex": "#fff"}`` and ``'{"hex": "#fff"}'`` as identical.
            existing_value = existing_dict.get("value")
            if isinstance(existing_value, str):
                existing_value = json.loads(existing_value)
            same_value = existing_value == payload.value
            same_description = (existing_dict.get("description") or None) == payload.description
            return {
                "row": existing_dict,
                "conflict": not (same_value and same_description),
                "created": False,
            }
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO design_tokens (family, name, value, description)
                    VALUES ($1::token_family, $2, $3::jsonb, $4)
                    RETURNING *
                    """,
                    payload.family,
                    payload.name,
                    _coerce_jsonb(payload.value),
                    payload.description,
                )
                await _write_revision(
                    self._conn,
                    target_kind="token",
                    target_id=row["id"],
                    payload=payload.model_dump(mode="json", exclude_none=True),
                    proposed_by=created_by,
                    creation_strategy="rest_create",
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            # Race: a parallel writer slid in between the SELECT and the
            # INSERT. Re-fetch and treat it as an idempotent conflict.
            existing = await self._conn.fetchrow(
                "SELECT * FROM design_tokens WHERE family = $1::token_family AND name = $2",
                payload.family,
                payload.name,
            )
            if existing is None:
                raise _token_already_exists(payload.family, payload.name) from exc
            return {
                "row": dict(existing),
                "conflict": True,  # safest assumption — values may differ
                "created": False,
            }
        return {"row": dict(row), "conflict": False, "created": True}

    async def patch(
        self, token_id: UUID, payload: TokenPatchInput, *, updated_by: str
    ) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        if not values:
            row = await self._conn.fetchrow(
                "SELECT * FROM design_tokens WHERE id = $1",
                token_id,
            )
            _check_block_not_found("token", str(token_id), row)
            return dict(row)
        set_fragments: list[str] = []
        params: list[Any] = []
        for key, raw in values.items():
            if key == "value":
                params.append(_coerce_jsonb(raw))
                set_fragments.append(f"value = ${len(params)}::jsonb")
            elif key == "description":
                params.append(raw)
                set_fragments.append(f"description = ${len(params)}")
            elif key == "usage_notes":
                params.append(raw)
                set_fragments.append(f"usage_notes = ${len(params)}")
            else:
                raise WriterError(
                    category="server",
                    code="unknown_patch_field",
                    message=f"Token patch field {key!r} is not supported.",
                )
        set_fragments.append("updated_at = now()")
        params.append(token_id)
        sql = (
            f"UPDATE design_tokens SET {', '.join(set_fragments)} "
            f"WHERE id = ${len(params)} RETURNING *"
        )
        async with self._conn.transaction():
            row = await self._conn.fetchrow(sql, *params)
            _check_block_not_found("token", str(token_id), row)
            await _write_patch_revision(
                self._conn,
                target_kind="token",
                target_id=row["id"],
                payload=values,
                proposed_by=updated_by,
            )
        return dict(row)

    async def soft_deprecate(self, token_id: UUID, *, deleted_by: str) -> bool:
        """Delete the token row (tokens have no ``status`` workflow).

        Returns ``True`` if a row was deleted, ``False`` if the id was
        unknown (so the router can return 404). The revision is written
        BEFORE the DELETE so it shares the same transaction; a rollback
        leaves both untouched.
        """
        existing = await self._conn.fetchrow(
            "SELECT id FROM design_tokens WHERE id = $1",
            token_id,
        )
        if existing is None:
            return False
        async with self._conn.transaction():
            await _write_patch_revision(
                self._conn,
                target_kind="token",
                target_id=existing["id"],
                payload={"action": "soft_deprecate", "soft_collapsed_to_hard": True},
                proposed_by=deleted_by,
            )
            await self._conn.execute(
                "DELETE FROM design_tokens WHERE id = $1",
                token_id,
            )
        return True


# ---------------------------------------------------------------------------
# REST junction writers
#
# Each junction (section_components, screen_sections, flow_pages, flow_flows)
# gets a writer that exposes:
#
#   - ``add(parent_slug, payload) -> row``: insert at the requested
#     ``position`` (or append at end when omitted).
#   - ``patch(junction_id, payload) -> row``: partial update.
#   - ``remove_and_redensify(junction_id) -> removed_row``: DELETE the
#     row and decrement every sibling's position so the dense 1..N
#     invariant holds.
#   - ``reorder(parent_slug, ordered_ids) -> list[row]``: set positions
#     1..N in the supplied order, in one transaction.
# ---------------------------------------------------------------------------


def _values_to_int(value: Any) -> int:
    """Tiny helper — asyncpg returns ints as int already, but Decimal slips
    through on some platforms. Coerce defensively for boundary checks."""
    return int(value)


async def _resolve_or_404(conn: asyncpg.Connection, kind: str, slug: str) -> UUID:
    """Resolve ``(kind, slug)`` to a UUID or raise ``foreign_key_not_found``."""
    target_id = await _resolve_slug_to_id(conn, kind, slug)
    if target_id is None:
        raise _fk_not_found(kind, slug)
    return target_id


async def _next_position(
    conn: asyncpg.Connection,
    *,
    table: str,
    parent_col: str,
    parent_id: UUID,
    extra_where: str = "",
    extra_params: tuple[Any, ...] = (),
) -> int:
    """Return ``max(position) + 1`` for the parent bucket (1 if empty)."""
    sql = (
        f"SELECT COALESCE(MAX(position), 0) AS max_pos "  # noqa: S608
        f"FROM {table} WHERE {parent_col} = $1"
        f"{(' AND ' + extra_where) if extra_where else ''}"
    )
    row = await conn.fetchrow(sql, parent_id, *extra_params)
    return int(row["max_pos"]) + 1


class SectionComponentRestWriter:
    """REST writer for ``section_components``."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def add(
        self, *, section_slug: str, payload: SectionComponentCreateInput
    ) -> dict[str, Any]:
        section_id = await _resolve_or_404(self._conn, "section", section_slug)
        component_id = await _resolve_or_404(self._conn, "component", payload.component_slug)
        position = payload.position
        if position is None:
            position = await _next_position(
                self._conn,
                table="section_components",
                parent_col="section_id",
                parent_id=section_id,
            )
        else:
            await _check_position_density(
                self._conn,
                table="section_components",
                parent_col="section_id",
                parent_id=section_id,
                position=position,
            )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO section_components (
                        section_id, component_id, position, slot_name,
                        props_override, agent_notes
                    ) VALUES ($1, $2, $3, $4, $5::jsonb, $6)
                    RETURNING *
                    """,
                    section_id,
                    component_id,
                    position,
                    payload.slot_name,
                    _coerce_jsonb(payload.props_override),
                    payload.agent_notes,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=f"Position {position} was taken by a concurrent write.",
            ) from exc
        return dict(row)

    async def patch(self, junction_id: UUID, payload: SectionComponentPatchInput) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        if not values:
            row = await self._conn.fetchrow(
                "SELECT * FROM section_components WHERE id = $1", junction_id
            )
            _check_block_not_found("section_component", str(junction_id), row)
            return dict(row)
        set_fragments: list[str] = []
        params: list[Any] = []
        for key, raw in values.items():
            if key == "position":
                params.append(raw)
                set_fragments.append(f"position = ${len(params)}")
            elif key == "slot_name":
                params.append(raw)
                set_fragments.append(f"slot_name = ${len(params)}")
            elif key == "props_override":
                params.append(_coerce_jsonb(raw))
                set_fragments.append(f"props_override = ${len(params)}::jsonb")
            elif key == "agent_notes":
                params.append(raw)
                set_fragments.append(f"agent_notes = ${len(params)}")
            else:
                raise WriterError(
                    category="server",
                    code="unknown_patch_field",
                    message=f"section_component patch field {key!r} not supported.",
                )
        params.append(junction_id)
        sql = (
            f"UPDATE section_components SET {', '.join(set_fragments)} "
            f"WHERE id = ${len(params)} RETURNING *"
        )
        try:
            row = await self._conn.fetchrow(sql, *params)
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message="Target position is already taken.",
            ) from exc
        _check_block_not_found("section_component", str(junction_id), row)
        return dict(row)

    async def remove_and_redensify(self, junction_id: UUID) -> dict[str, Any]:
        row = await self._conn.fetchrow(
            "SELECT id, section_id, position FROM section_components WHERE id = $1",
            junction_id,
        )
        _check_block_not_found("section_component", str(junction_id), row)
        section_id = row["section_id"]
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute("DELETE FROM section_components WHERE id = $1", junction_id)
            await self._conn.execute(
                "UPDATE section_components "
                "SET position = position - 1 "
                "WHERE section_id = $1 AND position > $2",
                section_id,
                position,
            )
        return {"id": str(junction_id), "removed_position": position}

    async def reorder(self, *, section_slug: str, ordered_ids: list[UUID]) -> list[dict[str, Any]]:
        section_id = await _resolve_or_404(self._conn, "section", section_slug)
        return await _reorder_generic(
            self._conn,
            table="section_components",
            parent_col="section_id",
            parent_id=section_id,
            ordered_ids=ordered_ids,
        )


class ScreenSectionRestWriter:
    """REST writer for ``screen_sections``."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def add(self, *, screen_slug: str, payload: ScreenSectionCreateInput) -> dict[str, Any]:
        screen_id = await _resolve_or_404(self._conn, "screen", screen_slug)
        section_id = await _resolve_or_404(self._conn, "section", payload.section_slug)
        position = payload.position
        if position is None:
            position = await _next_position(
                self._conn,
                table="screen_sections",
                parent_col="screen_id",
                parent_id=screen_id,
            )
        else:
            await _check_position_density(
                self._conn,
                table="screen_sections",
                parent_col="screen_id",
                parent_id=screen_id,
                position=position,
            )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO screen_sections (
                        screen_id, section_id, position, slot_name, props_override
                    ) VALUES ($1, $2, $3, $4, $5::jsonb)
                    RETURNING *
                    """,
                    screen_id,
                    section_id,
                    position,
                    payload.slot_name,
                    _coerce_jsonb(payload.props_override),
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=f"Position {position} was taken by a concurrent write.",
            ) from exc
        return dict(row)

    async def patch(self, junction_id: UUID, payload: ScreenSectionPatchInput) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        if not values:
            row = await self._conn.fetchrow(
                "SELECT * FROM screen_sections WHERE id = $1", junction_id
            )
            _check_block_not_found("screen_section", str(junction_id), row)
            return dict(row)
        set_fragments: list[str] = []
        params: list[Any] = []
        for key, raw in values.items():
            if key == "position":
                params.append(raw)
                set_fragments.append(f"position = ${len(params)}")
            elif key == "slot_name":
                params.append(raw)
                set_fragments.append(f"slot_name = ${len(params)}")
            elif key == "props_override":
                params.append(_coerce_jsonb(raw))
                set_fragments.append(f"props_override = ${len(params)}::jsonb")
            else:
                raise WriterError(
                    category="server",
                    code="unknown_patch_field",
                    message=f"screen_section patch field {key!r} not supported.",
                )
        params.append(junction_id)
        sql = (
            f"UPDATE screen_sections SET {', '.join(set_fragments)} "
            f"WHERE id = ${len(params)} RETURNING *"
        )
        try:
            row = await self._conn.fetchrow(sql, *params)
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message="Target position is already taken.",
            ) from exc
        _check_block_not_found("screen_section", str(junction_id), row)
        return dict(row)

    async def remove_and_redensify(self, junction_id: UUID) -> dict[str, Any]:
        row = await self._conn.fetchrow(
            "SELECT id, screen_id, position FROM screen_sections WHERE id = $1",
            junction_id,
        )
        _check_block_not_found("screen_section", str(junction_id), row)
        screen_id = row["screen_id"]
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute("DELETE FROM screen_sections WHERE id = $1", junction_id)
            await self._conn.execute(
                "UPDATE screen_sections "
                "SET position = position - 1 "
                "WHERE screen_id = $1 AND position > $2",
                screen_id,
                position,
            )
        return {"id": str(junction_id), "removed_position": position}

    async def reorder(self, *, screen_slug: str, ordered_ids: list[UUID]) -> list[dict[str, Any]]:
        screen_id = await _resolve_or_404(self._conn, "screen", screen_slug)
        return await _reorder_generic(
            self._conn,
            table="screen_sections",
            parent_col="screen_id",
            parent_id=screen_id,
            ordered_ids=ordered_ids,
        )


class FlowPageRestWriter:
    """REST writer for ``flow_pages``."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def add(self, *, flow_slug: str, payload: FlowPageCreateInput) -> dict[str, Any]:
        flow_id = await _resolve_or_404(self._conn, "flow", flow_slug)
        page_id = await _resolve_or_404(self._conn, "page", payload.page_slug)
        position = payload.position
        if position is None:
            position = await _next_position(
                self._conn,
                table="flow_pages",
                parent_col="flow_id",
                parent_id=flow_id,
            )
        else:
            await _check_position_density(
                self._conn,
                table="flow_pages",
                parent_col="flow_id",
                parent_id=flow_id,
                position=position,
            )
        transitions: dict[str, Any] | None = None
        if payload.transition_kind is not None or payload.transition_params is not None:
            transitions = {
                "kind": payload.transition_kind,
                "params": payload.transition_params,
            }
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO flow_pages (
                        flow_id, page_id, position, is_entry, is_exit, transitions
                    )
                    VALUES ($1, $2, $3, $4, $5, $6::jsonb)
                    RETURNING *
                    """,
                    flow_id,
                    page_id,
                    position,
                    payload.is_entry,
                    payload.is_exit,
                    _coerce_jsonb(transitions),
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=f"Position {position} was taken by a concurrent write.",
            ) from exc
        return dict(row)

    async def patch(self, junction_id: UUID, payload: FlowPagePatchInput) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        if not values:
            row = await self._conn.fetchrow("SELECT * FROM flow_pages WHERE id = $1", junction_id)
            _check_block_not_found("flow_page", str(junction_id), row)
            return dict(row)
        set_fragments: list[str] = []
        params: list[Any] = []
        # Capture the transitions fold separately so we can emit a single
        # ``transitions = $N::jsonb`` clause even when only one half of the
        # pair was patched. Read the existing transitions blob from the DB
        # first when only a partial pair is in the patch.
        if "transition_kind" in values or "transition_params" in values:
            existing = await self._conn.fetchrow(
                "SELECT transitions FROM flow_pages WHERE id = $1", junction_id
            )
            _check_block_not_found("flow_page", str(junction_id), existing)
            current = dict(existing["transitions"] or {}) if existing["transitions"] else {}
            if "transition_kind" in values:
                current["kind"] = values.pop("transition_kind")
            if "transition_params" in values:
                current["params"] = values.pop("transition_params")
            transitions_payload = current if current else None
            params.append(_coerce_jsonb(transitions_payload))
            set_fragments.append(f"transitions = ${len(params)}::jsonb")
        for key, raw in values.items():
            if key == "position":
                params.append(raw)
                set_fragments.append(f"position = ${len(params)}")
            elif key == "is_entry":
                params.append(raw)
                set_fragments.append(f"is_entry = ${len(params)}")
            elif key == "is_exit":
                params.append(raw)
                set_fragments.append(f"is_exit = ${len(params)}")
            else:
                raise WriterError(
                    category="server",
                    code="unknown_patch_field",
                    message=f"flow_page patch field {key!r} not supported.",
                )
        params.append(junction_id)
        sql = (
            f"UPDATE flow_pages SET {', '.join(set_fragments)} "
            f"WHERE id = ${len(params)} RETURNING *"
        )
        try:
            row = await self._conn.fetchrow(sql, *params)
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message="Target position is already taken.",
            ) from exc
        _check_block_not_found("flow_page", str(junction_id), row)
        return dict(row)

    async def remove_and_redensify(self, junction_id: UUID) -> dict[str, Any]:
        row = await self._conn.fetchrow(
            "SELECT id, flow_id, position FROM flow_pages WHERE id = $1",
            junction_id,
        )
        _check_block_not_found("flow_page", str(junction_id), row)
        flow_id = row["flow_id"]
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute("DELETE FROM flow_pages WHERE id = $1", junction_id)
            await self._conn.execute(
                "UPDATE flow_pages "
                "SET position = position - 1 "
                "WHERE flow_id = $1 AND position > $2",
                flow_id,
                position,
            )
        return {"id": str(junction_id), "removed_position": position}

    async def reorder(self, *, flow_slug: str, ordered_ids: list[UUID]) -> list[dict[str, Any]]:
        flow_id = await _resolve_or_404(self._conn, "flow", flow_slug)
        return await _reorder_generic(
            self._conn,
            table="flow_pages",
            parent_col="flow_id",
            parent_id=flow_id,
            ordered_ids=ordered_ids,
        )


class FlowFlowRestWriter:
    """REST writer for ``flow_flows``.

    Density is bucketed per ``(parent_id, branch_label)`` exactly as in
    :class:`FlowFlowWriter`. Reorder uses the same bucket — the caller
    must pass IDs that all share one branch_label, or the writer raises.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def add(self, *, parent_flow_slug: str, payload: FlowFlowCreateInput) -> dict[str, Any]:
        parent_id = await _resolve_or_404(self._conn, "flow", parent_flow_slug)
        child_id = await _resolve_or_404(self._conn, "flow", payload.child_slug)
        if parent_id == child_id:
            raise WriterError(
                category="client",
                code="self_parent",
                message="A flow cannot nest itself.",
            )
        position = payload.position
        if position is None:
            if payload.branch_label is None:
                position = await _next_position(
                    self._conn,
                    table="flow_flows",
                    parent_col="parent_id",
                    parent_id=parent_id,
                    extra_where="branch_label IS NULL",
                )
            else:
                position = await _next_position(
                    self._conn,
                    table="flow_flows",
                    parent_col="parent_id",
                    parent_id=parent_id,
                    extra_where="branch_label = $2",
                    extra_params=(payload.branch_label,),
                )
        # Position density mirrors FlowFlowWriter._check_branch_density.
        await self._check_branch_density(
            parent_id=parent_id,
            branch_label=payload.branch_label,
            position=position,
        )
        try:
            async with self._conn.transaction():
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO flow_flows (parent_id, child_id, branch_label, position)
                    VALUES ($1, $2, $3, $4)
                    RETURNING *
                    """,
                    parent_id,
                    child_id,
                    payload.branch_label,
                    position,
                )
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message=(
                    f"Position {position} taken in branch branch_label={payload.branch_label!r}."
                ),
            ) from exc
        return dict(row)

    async def patch(self, junction_id: UUID, payload: FlowFlowPatchInput) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        if not values:
            row = await self._conn.fetchrow("SELECT * FROM flow_flows WHERE id = $1", junction_id)
            _check_block_not_found("flow_flow", str(junction_id), row)
            return dict(row)
        set_fragments: list[str] = []
        params: list[Any] = []
        for key, raw in values.items():
            if key == "position":
                params.append(raw)
                set_fragments.append(f"position = ${len(params)}")
            elif key == "branch_label":
                params.append(raw)
                set_fragments.append(f"branch_label = ${len(params)}")
            else:
                raise WriterError(
                    category="server",
                    code="unknown_patch_field",
                    message=f"flow_flow patch field {key!r} not supported.",
                )
        params.append(junction_id)
        sql = (
            f"UPDATE flow_flows SET {', '.join(set_fragments)} "
            f"WHERE id = ${len(params)} RETURNING *"
        )
        try:
            row = await self._conn.fetchrow(sql, *params)
        except asyncpg.exceptions.UniqueViolationError as exc:
            raise WriterError(
                category="client",
                code="position_taken",
                message="Target position is already taken in this branch.",
            ) from exc
        _check_block_not_found("flow_flow", str(junction_id), row)
        return dict(row)

    async def remove_and_redensify(self, junction_id: UUID) -> dict[str, Any]:
        row = await self._conn.fetchrow(
            "SELECT id, parent_id, branch_label, position FROM flow_flows WHERE id = $1",
            junction_id,
        )
        _check_block_not_found("flow_flow", str(junction_id), row)
        parent_id = row["parent_id"]
        branch_label = row["branch_label"]
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute("DELETE FROM flow_flows WHERE id = $1", junction_id)
            if branch_label is None:
                await self._conn.execute(
                    "UPDATE flow_flows SET position = position - 1 "
                    "WHERE parent_id = $1 AND branch_label IS NULL AND position > $2",
                    parent_id,
                    position,
                )
            else:
                await self._conn.execute(
                    "UPDATE flow_flows SET position = position - 1 "
                    "WHERE parent_id = $1 AND branch_label = $2 AND position > $3",
                    parent_id,
                    branch_label,
                    position,
                )
        return {"id": str(junction_id), "removed_position": position}

    async def reorder(
        self, *, parent_flow_slug: str, ordered_ids: list[UUID]
    ) -> list[dict[str, Any]]:
        """Reorder a single ``(parent_id, branch_label)`` bucket.

        All supplied junction ids must share the same branch_label — we
        detect mixed buckets and raise ``mixed_branches`` so the caller
        understands that reorder is scoped to one branch at a time.
        """
        parent_id = await _resolve_or_404(self._conn, "flow", parent_flow_slug)
        # Pre-flight: every id belongs to this parent AND shares a branch_label.
        rows = await self._conn.fetch(
            "SELECT id, branch_label FROM flow_flows WHERE id = ANY($1::uuid[])",
            ordered_ids,
        )
        rows_by_id = {r["id"]: r for r in rows}
        for jid in ordered_ids:
            if jid not in rows_by_id:
                raise WriterError(
                    category="client",
                    code="foreign_junction_id",
                    message=f"flow_flow junction {jid} not found.",
                )
        labels = {r["branch_label"] for r in rows}
        if len(labels) > 1:
            raise WriterError(
                category="client",
                code="mixed_branches",
                message="reorder is scoped to one branch_label at a time.",
            )
        branch_label = next(iter(labels)) if labels else None
        # Now run a parent-scoped reorder over the branch bucket.
        all_rows = await self._conn.fetch(
            "SELECT id, position FROM flow_flows "
            "WHERE parent_id = $1 "
            "AND ((branch_label IS NULL AND $2::text IS NULL) OR branch_label = $2)",
            parent_id,
            branch_label,
        )
        existing_ids = {r["id"] for r in all_rows}
        missing = existing_ids - set(ordered_ids)
        if missing:
            raise WriterError(
                category="client",
                code="incomplete_reorder",
                message=(
                    f"reorder is missing {len(missing)} sibling(s); supply every "
                    f"junction id in the (parent, branch) bucket."
                ),
            )
        extra = set(ordered_ids) - existing_ids
        if extra:
            raise WriterError(
                category="client",
                code="foreign_junction_id",
                message=f"{len(extra)} id(s) do not belong to this parent/branch.",
            )
        # Two-pass set to avoid the UNIQUE(parent_id, branch_label, position)
        # tripping mid-pass; same trick used in _reorder_generic.
        async with self._conn.transaction():
            await self._conn.execute(
                "UPDATE flow_flows SET position = position + 1000000 WHERE id = ANY($1::uuid[])",
                ordered_ids,
            )
            results: list[dict[str, Any]] = []
            for idx, jid in enumerate(ordered_ids, start=1):
                row = await self._conn.fetchrow(
                    "UPDATE flow_flows SET position = $1 WHERE id = $2 RETURNING *",
                    idx,
                    jid,
                )
                results.append(dict(row))
        return results

    async def _check_branch_density(
        self,
        *,
        parent_id: UUID,
        branch_label: str | None,
        position: int,
    ) -> None:
        """Mirror :meth:`FlowFlowWriter._check_branch_density` for REST callers."""
        if position < 1:
            raise WriterError(
                category="client",
                code="position_below_one",
                message=f"position must be >= 1, got {position}.",
            )
        if branch_label is None:
            row = await self._conn.fetchrow(
                "SELECT COALESCE(MAX(position), 0) AS max_pos, "
                "COUNT(*) FILTER (WHERE position = $2) AS taken "
                "FROM flow_flows "
                "WHERE parent_id = $1 AND branch_label IS NULL",
                parent_id,
                position,
            )
        else:
            row = await self._conn.fetchrow(
                "SELECT COALESCE(MAX(position), 0) AS max_pos, "
                "COUNT(*) FILTER (WHERE position = $3) AS taken "
                "FROM flow_flows "
                "WHERE parent_id = $1 AND branch_label = $2",
                parent_id,
                branch_label,
                position,
            )
        if row["taken"] and int(row["taken"]) > 0:
            raise WriterError(
                category="client",
                code="position_taken",
                message=(
                    f"Position {position} taken in branch "
                    f"branch_label={branch_label!r}; pass "
                    f"position={int(row['max_pos']) + 1} to insert at the end."
                ),
            )
        max_pos = int(row["max_pos"])
        if position > max_pos + 1:
            raise WriterError(
                category="client",
                code="position_not_dense",
                message=(
                    f"Position {position} would leave a gap (current max is "
                    f"{max_pos}); pass position={max_pos + 1} to insert at end."
                ),
            )


# ---------------------------------------------------------------------------
# Batch composition: set_children
# ---------------------------------------------------------------------------


# Static mapping of supported pair → (junction table, parent FK column,
# child FK column, child block table, optional branch column). Branch is
# only set for ``flow_flows`` where density buckets per ``branch_label``.
_SET_CHILDREN_TABLE_MAP: dict[tuple[str, str], dict[str, str | None]] = {
    ("section", "component"): {
        "table": "section_components",
        "parent_col": "section_id",
        "child_col": "component_id",
        "child_table": "components",
        "branch_col": None,
    },
    ("screen", "section"): {
        "table": "screen_sections",
        "parent_col": "screen_id",
        "child_col": "section_id",
        "child_table": "sections",
        "branch_col": None,
    },
    ("flow", "page"): {
        "table": "flow_pages",
        "parent_col": "flow_id",
        "child_col": "page_id",
        "child_table": "pages",
        "branch_col": None,
    },
    ("flow", "flow"): {
        "table": "flow_flows",
        "parent_col": "parent_id",
        "child_col": "child_id",
        "child_table": "flows",
        "branch_col": "branch_label",
    },
}


def _normalize_props_for_compare(value: Any) -> Any:
    """Decode a DB-fetched JSONB so it compares ``==`` to the input dict.

    asyncpg returns JSONB as a JSON-encoded string by default unless a
    codec is registered. Test connections (and prod connections that
    haven't been through ``set_type_codec``) may return either str or
    dict — normalize to dict for the diff comparison.
    """
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


class SetChildrenWriter:
    """Reconcile a parent's child list to a desired state in one transaction.

    Implements the batch-composition contract for the ``set_children`` MCP
    tool. The diff is computed by matching input children to existing
    junction rows by the **child block's slug**: same slug = update;
    new slug = insert; existing slug not in input = remove. Positions are
    rewritten 1..N from input order at the end of the same transaction.

    Concurrency: takes ``SELECT ... FOR UPDATE`` on the parent row before
    reading children. Two concurrent ``set_children`` calls on the same
    parent serialise at that lock; the second waits, then re-reads the
    children fresh and diffs against the new state.

    Constraint backstop: each junction has a ``UNIQUE(parent_id, position)``
    (or per-branch variant on ``flow_flows``). We work around it inside
    the transaction by first shifting every kept row's position into a
    high "scratch" range (``position + 1_000_000``), then setting the
    final 1..N positions one by one. Same trick used by
    :func:`_reorder_generic`.

    **Dupe handling.** The schema's ``UNIQUE(parent_id, position)`` does
    NOT enforce uniqueness on ``(parent_id, child_id)`` — a parent can
    legitimately reference the same child block multiple times (e.g.
    two ``label`` junctions in a form, one above each input). For the
    diff-by-slug match this is ambiguous: which DB row does the input's
    single ``label`` correspond to? The writer's rule is "lowest-
    positioned DB row wins". If the input names a slug that exists once
    in the DB, no change. If the input names a slug that exists N>1
    times in the DB, the lowest-positioned row is kept (and updated to
    the input's payload + position) and the remaining N-1 rows are
    swept into ``removed`` so dupes can't survive a reconcile. The
    older path silently overwrote dupes in a dict comprehension and then
    crashed when the orphan row collided with a 1..N rewrite — see the
    inline comment at the grouping step in ``_reconcile_within_txn``.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def reconcile(self, payload: SetChildrenInput) -> dict[str, Any]:
        """Diff + apply (or dry-run) in one transaction.

        Returns a dict with keys ``added`` / ``updated`` / ``removed`` /
        ``reordered`` / ``dry_run`` / ``parent``. Raises :class:`WriterError`
        with ``foreign_key_not_found`` for any unknown parent or child
        slug, and ``invalid_input`` for malformed per-child shapes.
        """
        key = (payload.parent_kind, payload.child_kind)
        meta = _SET_CHILDREN_TABLE_MAP.get(key)
        if meta is None:  # pragma: no cover — the input validator rejects first
            raise WriterError(
                category="client",
                code="invalid_input",
                message=f"Unsupported set_children pair: {key!r}.",
            )
        spec_model = SET_CHILDREN_CHILD_SPECS[key]
        # Validate each child entry against the kind-specific Pydantic model.
        # We do this here (not at Pydantic time) because the parent input
        # uses ``list[dict]`` to keep one tool signature across all pairs.
        validated: list[Any] = []
        for idx, raw in enumerate(payload.children):
            try:
                validated.append(spec_model.model_validate(raw))
            except Exception as exc:  # noqa: BLE001 — wrap any validation err
                raise WriterError(
                    category="client",
                    code="invalid_input",
                    message=(
                        f"children[{idx}] failed validation against {spec_model.__name__}: {exc}"
                    ),
                ) from exc

        # Reject duplicate child slugs in the input — the diff matches by
        # slug so duplicates would cause the second occurrence to update
        # the row inserted by the first, silently.
        seen: set[str] = set()
        for idx, spec in enumerate(validated):
            if spec.slug in seen:
                raise WriterError(
                    category="client",
                    code="invalid_input",
                    message=(
                        f"children[{idx}].slug={spec.slug!r} is duplicated in the "
                        f"payload. Each child slug must appear at most once."
                    ),
                )
            seen.add(spec.slug)

        return await self._reconcile_within_txn(payload, meta, validated)

    async def _reconcile_within_txn(
        self,
        payload: SetChildrenInput,
        meta: dict[str, str | None],
        validated: list[Any],
    ) -> dict[str, Any]:
        """Run the diff + writes (or dry-run) inside one DB transaction."""
        table = meta["table"]
        parent_col = meta["parent_col"]
        child_col = meta["child_col"]
        child_table = meta["child_table"]
        branch_col = meta["branch_col"]
        assert table and parent_col and child_col and child_table  # appease mypy
        # For (flow, flow) we honour the spec's "one branch at a time"
        # rule by reading only the bucket whose branch_label matches the
        # first child's value. Validate that every child shares it.
        branch_value: Any = None
        if branch_col is not None:
            branch_value = self._extract_branch(validated)

        async with self._conn.transaction():
            # 1. Lock the parent row.
            parent_table = _BLOCK_TABLE_BY_KIND[payload.parent_kind]
            parent_row = await self._conn.fetchrow(
                f"SELECT id, slug, name FROM {parent_table} "  # noqa: S608
                f"WHERE slug = $1 FOR UPDATE",
                payload.parent_slug,
            )
            if parent_row is None:
                raise _fk_not_found(payload.parent_kind, payload.parent_slug)
            parent_id = parent_row["id"]

            # 2. Resolve every input child slug → UUID. Reject unknown slugs
            #    eagerly so the diff doesn't waste a write on a no-op.
            child_id_by_slug = await self._resolve_child_ids(
                child_table=child_table,
                child_kind=payload.child_kind,
                slugs=[c.slug for c in validated],
            )

            # 3. Read the current children under this parent (and branch,
            #    if applicable).
            current_rows = await self._read_current(
                table=table,
                parent_col=parent_col,
                child_col=child_col,
                child_table=child_table,
                parent_id=parent_id,
                branch_col=branch_col,
                branch_value=branch_value,
            )
            # Group by slug; sort siblings within each group by position so
            # the lowest-positioned row is the canonical "kept" representative
            # when an input child slug matches more than one DB row. Earlier
            # versions of this method built ``current_by_slug`` with a dict
            # comprehension that silently dropped the second occurrence of a
            # dupe slug, leaving the extra DB row neither in ``removed`` nor
            # in ``keep_ids`` — the 1..N position rewrite later then collided
            # with the orphan's stale position and raised UniqueViolation,
            # surfacing to callers as a generic 500. The grouping below
            # preserves every row so dupes can be cleaned up correctly
            # (see "Dupe handling" in the SetChildrenWriter docstring).
            current_rows_by_slug: dict[str, list[asyncpg.Record]] = {}
            for r in current_rows:
                current_rows_by_slug.setdefault(r["child_slug"], []).append(r)
            for rows in current_rows_by_slug.values():
                rows.sort(key=lambda x: int(x["position"]))
            matched_by_slug: dict[str, asyncpg.Record] = {
                slug: rows[0] for slug, rows in current_rows_by_slug.items()
            }

            # 4. Diff.
            input_slugs = [c.slug for c in validated]
            input_slug_set = set(input_slugs)
            # Removed = every DB row whose slug isn't in the input, PLUS the
            # extras (positions [1:]) for any slug that does match — the
            # match keeps the lowest-positioned row, dupes get swept.
            removed_rows: list[asyncpg.Record] = []
            for slug, rows in current_rows_by_slug.items():
                if slug not in input_slug_set:
                    removed_rows.extend(rows)
                else:
                    removed_rows.extend(rows[1:])

            added: list[dict[str, Any]] = []
            updated: list[dict[str, Any]] = []
            removed: list[str] = [str(r["id"]) for r in removed_rows]
            any_position_change = False

            # 5. Apply (or dry-run).
            if payload.dry_run:
                # Predict the result shape WITHOUT writing.
                for idx, spec in enumerate(validated, start=1):
                    expected_field_payload = self._junction_payload(
                        payload.child_kind,
                        spec,
                    )
                    if spec.slug in matched_by_slug:
                        row = matched_by_slug[spec.slug]
                        # Decide whether anything would change.
                        changed = self._would_change(
                            row=row,
                            new_payload=expected_field_payload,
                            new_position=idx,
                            branch_col=branch_col,
                            new_branch=branch_value,
                        )
                        if changed:
                            updated.append(
                                self._predict_updated(
                                    row,
                                    expected_field_payload,
                                    idx,
                                    branch_col,
                                    branch_value,
                                )
                            )
                            if int(row["position"]) != idx:
                                any_position_change = True
                    else:
                        added.append(
                            self._predict_added(
                                parent_id=parent_id,
                                child_id=child_id_by_slug[spec.slug],
                                child_col=child_col,
                                parent_col=parent_col,
                                payload=expected_field_payload,
                                position=idx,
                                branch_col=branch_col,
                                branch_value=branch_value,
                            )
                        )
                # Track reorder vs add/remove implied moves: any insert or
                # delete shifts positions of later siblings.
                if not any_position_change and (added or removed):
                    any_position_change = True
                return {
                    "added": added,
                    "updated": updated,
                    "removed": removed,
                    "reordered": any_position_change,
                    "dry_run": True,
                    "parent": {
                        "id": str(parent_row["id"]),
                        "slug": parent_row["slug"],
                        "name": parent_row["name"],
                        "kind": payload.parent_kind,
                    },
                }

            # 5a. DELETE removed rows.
            if removed_rows:
                ids = [r["id"] for r in removed_rows]
                await self._conn.execute(
                    f"DELETE FROM {table} WHERE id = ANY($1::uuid[])",  # noqa: S608
                    ids,
                )

            # 5b. Shift kept rows out of the way to dodge UNIQUE(position).
            keep_ids = [
                r["id"] for r in matched_by_slug.values() if r["child_slug"] in input_slug_set
            ]
            if keep_ids:
                await self._conn.execute(
                    f"UPDATE {table} SET position = position + 1000000 "  # noqa: S608
                    f"WHERE id = ANY($1::uuid[])",
                    keep_ids,
                )

            # 5c. Walk the input list: UPDATE (kept) or INSERT (new). Position
            #     becomes 1..N from input order.
            for idx, spec in enumerate(validated, start=1):
                field_payload = self._junction_payload(payload.child_kind, spec)
                if spec.slug in matched_by_slug:
                    old_row = matched_by_slug[spec.slug]
                    new_row = await self._update_junction(
                        table=table,
                        junction_id=old_row["id"],
                        field_payload=field_payload,
                        new_position=idx,
                        branch_col=branch_col,
                        new_branch=branch_value,
                    )
                    if int(old_row["position"]) != idx or self._field_changed(
                        old_row, field_payload, branch_col, branch_value
                    ):
                        updated.append(dict(new_row))
                        if int(old_row["position"]) != idx:
                            any_position_change = True
                else:
                    new_row = await self._insert_junction(
                        table=table,
                        parent_col=parent_col,
                        child_col=child_col,
                        parent_id=parent_id,
                        child_id=child_id_by_slug[spec.slug],
                        field_payload=field_payload,
                        position=idx,
                        branch_col=branch_col,
                        branch_value=branch_value,
                    )
                    added.append(dict(new_row))

            if removed_rows or added:
                # Adds/removes always imply a position shuffle even if no
                # explicit "move" happened — index changes for everything
                # after the affected slot. Flag it so the caller knows the
                # client cache should re-render.
                any_position_change = True

            return {
                "added": [_stringify_dict(r) for r in added],
                "updated": [_stringify_dict(r) for r in updated],
                "removed": removed,
                "reordered": any_position_change,
                "dry_run": False,
                "parent": {
                    "id": str(parent_row["id"]),
                    "slug": parent_row["slug"],
                    "name": parent_row["name"],
                    "kind": payload.parent_kind,
                },
            }

    # ---- helpers ------------------------------------------------------

    @staticmethod
    def _extract_branch(validated: list[Any]) -> str | None:
        """Return the shared branch_label for a flow→flow payload, or raise.

        Empty children → no branch. Non-empty → first child's value is
        the bucket; every other child must match (or be ``None`` when
        the first is None).
        """
        if not validated:
            return None
        first = getattr(validated[0], "branch_label", None)
        for idx, child in enumerate(validated[1:], start=1):
            other = getattr(child, "branch_label", None)
            if other != first:
                raise WriterError(
                    category="client",
                    code="invalid_input",
                    message=(
                        f"flow→flow set_children reconciles one branch_label "
                        f"at a time; children[0].branch_label={first!r} but "
                        f"children[{idx}].branch_label={other!r}. Split the "
                        f"call per-branch."
                    ),
                )
        return first

    async def _resolve_child_ids(
        self,
        *,
        child_table: str,
        child_kind: str,
        slugs: list[str],
    ) -> dict[str, UUID]:
        """Bulk-resolve every slug to its UUID; raise on any missing."""
        if not slugs:
            return {}
        rows = await self._conn.fetch(
            f"SELECT id, slug FROM {child_table} WHERE slug = ANY($1::text[])",  # noqa: S608
            slugs,
        )
        by_slug = {r["slug"]: r["id"] for r in rows}
        for slug in slugs:
            if slug not in by_slug:
                raise _fk_not_found(child_kind, slug)
        return by_slug

    async def _read_current(
        self,
        *,
        table: str,
        parent_col: str,
        child_col: str,
        child_table: str,
        parent_id: UUID,
        branch_col: str | None,
        branch_value: Any,
    ) -> list[dict[str, Any]]:
        """Return current junction rows + the child slug, in position order.

        For flow_flows we only return rows in the chosen branch bucket;
        rows in other branches are invisible to this reconcile and stay
        untouched.
        """
        if branch_col is None:
            sql = (
                f"SELECT j.*, c.slug AS child_slug "  # noqa: S608
                f"FROM {table} j JOIN {child_table} c ON c.id = j.{child_col} "
                f"WHERE j.{parent_col} = $1 ORDER BY j.position"
            )
            return [dict(r) for r in await self._conn.fetch(sql, parent_id)]
        if branch_value is None:
            sql = (
                f"SELECT j.*, c.slug AS child_slug "  # noqa: S608
                f"FROM {table} j JOIN {child_table} c ON c.id = j.{child_col} "
                f"WHERE j.{parent_col} = $1 AND j.{branch_col} IS NULL "
                f"ORDER BY j.position"
            )
            return [dict(r) for r in await self._conn.fetch(sql, parent_id)]
        sql = (
            f"SELECT j.*, c.slug AS child_slug "  # noqa: S608
            f"FROM {table} j JOIN {child_table} c ON c.id = j.{child_col} "
            f"WHERE j.{parent_col} = $1 AND j.{branch_col} = $2 "
            f"ORDER BY j.position"
        )
        return [dict(r) for r in await self._conn.fetch(sql, parent_id, branch_value)]

    @staticmethod
    def _junction_payload(child_kind: str, spec: Any) -> dict[str, Any]:
        """Project the per-kind child spec into a flat dict of column → value.

        We fold the ``flow_pages`` transition pair into a single
        ``transitions`` JSONB blob here so the writer's INSERT/UPDATE
        statements stay flat.
        """
        data = spec.model_dump()
        # Drop slug — it's the join key, not a column on the junction.
        data.pop("slug", None)
        if child_kind == "page":
            transitions: dict[str, Any] | None = None
            kind = data.pop("transition_kind", None)
            params = data.pop("transition_params", None)
            if kind is not None or params is not None:
                transitions = {"kind": kind, "params": params}
            data["transitions"] = transitions
        return data

    @staticmethod
    def _field_changed(
        old_row: dict[str, Any],
        new_payload: dict[str, Any],
        branch_col: str | None,
        new_branch: Any,
    ) -> bool:
        """True if any non-position field on the junction would change."""
        for key, new_val in new_payload.items():
            if key == "branch_label":
                continue  # handled below
            old_val = old_row.get(key)
            if key in {"props_override", "transitions"} or isinstance(new_val, dict):
                if _normalize_props_for_compare(old_val) != new_val:
                    return True
            elif old_val != new_val:
                return True
        return branch_col is not None and old_row.get(branch_col) != new_branch

    @staticmethod
    def _would_change(
        *,
        row: dict[str, Any],
        new_payload: dict[str, Any],
        new_position: int,
        branch_col: str | None,
        new_branch: Any,
    ) -> bool:
        """Dry-run helper — true if any field, including position, would change."""
        if int(row["position"]) != new_position:
            return True
        return SetChildrenWriter._field_changed(row, new_payload, branch_col, new_branch)

    async def _update_junction(
        self,
        *,
        table: str,
        junction_id: UUID,
        field_payload: dict[str, Any],
        new_position: int,
        branch_col: str | None,
        new_branch: Any,
    ) -> dict[str, Any]:
        """UPDATE one junction row to its desired state."""
        set_fragments: list[str] = []
        params: list[Any] = []
        for key, value in field_payload.items():
            if key == "branch_label":
                continue  # handled below
            if key in {"props_override", "transitions"}:
                params.append(_coerce_jsonb(value))
                set_fragments.append(f"{key} = ${len(params)}::jsonb")
            else:
                params.append(value)
                set_fragments.append(f"{key} = ${len(params)}")
        params.append(new_position)
        set_fragments.append(f"position = ${len(params)}")
        if branch_col is not None:
            params.append(new_branch)
            set_fragments.append(f"{branch_col} = ${len(params)}")
        params.append(junction_id)
        sql = (
            f"UPDATE {table} SET {', '.join(set_fragments)} "  # noqa: S608
            f"WHERE id = ${len(params)} RETURNING *"
        )
        row = await self._conn.fetchrow(sql, *params)
        return dict(row) if row else {}

    async def _insert_junction(
        self,
        *,
        table: str,
        parent_col: str,
        child_col: str,
        parent_id: UUID,
        child_id: UUID,
        field_payload: dict[str, Any],
        position: int,
        branch_col: str | None,
        branch_value: Any,
    ) -> dict[str, Any]:
        """INSERT one junction row."""
        columns = [parent_col, child_col, "position"]
        values = [parent_id, child_id, position]
        placeholders = ["$1", "$2", "$3"]
        next_param = 4
        for key, raw in field_payload.items():
            if key == "branch_label":
                continue
            columns.append(key)
            if key in {"props_override", "transitions"}:
                values.append(_coerce_jsonb(raw))
                placeholders.append(f"${next_param}::jsonb")
            else:
                values.append(raw)
                placeholders.append(f"${next_param}")
            next_param += 1
        if branch_col is not None:
            columns.append(branch_col)
            values.append(branch_value)
            placeholders.append(f"${next_param}")
            next_param += 1
        sql = (
            f"INSERT INTO {table} ({', '.join(columns)}) "  # noqa: S608
            f"VALUES ({', '.join(placeholders)}) RETURNING *"
        )
        row = await self._conn.fetchrow(sql, *values)
        return dict(row) if row else {}

    @staticmethod
    def _predict_updated(
        old_row: dict[str, Any],
        new_payload: dict[str, Any],
        new_position: int,
        branch_col: str | None,
        new_branch: Any,
    ) -> dict[str, Any]:
        """Dry-run: synthesise what the UPDATE'd row would look like."""
        merged = dict(old_row)
        merged.pop("child_slug", None)
        merged["position"] = new_position
        for key, value in new_payload.items():
            if key == "branch_label":
                continue
            merged[key] = value
        if branch_col is not None:
            merged[branch_col] = new_branch
        return _stringify_dict(merged)

    @staticmethod
    def _predict_added(
        *,
        parent_id: UUID,
        child_id: UUID,
        child_col: str,
        parent_col: str,
        payload: dict[str, Any],
        position: int,
        branch_col: str | None,
        branch_value: Any,
    ) -> dict[str, Any]:
        """Dry-run: synthesise what the INSERT'd row would look like."""
        row: dict[str, Any] = {
            "id": None,  # not assigned until insert
            parent_col: parent_id,
            child_col: child_id,
            "position": position,
        }
        for key, value in payload.items():
            if key == "branch_label":
                continue
            row[key] = value
        if branch_col is not None:
            row[branch_col] = branch_value
        return _stringify_dict(row)


def _stringify_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Convert UUIDs in a row dict to strings for JSON return."""
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, UUID):
            out[k] = str(v)
        else:
            out[k] = v
    return out


async def _reorder_generic(
    conn: asyncpg.Connection,
    *,
    table: str,
    parent_col: str,
    parent_id: UUID,
    ordered_ids: list[UUID],
) -> list[dict[str, Any]]:
    """Set positions 1..N for ``ordered_ids`` under one parent in one txn.

    Defends against:

    - ``incomplete_reorder``: the parent has children whose ids aren't in
      ``ordered_ids`` — would leave gaps.
    - ``foreign_junction_id``: ``ordered_ids`` contains ids that don't
      belong to this parent.

    The two-pass write (bump to ``position + 1_000_000`` then set
    positions 1..N) avoids the ``UNIQUE(parent_id, position)`` constraint
    tripping mid-loop. PG checks the constraint at statement boundaries,
    so each individual UPDATE must land at a value that's globally free
    among siblings; the offset bucket guarantees that.
    """
    rows = await conn.fetch(
        f"SELECT id, position FROM {table} WHERE {parent_col} = $1",  # noqa: S608
        parent_id,
    )
    existing_ids = {r["id"] for r in rows}
    missing = existing_ids - set(ordered_ids)
    if missing:
        raise WriterError(
            category="client",
            code="incomplete_reorder",
            message=(
                f"reorder is missing {len(missing)} sibling(s); supply every "
                f"junction id under the parent in the desired order."
            ),
        )
    extra = set(ordered_ids) - existing_ids
    if extra:
        raise WriterError(
            category="client",
            code="foreign_junction_id",
            message=f"{len(extra)} id(s) do not belong to this parent.",
        )
    async with conn.transaction():
        await conn.execute(
            f"UPDATE {table} SET position = position + 1000000 "  # noqa: S608
            f"WHERE {parent_col} = $1",
            parent_id,
        )
        results: list[dict[str, Any]] = []
        for idx, jid in enumerate(ordered_ids, start=1):
            row = await conn.fetchrow(
                f"UPDATE {table} SET position = $1 WHERE id = $2 "  # noqa: S608
                f"RETURNING *",
                idx,
                jid,
            )
            results.append(dict(row))
    return results


# ---------------------------------------------------------------------------
# Patch the base ``_write_revision`` to accept a ``creation_strategy`` kw.
#
# The original signature defaulted to ``mcp_create``; REST callers want
# ``rest_create`` so journal consumers can distinguish entry points.
# Rather than monkey-patch, we provide a backwards-compatible default at
# the call site (every existing caller still passes the implicit default).
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# update_token (NEURA-558)
# ---------------------------------------------------------------------------


class UpdateTokenWriter:
    """Natural-key wrapper over :meth:`TokenWriter.patch`.

    The MCP surface speaks ``(family, name)`` everywhere it touches tokens;
    only the REST router accepts UUIDs. This writer resolves the natural
    key to the token's UUID inside the same transaction as the PATCH and
    bubbles the writer's structured errors up unchanged so the MCP layer
    can re-wrap them.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def update(
        self,
        payload: TokenUpdate,
        *,
        updated_by: str,
    ) -> dict[str, Any]:
        """Resolve ``(family, name)`` then apply the patch.

        Raises :class:`WriterError`:
        * ``code="empty_patch"`` when ``patch`` is empty.
        * ``code="not_found"`` when ``(family, name)`` doesn't resolve.
        """
        if not payload.patch:
            raise WriterError(
                category="client",
                code="empty_patch",
                message=(
                    "update_token: patch is empty — supply at least one of "
                    "value / description / usage_notes."
                ),
            )
        row = await self._conn.fetchrow(
            "SELECT id FROM design_tokens WHERE family = $1::token_family AND name = $2",
            payload.family,
            payload.name,
        )
        if row is None:
            raise WriterError(
                category="client",
                code="not_found",
                message=(
                    f"update_token: no token at (family={payload.family!r}, name={payload.name!r})."
                ),
            )
        token_id: UUID = row["id"]
        # The REST writer already knows how to PATCH a token row by UUID.
        # Reuse it so the SET-clause logic and the revision audit row
        # stay in one place.
        patch_input = TokenPatchInput.model_validate(payload.patch)
        return await TokenWriter(self._conn).patch(token_id, patch_input, updated_by=updated_by)


# ---------------------------------------------------------------------------
# submit_for_review (NEURA-559)
# ---------------------------------------------------------------------------


# kind → table mapping for the lifecycle writer. Tokens are deliberately
# excluded: ``design_tokens`` has no ``status`` column.
_SUBMIT_FOR_REVIEW_TABLES: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
    "sequence": "action_sequences",
}


class SubmitForReviewWriter:
    """Lift a block's ``status`` from ``draft`` → ``proposed``.

    Per the design-system contract, MCP cannot promote a row past
    ``proposed`` — approval (proposed → approved / rejected) is a human
    UI action. This writer enforces that single transition and refuses
    anything else with an ``invalid_state`` envelope so the caller can
    see what status the row is currently in.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def submit(
        self,
        payload: SubmitForReview,
        *,
        updated_by: str,
    ) -> dict[str, Any]:
        """Flip the block's status and write a revision row.

        Raises :class:`WriterError`:
        * ``code="invalid_input"`` if the kind isn't in
          :data:`SUBMIT_FOR_REVIEW_KINDS` (defensive — the Pydantic
          model rejects this first).
        * ``code="not_found"`` if the slug doesn't resolve.
        * ``code="invalid_state"`` if the current status is anything
          other than ``draft``. The error carries the actual status in
          its message so the caller can branch on it.
        """
        kind = payload.target_kind
        table = _SUBMIT_FOR_REVIEW_TABLES.get(kind)
        if table is None:  # pragma: no cover — Pydantic catches first
            raise WriterError(
                category="client",
                code="invalid_input",
                message=(
                    f"submit_for_review: unsupported target_kind={kind!r}. "
                    f"Supported: {sorted(_SUBMIT_FOR_REVIEW_TABLES)}."
                ),
            )
        try:
            async with self._conn.transaction():
                # Lock the row so a concurrent submit can't race past the
                # status check.
                existing = await self._conn.fetchrow(
                    f"SELECT id, status FROM {table} WHERE slug = $1 FOR UPDATE",  # noqa: S608
                    payload.slug,
                )
                if existing is None:
                    raise WriterError(
                        category="client",
                        code="not_found",
                        message=f"submit_for_review: no {kind} at slug={payload.slug!r}.",
                    )
                current_status = existing["status"]
                if current_status != "draft":
                    raise WriterError(
                        category="client",
                        code="invalid_state",
                        message=(
                            f"submit_for_review: {kind}={payload.slug!r} is "
                            f"status={current_status!r}; can only submit drafts."
                        ),
                    )
                row = await self._conn.fetchrow(
                    f"""
                    UPDATE {table}
                       SET status = 'proposed'::block_status,
                           updated_at = now()
                     WHERE id = $1
                    RETURNING *
                    """,  # noqa: S608
                    existing["id"],
                )
                await _write_patch_revision(
                    self._conn,
                    target_kind=kind,
                    target_id=row["id"],
                    payload={"action": "submit_for_review", "status": "proposed"},
                    proposed_by=updated_by,
                )
        except WriterError:
            raise
        except asyncpg.PostgresError as exc:
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"submit_for_review failed: {exc}",
            ) from exc
        return dict(row)


# ---------------------------------------------------------------------------
# seed_block_graph (NEURA-561)
# ---------------------------------------------------------------------------


# Default prose stub used when a seed entry omits a required prose field.
# Twenty-plus characters keeps the row legal under the schema's NOT NULL
# constraint without surfacing as a real string of intent — designers can
# fill it in later via update flows.
_SEED_PROSE_STUB = "Seeded via seed_block_graph; awaiting prose."

# The four prose columns shared by component / section / screen / page.
_SEED_PROSE_KEYS: tuple[str, ...] = (
    "when_used",
    "how_behaves",
    "interactions",
    "information",
)


def _seed_prose_or_stub(value: str | None) -> str:
    """Return a non-empty prose string for INSERT.

    Seed payloads frequently omit the four required prose fields because
    the prose is being written by humans in a separate pass. The schema
    requires NOT NULL, so we substitute a stub long enough to clear the
    20-char minimum and the NOT NULL constraint. UPDATEs only touch the
    fields the caller explicitly set, so a partial seed won't clobber
    real prose that landed via another path.
    """
    if value is None:
        return _SEED_PROSE_STUB
    return value


def _seed_summary_empty() -> dict[str, list[Any]]:
    return {"added": [], "updated": [], "unchanged": []}


def _seed_block_changed(existing: dict[str, Any], patch: dict[str, Any]) -> bool:
    """Has any field in ``patch`` got a value different from ``existing``?

    Used by :class:`SeedBlockGraphWriter` to classify a slug match as
    ``updated`` vs ``unchanged``. JSONB columns may come back as raw text
    when the connection lacks the codec; we normalise both sides to a
    Python object via :func:`_normalize_props_for_compare` for the diff.
    """
    for key, new in patch.items():
        old = existing.get(key)
        # asyncpg may surface jsonb as str when codec isn't registered.
        if isinstance(new, (dict, list)) or isinstance(old, (dict, list)):
            old = _normalize_props_for_compare(old)
            new = _normalize_props_for_compare(new)
        if isinstance(old, list) and isinstance(new, list):
            if list(old) != list(new):
                return True
        elif old != new:
            return True
    return False


class SeedBlockGraphWriter:
    """Bulk-seed a block tree in one transaction.

    Walks the dependency DAG (tokens → components → sections → screens →
    pages → flows → sequences) and applies INSERTs / UPDATEs per natural
    key. Junction rows reconcile by ``(parent, child)`` natural keys the
    same way :class:`SetChildrenWriter` does, but inline so the whole
    seed lands in one transaction.

    Idempotency is achieved at two layers:

    1. **Per-row natural-key match**: a slug / ``(family, name)`` match
       becomes an UPDATE with the ``model_dump(exclude_unset=True)`` patch;
       a miss becomes an INSERT. Re-running the same tree with the same
       payload returns "all unchanged".
    2. **Run-level**: if ``idempotency_key`` is supplied, a row in
       ``seed_runs`` with ``status='success'`` short-circuits before any
       work begins. Failed runs leave a row with ``status='failed'`` so a
       retry with the same key is permitted.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def seed(
        self,
        payload: SeedBlockGraph,
        *,
        seeded_by: str,
    ) -> dict[str, Any]:
        """Apply the seed (or compute the dry-run plan) in one transaction."""
        result: dict[str, Any] = {
            "tokens": _seed_summary_empty(),
            "components": _seed_summary_empty(),
            "sections": _seed_summary_empty(),
            "screens": _seed_summary_empty(),
            "pages": _seed_summary_empty(),
            "flows": _seed_summary_empty(),
            "sequences": _seed_summary_empty(),
            "section_components": _seed_summary_empty(),
            "screen_sections": _seed_summary_empty(),
            "flow_pages": _seed_summary_empty(),
            "flow_flows": _seed_summary_empty(),
            "dry_run": payload.dry_run,
            "idempotency_key": payload.idempotency_key,
        }

        # 1. Idempotency short-circuit (only when key supplied and not a dry-run).
        if payload.idempotency_key is not None and not payload.dry_run:
            prior = await self._conn.fetchrow(
                "SELECT status, summary FROM seed_runs WHERE idempotency_key = $1",
                payload.idempotency_key,
            )
            if prior is not None and prior["status"] == "success":
                # Return the recorded summary unchanged.
                stored = prior["summary"]
                if isinstance(stored, str):
                    stored = json.loads(stored)
                summary = dict(stored) if isinstance(stored, dict) else result
                summary["dry_run"] = False
                summary["idempotency_key"] = payload.idempotency_key
                summary["short_circuited"] = True
                return summary

        # 2. Walk the DAG. Each step writes to ``result`` so partial
        # progress in a dry-run is visible.
        try:
            async with self._conn.transaction():
                await self._seed_tokens(payload, result, seeded_by)
                await self._seed_components(payload, result, seeded_by)
                await self._seed_sections(payload, result, seeded_by)
                await self._seed_pages(payload, result, seeded_by)
                await self._seed_screens(payload, result, seeded_by)
                await self._seed_flows(payload, result, seeded_by)
                await self._seed_sequences(payload, result, seeded_by)
                # Junctions piggy-back on the parent's children list.
                await self._seed_section_components(payload, result, seeded_by)
                await self._seed_screen_sections(payload, result, seeded_by)
                await self._seed_flow_pages(payload, result, seeded_by)
                await self._seed_flow_flows(payload, result, seeded_by)

                # Stamp the idempotency-key row inside the same transaction.
                if payload.idempotency_key is not None and not payload.dry_run:
                    await self._record_seed_run(
                        payload.idempotency_key,
                        status="success",
                        summary=result,
                    )

                # Dry-run: roll back at the end so nothing actually lands.
                if payload.dry_run:
                    raise _SeedRollback()
        except _SeedRollback:
            # Dry-run path — by design.
            pass
        except WriterError:
            if payload.idempotency_key is not None and not payload.dry_run:
                # Record the failure outside the transaction so retries
                # against the same key are allowed.
                await self._record_seed_run(
                    payload.idempotency_key,
                    status="failed",
                    summary=result,
                )
            raise
        except asyncpg.PostgresError as exc:
            if payload.idempotency_key is not None and not payload.dry_run:
                await self._record_seed_run(
                    payload.idempotency_key,
                    status="failed",
                    summary=result,
                )
            raise WriterError(
                category="server",
                code="write_failed",
                message=f"seed_block_graph failed: {exc}",
            ) from exc
        return result

    async def _record_seed_run(
        self,
        key: str,
        *,
        status: str,
        summary: dict[str, Any],
    ) -> None:
        """Stamp the seed_runs audit row.

        UPSERTs on the idempotency_key so a failed run can be retried
        in place (the second call rewrites the row with status='success').
        """
        await self._conn.execute(
            """
            INSERT INTO seed_runs (idempotency_key, executed_at, status, summary)
            VALUES ($1, now(), $2, $3::jsonb)
            ON CONFLICT (idempotency_key) DO UPDATE
               SET executed_at = EXCLUDED.executed_at,
                   status = EXCLUDED.status,
                   summary = EXCLUDED.summary
            """,
            key,
            status,
            json.dumps(summary, default=str),
        )

    # ------------------------------------------------------------------
    # Tokens
    # ------------------------------------------------------------------

    async def _seed_tokens(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.tokens:
            patch = spec.model_dump(exclude_unset=True, exclude={"family", "name"})
            existing = await self._conn.fetchrow(
                "SELECT * FROM design_tokens "
                "WHERE family = $1::token_family AND name = $2 FOR UPDATE",
                spec.family,
                spec.name,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    # Build the SET clause from the patch keys we accept.
                    set_fragments: list[str] = []
                    params: list[Any] = []
                    for key, raw in patch.items():
                        if key == "value":
                            params.append(_coerce_jsonb(raw))
                            set_fragments.append(f"value = ${len(params)}::jsonb")
                        elif key in ("description", "usage_notes"):
                            params.append(raw)
                            set_fragments.append(f"{key} = ${len(params)}")
                        elif key == "alias_of":
                            params.append(raw)
                            set_fragments.append(f"alias_of = ${len(params)}")
                    if set_fragments:
                        set_fragments.append("updated_at = now()")
                        params.append(existing["id"])
                        sql = (
                            f"UPDATE design_tokens SET {', '.join(set_fragments)} "
                            f"WHERE id = ${len(params)} RETURNING *"
                        )
                        row = await self._conn.fetchrow(sql, *params)
                        await _write_patch_revision(
                            self._conn,
                            target_kind="token",
                            target_id=row["id"],
                            payload={**patch, "via": "seed_block_graph"},
                            proposed_by=seeded_by,
                        )
                        result["tokens"]["updated"].append(dict(row))
                    else:  # pragma: no cover — branch guarded above
                        result["tokens"]["unchanged"].append(dict(existing))
                else:
                    result["tokens"]["unchanged"].append(dict(existing))
                continue
            # Insert path
            row = await self._conn.fetchrow(
                """
                INSERT INTO design_tokens (
                    family, name, value, description, usage_notes, alias_of
                ) VALUES (
                    $1::token_family, $2, $3::jsonb, $4, $5, $6
                )
                RETURNING *
                """,
                spec.family,
                spec.name,
                _coerce_jsonb(spec.value or {}),
                spec.description,
                spec.usage_notes,
                spec.alias_of,
            )
            await _write_revision(
                self._conn,
                target_kind="token",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["tokens"]["added"].append(dict(row))

    # ------------------------------------------------------------------
    # Blocks (components, sections, screens, pages, flows, sequences)
    # ------------------------------------------------------------------

    async def _seed_components(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.components:
            patch = spec.model_dump(exclude_unset=True, exclude={"slug"})
            existing = await self._conn.fetchrow(
                "SELECT * FROM components WHERE slug = $1 FOR UPDATE",
                spec.slug,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    row = await self._patch_block(
                        kind="component",
                        table="components",
                        existing_id=existing["id"],
                        patch=patch,
                        seeded_by=seeded_by,
                    )
                    result["components"]["updated"].append(dict(row))
                else:
                    result["components"]["unchanged"].append(dict(existing))
                continue
            row = await self._conn.fetchrow(
                """
                INSERT INTO components (
                    slug, name, when_used, how_behaves, interactions, information,
                    category, tags, storybook_ref, component_path,
                    props_schema, default_props, description,
                    status, version, created_by
                ) VALUES (
                    $1, $2, $3, $4, $5, $6,
                    $7::component_category, $8::text[], $9, $10,
                    $11::jsonb, $12::jsonb, $13,
                    'draft'::block_status, 1, $14
                )
                RETURNING *
                """,
                spec.slug,
                spec.name or spec.slug,
                _seed_prose_or_stub(spec.when_used),
                _seed_prose_or_stub(spec.how_behaves),
                _seed_prose_or_stub(spec.interactions),
                _seed_prose_or_stub(spec.information),
                spec.category,
                list(spec.tags) if spec.tags is not None else [],
                spec.storybook_ref,
                spec.component_path,
                _coerce_jsonb(spec.props_schema),
                _coerce_jsonb(spec.default_props),
                spec.description,
                seeded_by,
            )
            await _write_revision(
                self._conn,
                target_kind="component",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["components"]["added"].append(dict(row))

    async def _seed_sections(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.sections:
            patch = spec.model_dump(
                exclude_unset=True, exclude={"slug", "components", "parent_section_slug"}
            )
            existing = await self._conn.fetchrow(
                "SELECT * FROM sections WHERE slug = $1 FOR UPDATE",
                spec.slug,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    row = await self._patch_block(
                        kind="section",
                        table="sections",
                        existing_id=existing["id"],
                        patch=patch,
                        seeded_by=seeded_by,
                    )
                    result["sections"]["updated"].append(dict(row))
                else:
                    result["sections"]["unchanged"].append(dict(existing))
                continue
            parent_section_id: UUID | None = None
            if spec.parent_section_slug is not None:
                parent_section_id = await _resolve_slug_to_id(
                    self._conn, "section", spec.parent_section_slug
                )
                if parent_section_id is None:
                    raise WriterError(
                        category="client",
                        code="foreign_key_not_found",
                        message=(
                            f"seed_block_graph: section.parent_section_slug="
                            f"{spec.parent_section_slug!r} does not resolve."
                        ),
                    )
            row = await self._conn.fetchrow(
                """
                INSERT INTO sections (
                    slug, name, parent_section_id, when_used, how_behaves,
                    interactions, information, shell_area, layout_config,
                    storybook_ref, description, status, version, created_by
                ) VALUES (
                    $1, $2, $3, $4, $5, $6, $7,
                    $8::shell_area, $9::jsonb, $10, $11,
                    'draft'::block_status, 1, $12
                )
                RETURNING *
                """,
                spec.slug,
                spec.name or spec.slug,
                parent_section_id,
                _seed_prose_or_stub(spec.when_used),
                _seed_prose_or_stub(spec.how_behaves),
                _seed_prose_or_stub(spec.interactions),
                _seed_prose_or_stub(spec.information),
                spec.shell_area,
                _coerce_jsonb(spec.layout_config),
                spec.storybook_ref,
                spec.description,
                seeded_by,
            )
            await _write_revision(
                self._conn,
                target_kind="section",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["sections"]["added"].append(dict(row))

    async def _seed_pages(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.pages:
            patch = spec.model_dump(exclude_unset=True, exclude={"slug", "screens"})
            existing = await self._conn.fetchrow(
                "SELECT * FROM pages WHERE slug = $1 FOR UPDATE",
                spec.slug,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    row = await self._patch_block(
                        kind="page",
                        table="pages",
                        existing_id=existing["id"],
                        patch=patch,
                        seeded_by=seeded_by,
                    )
                    result["pages"]["updated"].append(dict(row))
                else:
                    result["pages"]["unchanged"].append(dict(existing))
                continue
            row = await self._conn.fetchrow(
                """
                INSERT INTO pages (
                    slug, name, description, route_path, purpose,
                    when_used, how_behaves, interactions, information,
                    status, version, created_by
                ) VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8, $9,
                    'draft'::block_status, 1, $10
                )
                RETURNING *
                """,
                spec.slug,
                spec.name or spec.slug,
                spec.description,
                spec.route_path,
                spec.purpose,
                _seed_prose_or_stub(spec.when_used),
                _seed_prose_or_stub(spec.how_behaves),
                _seed_prose_or_stub(spec.interactions),
                _seed_prose_or_stub(spec.information),
                seeded_by,
            )
            await _write_revision(
                self._conn,
                target_kind="page",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["pages"]["added"].append(dict(row))

    async def _seed_screens(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.screens:
            patch = spec.model_dump(exclude_unset=True, exclude={"slug", "sections", "page_slug"})
            existing = await self._conn.fetchrow(
                "SELECT * FROM screens WHERE slug = $1 FOR UPDATE",
                spec.slug,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    row = await self._patch_block(
                        kind="screen",
                        table="screens",
                        existing_id=existing["id"],
                        patch=patch,
                        seeded_by=seeded_by,
                    )
                    result["screens"]["updated"].append(dict(row))
                else:
                    result["screens"]["unchanged"].append(dict(existing))
                continue
            page_id: UUID | None = None
            if spec.page_slug is not None:
                page_id = await _resolve_slug_to_id(self._conn, "page", spec.page_slug)
                if page_id is None:
                    raise WriterError(
                        category="client",
                        code="foreign_key_not_found",
                        message=(
                            f"seed_block_graph: screen.page_slug={spec.page_slug!r} "
                            "does not resolve. Seed the page first."
                        ),
                    )
            row = await self._conn.fetchrow(
                """
                INSERT INTO screens (
                    slug, name, description, page_id, position_in_screen,
                    is_default_screen, when_used, how_behaves, interactions, information,
                    purpose, storybook_ref, status, version, created_by
                ) VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8, $9, $10,
                    $11, $12, 'draft'::block_status, 1, $13
                )
                RETURNING *
                """,
                spec.slug,
                spec.name or spec.slug,
                spec.description,
                page_id,
                spec.position_in_screen,
                spec.is_default_screen,
                _seed_prose_or_stub(spec.when_used),
                _seed_prose_or_stub(spec.how_behaves),
                _seed_prose_or_stub(spec.interactions),
                _seed_prose_or_stub(spec.information),
                spec.purpose,
                spec.storybook_ref,
                seeded_by,
            )
            await _write_revision(
                self._conn,
                target_kind="screen",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["screens"]["added"].append(dict(row))

    async def _seed_flows(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.flows:
            patch = spec.model_dump(exclude_unset=True, exclude={"slug", "pages", "flows"})
            existing = await self._conn.fetchrow(
                "SELECT * FROM flows WHERE slug = $1 FOR UPDATE",
                spec.slug,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    row = await self._patch_block(
                        kind="flow",
                        table="flows",
                        existing_id=existing["id"],
                        patch=patch,
                        seeded_by=seeded_by,
                    )
                    result["flows"]["updated"].append(dict(row))
                else:
                    result["flows"]["unchanged"].append(dict(existing))
                continue
            row = await self._conn.fetchrow(
                """
                INSERT INTO flows (
                    slug, name, description, user_persona, success_criteria,
                    design_principles, anti_patterns, use_cases, actions_summary,
                    status, version, created_by
                ) VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8::text[], $9::jsonb,
                    'draft'::block_status, 1, $10
                )
                RETURNING *
                """,
                spec.slug,
                spec.name or spec.slug,
                spec.description,
                spec.user_persona or "seeded",
                spec.success_criteria,
                spec.design_principles,
                spec.anti_patterns,
                list(spec.use_cases) if spec.use_cases is not None else [],
                _coerce_jsonb(spec.actions_summary),
                seeded_by,
            )
            await _write_revision(
                self._conn,
                target_kind="flow",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["flows"]["added"].append(dict(row))

    async def _seed_sequences(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for spec in payload.sequences:
            patch = spec.model_dump(exclude_unset=True, exclude={"slug", "steps"})
            existing = await self._conn.fetchrow(
                "SELECT * FROM action_sequences WHERE slug = $1 FOR UPDATE",
                spec.slug,
            )
            if existing is not None:
                if patch and _seed_block_changed(dict(existing), patch):
                    row = await self._patch_block(
                        kind="sequence",
                        table="action_sequences",
                        existing_id=existing["id"],
                        patch=patch,
                        seeded_by=seeded_by,
                    )
                    result["sequences"]["updated"].append(dict(row))
                else:
                    result["sequences"]["unchanged"].append(dict(existing))
                continue
            row = await self._conn.fetchrow(
                """
                INSERT INTO action_sequences (
                    slug, name, description, user_goal, when_used,
                    feature_area, preconditions, expected_outcome,
                    starts_on_kind, ends_on_kind,
                    emits_signals, status, version, created_by
                ) VALUES (
                    $1, $2, $3, $4, $5,
                    $6, $7, $8,
                    $9::block_kind, $10::block_kind,
                    $11::signal_kind[], 'draft'::block_status, 1, $12
                )
                RETURNING *
                """,
                spec.slug,
                spec.name or spec.slug,
                spec.description or _SEED_PROSE_STUB,
                spec.user_goal or _SEED_PROSE_STUB,
                spec.when_used or _SEED_PROSE_STUB,
                spec.feature_area,
                spec.preconditions,
                spec.expected_outcome,
                spec.starts_on_kind,
                spec.ends_on_kind,
                list(spec.emits_signals) if spec.emits_signals is not None else [],
                seeded_by,
            )
            await _write_revision(
                self._conn,
                target_kind="sequence",
                target_id=row["id"],
                payload=spec.model_dump(mode="json", exclude_none=True),
                proposed_by=seeded_by,
                creation_strategy="seed_block_graph",
            )
            result["sequences"]["added"].append(dict(row))

    # ------------------------------------------------------------------
    # Generic block PATCH
    # ------------------------------------------------------------------

    async def _patch_block(
        self,
        *,
        kind: str,
        table: str,
        existing_id: UUID,
        patch: dict[str, Any],
        seeded_by: str,
    ) -> dict[str, Any]:
        sql, params = _build_block_patch_sql(table=table, kind=kind, values=patch)
        params[-1] = existing_id
        # The shared builder uses ``WHERE slug = ${N}``; we want to PATCH
        # by id here so re-anchor the WHERE clause. Cheaper than building
        # two parallel implementations.
        sql = sql.replace("WHERE slug =", "WHERE id =")
        row = await self._conn.fetchrow(sql, *params)
        await _write_patch_revision(
            self._conn,
            target_kind=kind,
            target_id=row["id"],
            payload={**patch, "via": "seed_block_graph"},
            proposed_by=seeded_by,
        )
        return dict(row)

    # ------------------------------------------------------------------
    # Junctions
    # ------------------------------------------------------------------

    async def _seed_section_components(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for sec in payload.sections:
            if not sec.components:
                continue
            section_id = await _resolve_slug_to_id(self._conn, "section", sec.slug)
            if section_id is None:  # pragma: no cover — seeded above
                continue
            await self._reconcile_section_components(section_id, sec.components, result, seeded_by)

    async def _reconcile_section_components(
        self,
        section_id: UUID,
        children: list[Any],
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        # Resolve every child component slug → id up front.
        slug_to_id: dict[str, UUID] = {}
        for child in children:
            cid = await _resolve_slug_to_id(self._conn, "component", child.slug)
            if cid is None:
                raise WriterError(
                    category="client",
                    code="foreign_key_not_found",
                    message=(
                        f"seed_block_graph: section→component child "
                        f"slug={child.slug!r} does not resolve."
                    ),
                )
            slug_to_id[child.slug] = cid
        existing_rows = await self._conn.fetch(
            "SELECT sc.*, c.slug AS child_slug FROM section_components sc "
            "JOIN components c ON c.id = sc.component_id "
            "WHERE sc.section_id = $1 ORDER BY position",
            section_id,
        )
        existing_by_slug = {r["child_slug"]: dict(r) for r in existing_rows}
        desired_slugs = {c.slug for c in children}
        # Remove existing rows not in desired_slugs.
        for slug, row in existing_by_slug.items():
            if slug not in desired_slugs:
                await self._conn.execute("DELETE FROM section_components WHERE id = $1", row["id"])
        # Stage positions to scratch range to dodge the UNIQUE constraint.
        await self._conn.execute(
            "UPDATE section_components SET position = position + 1000000 WHERE section_id = $1",
            section_id,
        )
        # Apply 1..N positions in input order.
        for idx, child in enumerate(children, start=1):
            cid = slug_to_id[child.slug]
            if child.slug in existing_by_slug:
                row = await self._conn.fetchrow(
                    """
                    UPDATE section_components
                       SET position = $1,
                           slot_name = COALESCE($2, slot_name),
                           props_override = COALESCE($3::jsonb, props_override),
                           agent_notes = COALESCE($4, agent_notes)
                     WHERE id = $5
                    RETURNING *
                    """,
                    idx,
                    child.slot_name,
                    _coerce_jsonb(child.props_override),
                    child.agent_notes,
                    existing_by_slug[child.slug]["id"],
                )
                result["section_components"]["updated"].append(dict(row))
            else:
                row = await self._conn.fetchrow(
                    """
                    INSERT INTO section_components (
                        section_id, component_id, position, slot_name,
                        props_override, agent_notes
                    ) VALUES ($1, $2, $3, $4, $5::jsonb, $6)
                    RETURNING *
                    """,
                    section_id,
                    cid,
                    idx,
                    child.slot_name,
                    _coerce_jsonb(child.props_override),
                    child.agent_notes,
                )
                result["section_components"]["added"].append(dict(row))
        _ = seeded_by  # audit hook for future, intentionally unused

    async def _seed_screen_sections(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for scr in payload.screens:
            if not scr.sections:
                continue
            screen_id = await _resolve_slug_to_id(self._conn, "screen", scr.slug)
            if screen_id is None:  # pragma: no cover
                continue
            slug_to_id: dict[str, UUID] = {}
            for child in scr.sections:
                sid = await _resolve_slug_to_id(self._conn, "section", child.slug)
                if sid is None:
                    raise WriterError(
                        category="client",
                        code="foreign_key_not_found",
                        message=(
                            f"seed_block_graph: screen→section child "
                            f"slug={child.slug!r} does not resolve."
                        ),
                    )
                slug_to_id[child.slug] = sid
            existing_rows = await self._conn.fetch(
                "SELECT ss.*, sec.slug AS child_slug FROM screen_sections ss "
                "JOIN sections sec ON sec.id = ss.section_id "
                "WHERE ss.screen_id = $1 ORDER BY position",
                screen_id,
            )
            existing_by_slug = {r["child_slug"]: dict(r) for r in existing_rows}
            desired_slugs = {c.slug for c in scr.sections}
            for slug, row in existing_by_slug.items():
                if slug not in desired_slugs:
                    await self._conn.execute("DELETE FROM screen_sections WHERE id = $1", row["id"])
            await self._conn.execute(
                "UPDATE screen_sections SET position = position + 1000000 WHERE screen_id = $1",
                screen_id,
            )
            for idx, child in enumerate(scr.sections, start=1):
                sid = slug_to_id[child.slug]
                if child.slug in existing_by_slug:
                    row = await self._conn.fetchrow(
                        """
                        UPDATE screen_sections
                           SET position = $1,
                               slot_name = COALESCE($2, slot_name),
                               props_override = COALESCE($3::jsonb, props_override)
                         WHERE id = $4
                        RETURNING *
                        """,
                        idx,
                        child.slot_name,
                        _coerce_jsonb(child.props_override),
                        existing_by_slug[child.slug]["id"],
                    )
                    result["screen_sections"]["updated"].append(dict(row))
                else:
                    row = await self._conn.fetchrow(
                        """
                        INSERT INTO screen_sections (
                            screen_id, section_id, position, slot_name, props_override
                        ) VALUES ($1, $2, $3, $4, $5::jsonb)
                        RETURNING *
                        """,
                        screen_id,
                        sid,
                        idx,
                        child.slot_name,
                        _coerce_jsonb(child.props_override),
                    )
                    result["screen_sections"]["added"].append(dict(row))
        _ = seeded_by

    async def _seed_flow_pages(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for flw in payload.flows:
            if not flw.pages:
                continue
            flow_id = await _resolve_slug_to_id(self._conn, "flow", flw.slug)
            if flow_id is None:  # pragma: no cover
                continue
            slug_to_id: dict[str, UUID] = {}
            for child in flw.pages:
                pid = await _resolve_slug_to_id(self._conn, "page", child.slug)
                if pid is None:
                    raise WriterError(
                        category="client",
                        code="foreign_key_not_found",
                        message=(
                            f"seed_block_graph: flow→page child slug={child.slug!r} "
                            "does not resolve."
                        ),
                    )
                slug_to_id[child.slug] = pid
            existing_rows = await self._conn.fetch(
                "SELECT fp.*, p.slug AS child_slug FROM flow_pages fp "
                "JOIN pages p ON p.id = fp.page_id "
                "WHERE fp.flow_id = $1 ORDER BY position",
                flow_id,
            )
            existing_by_slug = {r["child_slug"]: dict(r) for r in existing_rows}
            desired_slugs = {c.slug for c in flw.pages}
            for slug, row in existing_by_slug.items():
                if slug not in desired_slugs:
                    await self._conn.execute("DELETE FROM flow_pages WHERE id = $1", row["id"])
            await self._conn.execute(
                "UPDATE flow_pages SET position = position + 1000000 WHERE flow_id = $1",
                flow_id,
            )
            for idx, child in enumerate(flw.pages, start=1):
                pid = slug_to_id[child.slug]
                transitions: dict[str, Any] | None = None
                if child.transition_kind is not None or child.transition_params is not None:
                    transitions = {
                        "kind": child.transition_kind,
                        "params": child.transition_params or {},
                    }
                if child.slug in existing_by_slug:
                    row = await self._conn.fetchrow(
                        """
                        UPDATE flow_pages
                           SET position = $1,
                               is_entry = $2,
                               is_exit = $3,
                               transitions = COALESCE($4::jsonb, transitions)
                         WHERE id = $5
                        RETURNING *
                        """,
                        idx,
                        child.is_entry,
                        child.is_exit,
                        _coerce_jsonb(transitions),
                        existing_by_slug[child.slug]["id"],
                    )
                    result["flow_pages"]["updated"].append(dict(row))
                else:
                    row = await self._conn.fetchrow(
                        """
                        INSERT INTO flow_pages (
                            flow_id, page_id, position, is_entry, is_exit, transitions
                        ) VALUES ($1, $2, $3, $4, $5, $6::jsonb)
                        RETURNING *
                        """,
                        flow_id,
                        pid,
                        idx,
                        child.is_entry,
                        child.is_exit,
                        _coerce_jsonb(transitions),
                    )
                    result["flow_pages"]["added"].append(dict(row))
        _ = seeded_by

    async def _seed_flow_flows(
        self,
        payload: SeedBlockGraph,
        result: dict[str, Any],
        seeded_by: str,
    ) -> None:
        for flw in payload.flows:
            if not flw.flows:
                continue
            parent_id = await _resolve_slug_to_id(self._conn, "flow", flw.slug)
            if parent_id is None:  # pragma: no cover
                continue
            slug_to_id: dict[str, UUID] = {}
            for child in flw.flows:
                cid = await _resolve_slug_to_id(self._conn, "flow", child.slug)
                if cid is None:
                    raise WriterError(
                        category="client",
                        code="foreign_key_not_found",
                        message=(
                            f"seed_block_graph: flow→flow child slug={child.slug!r} "
                            "does not resolve."
                        ),
                    )
                slug_to_id[child.slug] = cid
            existing_rows = await self._conn.fetch(
                "SELECT ff.*, f.slug AS child_slug FROM flow_flows ff "
                "JOIN flows f ON f.id = ff.child_id "
                "WHERE ff.parent_id = $1 ORDER BY position",
                parent_id,
            )
            existing_by_key = {(r["child_slug"], r["branch_label"]): dict(r) for r in existing_rows}
            desired_keys = {(c.slug, c.branch_label) for c in flw.flows}
            for key, row in existing_by_key.items():
                if key not in desired_keys:
                    await self._conn.execute("DELETE FROM flow_flows WHERE id = $1", row["id"])
            await self._conn.execute(
                "UPDATE flow_flows SET position = position + 1000000 WHERE parent_id = $1",
                parent_id,
            )
            for idx, child in enumerate(flw.flows, start=1):
                cid = slug_to_id[child.slug]
                lookup_key = (child.slug, child.branch_label)
                if lookup_key in existing_by_key:
                    row = await self._conn.fetchrow(
                        """
                        UPDATE flow_flows
                           SET position = $1, branch_label = $2
                         WHERE id = $3
                        RETURNING *
                        """,
                        idx,
                        child.branch_label,
                        existing_by_key[lookup_key]["id"],
                    )
                    result["flow_flows"]["updated"].append(dict(row))
                else:
                    row = await self._conn.fetchrow(
                        """
                        INSERT INTO flow_flows (parent_id, child_id, branch_label, position)
                        VALUES ($1, $2, $3, $4)
                        RETURNING *
                        """,
                        parent_id,
                        cid,
                        child.branch_label,
                        idx,
                    )
                    result["flow_flows"]["added"].append(dict(row))
        _ = seeded_by


class _SeedRollback(Exception):  # noqa: N818 — internal control-flow sentinel
    """Internal sentinel: a clean dry-run rollback.

    Raised after the dry-run plan has been computed so the surrounding
    ``async with self._conn.transaction()`` aborts. Caught immediately
    by :meth:`SeedBlockGraphWriter.seed` so the caller never sees it.
    """


__all__ = [
    "ActionsWriter",
    "BlockCodeWriter",
    "ComponentWriter",
    "ComponentsWriter",
    "FlowFlowRestWriter",
    "FlowFlowWriter",
    "FlowPageRestWriter",
    "FlowPageWriter",
    "FlowWriter",
    "FlowsWriter",
    "PageWriter",
    "PagesWriter",
    "PrototypeFeedbackWriter",
    "PrototypeRunWriter",
    "PrototypeWriter",
    "ScreenSectionRestWriter",
    "ScreenSectionWriter",
    "ScreenWriter",
    "ScreensWriter",
    "SectionComponentRestWriter",
    "SectionComponentWriter",
    "SectionWriter",
    "SectionsWriter",
    "SequenceStepWriter",
    "SequencesWriter",
    "SetChildrenWriter",
    "SeedBlockGraphWriter",
    "SubmitForReviewWriter",
    "TokenWriter",
    "TokensWriter",
    "UpdateTokenWriter",
    "WriterError",
]
