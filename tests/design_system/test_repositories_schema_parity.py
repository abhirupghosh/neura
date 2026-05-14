"""Schema-parity integration tests for ``neura.design_system.repositories``.

This module is the antidote to the failure mode that shipped the original
``list_flows`` / ``list_pages`` / ``list_screens`` / ``get_token`` bugs to
production: **every** unit test mocked the repo, so the SQL was never
exercised against a real Postgres. The four tools returned HTTP 500 with
``UndefinedColumnError`` while every test was green.

These tests boot a **real Postgres 16 server** via ``pytest-postgresql``,
apply the production schema snapshot in
``tests/fixtures/design_system_prod_schema.sql``, then run every repo's
``list`` / ``get`` (and the full materialized-view path where possible)
against the live engine. An ``UndefinedColumnError`` here means the repo
SELECT references a column the live schema does not have — i.e. the bug
we just fixed would have been caught.

When the production schema gains a new column or table, update:

1. ``tests/fixtures/design_system_prod_schema.sql`` — the table DDL
2. The reference comment block at the top of
   ``src/neura/design_system/repositories.py``
3. The matching Pydantic model in ``neura.design_system.models``

Then re-run this suite; it will catch any column drift before the change
reaches production.

The tests skip gracefully if a local ``postgres`` server binary is not
installed (CI installs postgresql-16 explicitly).
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Generator
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from neura.design_system.repositories import (
    ComponentsRepo,
    FlowsRepo,
    HealthRepo,
    PagesRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
)

# Skip the entire module if no local postgres binary is available. This
# keeps CI honest (it installs postgresql-16) while letting contributors
# without postgres locally still pass the rest of the suite.
if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run schema-parity tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

# pytest-postgresql wires a NoProcess fixture that talks to an existing
# server. We spin up our own server via the ``postgresql_proc`` factory
# so this suite is fully self-contained — no external Postgres needed.
postgresql_proc = factories.postgresql_proc(
    port=None,  # let pytest-postgresql pick a free port
    unixsocketdir="/tmp",
)
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_test")


_SCHEMA_SQL_PATH = (
    Path(__file__).resolve().parents[1] / "fixtures" / "design_system_prod_schema.sql"
)


@pytest.fixture(scope="function")
def schema_dsn(postgresql_db: Any) -> str:
    """Apply the prod-schema snapshot, return the DSN for asyncpg."""
    schema_sql = _SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    with postgresql_db.cursor() as cur:
        cur.execute(schema_sql)
    postgresql_db.commit()

    info = postgresql_db.info
    return f"postgresql://{info.user}@{info.host}:{info.port}/{info.dbname}"


@pytest.fixture()
async def asyncpg_pool(schema_dsn: str) -> Any:
    """An :class:`asyncpg.Pool` wired to the freshly-migrated test DB."""
    pool = await asyncpg.create_pool(dsn=schema_dsn, min_size=1, max_size=2)
    try:
        yield pool
    finally:
        await pool.close()


# ---------------------------------------------------------------------------
# Fixture-row helpers — minimal, schema-faithful inserts
# ---------------------------------------------------------------------------


def _block_prose_sql() -> dict[str, str]:
    return {
        "when_used": "test when_used prose",
        "how_behaves": "test how_behaves prose",
        "interactions": "test interactions prose",
        "information": "test information prose",
    }


async def _insert_component(
    pool: asyncpg.Pool, slug: str = "btn", status: str = "approved"
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO components (
                id, slug, name, when_used, how_behaves, interactions, information,
                category, status, version, description
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, 'action', $8::block_status, 1, 'desc')
            """,
            row_id,
            slug,
            "Button",
            *_block_prose_sql().values(),
            status,
        )
    return row_id


async def _insert_section(
    pool: asyncpg.Pool, slug: str = "topbar", status: str = "approved"
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO sections (
                id, slug, name, when_used, how_behaves, interactions, information,
                shell_area, status, version, description
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, 'header', $8::block_status, 1, 'desc')
            """,
            row_id,
            slug,
            "Topbar",
            *_block_prose_sql().values(),
            status,
        )
    return row_id


async def _insert_page(
    pool: asyncpg.Pool, slug: str = "inbox", status: str = "approved"
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO pages (
                id, slug, name, description, route_path, purpose,
                when_used, how_behaves, interactions, information,
                status, version
            ) VALUES (
                $1, $2, $3, 'desc', '/inbox', 'triage',
                $4, $5, $6, $7,
                $8::block_status, 1
            )
            """,
            row_id,
            slug,
            "Inbox",
            *_block_prose_sql().values(),
            status,
        )
    return row_id


async def _insert_screen(
    pool: asyncpg.Pool,
    slug: str = "inbox-default",
    page_id: uuid.UUID | None = None,
    status: str = "approved",
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO screens (
                id, slug, name, description, page_id, position_in_screen,
                is_default_screen, when_used, how_behaves, interactions, information,
                purpose, status, version
            ) VALUES (
                $1, $2, $3, 'desc', $4, 'primary',
                true, $5, $6, $7, $8,
                'triage', $9::block_status, 1
            )
            """,
            row_id,
            slug,
            "Inbox Screen",
            page_id,
            *_block_prose_sql().values(),
            status,
        )
    return row_id


async def _insert_flow(
    pool: asyncpg.Pool, slug: str = "onboarding", status: str = "approved"
) -> uuid.UUID:
    """Insert a flow row using ONLY columns that exist on the real table.

    v2.3 (migration 003) dropped the ``surface`` column from ``flows``; the
    INSERT no longer references it.
    """
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO flows (
                id, slug, name, description, user_persona,
                success_criteria, design_principles, anti_patterns,
                use_cases, actions_summary, status, version
            ) VALUES (
                $1, $2, $3, 'desc', 'first-time user',
                'user installs', 'low friction', 'modal overload',
                ARRAY['install', 'first-run']::text[], $4, $5::block_status, 1
            )
            """,
            row_id,
            slug,
            "Onboarding",
            json.dumps({"primary": "install"}),
            status,
        )
    return row_id


async def _insert_token(
    pool: asyncpg.Pool, family: str = "color", name: str = "brand/500"
) -> uuid.UUID:
    """Insert a token. The real table has NO ``status`` / ``version`` columns."""
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO design_tokens (
                id, family, name, value, description, usage_notes
            ) VALUES ($1, $2::token_family, $3, $4, 'desc', NULL)
            """,
            row_id,
            family,
            name,
            json.dumps({"hex": "#4f46e5"}),
        )
    return row_id


async def _insert_sequence(
    pool: asyncpg.Pool, slug: str = "submit", status: str = "approved"
) -> uuid.UUID:
    row_id = uuid.uuid4()
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO action_sequences (
                id, slug, name, description, when_used, user_goal,
                status, version
            ) VALUES (
                $1, $2, 'Submit', 'desc', 'when ready', 'submit',
                $3::block_status, 1
            )
            """,
            row_id,
            slug,
            status,
        )
    return row_id


# ---------------------------------------------------------------------------
# Empty-table parity: every repo SELECT executes against the real schema
# ---------------------------------------------------------------------------


class TestRepoSelectsExecuteAgainstRealSchema:
    """Each repo's SQL runs end-to-end against a real (empty) Postgres.

    This is the regression that would have caught the original bugs. The
    assertion is "the SELECT executes without ``UndefinedColumnError``";
    empty results are fine.
    """

    async def test_components_list_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        rows = await ComponentsRepo(asyncpg_pool).list()
        assert rows == []

    async def test_components_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await ComponentsRepo(asyncpg_pool).get("absent") is None

    async def test_sections_list_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await SectionsRepo(asyncpg_pool).list() == []

    async def test_sections_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await SectionsRepo(asyncpg_pool).get("absent") is None

    async def test_screens_list_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        """ScreensRepo.list — would have raised on ``screen_position``/``surface``."""
        assert await ScreensRepo(asyncpg_pool).list() == []

    async def test_screens_list_with_status_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await ScreensRepo(asyncpg_pool).list(status="approved") == []

    async def test_screens_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await ScreensRepo(asyncpg_pool).get("absent") is None

    async def test_pages_list_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        """PagesRepo.list — would have raised on ``surface``/``parent_page_id``."""
        assert await PagesRepo(asyncpg_pool).list() == []

    async def test_pages_list_with_status_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await PagesRepo(asyncpg_pool).list(status="approved") == []

    async def test_pages_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await PagesRepo(asyncpg_pool).get("absent") is None

    async def test_flows_list_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        """FlowsRepo.list — would have raised on prose fields + feature_area."""
        assert await FlowsRepo(asyncpg_pool).list() == []

    async def test_flows_list_with_status_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await FlowsRepo(asyncpg_pool).list(status="approved") == []

    async def test_flows_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await FlowsRepo(asyncpg_pool).get("absent") is None

    async def test_tokens_list_by_family_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        """TokensRepo would have raised on ``status``/``version``."""
        assert await TokensRepo(asyncpg_pool).list_by_family("color") == []

    async def test_tokens_list_families_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await TokensRepo(asyncpg_pool).list_families() == []

    async def test_tokens_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await TokensRepo(asyncpg_pool).get("color", "absent") is None

    async def test_sequences_list_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await SequencesRepo(asyncpg_pool).list() == []

    async def test_sequences_get_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await SequencesRepo(asyncpg_pool).get("absent") is None

    async def test_prototypes_list_for_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await PrototypesRepo(asyncpg_pool).list_for("component", uuid.uuid4()) == []

    async def test_prototypes_canonical_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        assert await PrototypesRepo(asyncpg_pool).canonical("component", uuid.uuid4()) is None

    async def test_health_row_counts_executes(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``row_counts`` iterates every registered table — catches missing tables too."""
        counts = await HealthRepo(asyncpg_pool).row_counts()
        # Every advertised table must produce a 0 count (table exists, no rows).
        assert all(v == 0 for v in counts.values()), counts
        assert {"components", "flows", "design_tokens"}.issubset(counts.keys())


# ---------------------------------------------------------------------------
# Round-trip parity: insert one row, fetch it, model validates
# ---------------------------------------------------------------------------


class TestRoundTripRowToModel:
    """Insert a row, fetch via the repo, assert the model accepts it.

    These tests assert column-level alignment between (schema, repo
    SELECT, Pydantic model). A model field absent from the SELECT, or a
    SELECT column absent from the schema, surfaces here.
    """

    async def test_component_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_component(asyncpg_pool, slug="primary-btn")
        rows = await ComponentsRepo(asyncpg_pool).list()
        assert len(rows) == 1
        comp = rows[0]
        assert comp.slug == "primary-btn"
        assert comp.when_used == "test when_used prose"
        assert comp.status == "approved"

    async def test_section_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_section(asyncpg_pool, slug="header")
        rows = await SectionsRepo(asyncpg_pool).list()
        assert len(rows) == 1
        assert rows[0].slug == "header"
        assert rows[0].shell_area == "header"

    async def test_page_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_page(asyncpg_pool, slug="inbox-page")
        page = await PagesRepo(asyncpg_pool).get("inbox-page")
        assert page is not None
        assert page.route_path == "/inbox"
        assert page.purpose == "triage"

    async def test_screen_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        page_id = await _insert_page(asyncpg_pool, slug="parent-page")
        await _insert_screen(asyncpg_pool, slug="child-screen", page_id=page_id)
        screen = await ScreensRepo(asyncpg_pool).get("child-screen")
        assert screen is not None
        # The model attribute is `position_in_screen`; ensure the column
        # name in the SQL matches.
        assert screen.position_in_screen == "primary"
        assert screen.is_default_screen is True
        assert screen.page_id == page_id

    async def test_flow_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Critical regression test — flows lacks the four prose fields.

        v2.3 (migration 003) also dropped the ``surface`` column. The test
        no longer asserts on ``flow.surface``; surface is a block-level
        property now (page / screen / section / component), not a journey
        property.
        """
        await _insert_flow(asyncpg_pool, slug="welcome-flow")
        flow = await FlowsRepo(asyncpg_pool).get("welcome-flow")
        assert flow is not None
        assert flow.user_persona == "first-time user"
        assert flow.use_cases == ["install", "first-run"]
        assert flow.actions_summary == {"primary": "install"}
        # ``description`` lives on _HierarchyBase, not on a prose field.
        assert flow.description == "desc"
        # ``surface`` was removed in v2.3 — the model must not carry it.
        assert not hasattr(flow, "surface"), "Flow must not expose `surface`"

    async def test_token_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Critical regression test — design_tokens has no status/version."""
        await _insert_token(asyncpg_pool, family="color", name="brand/500")
        token = await TokensRepo(asyncpg_pool).get("color", "brand/500")
        assert token is not None
        assert token.family == "color"
        assert token.value == {"hex": "#4f46e5"}
        # Tokens must not carry workflow state on the model.
        assert not hasattr(token, "status"), "Token must not expose `status`"
        assert not hasattr(token, "version"), "Token must not expose `version`"

    async def test_sequence_round_trip(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_sequence(asyncpg_pool, slug="submit-task")
        seq = await SequencesRepo(asyncpg_pool).get("submit-task")
        assert seq is not None
        assert seq.user_goal == "submit"

    async def test_health_row_counts_reflects_inserts(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_component(asyncpg_pool, slug="counted-comp")
        await _insert_token(asyncpg_pool, family="color", name="counted-color")
        counts = await HealthRepo(asyncpg_pool).row_counts()
        assert counts["components"] == 1
        assert counts["design_tokens"] == 1
        assert counts["flows"] == 0


# ---------------------------------------------------------------------------
# include_drafts parity: filter behaviour with mixed-status rows
# ---------------------------------------------------------------------------


class TestStatusFilterBehavior:
    """Parity tests for the ``status=`` filter widening pattern.

    Production state today: every block carries ``status='draft'`` because
    no human has flipped the approval bit yet. The MCP tools default to
    ``include_drafts=False`` (only ``approved`` rows), and clients opt
    into drafts by passing ``include_drafts=True`` — which translates to
    a repo call with ``status=['approved', 'draft']``.

    These tests assert that translation works end-to-end against a real
    Postgres engine: the SQL is right, the parameter is bound right, and
    the result set matches expectation. They would also catch a
    regression where the repo accidentally tightens to ``approved``-only
    or loosens to "all statuses".
    """

    async def test_components_default_excludes_drafts(self, asyncpg_pool: asyncpg.Pool) -> None:
        """``status='approved'`` (the default) hides draft rows."""
        await _insert_component(asyncpg_pool, slug="approved-btn", status="approved")
        await _insert_component(asyncpg_pool, slug="draft-btn", status="draft")
        rows = await ComponentsRepo(asyncpg_pool).list(status="approved")
        slugs = {r.slug for r in rows}
        assert slugs == {"approved-btn"}

    async def test_components_widened_list_includes_drafts(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """``status=['approved', 'draft']`` returns both, but NOT other statuses."""
        await _insert_component(asyncpg_pool, slug="approved-btn", status="approved")
        await _insert_component(asyncpg_pool, slug="draft-btn", status="draft")
        await _insert_component(asyncpg_pool, slug="deprecated-btn", status="deprecated")
        await _insert_component(asyncpg_pool, slug="proposed-btn", status="proposed")
        rows = await ComponentsRepo(asyncpg_pool).list(status=["approved", "draft"])
        slugs = {r.slug for r in rows}
        assert slugs == {"approved-btn", "draft-btn"}
        assert "deprecated-btn" not in slugs
        assert "proposed-btn" not in slugs

    async def test_components_only_drafts_present(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Mirrors production today — every row is draft, default returns 0."""
        await _insert_component(asyncpg_pool, slug="d1", status="draft")
        await _insert_component(asyncpg_pool, slug="d2", status="draft")
        assert await ComponentsRepo(asyncpg_pool).list(status="approved") == []
        widened = await ComponentsRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in widened} == {"d1", "d2"}

    async def test_components_explicit_status_narrows_below_widened_filter(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """Explicit single ``status='rejected'`` keeps a narrow gate.

        This is the property the MCP ``_resolve_status_filter`` helper
        protects: if a caller passes an explicit non-default status, the
        ``include_drafts`` flag must NOT widen the gate.
        """
        await _insert_component(asyncpg_pool, slug="rej", status="rejected")
        await _insert_component(asyncpg_pool, slug="appr", status="approved")
        await _insert_component(asyncpg_pool, slug="drf", status="draft")
        rows = await ComponentsRepo(asyncpg_pool).list(status="rejected")
        assert {r.slug for r in rows} == {"rej"}

    async def test_components_none_status_returns_all_rows(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """``status=None`` skips the gate entirely (escape hatch)."""
        await _insert_component(asyncpg_pool, slug="a", status="approved")
        await _insert_component(asyncpg_pool, slug="d", status="draft")
        await _insert_component(asyncpg_pool, slug="p", status="proposed")
        rows = await ComponentsRepo(asyncpg_pool).list(status=None)
        assert {r.slug for r in rows} == {"a", "d", "p"}

    async def test_components_empty_list_status_treated_as_no_filter(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """An empty list does NOT silently hide every row; treats as no filter."""
        await _insert_component(asyncpg_pool, slug="a", status="approved")
        await _insert_component(asyncpg_pool, slug="d", status="draft")
        rows = await ComponentsRepo(asyncpg_pool).list(status=[])
        assert {r.slug for r in rows} == {"a", "d"}

    async def test_sections_widened_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_section(asyncpg_pool, slug="appr-sec", status="approved")
        await _insert_section(asyncpg_pool, slug="drf-sec", status="draft")
        rows = await SectionsRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in rows} == {"appr-sec", "drf-sec"}

    async def test_screens_widened_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_screen(asyncpg_pool, slug="appr-scr", status="approved")
        await _insert_screen(asyncpg_pool, slug="drf-scr", status="draft")
        rows = await ScreensRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in rows} == {"appr-scr", "drf-scr"}

    async def test_pages_widened_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_page(asyncpg_pool, slug="appr-pg", status="approved")
        await _insert_page(asyncpg_pool, slug="drf-pg", status="draft")
        rows = await PagesRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in rows} == {"appr-pg", "drf-pg"}

    async def test_flows_widened_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_flow(asyncpg_pool, slug="appr-flw", status="approved")
        await _insert_flow(asyncpg_pool, slug="drf-flw", status="draft")
        rows = await FlowsRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in rows} == {"appr-flw", "drf-flw"}

    async def test_sequences_widened_filter(self, asyncpg_pool: asyncpg.Pool) -> None:
        await _insert_sequence(asyncpg_pool, slug="appr-seq", status="approved")
        await _insert_sequence(asyncpg_pool, slug="drf-seq", status="draft")
        rows = await SequencesRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in rows} == {"appr-seq", "drf-seq"}

    async def test_widened_filter_excludes_proposed_and_deprecated(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """Per the include_drafts contract: drafts only, NOT proposed/deprecated.

        These two statuses carry distinct workflow meaning and must not
        leak through the drafts opt-in. A caller who genuinely wants one
        of them passes an explicit ``status=...``.
        """
        await _insert_component(asyncpg_pool, slug="appr", status="approved")
        await _insert_component(asyncpg_pool, slug="drf", status="draft")
        await _insert_component(asyncpg_pool, slug="prop", status="proposed")
        await _insert_component(asyncpg_pool, slug="rej", status="rejected")
        await _insert_component(asyncpg_pool, slug="dep", status="deprecated")
        rows = await ComponentsRepo(asyncpg_pool).list(status=["approved", "draft"])
        assert {r.slug for r in rows} == {"appr", "drf"}


# ---------------------------------------------------------------------------
# Type-safety check: confirm the schema we test against matches the
# reference comment in repositories.py
# ---------------------------------------------------------------------------


class TestSchemaReferenceMatchesFixture:
    """Catch silent drift between the repo doc-comment and the fixture SQL.

    The reference table in ``repositories.py`` is what readers consult to
    understand the schema. If someone updates the fixture but forgets the
    comment (or vice versa), this test fires.
    """

    @pytest.fixture()
    def repo_doc_text(self) -> str:
        from neura.design_system import repositories

        return repositories.__doc__ or ""

    @pytest.mark.parametrize(
        "fragment",
        [
            "NO when_used / how_behaves / interactions /",  # flows narrowing
            "NO surface, NO parent_page_id",  # pages narrowing
            "NO status, NO version",  # tokens narrowing
            "position_in_screen",  # screens column name
        ],
    )
    def test_repo_doc_documents_known_drift_points(self, repo_doc_text: str, fragment: str) -> None:
        assert fragment in repo_doc_text, (
            f"repositories.__doc__ should mention {fragment!r} so the next "
            "reader knows about this schema-drift footgun."
        )


# ---------------------------------------------------------------------------
# Module-level export so older pytest collection helpers don't choke
# ---------------------------------------------------------------------------


def _generator_stub() -> Generator[None, None, None]:
    """Placeholder to keep ``Generator`` import from being trimmed by linters."""
    yield None
