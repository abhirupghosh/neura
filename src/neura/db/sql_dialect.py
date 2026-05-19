"""Postgres SQL helpers used by the repository layer.

The runtime is Postgres-only. These helpers keep repository call sites
centralized around asyncpg placeholder numbering, Postgres identifier quoting,
and ``INSERT ... ON CONFLICT`` upserts. Passing any non-Postgres dialect is a
configuration error; active code must not emit MySQL SQL after the cutover.

Design notes
- Placeholders. asyncpg expects ``$1, $2, ...``. :func:`placeholders` builds a
  comma-separated run of N placeholders, and :func:`placeholder` builds one.
- Identifier quoting. Postgres uses double quotes. :func:`quote_ident` returns
  a column/table identifier wrapped in double quotes for reserved words like
  ``key`` and ``order``.
- Upserts. Postgres needs an explicit conflict target and the ``EXCLUDED``
  pseudo-table. :func:`upsert_sql` accepts the conflict columns explicitly and
  emits ``ON CONFLICT`` syntax.

These helpers are intentionally narrow — they cover the SQL fragments that
actually appear in the repository layer today, not a full SQL builder. New
patterns get added here when a repo needs them.
"""

from __future__ import annotations

from collections.abc import Iterable

_VALID_DIALECTS: frozenset[str] = frozenset({"postgres"})


def _check(dialect: str) -> None:
    if dialect not in _VALID_DIALECTS:
        raise ValueError(f"dialect must be one of {sorted(_VALID_DIALECTS)}, got {dialect!r}")


def placeholder(position: int, dialect: str) -> str:
    """Single asyncpg placeholder, e.g. ``$1``."""
    _check(dialect)
    if position < 1:
        raise ValueError(f"Postgres placeholder position must be >= 1, got {position}")
    return f"${position}"


def placeholders(count: int, dialect: str, *, start: int = 1) -> str:
    """Comma-separated run of *count* placeholders for the given dialect.

    Example::

        placeholders(3, "postgres")        -> "$1, $2, $3"
        placeholders(2, "postgres", start=4) -> "$4, $5"
    """
    _check(dialect)
    if count < 0:
        raise ValueError(f"placeholders count must be >= 0, got {count}")
    if count == 0:
        return ""
    return ", ".join(f"${i}" for i in range(start, start + count))


def quote_ident(name: str, dialect: str) -> str:
    """Quote a Postgres SQL identifier."""
    _check(dialect)
    return '"' + name.replace('"', '""') + '"'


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
    """Render an INSERT ... ON CONFLICT statement.

    Args:
        table: Target table name (assumed safe — not quoted).
        insert_columns: Columns named in the ``INSERT INTO … (cols)`` list.
        conflict_columns: Columns that participate in the unique constraint
            we want to upsert on for the ``ON CONFLICT (cols)`` clause.
        update_columns: Columns whose value should be replaced from the
            inserted row when a conflict happens.
        dialect: Must be ``"postgres"``.
        quoted_columns: Subset of column names that require quoting (e.g.
            reserved words like ``key``).
        start_position: Starting position for Postgres placeholders. Default
            1; pass a higher value when the upsert is concatenated after
            other parameterised SQL on the same statement.

    Returns the parameterised SQL string. Number of placeholders equals
    ``len(insert_columns)``; the caller provides args in that order.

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

    conflict_sql = ", ".join(_col(c) for c in conflict_cols)
    if not update_cols:
        return (
            f"INSERT INTO {table} ({cols_sql}) VALUES ({vals_sql}) "
            f"ON CONFLICT ({conflict_sql}) DO NOTHING"
        )
    update_sql = ", ".join(f"{_col(c)} = EXCLUDED.{_col(c)}" for c in update_cols)
    return (
        f"INSERT INTO {table} ({cols_sql}) VALUES ({vals_sql}) "
        f"ON CONFLICT ({conflict_sql}) DO UPDATE SET {update_sql}"
    )
