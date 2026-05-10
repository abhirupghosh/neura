"""Dialect-portable SQL helpers used by the repository layer.

Phase 0a Postgres cutover: existing repos are written against MySQL syntax
(``%s`` placeholders, ``ON DUPLICATE KEY UPDATE``, ``LAST_INSERT_ID()``,
backtick-quoted identifiers). Repos call into the helpers here to emit the
correct fragment for the active :class:`~neura.db.connection.DatabasePool`
dialect, so a single repo method works against both engines during the
cutover window.

Design notes
- Placeholders. asyncpg expects ``$1, $2, ...``; aiomysql expects ``%s``.
  :func:`placeholders` builds a comma-separated run of N placeholders for a
  given dialect, and :func:`placeholder` builds a single one (``$n`` needs
  the position; ``%s`` does not).
- Identifier quoting. MySQL uses backticks; Postgres uses double quotes.
  :func:`quote_ident` returns a column/table identifier wrapped in the
  dialect's quote chars. Used for reserved words like ``key`` and ``order``.
- Upserts. MySQL's ``INSERT … ON DUPLICATE KEY UPDATE col = VALUES(col)``
  has no direct Postgres equivalent: Postgres needs an explicit conflict
  target and the ``EXCLUDED`` pseudo-table. :func:`upsert_sql` accepts the
  conflict columns explicitly and emits the right syntax for each dialect.

These helpers are intentionally narrow — they cover the SQL fragments that
actually appear in the repository layer today, not a full SQL builder. New
patterns get added here when a repo needs them.
"""

from __future__ import annotations

from collections.abc import Iterable

_VALID_DIALECTS: frozenset[str] = frozenset({"mysql", "postgres"})


def _check(dialect: str) -> None:
    if dialect not in _VALID_DIALECTS:
        raise ValueError(f"dialect must be one of {sorted(_VALID_DIALECTS)}, got {dialect!r}")


def placeholder(position: int, dialect: str) -> str:
    """Single placeholder. ``%s`` for MySQL; ``$1, $2, …`` for Postgres."""
    _check(dialect)
    if dialect == "postgres":
        if position < 1:
            raise ValueError(f"Postgres placeholder position must be >= 1, got {position}")
        return f"${position}"
    return "%s"


def placeholders(count: int, dialect: str, *, start: int = 1) -> str:
    """Comma-separated run of *count* placeholders for the given dialect.

    Example::

        placeholders(3, "mysql")           -> "%s, %s, %s"
        placeholders(3, "postgres")        -> "$1, $2, $3"
        placeholders(2, "postgres", start=4) -> "$4, $5"
    """
    _check(dialect)
    if count < 0:
        raise ValueError(f"placeholders count must be >= 0, got {count}")
    if count == 0:
        return ""
    if dialect == "postgres":
        return ", ".join(f"${i}" for i in range(start, start + count))
    return ", ".join(["%s"] * count)


def quote_ident(name: str, dialect: str) -> str:
    """Quote a SQL identifier for the given dialect.

    MySQL uses backticks; Postgres uses double quotes. The quote char is
    doubled inside the identifier to escape it (per SQL standard).
    """
    _check(dialect)
    if dialect == "postgres":
        return '"' + name.replace('"', '""') + '"'
    return "`" + name.replace("`", "``") + "`"


def upsert_sql(
    *,
    table: str,
    insert_columns: Iterable[str],
    conflict_columns: Iterable[str],
    update_columns: Iterable[str],
    dialect: str,
    quoted_columns: Iterable[str] = (),
    start_position: int = 1,
) -> str:
    """Render an INSERT … ON CONFLICT/ON DUPLICATE KEY UPDATE statement.

    Args:
        table: Target table name (assumed safe — not quoted).
        insert_columns: Columns named in the ``INSERT INTO … (cols)`` list.
        conflict_columns: Columns that participate in the unique constraint
            we want to upsert on. Used by Postgres for the ``ON CONFLICT
            (cols)`` clause; MySQL does not need them (it picks any matching
            UNIQUE index automatically), but they must still be supplied so
            the call site is dialect-portable.
        update_columns: Columns whose value should be replaced from the
            inserted row when a conflict happens.
        dialect: 'mysql' or 'postgres'.
        quoted_columns: Subset of column names that require dialect-specific
            quoting (e.g. reserved words like ``key``).
        start_position: Starting position for Postgres placeholders. Default
            1; pass a higher value when the upsert is concatenated after
            other parameterised SQL on the same statement.

    Returns the parameterised SQL string. Number of placeholders equals
    ``len(insert_columns)``; the caller provides args in that order.

    MySQL example::

        INSERT INTO users (id, name) VALUES (%s, %s)
        ON DUPLICATE KEY UPDATE name=VALUES(name)

    Postgres example::

        INSERT INTO users (id, name) VALUES ($1, $2)
        ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name
    """
    _check(dialect)
    insert_cols = list(insert_columns)
    update_cols = list(update_columns)
    conflict_cols = list(conflict_columns)
    if not insert_cols:
        raise ValueError("upsert_sql requires at least one insert column")
    if not conflict_cols:
        raise ValueError("upsert_sql requires at least one conflict column")
    quoted = set(quoted_columns)

    def _col(name: str) -> str:
        return quote_ident(name, dialect) if name in quoted else name

    cols_sql = ", ".join(_col(c) for c in insert_cols)
    vals_sql = placeholders(len(insert_cols), dialect, start=start_position)

    if dialect == "postgres":
        if not update_cols:
            # Insert-or-do-nothing.
            conflict_sql = ", ".join(_col(c) for c in conflict_cols)
            return (
                f"INSERT INTO {table} ({cols_sql}) VALUES ({vals_sql}) "
                f"ON CONFLICT ({conflict_sql}) DO NOTHING"
            )
        conflict_sql = ", ".join(_col(c) for c in conflict_cols)
        update_sql = ", ".join(f"{_col(c)} = EXCLUDED.{_col(c)}" for c in update_cols)
        return (
            f"INSERT INTO {table} ({cols_sql}) VALUES ({vals_sql}) "
            f"ON CONFLICT ({conflict_sql}) DO UPDATE SET {update_sql}"
        )

    # MySQL.
    if not update_cols:
        return f"INSERT IGNORE INTO {table} ({cols_sql}) VALUES ({vals_sql})"
    update_sql = ", ".join(f"{_col(c)}=VALUES({_col(c)})" for c in update_cols)
    return (
        f"INSERT INTO {table} ({cols_sql}) VALUES ({vals_sql}) ON DUPLICATE KEY UPDATE {update_sql}"
    )
