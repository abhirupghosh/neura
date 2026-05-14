"""Schema-parity tests for ``neura.design_system.writers``.

Sibling of ``test_repositories_schema_parity.py`` — boots a real
Postgres 16 via ``pytest-postgresql`` and exercises every writer's
INSERT against the committed schema snapshot. Catches column drift
between (schema, writer SQL, Pydantic input model) the same way the
read-side parity suite catches drift on SELECTs.

Coverage targets (per ticket Test plan):

- One happy-path round trip per writer (8 block writers + 4 link writers).
- One revisions-row-written check per block writer.
- One slug-uniqueness conflict per block writer.
- One FK-not-found conflict for the FK-bearing writers
  (sections.parent, screens.page, sequences.starts/ends, every link).
- Position-density checks (gap, taken, parallel) for every link writer.
- Token (family, name) uniqueness, since tokens don't use slugs.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest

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
        "postgres binary not on PATH — install postgresql-16 to run writer parity tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_writer_test")


_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)

# Prose long enough to satisfy the ``min_length=20`` floor on the input
# model. Re-used across happy-path fixtures so the body of each test
# focuses on what's distinctive (the kind being created).
_PROSE = {
    "when_used": "Test prose: when this block is the right choice.",
    "how_behaves": "Test prose: how this block behaves visually.",
    "interactions": "Test prose: interactions keyboard ARIA touch.",
    "information": "Test prose: what data this block displays.",
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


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


async def _conn(pool: asyncpg.Pool) -> asyncpg.Connection:
    """Acquire a connection. Each test releases via ``async with`` blocks."""
    return await pool.acquire()


async def _count_revisions(pool: asyncpg.Pool, *, target_kind: str, target_id: uuid.UUID) -> int:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT COUNT(*)::int AS c FROM revisions "
            "WHERE target_kind = $1::block_kind AND target_id = $2",
            target_kind,
            target_id,
        )
        return int(row["c"])


def _component_payload(**overrides: Any) -> ComponentCreate:
    base: dict[str, Any] = {"slug": "btn", "name": "Button", **_PROSE}
    base.update(overrides)
    return ComponentCreate(**base)


def _section_payload(**overrides: Any) -> SectionCreate:
    base: dict[str, Any] = {"slug": "sec", "name": "Section", **_PROSE}
    base.update(overrides)
    return SectionCreate(**base)


def _page_payload(**overrides: Any) -> PageCreate:
    base: dict[str, Any] = {"slug": "pg", "name": "Page", **_PROSE}
    base.update(overrides)
    return PageCreate(**base)


def _screen_payload(**overrides: Any) -> ScreenCreate:
    base: dict[str, Any] = {"slug": "scr", "name": "Screen", **_PROSE}
    base.update(overrides)
    return ScreenCreate(**base)


def _flow_payload(**overrides: Any) -> FlowCreate:
    base: dict[str, Any] = {
        "slug": "flw",
        "name": "Flow",
        "description": "Test flow description that is long enough.",
    }
    base.update(overrides)
    return FlowCreate(**base)


def _sequence_payload(**overrides: Any) -> SequenceCreate:
    base: dict[str, Any] = {
        "slug": "seq",
        "name": "Sequence",
        "description": "Sequence description that is long enough text.",
        "when_used": "Test prose: when this sequence is right choice.",
        "user_goal": "Test prose: what the user is trying to do here.",
    }
    base.update(overrides)
    return SequenceCreate(**base)


def _token_payload(**overrides: Any) -> TokenCreate:
    base: dict[str, Any] = {
        "family": "color",
        "name": "brand/500",
        "value": {"hex": "#4f46e5"},
    }
    base.update(overrides)
    return TokenCreate(**base)


# ---------------------------------------------------------------------------
# Component writer
# ---------------------------------------------------------------------------


class TestComponentsWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await ComponentsWriter(conn).create(
                _component_payload(slug="primary-btn", category="action"),
                created_by="agent@abhirupghosh.com",
            )
        assert row["slug"] == "primary-btn"
        assert row["status"] == "draft"
        assert row["version"] == 1
        assert row["created_by"] == "agent@abhirupghosh.com"
        count = await _count_revisions(asyncpg_pool, target_kind="component", target_id=row["id"])
        assert count == 1

    async def test_revision_payload_captures_input(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await ComponentsWriter(conn).create(
                _component_payload(slug="audit-btn"),
                created_by="auditor@abhirupghosh.com",
            )
            rev = await conn.fetchrow(
                "SELECT payload, proposed_by, status, creation_strategy "
                "FROM revisions WHERE target_id = $1",
                row["id"],
            )
        assert rev["proposed_by"] == "auditor@abhirupghosh.com"
        assert rev["status"] == "draft"
        assert rev["creation_strategy"] == "mcp_create"
        # Payload is the model dump — slug/name/prose round-tripped.
        import json

        payload = json.loads(rev["payload"])
        assert payload["slug"] == "audit-btn"
        assert payload["name"] == "Button"

    async def test_duplicate_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(_component_payload(slug="dup"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await ComponentsWriter(conn).create(
                    _component_payload(slug="dup"), created_by="a@b"
                )
        assert exc.value.code == "slug_already_exists"
        assert exc.value.category == "client"

    async def test_optional_fields_persist(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await ComponentsWriter(conn).create(
                _component_payload(
                    slug="rich-btn",
                    category="action",
                    tags=["primary", "cta"],
                    storybook_ref="?path=/story/btn",
                    component_path="src/Button.tsx",
                    props_schema={"label": "string"},
                    default_props={"label": "OK"},
                    description="A rich button row.",
                ),
                created_by="a@b",
            )
        assert row["tags"] == ["primary", "cta"]
        assert row["category"] == "action"
        assert row["component_path"] == "src/Button.tsx"


# ---------------------------------------------------------------------------
# Section writer
# ---------------------------------------------------------------------------


class TestSectionsWriter:
    async def test_round_trip_top_level(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await SectionsWriter(conn).create(
                _section_payload(slug="hdr", shell_area="header"),
                created_by="a@b",
            )
        assert row["slug"] == "hdr"
        assert row["shell_area"] == "header"
        assert row["parent_section_id"] is None
        assert await _count_revisions(asyncpg_pool, target_kind="section", target_id=row["id"]) == 1

    async def test_parent_section_slug_resolves(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            parent = await SectionsWriter(conn).create(
                _section_payload(slug="parent-sec"), created_by="a@b"
            )
            child = await SectionsWriter(conn).create(
                _section_payload(slug="child-sec", parent_section_slug="parent-sec"),
                created_by="a@b",
            )
        assert child["parent_section_id"] == parent["id"]

    async def test_unknown_parent_section_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SectionsWriter(conn).create(
                    _section_payload(slug="orphan", parent_section_slug="ghost"),
                    created_by="a@b",
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_duplicate_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="dup-sec"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await SectionsWriter(conn).create(
                    _section_payload(slug="dup-sec"), created_by="a@b"
                )
        assert exc.value.code == "slug_already_exists"


# ---------------------------------------------------------------------------
# Page writer
# ---------------------------------------------------------------------------


class TestPagesWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await PagesWriter(conn).create(
                _page_payload(slug="inbox", route_path="/inbox", purpose="triage"),
                created_by="a@b",
            )
        assert row["route_path"] == "/inbox"
        assert row["status"] == "draft"
        assert await _count_revisions(asyncpg_pool, target_kind="page", target_id=row["id"]) == 1

    async def test_duplicate_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await PagesWriter(conn).create(_page_payload(slug="dup-pg"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await PagesWriter(conn).create(_page_payload(slug="dup-pg"), created_by="a@b")
        assert exc.value.code == "slug_already_exists"


# ---------------------------------------------------------------------------
# Screen writer
# ---------------------------------------------------------------------------


class TestScreensWriter:
    async def test_round_trip_orphan(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await ScreensWriter(conn).create(
                _screen_payload(slug="orphan-scr"), created_by="a@b"
            )
        assert row["page_id"] is None
        assert row["is_default_screen"] is False
        assert await _count_revisions(asyncpg_pool, target_kind="screen", target_id=row["id"]) == 1

    async def test_page_slug_resolves(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            page = await PagesWriter(conn).create(_page_payload(slug="host-pg"), created_by="a@b")
            scr = await ScreensWriter(conn).create(
                _screen_payload(
                    slug="child-scr",
                    page_slug="host-pg",
                    is_default_screen=True,
                    position_in_screen="primary",
                ),
                created_by="a@b",
            )
        assert scr["page_id"] == page["id"]
        assert scr["is_default_screen"] is True
        assert scr["position_in_screen"] == "primary"

    async def test_unknown_page_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await ScreensWriter(conn).create(
                    _screen_payload(slug="bad-scr", page_slug="ghost-pg"),
                    created_by="a@b",
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_duplicate_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload(slug="dup-scr"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await ScreensWriter(conn).create(_screen_payload(slug="dup-scr"), created_by="a@b")
        assert exc.value.code == "slug_already_exists"


# ---------------------------------------------------------------------------
# Flow writer
# ---------------------------------------------------------------------------


class TestFlowsWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await FlowsWriter(conn).create(
                _flow_payload(
                    slug="onboarding",
                    surface="extension",
                    user_persona="first-time user",
                    use_cases=["install", "first-run"],
                    actions_summary={"primary": "install"},
                ),
                created_by="a@b",
            )
        assert row["surface"] == "extension"
        assert row["use_cases"] == ["install", "first-run"]
        # asyncpg returns JSONB as str unless a codec is registered.
        import json

        summary = row["actions_summary"]
        if isinstance(summary, str):
            summary = json.loads(summary)
        assert summary == {"primary": "install"}
        assert await _count_revisions(asyncpg_pool, target_kind="flow", target_id=row["id"]) == 1

    async def test_duplicate_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="dup-flw"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await FlowsWriter(conn).create(_flow_payload(slug="dup-flw"), created_by="a@b")
        assert exc.value.code == "slug_already_exists"


# ---------------------------------------------------------------------------
# Sequence writer
# ---------------------------------------------------------------------------


class TestSequencesWriter:
    async def test_round_trip_no_endpoints(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await SequencesWriter(conn).create(
                _sequence_payload(slug="seq-1"), created_by="a@b"
            )
        assert row["status"] == "draft"
        assert row["starts_on_id"] is None
        assert row["ends_on_id"] is None
        count = await _count_revisions(asyncpg_pool, target_kind="sequence", target_id=row["id"])
        assert count == 1

    async def test_endpoints_resolve(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            comp = await ComponentsWriter(conn).create(
                _component_payload(slug="endp-btn"), created_by="a@b"
            )
            row = await SequencesWriter(conn).create(
                _sequence_payload(
                    slug="seq-2",
                    starts_on_kind="component",
                    starts_on_slug="endp-btn",
                    ends_on_kind="component",
                    ends_on_slug="endp-btn",
                ),
                created_by="a@b",
            )
        assert row["starts_on_id"] == comp["id"]
        assert row["ends_on_id"] == comp["id"]

    async def test_endpoint_kind_without_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SequencesWriter(conn).create(
                    _sequence_payload(slug="seq-3", starts_on_kind="component"),
                    created_by="a@b",
                )
        assert exc.value.code == "invalid_endpoint"

    async def test_unknown_endpoint_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SequencesWriter(conn).create(
                    _sequence_payload(
                        slug="seq-4",
                        starts_on_kind="component",
                        starts_on_slug="ghost",
                    ),
                    created_by="a@b",
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_duplicate_slug_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload(slug="dup-seq"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await SequencesWriter(conn).create(
                    _sequence_payload(slug="dup-seq"), created_by="a@b"
                )
        assert exc.value.code == "slug_already_exists"


# ---------------------------------------------------------------------------
# Token writer
# ---------------------------------------------------------------------------


class TestTokensWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            row = await TokensWriter(conn).create(
                _token_payload(family="color", name="brand/500"),
                created_by="a@b",
            )
        # asyncpg may return jsonb as raw text without a codec.
        import json

        value = row["value"]
        if isinstance(value, str):
            value = json.loads(value)
        assert value == {"hex": "#4f46e5"}
        assert row["family"] == "color"
        # Revision audit row still written — tokens count as 'token' kind.
        assert await _count_revisions(asyncpg_pool, target_kind="token", target_id=row["id"]) == 1

    async def test_duplicate_family_name_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await TokensWriter(conn).create(
                _token_payload(family="color", name="dup"), created_by="a@b"
            )
            with pytest.raises(WriterError) as exc:
                await TokensWriter(conn).create(
                    _token_payload(family="color", name="dup"), created_by="a@b"
                )
        assert exc.value.code == "token_already_exists"

    async def test_different_family_same_name_ok(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await TokensWriter(conn).create(
                _token_payload(family="color", name="brand"), created_by="a@b"
            )
            # Same name, different family — must be accepted.
            row = await TokensWriter(conn).create(
                _token_payload(family="spacing", name="brand", value={"px": 4}),
                created_by="a@b",
            )
        assert row["family"] == "spacing"


# ---------------------------------------------------------------------------
# Link writers — section_components
# ---------------------------------------------------------------------------


class TestSectionComponentWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="link-sec"), created_by="a@b")
            await ComponentsWriter(conn).create(
                _component_payload(slug="link-btn"), created_by="a@b"
            )
            row = await SectionComponentWriter(conn).create(
                SectionComponentAdd(
                    section_slug="link-sec",
                    component_slug="link-btn",
                    position=1,
                    slot_name="main",
                )
            )
        assert row["position"] == 1
        assert row["slot_name"] == "main"

    async def test_dense_appending_succeeds(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="dense-sec"), created_by="a@b")
            for i in range(1, 4):
                await ComponentsWriter(conn).create(
                    _component_payload(slug=f"dense-c{i}"), created_by="a@b"
                )
                await SectionComponentWriter(conn).create(
                    SectionComponentAdd(
                        section_slug="dense-sec",
                        component_slug=f"dense-c{i}",
                        position=i,
                    )
                )
            row = await conn.fetchrow("SELECT COUNT(*)::int AS c FROM section_components")
        assert row["c"] == 3

    async def test_gap_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="gap-sec"), created_by="a@b")
            await ComponentsWriter(conn).create(_component_payload(slug="gap-c1"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await SectionComponentWriter(conn).create(
                    SectionComponentAdd(
                        section_slug="gap-sec",
                        component_slug="gap-c1",
                        position=3,  # skips 1, 2
                    )
                )
        assert exc.value.code == "position_not_dense"

    async def test_taken_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="taken-sec"), created_by="a@b")
            for i in (1, 2):
                await ComponentsWriter(conn).create(
                    _component_payload(slug=f"taken-c{i}"), created_by="a@b"
                )
            await SectionComponentWriter(conn).create(
                SectionComponentAdd(section_slug="taken-sec", component_slug="taken-c1", position=1)
            )
            with pytest.raises(WriterError) as exc:
                await SectionComponentWriter(conn).create(
                    SectionComponentAdd(
                        section_slug="taken-sec",
                        component_slug="taken-c2",
                        position=1,
                    )
                )
        assert exc.value.code == "position_taken"

    async def test_unknown_section_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(_component_payload(slug="unk-c"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await SectionComponentWriter(conn).create(
                    SectionComponentAdd(section_slug="ghost", component_slug="unk-c", position=1)
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_unknown_component_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="unk-sec"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await SectionComponentWriter(conn).create(
                    SectionComponentAdd(section_slug="unk-sec", component_slug="ghost", position=1)
                )
        assert exc.value.code == "foreign_key_not_found"


# ---------------------------------------------------------------------------
# Link writers — screen_sections
# ---------------------------------------------------------------------------


class TestScreenSectionWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload(slug="link-scr"), created_by="a@b")
            await SectionsWriter(conn).create(
                _section_payload(slug="ss-link-sec"), created_by="a@b"
            )
            row = await ScreenSectionWriter(conn).create(
                ScreenSectionAdd(screen_slug="link-scr", section_slug="ss-link-sec", position=1)
            )
        assert row["position"] == 1

    async def test_gap_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ScreensWriter(conn).create(_screen_payload(slug="ss-gap-scr"), created_by="a@b")
            await SectionsWriter(conn).create(_section_payload(slug="ss-gap-sec"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await ScreenSectionWriter(conn).create(
                    ScreenSectionAdd(
                        screen_slug="ss-gap-scr",
                        section_slug="ss-gap-sec",
                        position=2,
                    )
                )
        assert exc.value.code == "position_not_dense"

    async def test_unknown_screen_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SectionsWriter(conn).create(_section_payload(slug="ss-unk-sec"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await ScreenSectionWriter(conn).create(
                    ScreenSectionAdd(
                        screen_slug="ghost",
                        section_slug="ss-unk-sec",
                        position=1,
                    )
                )
        assert exc.value.code == "foreign_key_not_found"


# ---------------------------------------------------------------------------
# Link writers — flow_pages
# ---------------------------------------------------------------------------


class TestFlowPageWriter:
    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="link-flw"), created_by="a@b")
            await PagesWriter(conn).create(_page_payload(slug="link-pg"), created_by="a@b")
            row = await FlowPageWriter(conn).create(
                FlowPageAdd(
                    flow_slug="link-flw",
                    page_slug="link-pg",
                    position=1,
                    transition_kind="submit",
                    transition_params={"target": "next"},
                )
            )
        assert row["position"] == 1
        # asyncpg returns jsonb as text without a codec.
        import json

        transitions = row["transitions"]
        if isinstance(transitions, str):
            transitions = json.loads(transitions)
        assert transitions == {"kind": "submit", "params": {"target": "next"}}

    async def test_unknown_flow_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await PagesWriter(conn).create(_page_payload(slug="fp-unk-pg"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await FlowPageWriter(conn).create(
                    FlowPageAdd(flow_slug="ghost", page_slug="fp-unk-pg", position=1)
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_taken_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="fp-tk-flw"), created_by="a@b")
            for i in (1, 2):
                await PagesWriter(conn).create(
                    _page_payload(slug=f"fp-tk-pg-{i}"), created_by="a@b"
                )
            await FlowPageWriter(conn).create(
                FlowPageAdd(flow_slug="fp-tk-flw", page_slug="fp-tk-pg-1", position=1)
            )
            with pytest.raises(WriterError) as exc:
                await FlowPageWriter(conn).create(
                    FlowPageAdd(flow_slug="fp-tk-flw", page_slug="fp-tk-pg-2", position=1)
                )
        assert exc.value.code == "position_taken"


# ---------------------------------------------------------------------------
# Link writers — sequence_steps
# ---------------------------------------------------------------------------


class TestSequenceStepWriter:
    async def test_root_step_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        action_id = uuid.uuid4()
        on_id = uuid.uuid4()
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload(slug="step-seq"), created_by="a@b")
            row = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="step-seq",
                    position=1,
                    action_id=action_id,
                    on_kind="component",
                    on_id=on_id,
                )
            )
        assert row["position"] == 1
        assert row["action_id"] == action_id
        assert row["parent_step_id"] is None

    async def test_child_step_attaches_to_parent(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload(slug="tree-seq"), created_by="a@b")
            root = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="tree-seq",
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=uuid.uuid4(),
                )
            )
            child = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="tree-seq",
                    parent_step_id=root["id"],
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=uuid.uuid4(),
                )
            )
        assert child["parent_step_id"] == root["id"]

    async def test_gap_at_root_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(
                _sequence_payload(slug="gap-step-seq"), created_by="a@b"
            )
            with pytest.raises(WriterError) as exc:
                await SequenceStepWriter(conn).create(
                    SequenceStepAdd(
                        sequence_slug="gap-step-seq",
                        position=2,
                        action_id=uuid.uuid4(),
                        on_kind="component",
                        on_id=uuid.uuid4(),
                    )
                )
        assert exc.value.code == "position_not_dense"

    async def test_taken_at_root_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(
                _sequence_payload(slug="taken-step-seq"), created_by="a@b"
            )
            await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="taken-step-seq",
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=uuid.uuid4(),
                )
            )
            with pytest.raises(WriterError) as exc:
                await SequenceStepWriter(conn).create(
                    SequenceStepAdd(
                        sequence_slug="taken-step-seq",
                        position=1,
                        action_id=uuid.uuid4(),
                        on_kind="component",
                        on_id=uuid.uuid4(),
                    )
                )
        assert exc.value.code == "position_taken"

    async def test_unknown_sequence_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await SequenceStepWriter(conn).create(
                    SequenceStepAdd(
                        sequence_slug="ghost",
                        position=1,
                        action_id=uuid.uuid4(),
                        on_kind="component",
                        on_id=uuid.uuid4(),
                    )
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_child_position_independent_of_root(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Position density is per (sequence_id, parent_step_id) bucket.

        A child at position 1 doesn't conflict with a sibling root at
        position 1 because they're in different buckets.
        """
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(
                _sequence_payload(slug="indep-seq"), created_by="a@b"
            )
            root = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="indep-seq",
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=uuid.uuid4(),
                )
            )
            child = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="indep-seq",
                    parent_step_id=root["id"],
                    position=1,  # OK: different bucket
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=uuid.uuid4(),
                )
            )
        assert child["parent_step_id"] == root["id"]
        assert child["position"] == 1
