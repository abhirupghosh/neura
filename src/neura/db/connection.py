"""Database connection pool — supports MySQL (aiomysql) and Postgres (asyncpg).

Phase 0a cutover (see docs/designs/neura-postgres-cutover.md):
- MySQL remains the default dialect; existing repositories continue to work
  against ``%s`` placeholders unchanged.
- Postgres uses asyncpg with native ``$1, $2, …`` placeholders. Repositories
  that upserted via ``ON DUPLICATE KEY UPDATE`` are rewritten in Step 3 of
  the cutover to use the helpers in :mod:`neura.db.sql_dialect`.
- ``execute()`` returns ``list[dict[str, Any]]`` for SELECTs on both
  dialects; for non-SELECT queries it returns ``[]``.
- ``execute_many()`` returns the affected-row count where the driver reports
  it (MySQL via aiomysql cursor) or 0 on asyncpg (asyncpg's ``executemany``
  doesn't surface a count).
"""

from __future__ import annotations

import re
from typing import Any

import aiomysql
import asyncpg
import structlog

logger = structlog.get_logger(__name__)

_VALID_DIALECTS: frozenset[str] = frozenset({"mysql", "postgres"})

# Naive substring match for ``%s`` placeholders. asyncpg requires positional
# ``$N`` placeholders; repositories are written against MySQL (``%s``) and this
# regex rewrites them in order. It is a simple match — it will rewrite *every*
# ``%s`` it encounters, including any that appear inside a ``LIKE '%s%'`` string
# literal. This is safe today because all percent literals in LIKE patterns in
# this codebase are passed as bound parameters (e.g. ``WHERE x LIKE :pattern``
# or a ``%s`` arg whose *value* contains the percent), never inlined directly
# into SQL. If you ever write an inline ``LIKE '%substr%'`` query with a literal
# ``%s`` inside the SQL string, this translator will silently renumber it as a
# positional arg.
_PERCENT_S_RE = re.compile(r"%s")
_DOLLAR_N_RE = re.compile(r"\$\d+")


class DatabasePool:
    """Async database connection pool — MySQL or Postgres."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 3306,
        user: str = "neura",
        password: str = "",
        db: str = "neura",
        minsize: int = 1,
        maxsize: int = 10,
        dialect: str = "mysql",
        ssl: str | None = None,
    ) -> None:
        if dialect not in _VALID_DIALECTS:
            raise ValueError(f"dialect must be one of {sorted(_VALID_DIALECTS)}, got {dialect!r}")
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._db = db
        self._minsize = minsize
        self._maxsize = maxsize
        self._dialect = dialect
        # Postgres-only: forwarded to asyncpg as the ``ssl`` kwarg. Accepts
        # the asyncpg string aliases (``"require"``, ``"prefer"``, ``"allow"``,
        # ``"disable"``, ``"verify-ca"``, ``"verify-full"``). ``None`` skips the
        # arg entirely (asyncpg default = no SSL). Required for Railway and
        # most managed Postgres providers.
        self._ssl = ssl
        self._pool: aiomysql.Pool | asyncpg.Pool | None = None

    @property
    def dialect(self) -> str:
        return self._dialect

    @property
    def pool(self) -> aiomysql.Pool | asyncpg.Pool | None:
        return self._pool

    async def connect(self) -> None:
        """Create the connection pool for the configured dialect."""
        if self._dialect == "postgres":
            self._pool = await self._create_pool_postgres()
        else:
            self._pool = await self._create_pool_mysql()
        logger.info("db.pool_connected", dialect=self._dialect, host=self._host, db=self._db)

    async def _create_pool_mysql(self) -> aiomysql.Pool:
        return await aiomysql.create_pool(
            host=self._host,
            port=self._port,
            user=self._user,
            password=self._password,
            db=self._db,
            minsize=self._minsize,
            maxsize=self._maxsize,
            autocommit=True,
        )

    async def _create_pool_postgres(self) -> asyncpg.Pool:
        kwargs: dict[str, Any] = {
            "host": self._host,
            "port": self._port,
            "user": self._user,
            "password": self._password,
            "database": self._db,
            "min_size": self._minsize,
            "max_size": self._maxsize,
        }
        if self._ssl:
            kwargs["ssl"] = self._ssl
        return await asyncpg.create_pool(**kwargs)

    async def disconnect(self) -> None:
        """Close the connection pool."""
        if self._pool is None:
            return
        if self._dialect == "postgres":
            await self._pool.close()
        else:
            self._pool.close()
            await self._pool.wait_closed()
        self._pool = None
        logger.info("db.pool_disconnected", dialect=self._dialect)

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        """Execute a query and return results as a list of dicts.

        Both dialects use ``%s`` style placeholders at the repository layer;
        on Postgres they are renumbered to ``$1, $2, …`` here so existing
        repos do not have to track the asyncpg parameter format. SELECTs
        return rows as dicts; non-SELECTs return ``[]``.
        """
        if not self._pool:
            raise RuntimeError("Database pool not connected")
        if self._dialect == "postgres":
            return await self._execute_postgres(query, args)
        async with self._pool.acquire() as conn, conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(query, args)
            if cur.description:
                return await cur.fetchall()
            return []

    async def execute_many(self, query: str, args_list: list[tuple]) -> int:
        """Execute a query with multiple parameter sets. Returns rows affected.

        On Postgres, asyncpg's ``executemany`` does not surface a row count,
        so the return value is ``0``. Repositories that need a count must
        switch to per-row ``execute()`` calls or do their own counting.
        """
        if not self._pool:
            raise RuntimeError("Database pool not connected")
        if self._dialect == "postgres":
            return await self._execute_many_postgres(query, args_list)
        async with self._pool.acquire() as conn, conn.cursor() as cur:
            await cur.executemany(query, args_list)
            return cur.rowcount

    async def _execute_postgres(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        """asyncpg execution path. Returns rows as dicts (or ``[]`` for non-SELECT)."""
        pg_query = translate_placeholders(query, len(args))
        is_select = looks_like_select(pg_query)
        async with self._pool.acquire() as conn:
            if is_select:
                records = await conn.fetch(pg_query, *args)
                return [dict(r) for r in records]
            await conn.execute(pg_query, *args)
            return []

    async def _execute_many_postgres(self, query: str, args_list: list[tuple]) -> int:
        """asyncpg ``executemany`` — no row count surfaced; returns 0."""
        if not args_list:
            return 0
        pg_query = translate_placeholders(query, len(args_list[0]))
        async with self._pool.acquire() as conn:
            await conn.executemany(pg_query, args_list)
        return 0

    async def fetchval_postgres(self, query: str, *args: Any) -> Any:
        """asyncpg-only: run a query and return the first column of the first row.

        Used by repositories that need ``RETURNING id`` semantics for an
        autogenerated PK. The query must already be in Postgres dialect
        (``$1, $2, …`` placeholders).
        """
        if self._dialect != "postgres":
            raise RuntimeError("fetchval_postgres only valid on a Postgres pool")
        if not self._pool:
            raise RuntimeError("Database pool not connected")
        async with self._pool.acquire() as conn:
            return await conn.fetchval(query, *args)

    async def health_check(self) -> bool:
        """Return True if the pool can serve a trivial query."""
        try:
            if self._dialect == "postgres":
                if not self._pool:
                    return False
                async with self._pool.acquire() as conn:
                    value = await conn.fetchval("SELECT 1")
                return value == 1
            result = await self.execute("SELECT 1")
            return len(result) > 0
        except Exception:
            return False


def translate_placeholders(query: str, expected_count: int) -> str:
    """Rewrite ``%s`` placeholders to ``$1, $2, …`` for asyncpg.

    Repositories share a single SQL string between MySQL and Postgres; the
    MySQL dialect (aiomysql) accepts ``%s`` natively while asyncpg requires
    positional ``$N``. This helper rewrites the placeholders in order.

    If the query already contains ``$N`` placeholders (e.g. it was built by
    :func:`neura.db.sql_dialect.upsert_sql` in Postgres mode), it is returned
    unchanged. This makes the helper a no-op when both halves of the SQL
    pipeline have already converged on Postgres syntax.

    Sanity-checks that the number of placeholders equals *expected_count* so
    a typo where the SQL has fewer placeholders than supplied args is caught
    before the query reaches the wire.
    """
    if "%s" not in query:
        # Already in Postgres dialect (e.g. from sql_dialect.upsert_sql).
        # Count $N tokens so we can still surface a placeholder/arg mismatch.
        existing = len(_DOLLAR_N_RE.findall(query))
        if existing != expected_count:
            raise ValueError(
                "asyncpg placeholder mismatch: query has "
                f"{existing} $N placeholder(s) but {expected_count} arg(s) supplied"
            )
        return query

    counter = {"n": 0}

    def _sub(_: re.Match) -> str:
        counter["n"] += 1
        return f"${counter['n']}"

    rewritten = _PERCENT_S_RE.sub(_sub, query)
    if counter["n"] != expected_count:
        raise ValueError(
            "asyncpg placeholder mismatch: query has "
            f"{counter['n']} %s placeholder(s) but {expected_count} arg(s) supplied"
        )
    return rewritten


def looks_like_select(query: str) -> bool:
    """Heuristic: does this SQL produce rows we should fetch?

    asyncpg has separate APIs for row-returning vs row-affecting statements
    (``conn.fetch`` vs ``conn.execute``). The repository layer doesn't tell
    us which it expects, so we sniff the leading keyword. This is safe
    because every row-returning repo SQL in our codebase starts with
    SELECT, SHOW, or RETURNING-bearing CTEs (we don't use those today).
    """
    stripped = query.lstrip().lstrip("(").lstrip()
    upper = stripped.upper()
    head = upper[:8]
    return head.startswith(("SELECT", "SHOW", "WITH ", "VALUES ")) or " RETURNING " in upper


_translate_placeholders = translate_placeholders
_looks_like_select = looks_like_select
