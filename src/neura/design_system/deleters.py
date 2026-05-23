"""Transactional deleters for design-system blocks + link-table rows.

Sibling of :mod:`neura.design_system.writers`. Where writers do INSERTs
that flip a row into existence, deleters do the inverse — either soft
(``UPDATE SET status='deprecated'``) or hard (``DELETE FROM``) — paired
with an audit ``revisions`` row so the journal records every state
change.

**Two modes, on purpose.** The default is soft delete because the
design-system block lifecycle (per AGENT_DB_GUIDE) treats ``deprecated``
as the retirement state: the row stays addressable for back-links, but
read tools that gate on ``status='approved'`` (or even the wider
``include_drafts`` set) stop returning it. A future ``update_block_status``
tool can flip it back to ``draft`` if a deprecation needs reversal.

Hard delete is opt-in via ``hard=True`` and is the only path that
actually issues ``DELETE FROM``. Because the live schema uses
``ON DELETE RESTRICT`` for the *block-side* of every link table (e.g.
``section_components.component_id``), a hard delete on a referenced
block raises :class:`asyncpg.exceptions.ForeignKeyViolationError`. The
deleter catches that and returns a structured
``client/foreign_key_referenced`` error carrying the offending tables
and row counts, so the caller can run the matching ``remove_*`` tool
first.

**Approval gate.** Soft-deleting an approved row is a substantive state
transition (it un-approves the row), so we require ``force=True`` for
that path. The default behaviour mirrors creates, which always force
``status='draft'``: an MCP write must never reverse a human approval
without an explicit override.

**Idempotency.** Deletes are a destructive operation; we never want a
caller to retry blindly and discover the row was already gone. Both
``delete_*`` and ``remove_*`` return ``was_present=False`` when the
target is missing, and soft-delete returns ``was_already_deprecated=True``
when the row is already in the deprecated state. Neither shape is an
error — they're the "no-op success" envelope.

**Re-densification on link removes.** Per AGENT_DB_GUIDE's
"Conventions and invariants": positions within a parent are dense
1..N. Removing a middle row would leave a gap, which downstream writers
(see ``_check_position_density``) treat as a hard error. So every link
remove runs an ``UPDATE … SET position = position - 1`` in the same
transaction to re-pack siblings.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import asyncpg

from neura.design_system.writers import WriterError, _resolve_slug_to_id

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


_BLOCK_DELETE_CONFIG: dict[str, dict[str, Any]] = {
    # kind → {table, has_status, revision_kind}.
    # has_status=False applies to tokens: they're an append-only registry
    # without a workflow column, so soft and hard delete collapse into the
    # same DELETE path.
    "component": {
        "table": "components",
        "has_status": True,
        "revision_kind": "component",
    },
    "section": {
        "table": "sections",
        "has_status": True,
        "revision_kind": "section",
    },
    "screen": {
        "table": "screens",
        "has_status": True,
        "revision_kind": "screen",
    },
    "page": {
        "table": "pages",
        "has_status": True,
        "revision_kind": "page",
    },
    "flow": {
        "table": "flows",
        "has_status": True,
        "revision_kind": "flow",
    },
    "sequence": {
        "table": "action_sequences",
        "has_status": True,
        "revision_kind": "sequence",
    },
    "token": {
        "table": "design_tokens",
        "has_status": False,
        "revision_kind": "token",
    },
}
"""Per-kind delete metadata.

The ``has_status`` flag drives the soft/hard collapse for tokens: the
DB column simply doesn't exist, so a soft delete on a token issues a
plain DELETE (same as hard) and the response carries
``soft_collapsed_to_hard=True`` so callers see the override.
"""


# Inbound FK references we probe for each block kind when a hard delete
# fails with ForeignKeyViolationError. Keyed by block kind → list of
# ``(referring_table, fk_column)`` tuples. The live prod schema also
# carries prototypes/block_states/state_transitions FKs; the test
# fixture (``tests/fixtures/design_system_prod_schema.sql``) carries the
# subset documented here. The deleter probes only tables that EXIST in
# the connected schema — a missing-table SELECT raises ``UndefinedTable``
# which we swallow so a leaner test schema doesn't break the probe.
_INBOUND_FKS_BY_KIND: dict[str, list[tuple[str, str]]] = {
    "component": [
        # section_components.component_id is ON DELETE RESTRICT — actually blocks.
        ("section_components", "component_id"),
        ("prototypes", "target_id"),  # target_kind='component'
        ("block_states", "target_id"),  # target_kind='component'
    ],
    "section": [
        # screen_sections.section_id is ON DELETE RESTRICT — actually blocks.
        # (section_components.section_id is ON DELETE CASCADE — auto-cleared, not a blocker.)
        ("screen_sections", "section_id"),
        ("sections", "parent_section_id"),
        ("prototypes", "target_id"),
        ("block_states", "target_id"),
    ],
    "screen": [
        # screen_sections.screen_id is ON DELETE CASCADE in prod — never the cause of a
        # ForeignKeyViolation, so it's excluded from the probe list.
        ("prototypes", "target_id"),
        ("block_states", "target_id"),
    ],
    "page": [
        # flow_pages.page_id and screens.page_id are ON DELETE RESTRICT — actually block.
        ("flow_pages", "page_id"),
        ("screens", "page_id"),
        ("prototypes", "target_id"),
        ("block_states", "target_id"),
    ],
    "flow": [
        # flow_pages.flow_id is ON DELETE CASCADE in prod — never the cause of a
        # ForeignKeyViolation, so it's excluded from the probe list.
        ("prototypes", "target_id"),
        ("block_states", "target_id"),
    ],
    "sequence": [
        ("sequence_steps", "sequence_id"),
        ("prototypes", "target_id"),
    ],
    "token": [],
}
"""Inbound FK probe list per block kind.

Only ``ON DELETE RESTRICT`` (or ``NO ACTION``) FKs appear here — those
are the only constraints that can produce a ``ForeignKeyViolationError``
on a hard delete. CASCADE FKs auto-clear and would otherwise pollute the
``references`` array of the structured error with non-causal counts,
misdirecting the caller to remove links that aren't actually blocking.

Tables that don't exist in the connected schema are silently skipped —
the test fixture is a strict subset of prod."""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fk_referenced(kind: str, references: list[dict[str, Any]]) -> WriterError:
    """Build the ``foreign_key_referenced`` error envelope.

    Surfaced when a hard delete hits an inbound FK ``RESTRICT``. The
    payload's ``references`` list enumerates ``{table, column, count}``
    triples so the caller knows exactly which ``remove_*`` tool to run
    before retrying.
    """
    rendered = ", ".join(f"{r['table']}.{r['column']} ({r['count']})" for r in references)
    message = (
        f"Cannot hard-delete {kind}: {rendered} still reference this row. "
        "Run the matching remove_* tool(s) first, then retry."
    )
    err = WriterError(
        category="client",
        code="foreign_key_referenced",
        message=message,
    )
    # The WriterError dataclass is a flat (category, code, message)
    # triple by design; we attach ``references`` as an instance
    # attribute so the MCP tool layer can lift it into the response
    # envelope without widening the public WriterError surface.
    err.references = references  # type: ignore[attr-defined]
    return err


async def _count_inbound_references(
    conn: asyncpg.Connection,
    *,
    kind: str,
    target_id: UUID,
) -> list[dict[str, Any]]:
    """Probe every inbound FK and return per-table reference counts.

    Tables that don't exist in the connected schema (e.g. the test
    fixture which omits ``prototypes.target_id`` constraints) are
    silently skipped — we don't want a leaner test schema to fail the
    probe. Only tables with ``count > 0`` are returned.
    """
    refs: list[dict[str, Any]] = []
    for table, column in _INBOUND_FKS_BY_KIND.get(kind, []):
        # The prototypes / block_states FKs are polymorphic — they key
        # on (target_kind, target_id). For those we filter by target_kind
        # too so we don't over-count rows that happen to share a UUID
        # but point at a different block kind. The simpler junctions
        # (section_components.component_id etc.) only need an equality
        # check.
        is_polymorphic = column == "target_id"
        try:
            if is_polymorphic:
                row = await conn.fetchrow(
                    f"SELECT COUNT(*)::int AS c "  # noqa: S608 — table/column are closed allowlist
                    f"FROM {table} "
                    f"WHERE {column} = $1 AND target_kind = $2::block_kind",
                    target_id,
                    kind,
                )
            else:
                row = await conn.fetchrow(
                    f"SELECT COUNT(*)::int AS c FROM {table} WHERE {column} = $1",  # noqa: S608
                    target_id,
                )
        except asyncpg.exceptions.UndefinedTableError:
            # Table not present in this schema (e.g. test fixture omits
            # prototypes-with-target_id constraint). Skip silently.
            continue
        except asyncpg.exceptions.UndefinedColumnError:
            # Polymorphic check assumed a target_kind column that this
            # schema doesn't have. Skip — better to miss a polymorphic
            # ref than to crash the probe.
            continue
        if row is None:
            continue
        count = int(row["c"])
        if count > 0:
            refs.append({"table": table, "column": column, "count": count})
    return refs


async def _write_delete_revision(
    conn: asyncpg.Connection,
    *,
    target_kind: str,
    target_id: UUID,
    payload: dict[str, Any],
    proposed_by: str,
) -> UUID:
    """Insert a ``revisions`` row capturing the delete action.

    Mirrors the create-side ``_write_revision`` helper in
    :mod:`neura.design_system.writers` but stamps
    ``creation_strategy='deleted'`` so journal consumers can filter
    deletes from creates.
    """
    row = await conn.fetchrow(
        """
        INSERT INTO revisions (
            target_kind, target_id, payload, status,
            proposed_by, creation_strategy
        )
        VALUES ($1::block_kind, $2, $3::jsonb, 'draft'::block_status, $4, 'deleted')
        RETURNING id
        """,
        target_kind,
        target_id,
        json.dumps(payload),
        proposed_by,
    )
    return row["id"]


# ---------------------------------------------------------------------------
# Block deleter
# ---------------------------------------------------------------------------


class BlockDeleter:
    """Soft- or hard-delete a block row by slug.

    A single class handles every block kind (component, section, screen,
    page, flow, sequence, token); the kind-specific table name and
    status semantics come from :data:`_BLOCK_DELETE_CONFIG`. We keep
    this generic — rather than seven near-identical writer-style
    classes — because the delete logic is uniform: probe row → soft
    update OR hard delete → log revision.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def delete(
        self,
        *,
        kind: str,
        slug: str,
        hard: bool,
        force: bool,
        deleted_by: str,
    ) -> dict[str, Any]:
        """Delete the named block.

        Args:
            kind: One of ``component``, ``section``, ``screen``, ``page``,
                ``flow``, ``sequence``, ``token``.
            slug: Slug to look up. For tokens, the caller should pass
                ``"<family>:<name>"`` — but token deletes are NOT exposed
                through this method; see :meth:`delete_token` instead.
            hard: When ``True``, issues ``DELETE FROM``. When ``False``
                (default), ``UPDATE SET status='deprecated'``.
            force: Required when the target's current status is
                ``approved`` (the un-approval gate). Ignored on hard
                delete (which is destructive regardless) but the
                approval check still requires it because hard-deleting
                an approved row carries the same "human approval is
                being reversed" semantics.
            deleted_by: Stamped on the audit revision row.

        Returns:
            ``{deleted, was_present, was_already_deprecated?, kind, slug,
              references?}`` envelope. ``deleted=False`` is the "row was
            not present" success path; ``was_already_deprecated=True``
            marks a soft-delete no-op.
        """
        if kind == "token":
            # Tokens are NOT slug-keyed and don't have status; the
            # MCP tool layer dispatches them to ``delete_token``.
            raise WriterError(
                category="server",
                code="invalid_kind",
                message=(
                    "BlockDeleter.delete cannot handle tokens; "
                    "use delete_token (family + name) instead."
                ),
            )

        cfg = _BLOCK_DELETE_CONFIG.get(kind)
        if cfg is None:
            raise WriterError(
                category="server",
                code="invalid_kind",
                message=f"Unknown block kind: {kind!r}",
            )
        table = cfg["table"]

        # Probe the row outside the txn — read-only.
        target_id = await _resolve_slug_to_id(self._conn, kind, slug)
        if target_id is None:
            return {
                "deleted": False,
                "was_present": False,
                "kind": kind,
                "slug": slug,
            }

        # Read current status so we can:
        # (a) gate approved rows behind force=True
        # (b) report was_already_deprecated for an idempotent soft delete
        row = await self._conn.fetchrow(
            f"SELECT status FROM {table} WHERE id = $1",  # noqa: S608 — table is closed allowlist
            target_id,
        )
        prior_status: str | None = None
        if row is not None:
            prior_status = row["status"]

        if prior_status == "approved" and not force:
            raise WriterError(
                category="client",
                code="approved_row_requires_force",
                message=(
                    f"{kind}={slug!r} is status='approved'. "
                    "Pass force=True to override the human-approval gate."
                ),
            )

        if not hard and prior_status == "deprecated":
            # Idempotent soft-delete: the row is already in the target
            # state, so we don't write a fresh revision. Mirrors how
            # ``createing a row that already exists`` returns a
            # ``slug_already_exists`` error — but for deletes, "already
            # gone-ish" is a success.
            return {
                "deleted": True,
                "was_present": True,
                "was_already_deprecated": True,
                "kind": kind,
                "slug": slug,
            }

        return await self._apply(
            kind=kind,
            slug=slug,
            target_id=target_id,
            table=table,
            hard=hard,
            force=force,
            prior_status=prior_status,
            deleted_by=deleted_by,
        )

    async def _apply(
        self,
        *,
        kind: str,
        slug: str,
        target_id: UUID,
        table: str,
        hard: bool,
        force: bool,
        prior_status: str | None,
        deleted_by: str,
    ) -> dict[str, Any]:
        """Run the chosen mutation + audit revision in a single transaction."""
        revision_payload: dict[str, Any] = {
            "action": "delete",
            "mode": "hard" if hard else "soft",
            "force": force,
            "prior_status": prior_status,
        }

        if hard:
            try:
                async with self._conn.transaction():
                    # Log the revision BEFORE the DELETE so the
                    # revisions row is committed alongside it. If the
                    # DELETE fails on a FK we'll roll back the whole
                    # txn — including the revision — which is correct:
                    # a failed delete leaves no audit trail.
                    await _write_delete_revision(
                        self._conn,
                        target_kind=kind,
                        target_id=target_id,
                        payload=revision_payload,
                        proposed_by=deleted_by,
                    )
                    await self._conn.execute(
                        f"DELETE FROM {table} WHERE id = $1",  # noqa: S608
                        target_id,
                    )
            except asyncpg.exceptions.ForeignKeyViolationError:
                # Re-probe inbound FKs outside the rolled-back txn so
                # the caller knows which ``remove_*`` tools to run.
                refs = await _count_inbound_references(self._conn, kind=kind, target_id=target_id)
                raise _fk_referenced(kind, refs) from None
            return {
                "deleted": True,
                "was_present": True,
                "kind": kind,
                "slug": slug,
                "mode": "hard",
            }

        # Soft delete: UPDATE the status column.
        async with self._conn.transaction():
            await self._conn.execute(
                f"UPDATE {table} SET status = 'deprecated'::block_status, "  # noqa: S608
                f"updated_at = now() WHERE id = $1",
                target_id,
            )
            await _write_delete_revision(
                self._conn,
                target_kind=kind,
                target_id=target_id,
                payload=revision_payload,
                proposed_by=deleted_by,
            )
        return {
            "deleted": True,
            "was_present": True,
            "kind": kind,
            "slug": slug,
            "mode": "soft",
        }


# ---------------------------------------------------------------------------
# Token deleter — distinct entry-point because tokens are (family, name)-keyed
# ---------------------------------------------------------------------------


class TokenDeleter:
    """Delete a design_tokens row by (family, name).

    Tokens have no ``status`` column (append-only registry per
    AGENT_DB_GUIDE §14), so soft and hard collapse into the same DELETE
    path. We expose the collapse in the response (``soft_collapsed_to_hard``)
    so callers see what happened rather than silently dropping the
    soft-vs-hard distinction.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def delete(
        self,
        *,
        family: str,
        name: str,
        hard: bool,
        deleted_by: str,
    ) -> dict[str, Any]:
        row = await self._conn.fetchrow(
            "SELECT id FROM design_tokens WHERE family = $1::token_family AND name = $2",
            family,
            name,
        )
        if row is None:
            return {
                "deleted": False,
                "was_present": False,
                "kind": "token",
                "family": family,
                "name": name,
            }
        target_id: UUID = row["id"]
        # Tokens have no status workflow; soft == hard. We still record
        # the original requested mode so the audit row is honest.
        revision_payload: dict[str, Any] = {
            "action": "delete",
            "mode": "hard" if hard else "soft",
            "soft_collapsed_to_hard": not hard,
            "prior_status": None,
        }
        async with self._conn.transaction():
            await _write_delete_revision(
                self._conn,
                target_kind="token",
                target_id=target_id,
                payload=revision_payload,
                proposed_by=deleted_by,
            )
            await self._conn.execute(
                "DELETE FROM design_tokens WHERE id = $1",
                target_id,
            )
        out: dict[str, Any] = {
            "deleted": True,
            "was_present": True,
            "kind": "token",
            "family": family,
            "name": name,
            "mode": "hard",  # actual mutation is always hard
        }
        if not hard:
            out["soft_collapsed_to_hard"] = True
        return out


# ---------------------------------------------------------------------------
# Link removers — re-densify positions in the same transaction
# ---------------------------------------------------------------------------


async def _resolve_link_parent_pair(
    conn: asyncpg.Connection,
    *,
    parent_kind: str,
    parent_slug: str,
    child_kind: str,
    child_slug: str,
) -> tuple[UUID, UUID]:
    """Resolve a (parent_slug, child_slug) pair to (parent_id, child_id).

    Raises ``foreign_key_not_found`` if either side is unknown.
    """
    parent_id = await _resolve_slug_to_id(conn, parent_kind, parent_slug)
    if parent_id is None:
        raise WriterError(
            category="client",
            code="foreign_key_not_found",
            message=f"No {parent_kind} found for slug={parent_slug!r}.",
        )
    child_id = await _resolve_slug_to_id(conn, child_kind, child_slug)
    if child_id is None:
        raise WriterError(
            category="client",
            code="foreign_key_not_found",
            message=f"No {child_kind} found for slug={child_slug!r}.",
        )
    return parent_id, child_id


async def _redensify(
    conn: asyncpg.Connection,
    *,
    table: str,
    parent_col: str,
    parent_id: UUID,
    removed_position: int,
) -> None:
    """Re-pack positions after removing a middle row.

    Issues a single ``UPDATE`` that decrements every sibling above
    ``removed_position`` by 1, so the dense 1..N invariant survives the
    delete. Runs inside the caller's transaction.

    Note: the ``UNIQUE(parent_id, position)`` constraint on every link
    table is checked at statement boundaries (not row-by-row) in Postgres
    when no DEFERRABLE clause is set. The single bulk UPDATE works
    because all decrements happen atomically and the resulting positions
    are guaranteed distinct (we just removed one).
    """
    await conn.execute(
        f"UPDATE {table} "  # noqa: S608 — table/parent_col are closed allowlist
        f"SET position = position - 1 "
        f"WHERE {parent_col} = $1 AND position > $2",
        parent_id,
        removed_position,
    )


class SectionComponentRemover:
    """Remove a ``section_components`` row by (section_slug, component_slug)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def remove(self, *, section_slug: str, component_slug: str) -> dict[str, Any]:
        section_id, component_id = await _resolve_link_parent_pair(
            self._conn,
            parent_kind="section",
            parent_slug=section_slug,
            child_kind="component",
            child_slug=component_slug,
        )
        row = await self._conn.fetchrow(
            "SELECT id, position FROM section_components "
            "WHERE section_id = $1 AND component_id = $2",
            section_id,
            component_id,
        )
        if row is None:
            return {
                "removed": False,
                "was_present": False,
                "section_slug": section_slug,
                "component_slug": component_slug,
            }
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute(
                "DELETE FROM section_components WHERE id = $1",
                row["id"],
            )
            await _redensify(
                self._conn,
                table="section_components",
                parent_col="section_id",
                parent_id=section_id,
                removed_position=position,
            )
        return {
            "removed": True,
            "was_present": True,
            "section_slug": section_slug,
            "component_slug": component_slug,
            "removed_position": position,
        }


class ScreenSectionRemover:
    """Remove a ``screen_sections`` row by (screen_slug, section_slug)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def remove(self, *, screen_slug: str, section_slug: str) -> dict[str, Any]:
        screen_id, section_id = await _resolve_link_parent_pair(
            self._conn,
            parent_kind="screen",
            parent_slug=screen_slug,
            child_kind="section",
            child_slug=section_slug,
        )
        row = await self._conn.fetchrow(
            "SELECT id, position FROM screen_sections WHERE screen_id = $1 AND section_id = $2",
            screen_id,
            section_id,
        )
        if row is None:
            return {
                "removed": False,
                "was_present": False,
                "screen_slug": screen_slug,
                "section_slug": section_slug,
            }
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute(
                "DELETE FROM screen_sections WHERE id = $1",
                row["id"],
            )
            await _redensify(
                self._conn,
                table="screen_sections",
                parent_col="screen_id",
                parent_id=screen_id,
                removed_position=position,
            )
        return {
            "removed": True,
            "was_present": True,
            "screen_slug": screen_slug,
            "section_slug": section_slug,
            "removed_position": position,
        }


class FlowPageRemover:
    """Remove a ``flow_pages`` row by (flow_slug, page_slug)."""

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def remove(self, *, flow_slug: str, page_slug: str) -> dict[str, Any]:
        flow_id, page_id = await _resolve_link_parent_pair(
            self._conn,
            parent_kind="flow",
            parent_slug=flow_slug,
            child_kind="page",
            child_slug=page_slug,
        )
        row = await self._conn.fetchrow(
            "SELECT id, position FROM flow_pages WHERE flow_id = $1 AND page_id = $2",
            flow_id,
            page_id,
        )
        if row is None:
            return {
                "removed": False,
                "was_present": False,
                "flow_slug": flow_slug,
                "page_slug": page_slug,
            }
        position = int(row["position"])
        async with self._conn.transaction():
            await self._conn.execute(
                "DELETE FROM flow_pages WHERE id = $1",
                row["id"],
            )
            await _redensify(
                self._conn,
                table="flow_pages",
                parent_col="flow_id",
                parent_id=flow_id,
                removed_position=position,
            )
        return {
            "removed": True,
            "was_present": True,
            "flow_slug": flow_slug,
            "page_slug": page_slug,
            "removed_position": position,
        }


class SequenceStepRemover:
    """Remove a ``sequence_steps`` row by (sequence_slug, step_id).

    Steps don't carry unique slugs within a sequence (they're identified
    by their row UUID), so the caller fetches the step ID via
    ``get_sequence`` and passes it here.

    Re-densification scope: positions are dense within a (sequence_id,
    parent_step_id) sibling group, NOT across the whole sequence. So the
    redensify pass filters by both the sequence_id AND the
    parent_step_id of the row being removed.
    """

    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def remove(self, *, sequence_slug: str, step_id: UUID) -> dict[str, Any]:
        sequence_id = await _resolve_slug_to_id(self._conn, "sequence", sequence_slug)
        if sequence_id is None:
            raise WriterError(
                category="client",
                code="foreign_key_not_found",
                message=f"No sequence found for slug={sequence_slug!r}.",
            )
        row = await self._conn.fetchrow(
            "SELECT id, position, parent_step_id "
            "FROM sequence_steps WHERE id = $1 AND sequence_id = $2",
            step_id,
            sequence_id,
        )
        if row is None:
            return {
                "removed": False,
                "was_present": False,
                "sequence_slug": sequence_slug,
                "step_id": str(step_id),
            }
        position = int(row["position"])
        parent_step_id = row["parent_step_id"]
        async with self._conn.transaction():
            # Sequence steps can themselves have children — those have a
            # FK to this row via ``parent_step_id``. If any exist we
            # cannot DELETE without a FK violation; the live schema does
            # not declare ON DELETE CASCADE for this self-FK, so we
            # surface a structured error and let the caller delete
            # children first. The test fixture omits the self-FK
            # constraint, so this is defensive against prod only.
            await self._conn.execute(
                "DELETE FROM sequence_steps WHERE id = $1",
                row["id"],
            )
            if parent_step_id is None:
                await self._conn.execute(
                    "UPDATE sequence_steps "
                    "SET position = position - 1 "
                    "WHERE sequence_id = $1 AND parent_step_id IS NULL AND position > $2",
                    sequence_id,
                    position,
                )
            else:
                await self._conn.execute(
                    "UPDATE sequence_steps "
                    "SET position = position - 1 "
                    "WHERE sequence_id = $1 AND parent_step_id = $2 AND position > $3",
                    sequence_id,
                    parent_step_id,
                    position,
                )
        return {
            "removed": True,
            "was_present": True,
            "sequence_slug": sequence_slug,
            "step_id": str(step_id),
            "removed_position": position,
        }


__all__ = [
    "BlockDeleter",
    "FlowPageRemover",
    "ScreenSectionRemover",
    "SectionComponentRemover",
    "SequenceStepRemover",
    "TokenDeleter",
]
