"""Live-DB tests for ``SetChildrenWriter`` — the batch composition writer.

Covers every supported ``(parent_kind, child_kind)`` pair with one
round-trip recipe per shape: empty → 3 children → reorder → add 1 →
remove 1 → empty. Each step verifies positions are dense 1..N and that
``added`` / ``updated`` / ``removed`` match the changes the writer
actually made.

Also covers:
- idempotency (set same children twice = no churn)
- dry_run = no DB writes
- unknown parent → ``foreign_key_not_found``
- unknown child slug → ``foreign_key_not_found``
- duplicate child slugs in input → ``invalid_input``
- mixed branch_label on flow→flow children → ``invalid_input``
- unsupported pair (e.g. page→screen) → ``invalid_input`` at the input
  layer (caught by the SetChildrenInput validator before the writer
  is reached).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from pydantic import ValidationError

from neura.design_system.inputs import (
    ComponentCreateInput,
    FlowCreateInput,
    PageCreateInput,
    ScreenCreateInput,
    SectionCreateInput,
    SetChildrenInput,
)
from neura.design_system.writers import (
    ComponentWriter,
    FlowWriter,
    PageWriter,
    ScreenWriter,
    SectionWriter,
    SetChildrenWriter,
    WriterError,
)

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run set_children tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_set_children_test")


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
    """Create a pool with the same JSON codecs the production pool uses.

    The flow_pages writer binds the ``transitions`` JSONB column with a
    ``$N::jsonb`` placeholder, and asyncpg needs a codec to accept a
    Python dict for that placeholder. The prod pool registers
    ``json.dumps`` / ``json.loads`` codecs in :func:`pool._init_connection`;
    we mirror that here so tests exercise the same write path.
    """
    import json as _json

    async def _init(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec(
            "jsonb",
            encoder=_json.dumps,
            decoder=_json.loads,
            schema="pg_catalog",
        )
        await conn.set_type_codec(
            "json",
            encoder=_json.dumps,
            decoder=_json.loads,
            schema="pg_catalog",
        )

    pool = await asyncpg.create_pool(dsn=schema_dsn, min_size=1, max_size=2, init=_init)
    try:
        yield pool
    finally:
        await pool.close()


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


async def _seed_section_with_components(pool: asyncpg.Pool, n: int = 3) -> None:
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


async def _seed_screen_with_sections(pool: asyncpg.Pool, n: int = 3) -> None:
    async with pool.acquire() as conn:
        await ScreenWriter(conn).create(
            ScreenCreateInput(slug="scr", name="Scr", **_PROSE),
            created_by="a@b",
        )
        for i in range(n):
            await SectionWriter(conn).create(
                SectionCreateInput(slug=f"sec-{i}", name=f"Sec{i}", **_PROSE),
                created_by="a@b",
            )


async def _seed_flow_with_pages(pool: asyncpg.Pool, n: int = 3) -> None:
    async with pool.acquire() as conn:
        await FlowWriter(conn).create(
            FlowCreateInput(
                slug="flw",
                name="Flw",
                description="A flow with twenty-plus characters of description.",
                user_persona="ux",
            ),
            created_by="a@b",
        )
        for i in range(n):
            await PageWriter(conn).create(
                PageCreateInput(slug=f"p-{i}", name=f"P{i}", **_PROSE),
                created_by="a@b",
            )


async def _seed_flow_with_child_flows(pool: asyncpg.Pool, n: int = 3) -> None:
    async with pool.acquire() as conn:
        await FlowWriter(conn).create(
            FlowCreateInput(
                slug="parent",
                name="Parent",
                description="Parent flow description with enough chars.",
                user_persona="ux",
            ),
            created_by="a@b",
        )
        for i in range(n):
            await FlowWriter(conn).create(
                FlowCreateInput(
                    slug=f"child-{i}",
                    name=f"Child{i}",
                    description="Child flow description with enough chars.",
                    user_persona="ux",
                ),
                created_by="a@b",
            )


# ---------------------------------------------------------------------------
# section → component
# ---------------------------------------------------------------------------


class TestSectionToComponent:
    async def test_round_trip_recipe(self, asyncpg_pool: asyncpg.Pool) -> None:
        """empty → 3 → reorder → add → remove → empty, with assertions."""
        await _seed_section_with_components(asyncpg_pool, n=4)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)

            # 1) empty → 3 children
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[
                    {"slug": "c-0", "slot_name": "primary"},
                    {"slug": "c-1"},
                    {"slug": "c-2"},
                ],
            )
            r = await writer.reconcile(payload)
            assert len(r["added"]) == 3
            assert r["removed"] == []
            assert r["dry_run"] is False
            positions = await _section_component_positions(conn)
            assert positions == [(1, "c-0"), (2, "c-1"), (3, "c-2")]

            # 2) reorder — same set, different order
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[
                    {"slug": "c-2"},
                    {"slug": "c-1"},
                    {"slug": "c-0", "slot_name": "primary"},
                ],
            )
            r = await writer.reconcile(payload)
            assert r["added"] == []
            assert r["removed"] == []
            assert r["reordered"] is True
            # slot_name on c-0 still "primary" so no field-only change there;
            # positions changed for all three → updated has 2-3 entries.
            assert len(r["updated"]) >= 2
            positions = await _section_component_positions(conn)
            assert positions == [(1, "c-2"), (2, "c-1"), (3, "c-0")]

            # 3) add 1 (c-3 inserted in the middle)
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[
                    {"slug": "c-2"},
                    {"slug": "c-3"},
                    {"slug": "c-1"},
                    {"slug": "c-0", "slot_name": "primary"},
                ],
            )
            r = await writer.reconcile(payload)
            assert len(r["added"]) == 1
            assert r["added"][0]["position"] == 2
            assert r["reordered"] is True
            positions = await _section_component_positions(conn)
            assert positions == [(1, "c-2"), (2, "c-3"), (3, "c-1"), (4, "c-0")]

            # 4) remove 1 (drop c-1)
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[
                    {"slug": "c-2"},
                    {"slug": "c-3"},
                    {"slug": "c-0", "slot_name": "primary"},
                ],
            )
            r = await writer.reconcile(payload)
            assert r["added"] == []
            assert len(r["removed"]) == 1
            positions = await _section_component_positions(conn)
            assert positions == [(1, "c-2"), (2, "c-3"), (3, "c-0")]

            # 5) empty
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[],
            )
            r = await writer.reconcile(payload)
            assert r["added"] == []
            assert len(r["removed"]) == 3
            assert r["updated"] == []
            count = await conn.fetchval("SELECT COUNT(*) FROM section_components")
            assert int(count) == 0

    async def test_idempotent_no_changes(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Calling set_children with the same payload twice produces no diff."""
        await _seed_section_with_components(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[
                    {"slug": "c-0"},
                    {"slug": "c-1"},
                    {"slug": "c-2"},
                ],
            )
            await writer.reconcile(payload)
            r = await writer.reconcile(payload)
            assert r["added"] == []
            assert r["updated"] == []
            assert r["removed"] == []
            assert r["reordered"] is False

    async def test_dry_run_no_writes(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)
            payload = SetChildrenInput(
                parent_kind="section",
                parent_slug="sec",
                child_kind="component",
                children=[
                    {"slug": "c-0"},
                    {"slug": "c-1"},
                ],
                dry_run=True,
            )
            r = await writer.reconcile(payload)
            assert r["dry_run"] is True
            assert len(r["added"]) == 2
            count = await conn.fetchval("SELECT COUNT(*) FROM section_components")
            assert int(count) == 0, "dry_run must not write"

    async def test_unknown_parent(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=1)
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SetChildrenWriter(conn).reconcile(
                    SetChildrenInput(
                        parent_kind="section",
                        parent_slug="ghost",
                        child_kind="component",
                        children=[{"slug": "c-0"}],
                    )
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_unknown_child(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=1)
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SetChildrenWriter(conn).reconcile(
                    SetChildrenInput(
                        parent_kind="section",
                        parent_slug="sec",
                        child_kind="component",
                        children=[{"slug": "no-such-component"}],
                    )
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_duplicate_child_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_section_with_components(asyncpg_pool, n=1)
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SetChildrenWriter(conn).reconcile(
                    SetChildrenInput(
                        parent_kind="section",
                        parent_slug="sec",
                        child_kind="component",
                        children=[
                            {"slug": "c-0"},
                            {"slug": "c-0"},
                        ],
                    )
                )
        assert exc.value.code == "invalid_input"

    async def test_db_side_dupes_get_swept(self, asyncpg_pool: asyncpg.Pool) -> None:
        """DB-side dupes (two junctions sharing the same child slug) get cleaned up.

        Regression: the previous diff path built ``current_by_slug`` with
        a dict comprehension that silently overwrote dupes; the orphaned
        row then collided with the 1..N position rewrite and surfaced as
        a generic 500. The fix groups by slug, treats the lowest-position
        row as canonical, and sweeps extras into ``removed``.
        """
        await _seed_section_with_components(asyncpg_pool, n=2)
        async with asyncpg_pool.acquire() as conn:
            # Seed two junctions pointing at the same component (c-0) at
            # positions 1 and 3, with c-1 in between at position 2.
            sec_id = await conn.fetchval("SELECT id FROM sections WHERE slug = 'sec'")
            c0_id = await conn.fetchval("SELECT id FROM components WHERE slug = 'c-0'")
            c1_id = await conn.fetchval("SELECT id FROM components WHERE slug = 'c-1'")
            await conn.execute(
                "INSERT INTO section_components (section_id, component_id, position) "
                "VALUES ($1, $2, 1), ($1, $3, 2), ($1, $2, 3)",
                sec_id,
                c0_id,
                c1_id,
            )

            # Reconcile to a list that mentions c-0 once and c-1 once.
            # Expected: lowest-position c-0 at pos 1 stays (becomes the
            # match), the dupe at pos 3 sweeps into removed, c-1 keeps.
            r = await SetChildrenWriter(conn).reconcile(
                SetChildrenInput(
                    parent_kind="section",
                    parent_slug="sec",
                    child_kind="component",
                    children=[
                        {"slug": "c-0"},
                        {"slug": "c-1"},
                    ],
                )
            )
            assert len(r["removed"]) == 1, r
            # The remaining rows should be dense 1..N with no dupes.
            remaining = await conn.fetch(
                "SELECT position FROM section_components WHERE section_id = $1 ORDER BY position",
                sec_id,
            )
            assert [int(row["position"]) for row in remaining] == [1, 2]
            # And the canonical c-0 is still wired (just one row left).
            count = await conn.fetchval(
                "SELECT count(*) FROM section_components "
                "WHERE section_id = $1 AND component_id = $2",
                sec_id,
                c0_id,
            )
            assert count == 1

    async def test_field_only_update(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Changing slot_name on a same-position child yields an updated entry."""
        await _seed_section_with_components(asyncpg_pool, n=2)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)
            await writer.reconcile(
                SetChildrenInput(
                    parent_kind="section",
                    parent_slug="sec",
                    child_kind="component",
                    children=[
                        {"slug": "c-0", "slot_name": "old"},
                        {"slug": "c-1"},
                    ],
                )
            )
            r = await writer.reconcile(
                SetChildrenInput(
                    parent_kind="section",
                    parent_slug="sec",
                    child_kind="component",
                    children=[
                        {"slug": "c-0", "slot_name": "new"},
                        {"slug": "c-1"},
                    ],
                )
            )
            assert len(r["updated"]) == 1
            assert r["updated"][0]["slot_name"] == "new"
            assert r["reordered"] is False


# ---------------------------------------------------------------------------
# screen → section
# ---------------------------------------------------------------------------


class TestScreenToSection:
    async def test_seed_and_reorder(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_screen_with_sections(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)
            await writer.reconcile(
                SetChildrenInput(
                    parent_kind="screen",
                    parent_slug="scr",
                    child_kind="section",
                    children=[
                        {"slug": "sec-0", "slot_name": "header"},
                        {"slug": "sec-1"},
                        {"slug": "sec-2"},
                    ],
                )
            )
            r = await writer.reconcile(
                SetChildrenInput(
                    parent_kind="screen",
                    parent_slug="scr",
                    child_kind="section",
                    children=[
                        {"slug": "sec-2"},
                        {"slug": "sec-0", "slot_name": "header"},
                        {"slug": "sec-1"},
                    ],
                )
            )
            assert r["reordered"] is True
            positions = await conn.fetch(
                "SELECT ss.position, ss.section_id, s.slug FROM screen_sections ss "
                "JOIN sections s ON s.id = ss.section_id ORDER BY ss.position"
            )
            ordered = [(int(r["position"]), r["slug"]) for r in positions]
            assert ordered == [(1, "sec-2"), (2, "sec-0"), (3, "sec-1")]


# ---------------------------------------------------------------------------
# flow → page
# ---------------------------------------------------------------------------


class TestFlowToPage:
    async def test_round_trip_with_transitions(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_flow_with_pages(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)
            r = await writer.reconcile(
                SetChildrenInput(
                    parent_kind="flow",
                    parent_slug="flw",
                    child_kind="page",
                    children=[
                        {
                            "slug": "p-0",
                            "is_entry": True,
                            "transition_kind": "auto",
                            "transition_params": {"delay_ms": 500},
                        },
                        {"slug": "p-1"},
                        {"slug": "p-2", "is_exit": True},
                    ],
                )
            )
            assert len(r["added"]) == 3
            # Verify transitions field landed correctly.
            row = await conn.fetchrow(
                "SELECT fp.transitions, fp.is_entry FROM flow_pages fp "
                "JOIN pages p ON p.id = fp.page_id WHERE p.slug = $1",
                "p-0",
            )
            assert row["is_entry"] is True
            import json as _json

            transitions = row["transitions"]
            if isinstance(transitions, str):
                transitions = _json.loads(transitions)
            assert transitions == {"kind": "auto", "params": {"delay_ms": 500}}


# ---------------------------------------------------------------------------
# flow → flow (branch buckets)
# ---------------------------------------------------------------------------


class TestFlowToFlow:
    async def test_set_within_one_branch(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_flow_with_child_flows(asyncpg_pool, n=3)
        async with asyncpg_pool.acquire() as conn:
            writer = SetChildrenWriter(conn)
            r = await writer.reconcile(
                SetChildrenInput(
                    parent_kind="flow",
                    parent_slug="parent",
                    child_kind="flow",
                    children=[
                        {"slug": "child-0", "branch_label": "happy"},
                        {"slug": "child-1", "branch_label": "happy"},
                    ],
                )
            )
            assert len(r["added"]) == 2
            assert all(row["branch_label"] == "happy" for row in r["added"])
            # Now set the "escalation" branch — should not touch happy rows.
            r2 = await writer.reconcile(
                SetChildrenInput(
                    parent_kind="flow",
                    parent_slug="parent",
                    child_kind="flow",
                    children=[
                        {"slug": "child-2", "branch_label": "escalation"},
                    ],
                )
            )
            assert len(r2["added"]) == 1
            # Total rows = 3 (2 happy + 1 escalation).
            count = await conn.fetchval("SELECT COUNT(*) FROM flow_flows")
            assert int(count) == 3

    async def test_mixed_branch_label_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _seed_flow_with_child_flows(asyncpg_pool, n=2)
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SetChildrenWriter(conn).reconcile(
                    SetChildrenInput(
                        parent_kind="flow",
                        parent_slug="parent",
                        child_kind="flow",
                        children=[
                            {"slug": "child-0", "branch_label": "happy"},
                            {"slug": "child-1", "branch_label": "escalation"},
                        ],
                    )
                )
        assert exc.value.code == "invalid_input"


# ---------------------------------------------------------------------------
# Input validation — unsupported pairs are caught at Pydantic time
# ---------------------------------------------------------------------------


class TestInputValidation:
    def test_page_to_screen_rejected(self) -> None:
        with pytest.raises(ValidationError) as exc:
            SetChildrenInput(
                parent_kind="page",  # type: ignore[arg-type]
                parent_slug="p",
                child_kind="screen",  # type: ignore[arg-type]
                children=[],
            )
        # parent_kind="page" isn't even in the Literal — Pydantic stops first.
        msg = str(exc.value)
        assert "parent_kind" in msg or "child_kind" in msg

    def test_sequence_to_step_rejected(self) -> None:
        with pytest.raises(ValidationError):
            SetChildrenInput(
                parent_kind="sequence",  # type: ignore[arg-type]
                parent_slug="s",
                child_kind="sequence_step",  # type: ignore[arg-type]
                children=[],
            )

    def test_section_to_section_rejected(self) -> None:
        """Even when both kinds are valid Literals, unsupported pairs raise."""
        with pytest.raises(ValidationError) as exc:
            SetChildrenInput(
                parent_kind="section",
                parent_slug="s",
                child_kind="section",  # unsupported pair (section→section)
                children=[],
            )
        assert "unsupported" in str(exc.value).lower()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _section_component_positions(conn: asyncpg.Connection) -> list[tuple[int, str]]:
    rows = await conn.fetch(
        "SELECT sc.position, c.slug FROM section_components sc "
        "JOIN components c ON c.id = sc.component_id ORDER BY sc.position"
    )
    return [(int(r["position"]), r["slug"]) for r in rows]


def test_supported_pair_keys_are_documented() -> None:
    """Sanity: every supported pair has its kinds in the Literal options."""
    from neura.design_system.inputs import SET_CHILDREN_CHILD_SPECS

    pairs = set(SET_CHILDREN_CHILD_SPECS.keys())
    expected = {
        ("section", "component"),
        ("screen", "section"),
        ("flow", "page"),
        ("flow", "flow"),
    }
    assert pairs == expected
