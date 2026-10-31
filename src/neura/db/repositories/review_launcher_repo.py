"""``review_launcher_requests``: the queue between the review worker and the host launcher.

LIVE-CONTRACT amendment A1 (migration 090). The worker's ``RemoteRunnerBridge``
creates a request and waits on it; the host launcher claims it through
``/api/reviews/launcher/next`` with a lease, heartbeats and posts the result.
Every write that comes from the launcher carries the claim token it was given,
so a result or heartbeat from a stale claim changes nothing.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

TERMINAL = ("succeeded", "failed", "cancelled")
_PUBLIC = (
    "id, job_id, kind, repo, pr_number, labels, status, status_reason, attempts, "
    "claim_token, claimed_by, lease_expires_at, cancel_requested, error, created_at, updated_at"
)


def _row(record: Any) -> dict[str, Any] | None:
    if record is None:
        return None
    row = dict(record)
    for key in ("labels", "error"):
        if isinstance(row.get(key), str):
            row[key] = json.loads(row[key])
    return row


class ReviewLauncherRepository(BaseRepository):
    TABLE = "review_launcher_requests"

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

    # ------------------------------------------------------------- worker side

    async def create(
        self,
        *,
        kind: str,
        repo: str,
        pr_number: int,
        payload: Mapping[str, Any],
        labels: Mapping[str, str],
        job_id: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any]:
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"INSERT INTO {self.TABLE} (tenant_id, job_id, kind, repo, pr_number, labels, "
                f"payload) VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7) RETURNING {_PUBLIC}",
                tenant_id,
                uuid.UUID(str(job_id)) if job_id else None,
                kind,
                repo.lower(),
                pr_number,
                json.dumps(dict(labels)),
                json.dumps(payload),
            )
        return _row(record) or {}

    async def get(self, request_id: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> dict | None:
        """The row with its decoded ``result`` (None until terminal)."""
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"SELECT {_PUBLIC}, result FROM {self.TABLE} WHERE id = $1",
                uuid.UUID(str(request_id)),
            )
        row = _row(record)
        if row is not None and isinstance(row.get("result"), str):
            row["result"] = json.loads(row["result"])
        return row

    async def request_cancel(self, request_id: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> None:
        """Ask the launcher to stop; a still-pending request is cancelled outright."""
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                f"UPDATE {self.TABLE} SET cancel_requested = TRUE, "
                "status = CASE WHEN status = 'pending' THEN 'cancelled' ELSE status END, "
                "status_reason = CASE WHEN status = 'pending' THEN 'cancelled' "
                "ELSE status_reason END, updated_at = now() WHERE id = $1",
                uuid.UUID(str(request_id)),
            )

    # ----------------------------------------------------------- launcher side

    async def requeue_expired(self, *, tenant_id: str = DEFAULT_TENANT_ID) -> int:
        async with self._scoped(tenant_id) as conn:
            result = await conn.execute(
                f"UPDATE {self.TABLE} SET "
                "status = CASE WHEN attempts < max_attempts AND NOT cancel_requested "
                "THEN 'pending' ELSE 'failed' END, "
                "status_reason = CASE WHEN attempts < max_attempts AND NOT cancel_requested "
                "THEN status_reason ELSE 'lease_expired' END, "
                "claim_token = NULL, lease_expires_at = NULL, updated_at = now() "
                "WHERE status = 'claimed' AND lease_expires_at < now()"
            )
        return int(str(result).split()[-1]) if result else 0

    async def claim(
        self,
        launcher: str,
        *,
        lease_seconds: int = 900,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Claim the oldest pending request (with its payload), or None."""
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"UPDATE {self.TABLE} SET status = 'claimed', claimed_by = $1, "
                "claim_token = gen_random_uuid(), attempts = attempts + 1, "
                "lease_expires_at = now() + make_interval(secs => $2), updated_at = now() "
                f"WHERE id = (SELECT id FROM {self.TABLE} WHERE status = 'pending' "
                "AND NOT cancel_requested ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED) "
                f"RETURNING {_PUBLIC}, payload",
                launcher,
                float(lease_seconds),
            )
        row = _row(record)
        if row is not None:
            row["payload"] = json.loads(row["payload"])
        return row

    async def heartbeat(
        self,
        request_id: str,
        claim_token: str,
        *,
        lease_seconds: int = 900,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Extend the lease; None when the claim is no longer ours (then the launcher stops)."""
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"UPDATE {self.TABLE} SET lease_expires_at = now() + make_interval(secs => $3), "
                "updated_at = now() WHERE id = $1 AND claim_token = $2 AND status = 'claimed' "
                "RETURNING cancel_requested",
                uuid.UUID(str(request_id)),
                uuid.UUID(str(claim_token)),
                float(lease_seconds),
            )
        return dict(record) if record else None

    async def release(
        self, request_id: str, claim_token: str, reason: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> bool:
        """Give a claim back without spending an attempt (launcher-side quota)."""
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"UPDATE {self.TABLE} SET status = 'pending', status_reason = $3, "
                "attempts = GREATEST(attempts - 1, 0), claim_token = NULL, "
                "lease_expires_at = NULL, claimed_by = NULL, updated_at = now() "
                "WHERE id = $1 AND claim_token = $2 AND status = 'claimed' RETURNING id",
                uuid.UUID(str(request_id)),
                uuid.UUID(str(claim_token)),
                reason[:200],
            )
        return record is not None

    async def complete(
        self,
        request_id: str,
        claim_token: str,
        *,
        status: str,
        result: Mapping[str, Any] | None,
        error: Mapping[str, Any] | None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> bool:
        """Record the launcher's result once; False for a stale claim or a replay."""
        if status not in TERMINAL:
            raise ValueError(f"status must be one of {TERMINAL}")
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"UPDATE {self.TABLE} SET status = $3, result = $4, error = $5::jsonb, "
                "status_reason = $6, claim_token = NULL, lease_expires_at = NULL, "
                "updated_at = now() WHERE id = $1 AND claim_token = $2 AND status = 'claimed' "
                "RETURNING id",
                uuid.UUID(str(request_id)),
                uuid.UUID(str(claim_token)),
                status,
                None if result is None else json.dumps(result),
                None if error is None else json.dumps(dict(error)),
                (error or {}).get("reason") if error else None,
            )
        return record is not None
