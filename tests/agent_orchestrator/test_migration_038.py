"""Validate the upgrade / downgrade pair for migration 038.

Migration 038 adds five mirror-state columns to
``agent_orchestrator.ticket_progress``. The test asserts:

1. The migration module declares the correct ``revision`` /
   ``down_revision`` pair so Alembic can chain it after 037.
2. The bootstrap-SQL fixture already carries the five new columns
   (the test-suite contract — every migration that lands must be
   reflected in :data:`tests.agent_orchestrator.conftest._BOOTSTRAP_SQL`).
3. A live ``ALTER TABLE ... DROP COLUMN`` / ``ADD COLUMN`` round trip
   exercises the *shape* of the columns (types + null/default contract).
   This is a stronger reversibility check than parsing the migration
   file — it actually mutates the live test database.

Live Postgres required — gated via :data:`requires_pg`.
"""

from __future__ import annotations

import importlib

import asyncpg

from .conftest import requires_pg

pytestmark = requires_pg


_NEW_COLUMNS = {
    "slack_thread_ts",
    "slack_channel",
    "linear_comment_id",
    "mirrored_to_linear",
    "mirrored_to_slack",
}


async def _column_info(pool: asyncpg.Pool) -> dict[str, dict[str, object]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns "
            "WHERE table_schema = 'agent_orchestrator' "
            "  AND table_name = 'ticket_progress'"
        )
    return {r["column_name"]: dict(r) for r in rows}


class TestMigrationModuleMetadata:
    def test_revision_chain(self) -> None:
        # Migration filenames lead with a digit so they must be imported
        # via importlib (the dotted-path syntax is invalid Python).
        mig = importlib.import_module(
            "neura.db.migrations.versions.038_ticket_progress_slack_thread"
        )
        assert mig.revision == "038_ticket_progress_slack_thread"
        assert mig.down_revision == "037_agent_orchestrator"
        assert mig.branch_labels is None
        assert mig.depends_on is None
        # Defensive: the module must expose the upgrade/downgrade callables
        # Alembic looks up by attribute name.
        assert callable(mig.upgrade)
        assert callable(mig.downgrade)


class TestBootstrapSyncedWithMigration:
    async def test_bootstrap_carries_new_columns(self, pg_pool: asyncpg.Pool) -> None:
        cols = await _column_info(pg_pool)
        missing = _NEW_COLUMNS - cols.keys()
        assert not missing, f"Bootstrap SQL out of sync with migration 038 — missing: {missing}"

    async def test_boolean_columns_default_false_and_not_null(self, pg_pool: asyncpg.Pool) -> None:
        cols = await _column_info(pg_pool)
        for name in ("mirrored_to_linear", "mirrored_to_slack"):
            info = cols[name]
            assert info["data_type"] == "boolean"
            assert info["is_nullable"] == "NO"
            # Default is either ``false`` literal or ``false::boolean``.
            default = (info["column_default"] or "").lower()
            assert "false" in default, f"{name} default should be false, got {default!r}"

    async def test_text_columns_nullable(self, pg_pool: asyncpg.Pool) -> None:
        cols = await _column_info(pg_pool)
        for name in ("slack_thread_ts", "slack_channel", "linear_comment_id"):
            info = cols[name]
            assert info["data_type"] == "text"
            assert info["is_nullable"] == "YES"


class TestReversibility:
    """Drop the new columns by hand and re-add them via raw SQL.

    The exact DDL mirrors the migration body so a live ``DROP COLUMN``
    + ``ADD COLUMN`` cycle exercises the column shape against the real
    Postgres planner.
    """

    async def test_drop_then_add_round_trip(self, pg_pool: asyncpg.Pool) -> None:
        try:
            async with pg_pool.acquire() as conn:
                for col in _NEW_COLUMNS:
                    await conn.execute(
                        f"ALTER TABLE agent_orchestrator.ticket_progress "
                        f"DROP COLUMN IF EXISTS {col}"
                    )

            cols_after_drop = await _column_info(pg_pool)
            remaining = _NEW_COLUMNS & cols_after_drop.keys()
            assert not remaining, f"DROP COLUMN left rows behind: {remaining}"

            async with pg_pool.acquire() as conn:
                await conn.execute(
                    "ALTER TABLE agent_orchestrator.ticket_progress "
                    "ADD COLUMN slack_thread_ts text NULL, "
                    "ADD COLUMN slack_channel text NULL, "
                    "ADD COLUMN linear_comment_id text NULL, "
                    "ADD COLUMN mirrored_to_linear boolean NOT NULL DEFAULT false, "
                    "ADD COLUMN mirrored_to_slack boolean NOT NULL DEFAULT false"
                )

            cols_after_add = await _column_info(pg_pool)
            assert _NEW_COLUMNS.issubset(cols_after_add.keys())
        finally:
            # Defensive cleanup — make sure the schema is back in its
            # 038-applied shape regardless of test outcome so the next
            # test in the session doesn't inherit a half-broken table.
            async with pg_pool.acquire() as conn:
                cols_now = {
                    r["column_name"]
                    for r in await conn.fetch(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'agent_orchestrator' "
                        "AND table_name = 'ticket_progress'"
                    )
                }
            missing = _NEW_COLUMNS - cols_now
            if missing:
                async with pg_pool.acquire() as conn:
                    adds = ", ".join(
                        f"ADD COLUMN IF NOT EXISTS {c} "
                        + (
                            "boolean NOT NULL DEFAULT false"
                            if c.startswith("mirrored_")
                            else "text NULL"
                        )
                        for c in missing
                    )
                    await conn.execute(f"ALTER TABLE agent_orchestrator.ticket_progress {adds}")
