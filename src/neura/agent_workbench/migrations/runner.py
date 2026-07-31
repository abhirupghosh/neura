"""Tiny forward-only migration applier for the agent_workbench schema.

Picks up every ``*.sql`` file next to this module, sorts them
alphanumerically (which is also the chronological order given the
``NNN_description.sql`` convention), and applies each one inside its own
transaction. Applied versions are recorded in
``agent_workbench.schema_migrations`` so re-runs are idempotent.

We deliberately do not depend on Alembic here. The MySQL side already
owns the Alembic toolchain for its own schema; introducing Alembic for a
three-table greenfield Postgres schema buys nothing but a config file.

Usage
-----

Programmatic::

    from neura.agent_workbench.pool import get_pool
    from neura.agent_workbench.migrations.runner import apply_pending
    applied = await apply_pending(await get_pool())

CLI::

    python -m neura.agent_workbench.migrations.runner

The CLI form reads ``AGENT_WORKBENCH_DATABASE_URL`` from the env (with
``DATABASE_URL`` as a fallback) and prints the list of
versions that were applied.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import asyncpg
import structlog

logger = structlog.get_logger(__name__)

_MIGRATIONS_DIR = Path(__file__).resolve().parent
_BOOTSTRAP_SQL = """
CREATE SCHEMA IF NOT EXISTS agent_workbench;
CREATE TABLE IF NOT EXISTS agent_workbench.schema_migrations (
    version    TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def _discover_files() -> list[Path]:
    """Return every ``*.sql`` file next to this module, sorted by name."""
    return sorted(p for p in _MIGRATIONS_DIR.glob("*.sql") if p.is_file())


def _version_from(path: Path) -> str:
    """The DB-side version key is the filename without ``.sql``."""
    return path.stem


async def apply_pending(pool: asyncpg.Pool) -> list[str]:
    """Apply every migration not yet recorded; return the versions applied.

    Each file is executed inside its own transaction so a failure in one
    migration does not poison the earlier ones. The ``schema_migrations``
    insert is part of the same transaction, so a partial apply rolls
    back cleanly and re-runs from a known state.
    """
    async with pool.acquire() as conn:
        # Bootstrap: ensure the bookkeeping table exists before we read it.
        await conn.execute(_BOOTSTRAP_SQL)
        applied_rows = await conn.fetch("SELECT version FROM agent_workbench.schema_migrations")
        already_applied = {r["version"] for r in applied_rows}

        applied: list[str] = []
        for path in _discover_files():
            version = _version_from(path)
            if version in already_applied:
                continue
            sql = path.read_text(encoding="utf-8")
            logger.info("[agent_workbench.migrations] applying", version=version)
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    "INSERT INTO agent_workbench.schema_migrations(version) VALUES ($1)",
                    version,
                )
            applied.append(version)
        return applied


async def _cli_main() -> None:
    """CLI entrypoint — reads DSN from env, applies, prints results."""
    from neura.agent_workbench.config import _coerce_to_asyncpg

    dsn = os.environ.get("AGENT_WORKBENCH_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    if not dsn:
        raise SystemExit(
            "AGENT_WORKBENCH_DATABASE_URL (or DATABASE_URL) "
            "is not set. Run via `infisical run -- python -m ...` or export "
            "the DSN before invoking the runner."
        )
    dsn = _coerce_to_asyncpg(dsn)
    # Use a one-shot pool here so the CLI doesn't depend on the module's
    # cached global pool — the runner is sometimes invoked from contexts
    # (CI, ad-hoc operator shells) where the app pool was never primed.
    pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=2)
    try:
        applied = await apply_pending(pool)
    finally:
        await pool.close()

    if applied:
        print("Applied agent_workbench migrations:")
        for version in applied:
            print(f"  - {version}")
    else:
        print("agent_workbench: already up to date.")


if __name__ == "__main__":
    asyncio.run(_cli_main())
