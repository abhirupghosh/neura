"""``review_sessions``: the CLI session a PR's review agent continues (LIVE-CONTRACT 5).

At most one ``active`` row per (tenant, repo, pr) (``review_sessions_active``).
Starting a new session rolls the active one over in the same transaction.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from neura.db.connection import PoolNotConnectedError
from neura.db.models.review import NewReviewSession
from neura.db.repositories.base import BaseRepository
from neura.db.repositories.review_jobs_repo import decode_row
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope


class ReviewSessionsRepository(BaseRepository):
    @asynccontextmanager
    async def _scoped(self, tenant_id: str) -> AsyncIterator[Any]:
        if self._db.pool is None:
            raise PoolNotConnectedError
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            yield conn

    async def active(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM review_sessions WHERE repo = $1 AND pr_number = $2 "
                "AND status = 'active'",
                repo.lower(),
                pr_number,
            )
        return decode_row(row) if row else None

    async def start(
        self, session: NewReviewSession, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any]:
        """Insert an active session, rolling over any active one for the PR."""
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "UPDATE review_sessions SET status = 'rolled_over', updated_at = now() "
                "WHERE repo = $1 AND pr_number = $2 AND status = 'active'",
                session.repo.lower(),
                session.pr_number,
            )
            row = await conn.fetchrow(
                "INSERT INTO review_sessions (tenant_id, repo, pr_number, reviewer, "
                "cli_session_id, origin_run_id, head_sha, turn, archive_path, archive_sha256, "
                "context_tokens) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) "
                "RETURNING *",
                tenant_id,
                session.repo.lower(),
                session.pr_number,
                session.reviewer,
                session.cli_session_id,
                session.origin_run_id,
                session.head_sha,
                session.turn,
                session.archive_path,
                session.archive_sha256,
                session.context_tokens,
            )
        return decode_row(row)

    async def advance(
        self,
        session_id: str,
        *,
        turn: int,
        head_sha: str,
        archive_path: str,
        archive_sha256: str,
        context_tokens: int | None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Record a turn appended to an active session (turn only moves forward)."""
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(
                "UPDATE review_sessions SET turn = $2, head_sha = $3, archive_path = $4, "
                "archive_sha256 = $5, context_tokens = $6, updated_at = now() "
                "WHERE id = $1 AND status = 'active' AND turn < $2 RETURNING id",
                session_id,
                turn,
                head_sha,
                archive_path,
                archive_sha256,
                context_tokens,
            )
        return row is not None

    async def set_status(
        self, session_id: str, status: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> None:
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "UPDATE review_sessions SET status = $2, updated_at = now() WHERE id = $1",
                session_id,
                status,
            )

    async def roll_over_pr(
        self, repo: str, pr_number: int, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> int:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "UPDATE review_sessions SET status = 'rolled_over', updated_at = now() "
                "WHERE repo = $1 AND pr_number = $2 AND status = 'active' RETURNING id",
                repo.lower(),
                pr_number,
            )
        return len(rows)
