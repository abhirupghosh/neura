"""Postgres database connection pool.

Repositories keep using ``%s`` placeholders at the call site; this module
rewrites them to asyncpg's native ``$1, $2, ...`` placeholders before execution.
``execute()`` returns ``list[dict[str, Any]]`` for row-producing statements and
``[]`` for row-affecting statements. ``execute_many()`` returns 0 because
asyncpg's ``executemany`` does not expose an affected-row count.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import asyncpg
import structlog

logger = structlog.get_logger(__name__)

# Naive substring match for ``%s`` placeholders. asyncpg requires positional
# ``$N`` placeholders; repositories still use ``%s`` and this regex rewrites
# them in order. It is a simple match — it will rewrite *every*
# ``%s`` it encounters, including any that appear inside a ``LIKE '%s%'`` string
# literal. This is safe today because all percent literals in LIKE patterns in
# this codebase are passed as bound parameters (e.g. ``WHERE x LIKE :pattern``
# or a ``%s`` arg whose *value* contains the percent), never inlined directly
# into SQL. If you ever write an inline ``LIKE '%substr%'`` query with a literal
# ``%s`` inside the SQL string, this translator will silently renumber it as a
# positional arg.
_PERCENT_S_RE = re.compile(r"%s")
_DOLLAR_N_RE = re.compile(r"\$\d+")


class PoolNotConnectedError(RuntimeError):
    """The pool was never connected (or has been closed): no statement can run.

    A ``RuntimeError`` so existing handlers keep catching it; its own type lets
    a caller tell "the database is unavailable" apart from a bug.
    """

    def __init__(self, message: str = "Database pool not connected") -> None:
        # The message is a parameter so ``cls(*self.args)`` — how pickle and
        # ``copy`` rebuild an exception (arq pickles a failed job's) — works.
        super().__init__(message)


class DatabasePool:
    """Async Postgres connection pool."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 5432,
        user: str = "neura",
        password: str = "",
        db: str = "neura",
        minsize: int = 1,
        maxsize: int = 10,
        dialect: str = "postgres",
        ssl: str | None = None,
        connect_max_attempts: int = 1,
        connect_retry_delay: float = 3.0,
    ) -> None:
        if dialect != "postgres":
            raise ValueError("DatabasePool only supports dialect='postgres'")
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
        # Bounded startup retry. Default 1 = no retry (unchanged for tests +
        # the worker, which tolerates a missing DB on its own). The API opts
        # into a higher count so it rides out the Railway preview boot race
        # where ``postgres.railway.internal`` isn't resolvable until the
        # per-PR Postgres finishes provisioning (socket.gaierror at connect).
        self._connect_max_attempts = max(1, connect_max_attempts)
        self._connect_retry_delay = connect_retry_delay
        self._pool: asyncpg.Pool | None = None

    @property
    def dialect(self) -> str:
        return self._dialect

    @property
    def pool(self) -> asyncpg.Pool | None:
        return self._pool

    async def connect(self) -> None:
        """Create the Postgres connection pool, with a bounded startup retry.

        Connection-time failures (``socket.gaierror`` / OSError when the DB
        host isn't resolvable yet, or asyncpg connection errors while Postgres
        is still starting) are retried up to ``connect_max_attempts`` times,
        ``connect_retry_delay`` seconds apart, then re-raised. Defaults to a
        single attempt (no behavior change); the API raises the count so a
        fresh Railway preview can wait for its per-PR Postgres to come up.
        """
        last_exc: Exception | None = None
        for attempt in range(1, self._connect_max_attempts + 1):
            try:
                self._pool = await self._create_pool_postgres()
                logger.info(
                    "db.pool_connected",
                    dialect=self._dialect,
                    host=self._host,
                    db=self._db,
                    attempt=attempt,
                )
                return
            except (OSError, asyncpg.PostgresError) as exc:
                # OSError covers socket.gaierror (DNS not up yet) + conn refused.
                last_exc = exc
                if attempt >= self._connect_max_attempts:
                    break
                logger.warning(
                    "db.pool_connect_retry",
                    host=self._host,
                    attempt=attempt,
                    max_attempts=self._connect_max_attempts,
                    retry_in_s=self._connect_retry_delay,
                    error=str(exc),
                )
                await asyncio.sleep(self._connect_retry_delay)
        assert last_exc is not None  # loop always sets it before break
        raise last_exc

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
        await self._pool.close()
        self._pool = None
        logger.info("db.pool_disconnected", dialect=self._dialect)

    async def execute(self, query: str, args: tuple = ()) -> list[dict[str, Any]]:
        """Execute a query and return results as a list of dicts.

        Repository SQL uses ``%s`` placeholders at the call site; they are
        renumbered to ``$1, $2, ...`` here so repositories do not have to track
        the asyncpg parameter format. SELECTs return rows as dicts; non-SELECTs
        return ``[]``.
        """
        if not self._pool:
            raise PoolNotConnectedError
        return await self._execute_postgres(query, args)

    async def execute_many(self, query: str, args_list: list[tuple]) -> int:
        """Execute a query with multiple parameter sets. Returns rows affected.

        asyncpg's ``executemany`` does not surface a row count, so the return
        value is ``0``. Repositories that need a count must switch to per-row
        ``execute()`` calls or do their own counting.
        """
        if not self._pool:
            raise PoolNotConnectedError
        return await self._execute_many_postgres(query, args_list)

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
        """Run a query and return the first column of the first row.

        Used by repositories that need ``RETURNING id`` semantics for an
        autogenerated PK. The query must already be in Postgres dialect
        (``$1, $2, …`` placeholders).
        """
        if not self._pool:
            raise PoolNotConnectedError
        async with self._pool.acquire() as conn:
            return await conn.fetchval(query, *args)

    async def health_check(self) -> bool:
        """Return True if the pool can serve a trivial query."""
        try:
            if not self._pool:
                return False
            async with self._pool.acquire() as conn:
                value = await conn.fetchval("SELECT 1")
            return value == 1
        except Exception:
            return False


def translate_placeholders(query: str, expected_count: int) -> str:
    """Rewrite ``%s`` placeholders to ``$1, $2, …`` for asyncpg.

    Repositories use ``%s`` placeholders while asyncpg requires positional
    ``$N``. This helper rewrites the placeholders in order.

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
