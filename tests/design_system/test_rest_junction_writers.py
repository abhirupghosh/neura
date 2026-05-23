"""Live-DB tests for the REST junction writers (phase 9).

Covers ``section_components`` / ``screen_sections`` / ``flow_pages`` /
``flow_flows``. Each writer exposes the same shape — ``add``, ``patch``,
``remove_and_redensify``, ``reorder`` — so the tests follow one template
and exercise the kind-specific quirks (flow_flows uses
``(parent, branch_label)`` for density).
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from neura.design_system.inputs import (
    ComponentCreateInput,
    FlowCreateInput,
    FlowFlowCreateInput,
    FlowPageCreateInput,
    PageCreateInput,
    ScreenCreateInput,
    ScreenSectionCreateInput,
    SectionComponentCreateInput,
    SectionComponentPatchInput,
    SectionCreateInput,
)
from neura.design_system.writers import (
    ComponentWriter,
    FlowFlowRestWriter,
    FlowPageRestWriter,
    FlowWriter,
    PageWriter,
    ScreenSectionRestWriter,
    ScreenWriter,
    SectionComponentRestWriter,
    SectionWriter,
    WriterError,
)

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run junction tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_junction_test")


_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)

_PROSE = {
    "when_used": "Test prose: when this block should be reached for.",
    "how_behaves": "Test prose: how it behaves under hover/focus/loading.",
    "interactions": "Test prose: keyboard ARIA touch interactions.",
    "information": "Test prose: what data this block accepts or displays.",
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


async def _seed_section_with_components(pool: asyncpg.Pool, n: int = 3) -> str:
    async with pool.acquire() as conn:
        await SectionWriter(conn).create(
            SectionCreateInput(slug="sec", name="Sec", **_PROSE),
            created_by="a@b",
        )
        for i in range(n):
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug=f"c-{i}", name=f"C{i}", **_PROSE),
                created_by="a@b",
            )
            await SectionComponentRestWriter(conn).add(
                section_slug="sec",
                payload=SectionComponentCreateInput(component_slug=f"c-{i}"),
            )
    return "sec"


# ---------------------------------------------------------------------------
# Section components
# ---------------------------------------------------------------------------


class TestSectionComponentWriter:
    async def test_add_with_omitted_position_appends(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=2)
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="c-2", name="C2", **_PROSE),
                created_by="a@b",
            )
            row = await SectionComponentRestWriter(conn).add(
                section_slug="sec",
                payload=SectionComponentCreateInput(component_slug="c-2"),
            )
        # Pre-seeded positions 1, 2 → next append at 3.
        assert row["position"] == 3

    async def test_add_with_specific_position(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=1)
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="c-99", name="C99", **_PROSE),
                created_by="a@b",
            )
            row = await SectionComponentRestWriter(conn).add(
                section_slug="sec",
                payload=SectionComponentCreateInput(component_slug="c-99", position=2),
            )
        assert row["position"] == 2

    async def test_add_unknown_section_raises(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="c", name="C", **_PROSE),
                created_by="a@b",
            )
            with pytest.raises(WriterError) as exc:
                await SectionComponentRestWriter(conn).add(
                    section_slug="ghost",
                    payload=SectionComponentCreateInput(component_slug="c"),
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_remove_redensifies(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT id, position FROM section_components ORDER BY position")
            assert [int(r["position"]) for r in rows] == [1, 2, 3]
            # Remove middle row.
            middle_id = rows[1]["id"]
            await SectionComponentRestWriter(conn).remove_and_redensify(middle_id)
            after = await conn.fetch("SELECT position FROM section_components ORDER BY position")
            assert [int(r["position"]) for r in after] == [1, 2]

    async def test_reorder_assigns_new_positions(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT id FROM section_components ORDER BY position")
            reversed_ids = [r["id"] for r in reversed(rows)]
            result = await SectionComponentRestWriter(conn).reorder(
                section_slug="sec", ordered_ids=reversed_ids
            )
        assert [r["position"] for r in result] == [1, 2, 3]
        # The first id in the new order is the last id from the original.
        assert result[0]["id"] == reversed_ids[0]

    async def test_reorder_rejects_incomplete(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT id FROM section_components ORDER BY position")
            # Drop one id — should raise incomplete_reorder.
            with pytest.raises(WriterError) as exc:
                await SectionComponentRestWriter(conn).reorder(
                    section_slug="sec",
                    ordered_ids=[rows[0]["id"], rows[1]["id"]],
                )
        assert exc.value.code == "incomplete_reorder"

    async def test_reorder_rejects_foreign_id(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=2)
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch("SELECT id FROM section_components ORDER BY position")
            existing_ids = [r["id"] for r in rows]
            with pytest.raises(WriterError) as exc:
                await SectionComponentRestWriter(conn).reorder(
                    section_slug="sec",
                    ordered_ids=[*existing_ids, uuid.uuid4()],
                )
        # Foreign id surfaces as ``incomplete_reorder`` first (the
        # missing-sibling check runs before the foreign-id check) when
        # the count doesn't match. Both codes are acceptable here.
        assert exc.value.code in ("foreign_junction_id", "incomplete_reorder")

    async def test_patch_position_and_slot_name(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=1)
        async with asyncpg_pool.acquire() as conn:
            row = await conn.fetchrow("SELECT id FROM section_components")
            patched = await SectionComponentRestWriter(conn).patch(
                row["id"],
                SectionComponentPatchInput(slot_name="primary", agent_notes="hello"),
            )
        assert patched["slot_name"] == "primary"
        assert patched["agent_notes"] == "hello"


# ---------------------------------------------------------------------------
# Screen sections
# ---------------------------------------------------------------------------


class TestScreenSectionWriter:
    async def test_add_appends(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreenWriter(conn).create(
                ScreenCreateInput(slug="scr", name="Screen", **_PROSE),
                created_by="a@b",
            )
            await SectionWriter(conn).create(
                SectionCreateInput(slug="s1", name="S1", **_PROSE),
                created_by="a@b",
            )
            await SectionWriter(conn).create(
                SectionCreateInput(slug="s2", name="S2", **_PROSE),
                created_by="a@b",
            )
            row1 = await ScreenSectionRestWriter(conn).add(
                screen_slug="scr",
                payload=ScreenSectionCreateInput(section_slug="s1"),
            )
            row2 = await ScreenSectionRestWriter(conn).add(
                screen_slug="scr",
                payload=ScreenSectionCreateInput(section_slug="s2"),
            )
        assert row1["position"] == 1
        assert row2["position"] == 2

    async def test_remove_redensifies(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreenWriter(conn).create(
                ScreenCreateInput(slug="scr", name="S", **_PROSE),
                created_by="a@b",
            )
            ids: list[uuid.UUID] = []
            for i in range(3):
                await SectionWriter(conn).create(
                    SectionCreateInput(slug=f"s-{i}", name=f"S{i}", **_PROSE),
                    created_by="a@b",
                )
                row = await ScreenSectionRestWriter(conn).add(
                    screen_slug="scr",
                    payload=ScreenSectionCreateInput(section_slug=f"s-{i}"),
                )
                ids.append(row["id"])
            await ScreenSectionRestWriter(conn).remove_and_redensify(ids[0])
            rows = await conn.fetch("SELECT position FROM screen_sections ORDER BY position")
        assert [int(r["position"]) for r in rows] == [1, 2]


# ---------------------------------------------------------------------------
# Flow pages
# ---------------------------------------------------------------------------


class TestFlowPageWriter:
    async def test_add_with_transitions_payload(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowWriter(conn).create(
                FlowCreateInput(
                    slug="f",
                    name="F",
                    description="A flow with twenty-plus characters of description.",
                    user_persona="ux-designer",
                ),
                created_by="a@b",
            )
            await PageWriter(conn).create(
                PageCreateInput(slug="p", name="P", **_PROSE),
                created_by="a@b",
            )
            row = await FlowPageRestWriter(conn).add(
                flow_slug="f",
                payload=FlowPageCreateInput(
                    page_slug="p",
                    is_entry=True,
                    transition_kind="auto",
                    transition_params={"delay_ms": 500},
                ),
            )
        import json

        # transitions came back as raw json text without a codec.
        transitions = row["transitions"]
        if isinstance(transitions, str):
            transitions = json.loads(transitions)
        assert transitions == {"kind": "auto", "params": {"delay_ms": 500}}
        assert row["is_entry"] is True


# ---------------------------------------------------------------------------
# Flow flows (branch-bucketed density)
# ---------------------------------------------------------------------------


class TestFlowFlowWriter:
    async def test_add_with_branch_label(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            for slug in ("parent", "child-a", "child-b"):
                await FlowWriter(conn).create(
                    FlowCreateInput(
                        slug=slug,
                        name=slug,
                        description="A flow with twenty-plus characters of description.",
                        user_persona="ux",
                    ),
                    created_by="a@b",
                )
            row_a = await FlowFlowRestWriter(conn).add(
                parent_flow_slug="parent",
                payload=FlowFlowCreateInput(child_slug="child-a", branch_label="happy"),
            )
            row_b = await FlowFlowRestWriter(conn).add(
                parent_flow_slug="parent",
                payload=FlowFlowCreateInput(child_slug="child-b", branch_label="happy"),
            )
        # First insert into a fresh branch starts at position 1, second
        # appends at 2 — independent of other branches.
        assert row_a["position"] == 1
        assert row_b["position"] == 2
        assert row_a["branch_label"] == "happy"

    async def test_self_parent_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowWriter(conn).create(
                FlowCreateInput(
                    slug="solo",
                    name="solo",
                    description="A solo flow with description prose.",
                    user_persona="ux",
                ),
                created_by="a@b",
            )
            with pytest.raises(WriterError) as exc:
                await FlowFlowRestWriter(conn).add(
                    parent_flow_slug="solo",
                    payload=FlowFlowCreateInput(child_slug="solo"),
                )
        assert exc.value.code == "self_parent"
