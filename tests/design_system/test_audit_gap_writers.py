"""Live-DB writer tests for the four audit-gap MCP tools.

Covers the four writers added in NEURA-558/559/560/561:

* :class:`UpdateTokenWriter` — natural-key (family, name) token patch.
* :class:`SubmitForReviewWriter` — draft → proposed lifecycle move.
* :class:`PrototypeWriter.promote_to_canonical` — flip the canonical
  prototype for a block. The writer itself ships in PR #138; the new
  tool layer just wraps it, so the test verifies the wrapper's
  behaviour from a clean pool.
* :class:`SeedBlockGraphWriter` — bulk-seed a block tree in one tx with
  natural-key idempotency and a ``seed_runs`` short-circuit.

The fixture rebuilds a pristine schema for every test (the
``pytest-postgresql`` factory drops + recreates the DB between cases)
so seeding helpers can stamp arbitrary slugs without colliding with the
previous test's rows.
"""

from __future__ import annotations

import json as _json
import shutil
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest

from neura.design_system.inputs import (
    ComponentCreateInput,
    PromotePrototypeToCanonical,
    SeedBlockGraph,
    SectionCreateInput,
    SubmitForReview,
    TokenUpdate,
)
from neura.design_system.writers import (
    ComponentWriter,
    PrototypeWriter,
    SectionWriter,
    SeedBlockGraphWriter,
    SubmitForReviewWriter,
    UpdateTokenWriter,
    WriterError,
)

if shutil.which("postgres") is None:
    pytest.skip(
        "postgres binary not on PATH — install postgresql-16 to run "
        "audit-gap writer tests",
        allow_module_level=True,
    )

from pytest_postgresql import factories  # noqa: E402

postgresql_proc = factories.postgresql_proc(port=None, unixsocketdir="/tmp")
postgresql_db = factories.postgresql("postgresql_proc", dbname="ds_audit_gap_test")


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
    """Pool with the same JSONB codec configuration the prod pool uses."""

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


# ===========================================================================
# update_token (NEURA-558)
# ===========================================================================


class TestUpdateTokenWriter:
    async def test_patch_value_persists(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Create → patch value → reload → assert the new value is on the row."""
        async with asyncpg_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO design_tokens (family, name, value, description)
                VALUES ('color'::token_family, 'primary-500', $1::jsonb, 'old')
                """,
                _json.dumps({"hex": "#000"}),
            )
            writer = UpdateTokenWriter(conn)
            row = await writer.update(
                TokenUpdate(
                    family="color",
                    name="primary-500",
                    patch={"value": {"hex": "#fff"}, "description": "new"},
                ),
                updated_by="abhirup@abhirupghosh.com",
            )
            assert row["description"] == "new"
            # The codec normalises jsonb on the way back.
            val = row["value"]
            if isinstance(val, str):
                val = _json.loads(val)
            assert val == {"hex": "#fff"}

    async def test_empty_patch_raises_empty_patch(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO design_tokens (family, name, value)
                VALUES ('color'::token_family, 'primary-500', $1::jsonb)
                """,
                _json.dumps({"hex": "#000"}),
            )
            with pytest.raises(WriterError) as exc_info:
                await UpdateTokenWriter(conn).update(
                    TokenUpdate(family="color", name="primary-500", patch={}),
                    updated_by="x@y",
                )
            assert exc_info.value.code == "empty_patch"

    async def test_unknown_token_raises_not_found(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await UpdateTokenWriter(conn).update(
                    TokenUpdate(
                        family="color",
                        name="nonexistent",
                        patch={"description": "x"},
                    ),
                    updated_by="x@y",
                )
            assert exc_info.value.code == "not_found"


# ===========================================================================
# submit_for_review (NEURA-559)
# ===========================================================================


class TestSubmitForReviewWriter:
    async def test_draft_to_proposed(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            row = await SubmitForReviewWriter(conn).submit(
                SubmitForReview(target_kind="component", slug="btn"),
                updated_by="a@b",
            )
            assert row["status"] == "proposed"

    async def test_re_submit_is_invalid_state(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            await SubmitForReviewWriter(conn).submit(
                SubmitForReview(target_kind="component", slug="btn"),
                updated_by="a@b",
            )
            with pytest.raises(WriterError) as exc_info:
                await SubmitForReviewWriter(conn).submit(
                    SubmitForReview(target_kind="component", slug="btn"),
                    updated_by="a@b",
                )
            assert exc_info.value.code == "invalid_state"
            assert "proposed" in exc_info.value.message

    async def test_approved_cannot_be_submitted(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="btn", name="Btn", **_PROSE),
                created_by="a@b",
            )
            # Manually flip to approved as a human UI would.
            await conn.execute(
                "UPDATE components SET status='approved'::block_status WHERE slug=$1",
                "btn",
            )
            with pytest.raises(WriterError) as exc_info:
                await SubmitForReviewWriter(conn).submit(
                    SubmitForReview(target_kind="component", slug="btn"),
                    updated_by="a@b",
                )
            assert exc_info.value.code == "invalid_state"
            assert "approved" in exc_info.value.message

    async def test_unknown_slug_raises_not_found(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await SubmitForReviewWriter(conn).submit(
                    SubmitForReview(target_kind="component", slug="ghost"),
                    updated_by="a@b",
                )
            assert exc_info.value.code == "not_found"


# ===========================================================================
# promote_prototype_to_canonical (NEURA-560)
# ===========================================================================


class TestPromotePrototypeToCanonical:
    async def test_three_variant_promotion_round_trip(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        """Three variants → promote v1 → v0 → v1; verify canonical flips."""
        async with asyncpg_pool.acquire() as conn:
            # Seed a component to anchor the prototype variants.
            row = await ComponentWriter(conn).create(
                ComponentCreateInput(slug="card", name="Card", **_PROSE),
                created_by="a@b",
            )
            target_id = row["id"]
            run_id = uuid.uuid4()
            await conn.execute(
                """
                INSERT INTO prototype_runs (id, target_kind, target_id, model, count)
                VALUES ($1, 'component'::block_kind, $2, 'gpt-image-1', 3)
                """,
                run_id,
                target_id,
            )
            variants: list[Any] = []
            for idx in range(3):
                variant_row = await PrototypeWriter(conn).insert(
                    target_kind="component",
                    target_id=target_id,
                    source="rendered",
                    image_url=f"https://example.com/v{idx}.png",
                    thumbnail_url=None,
                    prompt="card prototype",
                    model="other",
                    run_id=run_id,
                    variant_index=idx,
                    created_by="a@b",
                )
                variants.append(variant_row)
            v0_id, v1_id, v2_id = (v["id"] for v in variants)

            # Promote v1.
            async with conn.transaction():
                await PrototypeWriter(conn).promote_to_canonical(v1_id, "a@b")
            assert (await _is_live(conn, v0_id)) is False
            assert (await _is_live(conn, v1_id)) is True
            assert (await _is_live(conn, v2_id)) is False

            # Promote v0.
            async with conn.transaction():
                await PrototypeWriter(conn).promote_to_canonical(v0_id, "a@b")
            assert (await _is_live(conn, v0_id)) is True
            assert (await _is_live(conn, v1_id)) is False
            assert (await _is_live(conn, v2_id)) is False

            # Promote v1 again.
            async with conn.transaction():
                await PrototypeWriter(conn).promote_to_canonical(v1_id, "a@b")
            assert (await _is_live(conn, v0_id)) is False
            assert (await _is_live(conn, v1_id)) is True

            # Idempotent re-promotion of the canonical row is a no-op.
            async with conn.transaction():
                await PrototypeWriter(conn).promote_to_canonical(v1_id, "a@b")
            assert (await _is_live(conn, v1_id)) is True

    async def test_unknown_prototype_id_raises_not_found(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                async with conn.transaction():
                    await PrototypeWriter(conn).promote_to_canonical(
                        uuid.uuid4(), "a@b"
                    )
            assert exc_info.value.code == "not_found"


async def _is_live(conn: asyncpg.Connection, prototype_id: uuid.UUID) -> bool:
    row = await conn.fetchrow(
        "SELECT is_live_rendition FROM prototypes WHERE id = $1", prototype_id
    )
    return bool(row["is_live_rendition"])


# ===========================================================================
# seed_block_graph (NEURA-561)
# ===========================================================================


def _seed_tree_v1() -> SeedBlockGraph:
    """A small valid tree: 1 component, 1 section using it, 1 screen."""
    return SeedBlockGraph(
        components=[
            {
                "slug": "stat-card",
                "name": "Stat Card",
                "when_used": "show one metric",
                "how_behaves": "static; tooltip on hover",
                "interactions": "no keyboard events",
                "information": "displays a number + label",
            }
        ],
        sections=[
            {
                "slug": "metrics",
                "name": "Metrics",
                "when_used": "top-of-dashboard summary band",
                "how_behaves": "static row",
                "interactions": "none",
                "information": "multiple stat cards",
                "components": [{"slug": "stat-card", "slot_name": "main"}],
            }
        ],
        screens=[
            {
                "slug": "dashboard",
                "name": "Dashboard",
                "when_used": "primary landing screen",
                "how_behaves": "scrolls",
                "interactions": "click cards to drill in",
                "information": "metrics + recent items",
                "sections": [{"slug": "metrics", "slot_name": "header"}],
            }
        ],
    )


class TestSeedBlockGraphWriter:
    async def test_empty_graph(self, asyncpg_pool: asyncpg.Pool) -> None:
        async with asyncpg_pool.acquire() as conn:
            result = await SeedBlockGraphWriter(conn).seed(
                SeedBlockGraph(), seeded_by="a@b"
            )
            assert result["components"]["added"] == []
            assert result["components"]["updated"] == []

    async def test_fresh_seed_inserts(self, asyncpg_pool: asyncpg.Pool) -> None:
        tree = _seed_tree_v1()
        async with asyncpg_pool.acquire() as conn:
            result = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert len(result["components"]["added"]) == 1
            assert len(result["sections"]["added"]) == 1
            assert len(result["screens"]["added"]) == 1
            assert len(result["section_components"]["added"]) == 1
            assert len(result["screen_sections"]["added"]) == 1
            assert result["dry_run"] is False
            # Verify rows actually landed.
            comp = await conn.fetchrow(
                "SELECT slug, status FROM components WHERE slug = 'stat-card'"
            )
            assert comp["status"] == "draft"

    async def test_re_seed_is_unchanged(self, asyncpg_pool: asyncpg.Pool) -> None:
        tree = _seed_tree_v1()
        async with asyncpg_pool.acquire() as conn:
            await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            result = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert result["components"]["added"] == []
            assert result["components"]["updated"] == []
            assert len(result["components"]["unchanged"]) == 1
            assert len(result["sections"]["unchanged"]) == 1
            assert len(result["screens"]["unchanged"]) == 1

    async def test_tweak_marks_updated(self, asyncpg_pool: asyncpg.Pool) -> None:
        tree_v1 = _seed_tree_v1()
        tree_v2 = _seed_tree_v1()
        # Change one prose field on the component.
        tree_v2.components[0].when_used = "updated when_used prose 20+ chars long"
        async with asyncpg_pool.acquire() as conn:
            await SeedBlockGraphWriter(conn).seed(tree_v1, seeded_by="a@b")
            result = await SeedBlockGraphWriter(conn).seed(tree_v2, seeded_by="a@b")
            assert len(result["components"]["updated"]) == 1
            assert result["components"]["updated"][0]["slug"] == "stat-card"

    async def test_dry_run_writes_nothing(self, asyncpg_pool: asyncpg.Pool) -> None:
        tree = _seed_tree_v1()
        tree.dry_run = True
        async with asyncpg_pool.acquire() as conn:
            result = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            # The plan still shows what *would* land.
            assert len(result["components"]["added"]) == 1
            assert result["dry_run"] is True
            # But the DB is empty.
            count = await conn.fetchval("SELECT COUNT(*) FROM components")
            assert count == 0
            count = await conn.fetchval("SELECT COUNT(*) FROM sections")
            assert count == 0

    async def test_idempotency_key_short_circuit(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        tree = _seed_tree_v1()
        tree.idempotency_key = "test-key-12345"
        async with asyncpg_pool.acquire() as conn:
            first = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert len(first["components"]["added"]) == 1
            # Second call with the same key short-circuits without writes.
            second = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert second.get("short_circuited") is True

    async def test_unknown_component_in_section_raises_fk(
        self, asyncpg_pool: asyncpg.Pool
    ) -> None:
        tree = SeedBlockGraph(
            sections=[
                {
                    "slug": "metrics",
                    "name": "Metrics",
                    "when_used": "top of dashboard 20 chars long",
                    "how_behaves": "static",
                    "interactions": "none",
                    "information": "multiple stat cards",
                    "components": [{"slug": "ghost-component"}],
                }
            ],
        )
        async with asyncpg_pool.acquire() as conn:
            with pytest.raises(WriterError) as exc_info:
                await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert exc_info.value.code == "foreign_key_not_found"
            assert "ghost-component" in exc_info.value.message

    async def test_seed_tokens(self, asyncpg_pool: asyncpg.Pool) -> None:
        tree = SeedBlockGraph(
            tokens=[
                {
                    "family": "color",
                    "name": "brand-500",
                    "value": {"hex": "#abc"},
                    "description": "brand primary",
                }
            ]
        )
        async with asyncpg_pool.acquire() as conn:
            result = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert len(result["tokens"]["added"]) == 1
            # Re-seed with a value tweak → updated.
            tree.tokens[0].value = {"hex": "#fff"}
            result = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert len(result["tokens"]["updated"]) == 1

    async def test_match_existing_block(self, asyncpg_pool: asyncpg.Pool) -> None:
        """Pre-existing component matched by slug → UPDATE not duplicate."""
        async with asyncpg_pool.acquire() as conn:
            await ComponentWriter(conn).create(
                ComponentCreateInput(slug="existing", name="Existing", **_PROSE),
                created_by="a@b",
            )
            await SectionWriter(conn).create(
                SectionCreateInput(slug="metrics", name="Metrics", **_PROSE),
                created_by="a@b",
            )
            tree = SeedBlockGraph(
                components=[
                    {
                        "slug": "existing",
                        "description": "new description from seed",
                    }
                ],
                sections=[
                    {
                        "slug": "metrics",
                        "components": [{"slug": "existing"}],
                    }
                ],
            )
            result = await SeedBlockGraphWriter(conn).seed(tree, seeded_by="a@b")
            assert len(result["components"]["updated"]) == 1
            # Section had no patch → unchanged.
            assert len(result["sections"]["unchanged"]) == 1
            assert len(result["section_components"]["added"]) == 1
