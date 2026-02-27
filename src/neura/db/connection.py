"""Database connection pool using aiomysql."""

from __future__ import annotations

import aiomysql
import structlog

logger = structlog.get_logger(__name__)


class DatabasePool:
    """Async MySQL connection pool."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 3306,
        user: str = "neura",
        password: str = "",
        db: str = "neura",
        minsize: int = 1,
        maxsize: int = 10,
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._db = db
        self._minsize = minsize
        self._maxsize = maxsize
        self._pool: aiomysql.Pool | None = None

    async def connect(self) -> None:
        """Create the connection pool."""
        self._pool = await aiomysql.create_pool(
            host=self._host,
            port=self._port,
            user=self._user,
            password=self._password,
            db=self._db,
            minsize=self._minsize,
            maxsize=self._maxsize,
            autocommit=True,
        )
        logger.info("db.pool_connected", host=self._host, db=self._db)

    async def disconnect(self) -> None:
        """Close the connection pool."""
        if self._pool:
            self._pool.close()
            await self._pool.wait_closed()
            self._pool = None
            logger.info("db.pool_disconnected")

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        """Execute a query and return results as list of dicts."""
        if not self._pool:
            raise RuntimeError("Database pool not connected")
        async with self._pool.acquire() as conn, conn.cursor(aiomysql.DictCursor) as cur:
            await cur.execute(query, args)
            if cur.description:
                return await cur.fetchall()
            return []

    async def execute_many(self, query: str, args_list: list[tuple]) -> int:
        """Execute a query with multiple parameter sets. Returns rows affected."""
        if not self._pool:
            raise RuntimeError("Database pool not connected")
        async with self._pool.acquire() as conn, conn.cursor() as cur:
            await cur.executemany(query, args_list)
            return cur.rowcount

    async def health_check(self) -> bool:
        """Check if the database connection is healthy."""
        try:
            result = await self.execute("SELECT 1")
            return len(result) > 0
        except Exception:
            return False

    @property
    def pool(self) -> aiomysql.Pool | None:
        return self._pool
