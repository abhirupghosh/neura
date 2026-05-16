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
    ActionCreate,
    BlockCodeWriteInput,
    ComponentCreate,
    FlowCreate,
    FlowFlowAdd,
    FlowPageAdd,
    PageCreate,
    ScreenCreate,
    ScreenSectionAdd,
    SectionComponentAdd,
    SectionCreate,
    SequenceCreate,
    SequenceStepAdd,
    TokenCreate,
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
        try:
            async with self._conn.transaction():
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
                    RETURNING id, slug, name, parent_section_id, when_used,
                              how_behaves, interactions, information, shell_area,
                              layout_config, storybook_ref, description, status,
                              version, created_by, created_at, updated_at,
                              canonical_prototype_id
                    """,
                    payload.slug,
                    payload.name,
                    parent_section_id,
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


__all__ = [
    "ActionsWriter",
    "BlockCodeWriter",
    "ComponentsWriter",
    "FlowFlowWriter",
    "FlowPageWriter",
    "FlowsWriter",
    "PagesWriter",
    "PrototypeFeedbackWriter",
    "PrototypeRunWriter",
    "PrototypeWriter",
    "ScreenSectionWriter",
    "ScreensWriter",
    "SectionComponentWriter",
    "SectionsWriter",
    "SequenceStepWriter",
    "SequencesWriter",
    "TokensWriter",
    "WriterError",
]
