"""Live-DB tests for the REST block writers (phase 9).

Boots a real Postgres 16 via ``pytest-postgresql`` against the committed
schema fixture and exercises the new REST writers end-to-end:

- ``create`` round-trips every column (incl. ``status`` and ``description``)
  and writes an audit revision tagged ``creation_strategy='rest_create'``.
- ``patch`` updates only the keys present in the payload, leaves the rest
  alone, and writes a ``creation_strategy='patched'`` revision.
- ``soft_deprecate`` flips ``status`` to ``deprecated`` and is idempotent.

Skips when no local ``postgres`` binary is on PATH (CI installs it).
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
    ComponentPatchInput,
    FlowCreateInput,
    FlowPatchInput,
    PageCreateInput,
    PagePatchInput,
    ScreenCreateInput,
    ScreenPatchInput,
    SectionCreateInput,
    SectionPatchInput,
)
from neura.design_system.writers import (
    ComponentWriter,
    FlowWriter,
    PageWriter,
    ScreenWriter,
    SectionWriter,
    WriterError,
)

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run REST writer tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_rest_writer_test")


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


def _decode_json(value: Any) -> Any:
    """Asyncpg returns jsonb as raw text without an explicit codec; decode here
    so equality checks read naturally."""
    import json

    if isinstance(value, str):
        return json.loads(value)
    return value


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _count_revisions(conn: asyncpg.Connection, target_id: uuid.UUID) -> int:
    row = await conn.fetchrow(
        "SELECT COUNT(*)::int AS c FROM revisions WHERE target_id = $1", target_id
    )
    return int(row["c"])


async def _revisions_strategies(conn: asyncpg.Connection, target_id: uuid.UUID) -> list[str]:
    rows = await conn.fetch(
        "SELECT creation_strategy FROM revisions WHERE target_id = $1 ORDER BY created_at",
        target_id,
    )
    return [r["creation_strategy"] for r in rows]


# ---------------------------------------------------------------------------
# Component
# ---------------------------------------------------------------------------


class TestComponentWriter:
    async def test_create_round_trips_every_column(self, asyncpg_pool: asyncpg.Pool) -> None:
        payload = ComponentCreateInput(
            slug="btn-primary",
            name="Primary button",
            status="proposed",
            category="action",
            tags=["form", "cta"],
            storybook_ref="components/button--primary",
            component_path="src/components/Button.tsx",
            props_schema={"variant": "primary"},
            default_props={"size": "md"},
            description="Calls a primary action.",
            **_PROSE,
        )
        async with asyncpg_pool.acquire() as conn:
            row = await ComponentWriter(conn).create(payload, created_by="abhirup@abhirupghosh.com")
            rev_count = await _count_revisions(conn, row["id"])
            strategies = await _revisions_strategies(conn, row["id"])
        assert row["slug"] == "btn-primary"
        assert row["status"] == "proposed"
        assert row["tags"] == ["form", "cta"]
        assert _decode_json(row["props_schema"]) == {"variant": "primary"}
        assert _decode_json(row["default_props"]) == {"size": "md"}
        assert row["category"] == "action"
        assert row["description"] == "Calls a primary action."
        assert row["created_by"] == "abhirup@abhirupghosh.com"
        assert rev_count == 1
        assert strategies == ["rest_create"]

    async def test_create_rejects_duplicate_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        payload = ComponentCreateInput(slug="dup", name="Dup", **_PROSE)
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(payload, created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await ComponentWriter(conn).create(payload, created_by="a@b")
        assert exc.value.code == "slug_already_exists"

    async def test_patch_only_touches_present_keys(self, asyncpg_pool: asyncpg.Pool) -> None:
        create_payload = ComponentCreateInput(
            slug="btn",
            name="Old name",
            description="Old desc",
            **_PROSE,
        )
        async with asyncpg_pool.acquire() as conn:
            created = await ComponentWriter(conn).create(create_payload, created_by="a@b")
            patched = await ComponentWriter(conn).patch(
                "btn",
                ComponentPatchInput(name="New name"),
                updated_by="b@c",
            )
            strategies = await _revisions_strategies(conn, created["id"])
        assert patched["name"] == "New name"
        # Other fields untouched.
        assert patched["description"] == "Old desc"
        assert patched["when_used"] == _PROSE["when_used"]
        assert "patched" in strategies

    async def test_patch_unknown_slug_raises_not_found(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await ComponentWriter(conn).patch(
                    "ghost",
                    ComponentPatchInput(name="X"),
                    updated_by="a@b",
                )
        assert exc.value.code == "not_found"

    async def test_soft_deprecate_flips_status(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            await ComponentWriter(conn).soft_deprecate("btn", deleted_by="a@b")
            row = await conn.fetchrow("SELECT status FROM components WHERE slug = 'btn'")
        assert row["status"] == "deprecated"

    async def test_soft_deprecate_idempotent(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            await ComponentWriter(conn).soft_deprecate("btn", deleted_by="a@b")
            # Calling twice should not raise.
            await ComponentWriter(conn).soft_deprecate("btn", deleted_by="a@b")
            row = await conn.fetchrow("SELECT status FROM components WHERE slug = 'btn'")
        assert row["status"] == "deprecated"

    async def test_patch_empty_dict_no_op(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            # Empty body produces no UPDATE; row returns unchanged.
            row = await ComponentWriter(conn).patch("btn", ComponentPatchInput(), updated_by="b@c")
        assert row["name"] == "Btn"

    async def test_patch_json_columns_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            patched = await ComponentWriter(conn).patch(
                "btn",
                ComponentPatchInput(
                    props_schema={"a": 1},
                    default_props={"size": "lg"},
                    tags=["x", "y"],
                ),
                updated_by="b@c",
            )
        assert _decode_json(patched["props_schema"]) == {"a": 1}
        assert _decode_json(patched["default_props"]) == {"size": "lg"}
        assert patched["tags"] == ["x", "y"]


# ---------------------------------------------------------------------------
# Section
# ---------------------------------------------------------------------------


class TestSectionWriter:
    async def test_create_with_parent_section_slug_resolves(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            parent = await SectionWriter(conn).create(
                SectionCreateInput(slug="parent", name="Parent", **_PROSE),
                created_by="a@b",
            )
            child = await SectionWriter(conn).create(
                SectionCreateInput(
                    slug="child",
                    name="Child",
                    parent_section_slug="parent",
                    shell_area="main",
                    **_PROSE,
                ),
                created_by="a@b",
            )
        assert child["parent_section_id"] == parent["id"]
        assert child["shell_area"] == "main"

    async def test_create_unknown_parent_slug_raises(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SectionWriter(conn).create(
                    SectionCreateInput(
                        slug="s",
                        name="S",
                        parent_section_slug="missing",
                        **_PROSE,
                    ),
                    created_by="a@b",
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_patch_updates_status_and_prose(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionWriter(conn).create(
                SectionCreateInput(slug="s", name="S", **_PROSE),
                created_by="a@b",
            )
            patched = await SectionWriter(conn).patch(
                "s",
                SectionPatchInput(
                    status="approved",
                    when_used="Brand new when-used prose that meets the floor.",
                ),
                updated_by="b@c",
            )
        assert patched["status"] == "approved"
        assert patched["when_used"].startswith("Brand new")


# ---------------------------------------------------------------------------
# Screen
# ---------------------------------------------------------------------------


class TestScreenWriter:
    async def test_create_with_page_slug(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await PageWriter(conn).create(
                PageCreateInput(slug="home", name="Home", **_PROSE),
                created_by="a@b",
            )
            row = await ScreenWriter(conn).create(
                ScreenCreateInput(
                    slug="home-default",
                    name="Home default",
                    page_slug="home",
                    is_default_screen=True,
                    position_in_screen="main",
                    **_PROSE,
                ),
                created_by="a@b",
            )
        assert row["is_default_screen"] is True
        assert row["position_in_screen"] == "main"

    async def test_patch_position_in_screen(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreenWriter(conn).create(
                ScreenCreateInput(slug="s", name="S", **_PROSE),
                created_by="a@b",
            )
            patched = await ScreenWriter(conn).patch(
                "s",
                ScreenPatchInput(position_in_screen="sidebar"),
                updated_by="b@c",
            )
        assert patched["position_in_screen"] == "sidebar"


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


class TestPageWriter:
    async def test_create_route_path(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await PageWriter(conn).create(
                PageCreateInput(
                    slug="settings",
                    name="Settings",
                    route_path="/settings/*",
                    purpose="Settings UI",
                    **_PROSE,
                ),
                created_by="a@b",
            )
        assert row["route_path"] == "/settings/*"
        assert row["purpose"] == "Settings UI"

    async def test_patch_route_path(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await PageWriter(conn).create(
                PageCreateInput(slug="p", name="P", **_PROSE),
                created_by="a@b",
            )
            patched = await PageWriter(conn).patch(
                "p",
                PagePatchInput(route_path="/new/path"),
                updated_by="b@c",
            )
        assert patched["route_path"] == "/new/path"


# ---------------------------------------------------------------------------
# Flow (no prose fields)
# ---------------------------------------------------------------------------


class TestFlowWriter:
    async def test_create_full_payload(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await FlowWriter(conn).create(
                FlowCreateInput(
                    slug="signup",
                    name="Signup",
                    description="The signup flow for new users to onboard.",
                    user_persona="new-user",
                    success_criteria="User completes onboarding.",
                    design_principles="Keep it short.",
                    anti_patterns="Don't ask for credit card upfront.",
                    use_cases=["onboarding", "trial"],
                    actions_summary={"steps": 3},
                    status="proposed",
                ),
                created_by="a@b",
            )
        assert row["status"] == "proposed"
        assert row["user_persona"] == "new-user"
        assert row["use_cases"] == ["onboarding", "trial"]
        assert _decode_json(row["actions_summary"]) == {"steps": 3}

    async def test_patch_use_cases_and_actions_summary(self, asyncpg_pool: asyncpg.Pool) -> None:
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
            patched = await FlowWriter(conn).patch(
                "f",
                FlowPatchInput(
                    use_cases=["new"],
                    actions_summary={"steps": 7},
                ),
                updated_by="b@c",
            )
        assert patched["use_cases"] == ["new"]
        assert _decode_json(patched["actions_summary"]) == {"steps": 7}
