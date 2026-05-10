"""Shared dialect-aware helpers for Alembic migrations (Phase 0a Postgres cutover).

The migration set must apply cleanly against MySQL (legacy default) and Postgres
(cutover target) in the same revision history. These helpers encapsulate the
dialect-specific differences so migration files stay readable.

Patterns covered:

- ``updated_at_default()`` — server default for ``updated_at`` columns.
  MySQL gets ``CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP``; Postgres gets a
  plain ``CURRENT_TIMESTAMP`` because Postgres has no equivalent column-level
  ``ON UPDATE`` clause. Auto-refresh on UPDATE is implemented via the trigger
  installed by :func:`install_updated_at_trigger`.
- ``install_updated_at_trigger(table)`` / ``drop_updated_at_trigger(table)`` —
  Postgres-only no-ops on MySQL. Installs a per-table BEFORE UPDATE trigger
  that calls a shared ``neura_set_updated_at`` plpgsql function.
- ``boolean_default(value)`` — emits ``sa.text("0"|"1")`` on MySQL or
  ``sa.text("false"|"true")`` on Postgres so ``server_default`` for
  ``sa.Boolean`` columns works under both dialects.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


def is_postgres() -> bool:
    """Return True when the active Alembic bind is Postgres."""
    return op.get_bind().dialect.name == "postgresql"


def is_mysql() -> bool:
    """Return True when the active Alembic bind is MySQL."""
    return op.get_bind().dialect.name == "mysql"


def updated_at_default() -> sa.sql.elements.TextClause:
    """Server default for ``updated_at`` columns (dialect-aware).

    MySQL: ``CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP`` — column refreshes
    on every UPDATE automatically.
    Postgres: ``CURRENT_TIMESTAMP`` — initial insert default only; pair with
    :func:`install_updated_at_trigger` to refresh on UPDATE.
    """
    if is_postgres():
        return sa.text("CURRENT_TIMESTAMP")
    return sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")


def install_updated_at_trigger(table: str) -> None:
    """On Postgres, install a BEFORE UPDATE trigger on *table* to refresh ``updated_at``.

    No-op on MySQL (column-level ``ON UPDATE CURRENT_TIMESTAMP`` already
    handles it). The trigger function ``neura_set_updated_at`` is created
    lazily and idempotently — safe to call from multiple migrations.
    """
    if not is_postgres():
        return
    op.execute(
        """
        CREATE OR REPLACE FUNCTION neura_set_updated_at() RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = CURRENT_TIMESTAMP;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_updated_at ON {table};")
    op.execute(
        f"""
        CREATE TRIGGER trg_{table}_updated_at
        BEFORE UPDATE ON {table}
        FOR EACH ROW EXECUTE FUNCTION neura_set_updated_at();
        """
    )


def drop_updated_at_trigger(table: str) -> None:
    """On Postgres, drop the BEFORE UPDATE trigger installed for *table*. No-op on MySQL."""
    if not is_postgres():
        return
    op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_updated_at ON {table};")


def boolean_default(value: bool) -> sa.sql.elements.TextClause:
    """Server default for ``sa.Boolean`` columns (dialect-aware).

    MySQL stores Boolean as TINYINT(1) and accepts ``0``/``1`` literals.
    Postgres has a real boolean type and requires ``true``/``false``.
    """
    if is_postgres():
        return sa.text("true" if value else "false")
    return sa.text("1" if value else "0")
