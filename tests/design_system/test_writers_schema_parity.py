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
    ActionCreate,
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
from neura.design_system.writers import (
    ActionsWriter,
    ComponentsWriter,
    FlowFlowWriter,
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
    # ``user_persona`` is required by FlowCreate (NOT-NULL in the live DB
    # post-v2.3); ``surface`` was dropped in migration 003 so the helper
    # never passes it. Callers can still override ``user_persona`` or any
    # optional flow field via ``**overrides``.
    base: dict[str, Any] = {
        "slug": "flw",
        "name": "Flow",
        "description": "Test flow description that is long enough.",
        "user_persona": "first-time user",
    }
    base.update(overrides)
    return FlowCreate(**base)


def _action_payload(**overrides: Any) -> ActionCreate:
    """Factory for the ``actions`` writer.

    Defaults attach to a ``component`` owner; tests that need a different
    owner_kind pass ``owner_kind=<kind>, owner_slug=<slug>`` overrides.
    The owner block must already exist when the writer runs — see
    :class:`TestActionsWriter` for the seed pattern.
    """
    base: dict[str, Any] = {
        "owner_kind": "component",
        "owner_slug": "act-owner",
        "name": "submit",
        "kind": "submit",
    }
    base.update(overrides)
    return ActionCreate(**base)


def _flow_flow_payload(**overrides: Any) -> FlowFlowAdd:
    """Factory for the ``flow_flows`` writer.

    Defaults to no ``branch_label`` (the primary spine) and position 1.
    """
    base: dict[str, Any] = {
        "parent_slug": "ff-parent",
        "child_slug": "ff-child",
        "position": 1,
    }
    base.update(overrides)
    return FlowFlowAdd(**base)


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

    async def test_jsonb_props_round_trip_as_object(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``default_props``/``props_schema`` persist as JSON objects, not strings.

        Regression guard for the double-encode bug: the writer must hand the
        dict to ``_coerce_jsonb`` (letting the pool codec encode once), never
        pre-``json.dumps`` it — otherwise the cell stores a JSON string and
        the read side 500s.
        """
        import json

        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload(
                    slug="otp-like",
                    props_schema={"length": "number"},
                    default_props={"length": 6},
                ),
                created_by="a@b",
            )
            stored = await conn.fetchrow(
                "SELECT jsonb_typeof(default_props) AS dp_type, "
                "jsonb_typeof(props_schema) AS ps_type, "
                "default_props, props_schema FROM components WHERE slug = 'otp-like'"
            )
        # The cells are JSON objects — NOT double-encoded strings.
        assert stored["dp_type"] == "object"
        assert stored["ps_type"] == "object"
        dp = stored["default_props"]
        if isinstance(dp, str):
            dp = json.loads(dp)
        assert dp == {"length": 6}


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
        # v2.3 (migration 003) dropped ``flows.surface`` and made
        # ``user_persona`` NOT-NULL. The payload no longer passes a
        # ``surface`` override, and the row no longer carries one.
        async with asyncpg_pool.acquire() as conn:
            row = await FlowsWriter(conn).create(
                _flow_payload(
                    slug="onboarding",
                    user_persona="first-time user",
                    use_cases=["install", "first-run"],
                    actions_summary={"primary": "install"},
                ),
                created_by="a@b",
            )
        assert row["user_persona"] == "first-time user"
        assert row["use_cases"] == ["install", "first-run"]
        # ``surface`` was dropped — the RETURNING clause must not carry it.
        assert "surface" not in row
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
        # ``is_entry`` / ``is_exit`` are exposed on the input model so a
        # designer can mark the entry / exit page of a flow at link time;
        # the live ``flow_pages`` columns are NOT NULL with defaults.
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="link-flw"), created_by="a@b")
            await PagesWriter(conn).create(_page_payload(slug="link-pg"), created_by="a@b")
            row = await FlowPageWriter(conn).create(
                FlowPageAdd(
                    flow_slug="link-flw",
                    page_slug="link-pg",
                    position=1,
                    is_entry=True,
                    is_exit=False,
                    transition_kind="submit",
                    transition_params={"target": "next"},
                )
            )
        assert row["position"] == 1
        # is_entry / is_exit round-trip exactly as supplied.
        assert row["is_entry"] is True
        assert row["is_exit"] is False
        # asyncpg returns jsonb as text without a codec.
        import json

        transitions = row["transitions"]
        if isinstance(transitions, str):
            transitions = json.loads(transitions)
        assert transitions == {"kind": "submit", "params": {"target": "next"}}

    async def test_round_trip_defaults_no_entry_no_exit(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Omitting ``is_entry`` / ``is_exit`` defaults both to False.

        Documents the model default so a future change to the Pydantic
        ``Field(default=...)`` surfaces here before it lands in prod.
        """
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="def-flw"), created_by="a@b")
            await PagesWriter(conn).create(_page_payload(slug="def-pg"), created_by="a@b")
            row = await FlowPageWriter(conn).create(
                FlowPageAdd(flow_slug="def-flw", page_slug="def-pg", position=1)
            )
        assert row["is_entry"] is False
        assert row["is_exit"] is False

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


# ---------------------------------------------------------------------------
# Link writers — flow_flows (parent → child flow nesting, v2.3 migration 003)
# ---------------------------------------------------------------------------


class TestFlowFlowWriter:
    """Parity coverage for :class:`FlowFlowWriter`.

    ``flow_flows`` is the junction introduced by migration 003 (v2.3) that
    nests a child flow under a parent flow. Unique key is
    ``(parent_id, branch_label, position)`` so parallel branches can share
    position numbers. The Pydantic model rejects ``parent_slug == child_slug``
    before the SQL runs, so we exercise that path on the input layer.
    """

    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="ff-parent"), created_by="a@b")
            await FlowsWriter(conn).create(_flow_payload(slug="ff-child"), created_by="a@b")
            row = await FlowFlowWriter(conn).create(
                _flow_flow_payload(
                    parent_slug="ff-parent",
                    child_slug="ff-child",
                    branch_label="happy",
                    position=1,
                )
            )
        assert row["branch_label"] == "happy"
        assert row["position"] == 1

    async def test_duplicate_parent_branch_position_rejected(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """``(parent_id, branch_label, position)`` is the natural key."""
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="ff-dup-p"), created_by="a@b")
            await FlowsWriter(conn).create(_flow_payload(slug="ff-dup-c1"), created_by="a@b")
            await FlowsWriter(conn).create(_flow_payload(slug="ff-dup-c2"), created_by="a@b")
            await FlowFlowWriter(conn).create(
                _flow_flow_payload(
                    parent_slug="ff-dup-p",
                    child_slug="ff-dup-c1",
                    branch_label="b1",
                    position=1,
                )
            )
            with pytest.raises(WriterError) as exc:
                await FlowFlowWriter(conn).create(
                    _flow_flow_payload(
                        parent_slug="ff-dup-p",
                        child_slug="ff-dup-c2",
                        branch_label="b1",
                        position=1,
                    )
                )
        assert exc.value.code == "position_taken"

    async def test_self_parent_rejected(self) -> None:
        """A flow cannot be its own child — model validator catches it."""
        from pydantic import ValidationError

        with pytest.raises(ValidationError) as exc:
            FlowFlowAdd(parent_slug="self", child_slug="self", position=1)
        # The validator message names the constraint so an agent can fix it
        # without re-reading the schema.
        assert "cannot nest itself" in str(exc.value) or "must differ" in str(exc.value)

    async def test_unknown_parent_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``parent_slug`` that doesn't resolve to a flow returns a tidy FK error."""
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="ff-orphan-c"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await FlowFlowWriter(conn).create(
                    _flow_flow_payload(parent_slug="ghost", child_slug="ff-orphan-c", position=1)
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_unknown_child_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``child_slug`` that doesn't resolve to a flow returns a tidy FK error."""
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="ff-real-p"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await FlowFlowWriter(conn).create(
                    _flow_flow_payload(parent_slug="ff-real-p", child_slug="ghost", position=1)
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_branches_share_positions(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Two children in different branches can both sit at position 1.

        This is the whole reason the unique key carries ``branch_label``:
        parallel branches (happy / escalation / failure) shouldn't compete
        for position slots.
        """
        async with asyncpg_pool.acquire() as conn:
            await FlowsWriter(conn).create(_flow_payload(slug="ff-bp"), created_by="a@b")
            await FlowsWriter(conn).create(_flow_payload(slug="ff-bc1"), created_by="a@b")
            await FlowsWriter(conn).create(_flow_payload(slug="ff-bc2"), created_by="a@b")
            await FlowFlowWriter(conn).create(
                _flow_flow_payload(
                    parent_slug="ff-bp",
                    child_slug="ff-bc1",
                    branch_label="happy",
                    position=1,
                )
            )
            row = await FlowFlowWriter(conn).create(
                _flow_flow_payload(
                    parent_slug="ff-bp",
                    child_slug="ff-bc2",
                    branch_label="escalation",
                    position=1,
                )
            )
        assert row["branch_label"] == "escalation"
        assert row["position"] == 1


# ---------------------------------------------------------------------------
# Action writer — polymorphic owner + (owner_kind, owner_id, name) uniqueness
# ---------------------------------------------------------------------------


class TestActionsWriter:
    """Parity coverage for :class:`ActionsWriter`.

    Actions are NOT slug-keyed; the natural key is
    ``(owner_kind, owner_id, name)``. The writer resolves ``owner_slug`` to
    a UUID via the same ``_resolve_slug_to_id`` helper used by other writers,
    surfacing :func:`_action_already_exists` on collision and
    :func:`_fk_not_found` on unknown owners.
    """

    async def test_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload(slug="act-owner"), created_by="a@b"
            )
            row = await ActionsWriter(conn).create(
                _action_payload(name="submit-reply", kind="submit"),
                created_by="a@b",
            )
        assert row["name"] == "submit-reply"
        assert row["kind"] == "submit"
        assert row["owner_kind"] == "component"
        # ``destination_screen`` / ``destination_page`` default to NULL.
        assert row["destination_screen"] is None
        assert row["destination_page"] is None

    async def test_duplicate_owner_name_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Same ``(owner_kind, owner_id, name)`` triple → action_already_exists."""
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload(slug="act-owner"), created_by="a@b"
            )
            await ActionsWriter(conn).create(_action_payload(name="dup-act"), created_by="a@b")
            with pytest.raises(WriterError) as exc:
                await ActionsWriter(conn).create(_action_payload(name="dup-act"), created_by="a@b")
        assert exc.value.code == "action_already_exists"
        assert exc.value.category == "client"

    async def test_unknown_owner_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``owner_slug`` that doesn't resolve to a block returns a tidy FK error."""
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc:
                await ActionsWriter(conn).create(
                    _action_payload(owner_kind="component", owner_slug="ghost-owner"),
                    created_by="a@b",
                )
        assert exc.value.code == "foreign_key_not_found"

    async def test_same_name_different_owners_ok(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Two distinct owners can both have an action called 'submit'.

        Uniqueness is on the full ``(owner_kind, owner_id, name)`` triple —
        the same action name on a different block is a different row.
        """
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload(slug="act-owner"), created_by="a@b"
            )
            await ComponentsWriter(conn).create(
                _component_payload(slug="act-other"), created_by="a@b"
            )
            await ActionsWriter(conn).create(
                _action_payload(name="shared", owner_slug="act-owner"),
                created_by="a@b",
            )
            row = await ActionsWriter(conn).create(
                _action_payload(name="shared", owner_slug="act-other"),
                created_by="a@b",
            )
        assert row["name"] == "shared"

    async def test_destination_screen_slug_resolves(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``destination_screen_slug`` resolves to the screen's UUID."""
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload(slug="act-owner"), created_by="a@b"
            )
            screen = await ScreensWriter(conn).create(
                _screen_payload(slug="dest-scr"), created_by="a@b"
            )
            row = await ActionsWriter(conn).create(
                _action_payload(
                    name="navigate-act",
                    kind="navigate",
                    destination_screen_slug="dest-scr",
                ),
                created_by="a@b",
            )
        assert row["destination_screen"] == screen["id"]

    async def test_destination_screen_unknown_rejected(self, asyncpg_pool: asyncpg.Pool) -> None:
        """An unknown ``destination_screen_slug`` is a precise FK error."""
        async with asyncpg_pool.acquire() as conn:
            await ComponentsWriter(conn).create(
                _component_payload(slug="act-owner"), created_by="a@b"
            )
            with pytest.raises(WriterError) as exc:
                await ActionsWriter(conn).create(
                    _action_payload(
                        name="bad-nav",
                        kind="navigate",
                        destination_screen_slug="ghost-scr",
                    ),
                    created_by="a@b",
                )
        assert exc.value.code == "foreign_key_not_found"


# ---------------------------------------------------------------------------
# Partial unique indexes — design-system-schema migration 005 backstop
# ---------------------------------------------------------------------------


class TestSequenceStepsPartialUniqueIndexes:
    """The fixture mirrors production's partial unique indexes.

    Two partial indexes split the
    ``UNIQUE(sequence_id, parent_step_id, position)`` invariant because
    Postgres treats ``NULL`` as distinct in a plain UNIQUE; one partial
    covers root-level rows (``parent_step_id IS NULL``) and the other
    covers nested rows. The :class:`SequenceStepWriter` catches the
    ``UniqueViolationError`` from either index as a race-loser backstop
    behind its in-process density pre-check.
    """

    async def test_partial_unique_indexes_present(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Both partials must be declared in the parity fixture."""
        async with asyncpg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'sequence_steps'"
            )
        names = {r["indexname"] for r in rows}
        assert "sequence_steps_uniq_root" in names, names
        assert "sequence_steps_uniq_nested" in names, names

    async def test_root_index_raises_unique_violation_on_collision(
        self,
        asyncpg_pool: asyncpg.Pool,
    ) -> None:
        """A direct INSERT bypassing the writer hits the partial index.

        We INSERT twice at the same root-level (sequence_id, position)
        without the writer's density pre-check; the second INSERT must
        raise :class:`asyncpg.exceptions.UniqueViolationError` and the
        ``constraint_name`` must match ``sequence_steps_uniq_root`` so
        the writer's race-loser branch fires.
        """
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(
                _sequence_payload(slug="uniq-root-seq"), created_by="a@b"
            )
            seq_id = await conn.fetchval(
                "SELECT id FROM action_sequences WHERE slug = $1", "uniq-root-seq"
            )
            await conn.execute(
                "INSERT INTO sequence_steps "
                "(sequence_id, parent_step_id, position, on_kind, on_id) "
                "VALUES ($1, NULL, 1, 'component'::block_kind, $2)",
                seq_id,
                uuid.uuid4(),
            )
            with pytest.raises(asyncpg.exceptions.UniqueViolationError) as exc:
                await conn.execute(
                    "INSERT INTO sequence_steps "
                    "(sequence_id, parent_step_id, position, on_kind, on_id) "
                    "VALUES ($1, NULL, 1, 'component'::block_kind, $2)",
                    seq_id,
                    uuid.uuid4(),
                )
        assert exc.value.constraint_name == "sequence_steps_uniq_root"

    async def test_nested_index_raises_unique_violation_on_collision(
        self,
        asyncpg_pool: asyncpg.Pool,
    ) -> None:
        """Nested duplicates hit ``sequence_steps_uniq_nested`` instead."""
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(
                _sequence_payload(slug="uniq-nest-seq"), created_by="a@b"
            )
            # Seed a root step the children can hang off.
            root = await SequenceStepWriter(conn).create(
                SequenceStepAdd(
                    sequence_slug="uniq-nest-seq",
                    position=1,
                    action_id=uuid.uuid4(),
                    on_kind="component",
                    on_id=uuid.uuid4(),
                )
            )
            seq_id = root["sequence_id"]
            parent_id = root["id"]
            await conn.execute(
                "INSERT INTO sequence_steps "
                "(sequence_id, parent_step_id, position, on_kind, on_id) "
                "VALUES ($1, $2, 1, 'component'::block_kind, $3)",
                seq_id,
                parent_id,
                uuid.uuid4(),
            )
            with pytest.raises(asyncpg.exceptions.UniqueViolationError) as exc:
                await conn.execute(
                    "INSERT INTO sequence_steps "
                    "(sequence_id, parent_step_id, position, on_kind, on_id) "
                    "VALUES ($1, $2, 1, 'component'::block_kind, $3)",
                    seq_id,
                    parent_id,
                    uuid.uuid4(),
                )
        assert exc.value.constraint_name == "sequence_steps_uniq_nested"

    async def test_writer_translates_unique_violation_to_position_taken(
        self,
        asyncpg_pool: asyncpg.Pool,
    ) -> None:
        """Race-loser path: a direct INSERT then a writer call collide.

        Bypass the writer's density check by inserting a row directly
        first (which counts toward MAX(position)), then call the writer
        on a colliding position. The writer's pre-flight check has to
        fire — but if it didn't, the partial-unique index would. The
        important shape is that the caller sees ``position_taken``,
        not a raw ``UniqueViolationError``, when either path catches.

        We verify the constraint-catch branch directly by patching the
        writer to skip its density check, then calling create — exactly
        the race-loser scenario.
        """
        async with asyncpg_pool.acquire() as conn:
            await SequencesWriter(conn).create(_sequence_payload(slug="race-seq"), created_by="a@b")
            seq_id = await conn.fetchval(
                "SELECT id FROM action_sequences WHERE slug = $1", "race-seq"
            )
            # Seed an existing row at (seq_id, NULL, 1).
            await conn.execute(
                "INSERT INTO sequence_steps "
                "(sequence_id, parent_step_id, position, on_kind, on_id) "
                "VALUES ($1, NULL, 1, 'component'::block_kind, $2)",
                seq_id,
                uuid.uuid4(),
            )

            # Skip the in-process density check; the DB constraint
            # is now the only line of defence — same shape a race
            # loser sees in production.
            writer = SequenceStepWriter(conn)

            async def _noop(**_kw: Any) -> None:
                return None

            writer._check_step_density = _noop  # type: ignore[assignment]
            with pytest.raises(WriterError) as exc:
                await writer.create(
                    SequenceStepAdd(
                        sequence_slug="race-seq",
                        position=1,
                        action_id=uuid.uuid4(),
                        on_kind="component",
                        on_id=uuid.uuid4(),
                    )
                )
        assert exc.value.code == "position_taken"
        assert exc.value.category == "client"
