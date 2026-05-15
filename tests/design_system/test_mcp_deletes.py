"""Round-trip integration tests for the design-system MCP delete/remove tools.

Sibling of ``test_writers_schema_parity.py``: each test boots a real
Postgres 16 via ``pytest-postgresql``, applies the committed schema
snapshot, exercises the deleter against an asyncpg pool, and asserts
the row is *physically* gone (or marked deprecated) via a follow-up
SELECT.

What's covered
--------------

For every block kind (component / section / screen / page / flow /
sequence / token):

- Soft delete round-trip — status flips to ``deprecated`` and a
  revision row is appended.
- Hard delete round-trip — row is physically gone.
- FK violation on hard delete (where the schema has inbound RESTRICT
  FKs) — surfaces ``foreign_key_referenced`` with a populated
  ``references`` list, and the matching remove_* clears the path.
- Approved-row protection — soft delete refuses without ``force=True``;
  the override succeeds and deprecates the row.
- Idempotency — second delete returns ``was_already_deprecated``;
  missing slug returns ``was_present=false``.

For every link kind (section_component / screen_section / flow_page /
sequence_step):

- Round-trip remove — link row gone, parent block untouched.
- Re-densification — removing position N renumbers positions N+1..max
  to N..max-1 in the same transaction.
- Idempotency — missing link returns ``was_present=false``.
- Unknown parent/child slug — ``foreign_key_not_found``.

Auth-gate tests (shared-token rejection) live in
``test_mcp_writes.py``; they're parametrised over every write tool name
and we extend that fixture in this file to cover the new 11 names.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest

import neura.design_system.mcp_server as mcp_module
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings
from neura.design_system.deleters import (
    BlockDeleter,
    FlowPageRemover,
    ScreenSectionRemover,
    SectionComponentRemover,
    SequenceStepRemover,
    TokenDeleter,
)
from neura.design_system.inputs import (
    ComponentCreate,
    FlowCreate,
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
from neura.design_system.writers import (
    ComponentsWriter,
    FlowPageWriter,
    FlowsWriter,
    PagesWriter,
    ScreenSectionWriter,
    ScreensWriter,
    SectionComponentWriter,
    SectionsWriter,
    SequenceStepWriter,
    SequencesWriter,
    TokensWriter,
    WriterError,
)

# Skip the whole module without a local postgres binary (CI installs it).
if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run delete parity tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_delete_test")


_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)


# Prose long enough to satisfy the ``min_length=20`` floor on the input
# model. Re-used across happy-path fixtures so each test focuses on the
# delete behaviour rather than re-stating long prose.
_PROSE = {
    "when_used": "Test prose: when this block is the right choice.",
    "how_behaves": "Test prose: how this block behaves visually.",
    "interactions": "Test prose: interactions keyboard ARIA touch.",
    "information": "Test prose: what data this block displays.",
}


@pytest.fixture(scope="function")
def schema_dsn(postgresql_db: Any) -> str:
    schema_sql = _SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with postgresql_db.cursor() as cur:
        cur.execute(schema_sql)
    postgresql_db.commit()
    info = postgresql_db.info
    return f"postgresql://{info.user}@{info.host}:{info.port}/{info.dbname}"


@pytest.fixture()
async def asyncpg_pool(schema_dsn: str) -> Any:
    pool = await asyncpg.create_pool(dsn=schema_dsn, min_size=1, max_size=2)
    try:
        yield pool
    finally:
        await pool.close()


# ---------------------------------------------------------------------------
# Payload factories — narrow versions of those in test_writers_schema_parity.
# ---------------------------------------------------------------------------


def _component_payload(slug: str, **overrides: Any) -> ComponentCreate:
    base: dict[str, Any] = {"slug": slug, "name": "Test Component", **_PROSE}
    base.update(overrides)
    return ComponentCreate(**base)


def _section_payload(slug: str, **overrides: Any) -> SectionCreate:
    base: dict[str, Any] = {"slug": slug, "name": "Test Section", **_PROSE}
    base.update(overrides)
    return SectionCreate(**base)


def _screen_payload(slug: str, **overrides: Any) -> ScreenCreate:
    base: dict[str, Any] = {"slug": slug, "name": "Test Screen", **_PROSE}
    base.update(overrides)
    return ScreenCreate(**base)


def _page_payload(slug: str, **overrides: Any) -> PageCreate:
    base: dict[str, Any] = {"slug": slug, "name": "Test Page", **_PROSE}
    base.update(overrides)
    return PageCreate(**base)


def _flow_payload(slug: str, **overrides: Any) -> FlowCreate:
    base: dict[str, Any] = {
        "slug": slug,
        "name": "Test Flow",
        "description": "Test flow description that is long enough.",
    }
    base.update(overrides)
    return FlowCreate(**base)


def _sequence_payload(slug: str, **overrides: Any) -> SequenceCreate:
    base: dict[str, Any] = {
        "slug": slug,
        "name": "Test Sequence",
        "description": "Test sequence description, long enough text.",
        "when_used": "Test prose: when this sequence is right choice.",
        "user_goal": "Test prose: what the user is trying to do here.",
    }
    base.update(overrides)
    return SequenceCreate(**base)


def _token_payload(family: str, name: str, **overrides: Any) -> TokenCreate:
    base: dict[str, Any] = {
        "family": family,
        "name": name,
        "value": {"hex": "#000"},
    }
    base.update(overrides)
    return TokenCreate(**base)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _row_exists(pool: asyncpg.Pool, *, table: str, slug: str) -> bool:
    """Return True iff a row with that slug exists in the table."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT 1 FROM {table} WHERE slug = $1",  # noqa: S608
            slug,
        )
        return row is not None


async def _row_status(pool: asyncpg.Pool, *, table: str, slug: str) -> str | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT status FROM {table} WHERE slug = $1",  # noqa: S608
            slug,
        )
        return row["status"] if row else None


async def _count_revisions(
    pool: asyncpg.Pool,
    *,
    target_kind: str,
    target_id: uuid.UUID,
) -> int:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT COUNT(*)::int AS c FROM revisions "
            "WHERE target_kind = $1::block_kind AND target_id = $2",
            target_kind,
            target_id,
        )
        return int(row["c"])


async def _approve(pool: asyncpg.Pool, *, table: str, slug: str) -> None:
    """Manually promote a draft row to status='approved' for the gate test."""
    async with pool.acquire() as conn:
        await conn.execute(
            f"UPDATE {table} SET status = 'approved'::block_status WHERE slug = $1",  # noqa: S608
            slug,
        )


# ===========================================================================
# Component round-trip
# ===========================================================================


class TestDeleteComponent:
    async def test_soft_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await ComponentsWriter(conn).create(
                _component_payload("rt-button"), created_by="a@b"
            )
        target_id = row["id"]
        # Sanity: the create wrote one revision.
        assert (
            await _count_revisions(asyncpg_pool, target_kind="component", target_id=target_id) == 1
        )

        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="component",
                slug="rt-button",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert resp["was_present"] is True
        assert resp["mode"] == "soft"

        # Row is still there, but deprecated.
        assert await _row_exists(asyncpg_pool, table="components", slug="rt-button") is True
        assert await _row_status(asyncpg_pool, table="components", slug="rt-button") == "deprecated"
        # Revision count == 2 (create + delete).
        assert (
            await _count_revisions(asyncpg_pool, target_kind="component", target_id=target_id) == 2
        )

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload("rt-button-hard"), created_by="a@b"
            )
            resp = await BlockDeleter(conn).delete(
                kind="component",
                slug="rt-button-hard",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert resp["mode"] == "hard"
        # Row is physically gone.
        assert await _row_exists(asyncpg_pool, table="components", slug="rt-button-hard") is False

    async def test_fk_violation_on_hard_delete(self, asyncpg_pool: asyncpg.Pool) -> None:
        # Create section, component, link them; hard-deleting the
        # component must fail with foreign_key_referenced and report
        # section_components in the ``references`` payload.
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload("fk-sec"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("fk-comp"), created_by="a@b")
            await SectionComponentWriter(conn).create(
                SectionComponentAdd(section_slug="fk-sec", component_slug="fk-comp", position=1)
            )
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="component",
                    slug="fk-comp",
                    hard=True,
                    force=False,
                    deleted_by="a@b",
                )
        exc = exc_info.value
        assert exc.code == "foreign_key_referenced"
        assert exc.category == "client"
        refs = exc.references  # type: ignore[attr-defined]
        assert any(r["table"] == "section_components" and r["count"] == 1 for r in refs), refs

        # After removing the link, the hard delete succeeds.
        async with asyncpg_pool.acquire() as conn:
            removed = await SectionComponentRemover(conn).remove(
                section_slug="fk-sec", component_slug="fk-comp"
            )
            assert removed["removed"] is True
            resp = await BlockDeleter(conn).delete(
                kind="component",
                slug="fk-comp",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert await _row_exists(asyncpg_pool, table="components", slug="fk-comp") is False

    async def test_approved_row_requires_force(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload("approved-btn"), created_by="a@b"
            )
        await _approve(asyncpg_pool, table="components", slug="approved-btn")

        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="component",
                    slug="approved-btn",
                    hard=False,
                    force=False,
                    deleted_by="a@b",
                )
            assert exc_info.value.code == "approved_row_requires_force"

            # Force=True lets it through.
            resp = await BlockDeleter(conn).delete(
                kind="component",
                slug="approved-btn",
                hard=False,
                force=True,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert (
            await _row_status(asyncpg_pool, table="components", slug="approved-btn") == "deprecated"
        )

    async def test_idempotent_missing_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="component",
                slug="does-not-exist",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp == {
            "deleted": False,
            "was_present": False,
            "kind": "component",
            "slug": "does-not-exist",
        }

    async def test_idempotent_already_deprecated(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(_component_payload("twice"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="component",
                slug="twice",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
            second = await BlockDeleter(conn).delete(
                kind="component",
                slug="twice",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert second["deleted"] is True
        assert second["was_already_deprecated"] is True


# ===========================================================================
# Section round-trip
# ===========================================================================


class TestDeleteSection:
    async def test_soft_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await SectionsWriter(conn).create(_section_payload("rt-sec"), created_by="a@b")
            resp = await BlockDeleter(conn).delete(
                kind="section",
                slug="rt-sec",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert await _row_status(asyncpg_pool, table="sections", slug="rt-sec") == "deprecated"
        assert await _count_revisions(asyncpg_pool, target_kind="section", target_id=row["id"]) == 2

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload("rt-sec-hard"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="section",
                slug="rt-sec-hard",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_exists(asyncpg_pool, table="sections", slug="rt-sec-hard") is False

    async def test_fk_violation_via_screen_section(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload("fk-scr"), created_by="a@b")
            await SectionsWriter(conn).create(_section_payload("fk-sec2"), created_by="a@b")
            await ScreenSectionWriter(conn).create(
                ScreenSectionAdd(screen_slug="fk-scr", section_slug="fk-sec2", position=1)
            )
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="section",
                    slug="fk-sec2",
                    hard=True,
                    force=False,
                    deleted_by="a@b",
                )
        refs = exc_info.value.references  # type: ignore[attr-defined]
        assert any(r["table"] == "screen_sections" for r in refs), refs

    async def test_approved_section_requires_force(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload("apr-sec"), created_by="a@b")
        await _approve(asyncpg_pool, table="sections", slug="apr-sec")
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="section",
                    slug="apr-sec",
                    hard=False,
                    force=False,
                    deleted_by="a@b",
                )
            assert exc_info.value.code == "approved_row_requires_force"

    async def test_idempotent_missing_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="section",
                slug="nope-sec",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["was_present"] is False


# ===========================================================================
# Screen round-trip
# ===========================================================================


class TestDeleteScreen:
    async def test_soft_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await ScreensWriter(conn).create(_screen_payload("rt-scr"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="screen",
                slug="rt-scr",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_status(asyncpg_pool, table="screens", slug="rt-scr") == "deprecated"
        assert await _count_revisions(asyncpg_pool, target_kind="screen", target_id=row["id"]) == 2

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload("rt-scr-hard"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="screen",
                slug="rt-scr-hard",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_exists(asyncpg_pool, table="screens", slug="rt-scr-hard") is False

    async def test_approved_screen_requires_force(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload("apr-scr"), created_by="a@b")
        await _approve(asyncpg_pool, table="screens", slug="apr-scr")
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="screen",
                    slug="apr-scr",
                    hard=False,
                    force=False,
                    deleted_by="a@b",
                )
            assert exc_info.value.code == "approved_row_requires_force"

    async def test_idempotent_missing_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="screen",
                slug="ghost-scr",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["was_present"] is False


# ===========================================================================
# Page round-trip
# ===========================================================================


class TestDeletePage:
    async def test_soft_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await PagesWriter(conn).create(_page_payload("rt-pg"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="page",
                slug="rt-pg",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_status(asyncpg_pool, table="pages", slug="rt-pg") == "deprecated"
        assert await _count_revisions(asyncpg_pool, target_kind="page", target_id=row["id"]) == 2

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await PagesWriter(conn).create(_page_payload("rt-pg-hard"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="page",
                slug="rt-pg-hard",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_exists(asyncpg_pool, table="pages", slug="rt-pg-hard") is False

    async def test_fk_violation_via_flow_page(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload("fk-flw"), created_by="a@b")
            await PagesWriter(conn).create(_page_payload("fk-pg"), created_by="a@b")
            await FlowPageWriter(conn).create(
                FlowPageAdd(flow_slug="fk-flw", page_slug="fk-pg", position=1)
            )
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="page",
                    slug="fk-pg",
                    hard=True,
                    force=False,
                    deleted_by="a@b",
                )
        refs = exc_info.value.references  # type: ignore[attr-defined]
        assert any(r["table"] == "flow_pages" and r["count"] == 1 for r in refs), refs

    async def test_approved_page_requires_force(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await PagesWriter(conn).create(_page_payload("apr-pg"), created_by="a@b")
        await _approve(asyncpg_pool, table="pages", slug="apr-pg")
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="page",
                    slug="apr-pg",
                    hard=False,
                    force=False,
                    deleted_by="a@b",
                )
            assert exc_info.value.code == "approved_row_requires_force"

    async def test_idempotent_missing_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="page",
                slug="ghost-pg",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["was_present"] is False


# ===========================================================================
# Flow round-trip
# ===========================================================================


class TestDeleteFlow:
    async def test_soft_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await FlowsWriter(conn).create(_flow_payload("rt-flw"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="flow",
                slug="rt-flw",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_status(asyncpg_pool, table="flows", slug="rt-flw") == "deprecated"
        assert await _count_revisions(asyncpg_pool, target_kind="flow", target_id=row["id"]) == 2

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload("rt-flw-hard"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="flow",
                slug="rt-flw-hard",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert await _row_exists(asyncpg_pool, table="flows", slug="rt-flw-hard") is False

    async def test_approved_flow_requires_force(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload("apr-flw"), created_by="a@b")
        await _approve(asyncpg_pool, table="flows", slug="apr-flw")
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="flow",
                    slug="apr-flw",
                    hard=False,
                    force=False,
                    deleted_by="a@b",
                )
            assert exc_info.value.code == "approved_row_requires_force"

    async def test_idempotent_missing_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="flow",
                slug="ghost-flw",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["was_present"] is False


# ===========================================================================
# Sequence round-trip
# ===========================================================================


class TestDeleteSequence:
    async def test_soft_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await SequencesWriter(conn).create(_sequence_payload("rt-seq"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="sequence",
                slug="rt-seq",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert (
            await _row_status(asyncpg_pool, table="action_sequences", slug="rt-seq") == "deprecated"
        )
        assert (
            await _count_revisions(asyncpg_pool, target_kind="sequence", target_id=row["id"]) == 2
        )

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload("rt-seq-hard"), created_by="a@b")
            await BlockDeleter(conn).delete(
                kind="sequence",
                slug="rt-seq-hard",
                hard=True,
                force=False,
                deleted_by="a@b",
            )
        assert (
            await _row_exists(asyncpg_pool, table="action_sequences", slug="rt-seq-hard") is False
        )

    async def test_fk_violation_via_sequence_step(self, asyncpg_pool: asyncpg.Pool) -> None:
        # Create a sequence + a single step, then attempt hard delete.
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload("fk-seq"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("fk-seq-comp"), created_by="a@b")
            comp_id = await conn.fetchval(
                "SELECT id FROM components WHERE slug = $1", "fk-seq-comp"
            )
            await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="fk-seq",
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=comp_id,
                )
            )
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="sequence",
                    slug="fk-seq",
                    hard=True,
                    force=False,
                    deleted_by="a@b",
                )
        refs = exc_info.value.references  # type: ignore[attr-defined]
        assert any(r["table"] == "sequence_steps" and r["count"] == 1 for r in refs), refs

    async def test_approved_sequence_requires_force(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload("apr-seq"), created_by="a@b")
        await _approve(asyncpg_pool, table="action_sequences", slug="apr-seq")
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await BlockDeleter(conn).delete(
                    kind="sequence",
                    slug="apr-seq",
                    hard=False,
                    force=False,
                    deleted_by="a@b",
                )
            assert exc_info.value.code == "approved_row_requires_force"

    async def test_idempotent_missing_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await BlockDeleter(conn).delete(
                kind="sequence",
                slug="ghost-seq",
                hard=False,
                force=False,
                deleted_by="a@b",
            )
        assert resp["was_present"] is False


# ===========================================================================
# Token round-trip — soft collapses to hard since there's no status column
# ===========================================================================


class TestDeleteToken:
    async def test_soft_delete_collapses_to_hard(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await TokensWriter(conn).create(_token_payload("color", "soft-token"), created_by="a@b")
            resp = await TokenDeleter(conn).delete(
                family="color",
                name="soft-token",
                hard=False,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert resp["soft_collapsed_to_hard"] is True
        # Token rows are physically gone even on soft delete.
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM design_tokens WHERE family = $1::token_family AND name = $2",
                "color",
                "soft-token",
            )
        assert row is None

    async def test_hard_delete_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await TokensWriter(conn).create(_token_payload("color", "hard-token"), created_by="a@b")
            resp = await TokenDeleter(conn).delete(
                family="color",
                name="hard-token",
                hard=True,
                deleted_by="a@b",
            )
        assert resp["deleted"] is True
        assert "soft_collapsed_to_hard" not in resp
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM design_tokens WHERE family = $1::token_family AND name = $2",
                "color",
                "hard-token",
            )
        assert row is None

    async def test_idempotent_missing_token(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            resp = await TokenDeleter(conn).delete(
                family="color",
                name="never-existed",
                hard=False,
                deleted_by="a@b",
            )
        assert resp == {
            "deleted": False,
            "was_present": False,
            "kind": "token",
            "family": "color",
            "name": "never-existed",
        }

    async def test_revision_logged(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await TokensWriter(conn).create(
                _token_payload("color", "logged-token"), created_by="a@b"
            )
            await TokenDeleter(conn).delete(
                family="color",
                name="logged-token",
                hard=False,
                deleted_by="auditor@b",
            )
        # Two revisions on the same target_id: the create + the delete.
        count = await _count_revisions(asyncpg_pool, target_kind="token", target_id=row["id"])
        assert count == 2


# ===========================================================================
# Link removers
# ===========================================================================


class TestRemoveSectionComponent:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload("rm-sec"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("rm-comp"), created_by="a@b")
            await SectionComponentWriter(conn).create(
                SectionComponentAdd(section_slug="rm-sec", component_slug="rm-comp", position=1)
            )
            resp = await SectionComponentRemover(conn).remove(
                section_slug="rm-sec", component_slug="rm-comp"
            )
        assert resp["removed"] is True
        assert resp["was_present"] is True
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM section_components "
                "WHERE section_id = (SELECT id FROM sections WHERE slug = $1)",
                "rm-sec",
            )
        assert row is None

    async def test_redensifies_positions(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload("dens-sec"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("dens-c1"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("dens-c2"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("dens-c3"), created_by="a@b")
            await SectionComponentWriter(conn).create(
                SectionComponentAdd(section_slug="dens-sec", component_slug="dens-c1", position=1)
            )
            await SectionComponentWriter(conn).create(
                SectionComponentAdd(section_slug="dens-sec", component_slug="dens-c2", position=2)
            )
            await SectionComponentWriter(conn).create(
                SectionComponentAdd(section_slug="dens-sec", component_slug="dens-c3", position=3)
            )
            await SectionComponentRemover(conn).remove(
                section_slug="dens-sec", component_slug="dens-c2"
            )
        # After removing position 2, dens-c3 should now be at position 2.
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT c.slug, sc.position FROM section_components sc "
                "JOIN components c ON c.id = sc.component_id "
                "WHERE sc.section_id = (SELECT id FROM sections WHERE slug = $1) "
                "ORDER BY sc.position",
                "dens-sec",
            )
        positions = {r["slug"]: r["position"] for r in rows}
        assert positions == {"dens-c1": 1, "dens-c3": 2}

    async def test_idempotent_missing_link(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload("mi-sec"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("mi-comp"), created_by="a@b")
            resp = await SectionComponentRemover(conn).remove(
                section_slug="mi-sec", component_slug="mi-comp"
            )
        assert resp == {
            "removed": False,
            "was_present": False,
            "section_slug": "mi-sec",
            "component_slug": "mi-comp",
        }

    async def test_unknown_section_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(_component_payload("unk-comp"), created_by="a@b")
            with pytest.raises(WriterError) as exc_info:
                await SectionComponentRemover(conn).remove(
                    section_slug="ghost-sec", component_slug="unk-comp"
                )
        assert exc_info.value.code == "foreign_key_not_found"


class TestRemoveScreenSection:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload("rm-scr"), created_by="a@b")
            await SectionsWriter(conn).create(_section_payload("rm-scr-sec"), created_by="a@b")
            await ScreenSectionWriter(conn).create(
                ScreenSectionAdd(screen_slug="rm-scr", section_slug="rm-scr-sec", position=1)
            )
            resp = await ScreenSectionRemover(conn).remove(
                screen_slug="rm-scr", section_slug="rm-scr-sec"
            )
        assert resp["removed"] is True
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM screen_sections "
                "WHERE screen_id = (SELECT id FROM screens WHERE slug = $1)",
                "rm-scr",
            )
        assert row is None

    async def test_redensifies_positions(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload("dens-scr"), created_by="a@b")
            for i in range(1, 4):
                await SectionsWriter(conn).create(
                    _section_payload(f"dens-scr-sec-{i}"), created_by="a@b"
                )
                await ScreenSectionWriter(conn).create(
                    ScreenSectionAdd(
                        screen_slug="dens-scr",
                        section_slug=f"dens-scr-sec-{i}",
                        position=i,
                    )
                )
            await ScreenSectionRemover(conn).remove(
                screen_slug="dens-scr", section_slug="dens-scr-sec-2"
            )
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT s.slug, ss.position FROM screen_sections ss "
                "JOIN sections s ON s.id = ss.section_id "
                "WHERE ss.screen_id = (SELECT id FROM screens WHERE slug = $1) "
                "ORDER BY ss.position",
                "dens-scr",
            )
        positions = {r["slug"]: r["position"] for r in rows}
        assert positions == {"dens-scr-sec-1": 1, "dens-scr-sec-3": 2}

    async def test_idempotent_missing_link(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload("mi-scr"), created_by="a@b")
            await SectionsWriter(conn).create(_section_payload("mi-scr-sec"), created_by="a@b")
            resp = await ScreenSectionRemover(conn).remove(
                screen_slug="mi-scr", section_slug="mi-scr-sec"
            )
        assert resp["was_present"] is False


class TestRemoveFlowPage:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload("rm-flw"), created_by="a@b")
            await PagesWriter(conn).create(_page_payload("rm-flw-pg"), created_by="a@b")
            await FlowPageWriter(conn).create(
                FlowPageAdd(flow_slug="rm-flw", page_slug="rm-flw-pg", position=1)
            )
            resp = await FlowPageRemover(conn).remove(flow_slug="rm-flw", page_slug="rm-flw-pg")
        assert resp["removed"] is True
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT 1 FROM flow_pages WHERE flow_id = (SELECT id FROM flows WHERE slug = $1)",
                "rm-flw",
            )
        assert row is None

    async def test_redensifies_positions(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload("dens-flw"), created_by="a@b")
            for i in range(1, 4):
                await PagesWriter(conn).create(_page_payload(f"dens-flw-pg-{i}"), created_by="a@b")
                await FlowPageWriter(conn).create(
                    FlowPageAdd(flow_slug="dens-flw", page_slug=f"dens-flw-pg-{i}", position=i)
                )
            await FlowPageRemover(conn).remove(flow_slug="dens-flw", page_slug="dens-flw-pg-2")
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT p.slug, fp.position FROM flow_pages fp "
                "JOIN pages p ON p.id = fp.page_id "
                "WHERE fp.flow_id = (SELECT id FROM flows WHERE slug = $1) "
                "ORDER BY fp.position",
                "dens-flw",
            )
        positions = {r["slug"]: r["position"] for r in rows}
        assert positions == {"dens-flw-pg-1": 1, "dens-flw-pg-3": 2}

    async def test_idempotent_missing_link(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload("mi-flw"), created_by="a@b")
            await PagesWriter(conn).create(_page_payload("mi-flw-pg"), created_by="a@b")
            resp = await FlowPageRemover(conn).remove(flow_slug="mi-flw", page_slug="mi-flw-pg")
        assert resp["was_present"] is False


class TestRemoveSequenceStep:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload("rm-seq"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload("rm-seq-comp"), created_by="a@b")
            comp_id = await conn.fetchval(
                "SELECT id FROM components WHERE slug = $1", "rm-seq-comp"
            )
            step = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="rm-seq",
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=comp_id,
                )
            )
            resp = await SequenceStepRemover(conn).remove(
                sequence_slug="rm-seq", step_id=step["id"]
            )
        assert resp["removed"] is True
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow("SELECT 1 FROM sequence_steps WHERE id = $1", step["id"])
        assert row is None

    async def test_redensifies_positions(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload("dens-seq"), created_by="a@b")
            await ComponentsWriter(conn).create(
                _component_payload("dens-seq-comp"), created_by="a@b"
            )
            comp_id = await conn.fetchval(
                "SELECT id FROM components WHERE slug = $1", "dens-seq-comp"
            )
            steps = []
            for i in range(1, 4):
                row = await SequenceStepWriter(conn).create(
                    SequenceStepAdd(
                        sequence_slug="dens-seq",
                        position=i,
                        action_id=uuid.uuid4(),
                        on_kind="component",
                        on_id=comp_id,
                    )
                )
                steps.append(row)
            await SequenceStepRemover(conn).remove(sequence_slug="dens-seq", step_id=steps[1]["id"])
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, position FROM sequence_steps "
                "WHERE sequence_id = (SELECT id FROM action_sequences WHERE slug = $1) "
                "ORDER BY position",
                "dens-seq",
            )
        positions = [(r["id"], r["position"]) for r in rows]
        # The first and third steps survive; their positions should be 1 and 2.
        assert positions == [(steps[0]["id"], 1), (steps[2]["id"], 2)]

    async def test_idempotent_missing_step(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload("mi-seq"), created_by="a@b")
            resp = await SequenceStepRemover(conn).remove(
                sequence_slug="mi-seq", step_id=uuid.uuid4()
            )
        assert resp["was_present"] is False

    async def test_unknown_sequence_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await SequenceStepRemover(conn).remove(
                    sequence_slug="ghost-seq", step_id=uuid.uuid4()
                )
        assert exc_info.value.code == "foreign_key_not_found"


# ===========================================================================
# Shared-token rejection (offline — no DB needed, but kept here so it
# lives alongside the other delete-tool coverage)
# ===========================================================================


@pytest.fixture(autouse=False)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    """Mirror the isolation in test_mcp_writes.py for the auth-gate tests."""
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


def _tool_fn(mcp: Any, name: str):
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _set_user_scope(monkeypatch: pytest.MonkeyPatch, email: str = "agent@abhirupghosh.com") -> None:
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "user",
            "client_id": f"user:{email}",
            "user_id": "user-id-123",
            "email": email,
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


def _set_shared_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "shared",
            "client_id": "tok:abc123",
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


class _FakePool:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        conn = self._conn

        class _CtxMgr:
            async def __aenter__(self) -> Any:  # noqa: N805
                return conn

            async def __aexit__(self, *_a: Any) -> None:  # noqa: N805
                return None

        return _CtxMgr()

    def is_closing(self) -> bool:
        return False


@pytest.fixture()
def patched_pool(monkeypatch: pytest.MonkeyPatch):
    conn = object()
    pool = _FakePool(conn)

    async def _get() -> Any:
        return pool

    monkeypatch.setattr(mcp_module, "get_pool", _get)
    return pool


def _patch_deleter(monkeypatch: pytest.MonkeyPatch, name: str, instance: Any) -> Any:
    def _factory(_conn: Any) -> Any:
        return instance

    monkeypatch.setattr(mcp_module, name, _factory)
    return instance


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    assert isinstance(result, dict)
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    return err


class TestDeleteToolAuthGate:
    """Shared-token callers and missing-scope callers are rejected."""

    @pytest.mark.parametrize(
        "tool_name",
        [
            "delete_component",
            "delete_section",
            "delete_screen",
            "delete_page",
            "delete_flow",
            "delete_sequence",
            "remove_section_component",
            "remove_screen_section",
            "remove_flow_page",
            "remove_sequence_step",
        ],
    )
    async def test_shared_token_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tool_name: str,
        _settings_isolation: None,
    ) -> None:
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        fn = _tool_fn(mcp, tool_name)
        kwargs = _kwargs_for(tool_name)
        result = await fn(**kwargs)
        _assert_error(result, category="client", code="write_requires_user_token")

    async def test_delete_token_shared_rejected(
        self,
        monkeypatch: pytest.MonkeyPatch,
        _settings_isolation: None,
    ) -> None:
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        fn = _tool_fn(mcp, "delete_token")
        result = await fn(family="color", name="x")
        _assert_error(result, category="client", code="write_requires_user_token")


def _kwargs_for(tool_name: str) -> dict[str, Any]:
    """Minimal kwargs for each delete/remove tool, by tool name."""
    if tool_name.startswith("delete_") and tool_name != "delete_token":
        return {"slug": "any-slug"}
    if tool_name == "remove_section_component":
        return {"section_slug": "any-sec", "component_slug": "any-comp"}
    if tool_name == "remove_screen_section":
        return {"screen_slug": "any-scr", "section_slug": "any-sec"}
    if tool_name == "remove_flow_page":
        return {"flow_slug": "any-flw", "page_slug": "any-pg"}
    if tool_name == "remove_sequence_step":
        return {"sequence_slug": "any-seq", "step_id": uuid.uuid4()}
    raise AssertionError(f"unhandled tool: {tool_name}")


class TestDeleteToolHappyPathMocked:
    """End-to-end of the tool wrapping, with the deleter mocked.

    Confirms the tool: invokes auth, acquires a pool, calls the
    deleter with kwargs from the auth context, and stringifies the
    response. Real-DB coverage lives in the round-trip classes above.
    """

    async def test_delete_component_dispatches(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: Any,
        _settings_isolation: None,
    ) -> None:
        _set_user_scope(monkeypatch, email="a@b.com")
        deleter = AsyncMock()
        deleter.delete = AsyncMock(
            return_value={
                "deleted": True,
                "was_present": True,
                "kind": "component",
                "slug": "btn",
                "mode": "soft",
            }
        )
        _patch_deleter(monkeypatch, "BlockDeleter", deleter)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "delete_component")(slug="btn")
        assert result["deleted"] is True
        deleter.delete.assert_awaited_once()
        assert deleter.delete.call_args.kwargs["deleted_by"] == "a@b.com"
        assert deleter.delete.call_args.kwargs["kind"] == "component"

    async def test_delete_token_dispatches_to_token_deleter(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: Any,
        _settings_isolation: None,
    ) -> None:
        _set_user_scope(monkeypatch)
        deleter = AsyncMock()
        deleter.delete = AsyncMock(
            return_value={
                "deleted": True,
                "was_present": True,
                "kind": "token",
                "family": "color",
                "name": "x",
            }
        )
        _patch_deleter(monkeypatch, "TokenDeleter", deleter)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "delete_token")(family="color", name="x")
        assert result["family"] == "color"

    async def test_fk_referenced_error_carries_references(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: Any,
        _settings_isolation: None,
    ) -> None:
        """A WriterError with .references attr is surfaced into the response."""
        _set_user_scope(monkeypatch)
        err = WriterError(
            category="client",
            code="foreign_key_referenced",
            message="blocked",
        )
        err.references = [{"table": "section_components", "column": "component_id", "count": 1}]  # type: ignore[attr-defined]
        deleter = AsyncMock()
        deleter.delete = AsyncMock(side_effect=err)
        _patch_deleter(monkeypatch, "BlockDeleter", deleter)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "delete_component")(slug="x", hard=True)
        err_payload = _assert_error(result, category="client", code="foreign_key_referenced")
        assert err_payload["references"] == [
            {"table": "section_components", "column": "component_id", "count": 1}
        ]

    async def test_remove_section_component_dispatches(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: Any,
        _settings_isolation: None,
    ) -> None:
        _set_user_scope(monkeypatch)
        remover = AsyncMock()
        remover.remove = AsyncMock(
            return_value={
                "removed": True,
                "was_present": True,
                "section_slug": "s",
                "component_slug": "c",
                "removed_position": 1,
            }
        )
        _patch_deleter(monkeypatch, "SectionComponentRemover", remover)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "remove_section_component")(
            section_slug="s", component_slug="c"
        )
        assert result["removed"] is True

    async def test_remove_sequence_step_dispatches(
        self,
        monkeypatch: pytest.MonkeyPatch,
        patched_pool: Any,
        _settings_isolation: None,
    ) -> None:
        _set_user_scope(monkeypatch)
        remover = AsyncMock()
        remover.remove = AsyncMock(
            return_value={
                "removed": True,
                "was_present": True,
                "sequence_slug": "seq",
                "step_id": str(uuid.uuid4()),
                "removed_position": 1,
            }
        )
        _patch_deleter(monkeypatch, "SequenceStepRemover", remover)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "remove_sequence_step")(
            sequence_slug="seq", step_id=uuid.uuid4()
        )
        assert result["removed"] is True
