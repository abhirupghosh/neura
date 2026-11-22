"""``review_launcher_requests``: the queue between the review worker and the host launcher.

LIVE-CONTRACT amendment A1 (migration 090). The worker's ``RemoteRunnerBridge``
creates a request and waits on it; the host launcher claims it through
``/api/reviews/launcher/next`` with a lease, heartbeats and posts the result.
Every write that comes from the launcher carries the claim token it was given,
so a result or heartbeat from a stale claim changes nothing.

``payload`` is the prepared job as ``neura_review.launcher.wire`` JSON, which
carries the PR checkout (often 100 MB or more). Only :meth:`claim` reads it, and
only from a pending row, so every write that moves a row to a terminal status
replaces it with :data:`PRUNED_PAYLOAD` in the same UPDATE. Without that the
table grows by the size of every job ever run.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

import structlog

from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

log = structlog.get_logger(__name__)

TERMINAL = ("succeeded", "failed", "cancelled")
# What a terminal row keeps in ``payload`` (the column is NOT NULL). Migration
# 092 writes the same marker into rows that finished before this existed.
PRUNED_PAYLOAD = json.dumps({"pruned": True})
# A payload above this logs a warning at create; the row is still written.
PAYLOAD_WARN_BYTES = 64 * 1024 * 1024
LEGACY_NARRATOR = "claude/claude-sonnet-5-5"
"""The narrator of narrate rows written before the ``narrator`` label (A7.1's first narrator)."""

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
        encoded = json.dumps(payload)
        size = len(encoded)
        (log.warning if size > PAYLOAD_WARN_BYTES else log.info)(
            "reviews.launcher_payload_size",
            kind=kind,
            repo=repo.lower(),
            pr=pr_number,
            bytes=size,
        )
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
                encoded,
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

    async def find_for_job(
        self,
        job_id: str,
        kind: str,
        *,
        narrator: str | None = None,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """The newest request of ``job_id`` a retried job can wait on instead of a new run.

        A worker that stops while it waits (a deploy, a crash) leaves its request running on
        the launcher; the job's next attempt reattaches to it, or reads its stored result,
        rather than starting the same review twice. Failed and cancelled requests are not
        reused. ``result`` is not read here (:meth:`get` reads it when the wait ends).

        ``narrator`` (``agent/model``, narrate requests only) limits the search to that
        narrator's rows, so a job that ran its fallback (A7.1) finds each narrator's own
        request on a retry. Rows from before the ``narrator`` label are Claude Sonnet's.
        """
        sql = (
            f"SELECT {_PUBLIC} FROM {self.TABLE} WHERE job_id = $1 AND kind = $2 "
            "AND status IN ('pending', 'claimed', 'succeeded') AND NOT cancel_requested "
        )
        args: list[Any] = [uuid.UUID(str(job_id)), kind]
        if narrator is not None:
            sql += f"AND COALESCE(labels->>'narrator', '{LEGACY_NARRATOR}') = $3 "
            args.append(narrator)
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(sql + "ORDER BY created_at DESC LIMIT 1", *args)
        return _row(record)

    async def request_cancel(self, request_id: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> None:
        """Ask the launcher to stop; a still-pending request is cancelled outright.

        A claimed request keeps its payload until the launcher's result, a lease
        expiry or a release ends it; each of those prunes it.
        """
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                f"UPDATE {self.TABLE} SET cancel_requested = TRUE, "
                "status = CASE WHEN status = 'pending' THEN 'cancelled' ELSE status END, "
                "status_reason = CASE WHEN status = 'pending' THEN 'cancelled' "
                "ELSE status_reason END, "
                "payload = CASE WHEN status = 'pending' THEN $2 ELSE payload END, "
                "updated_at = now() WHERE id = $1",
                uuid.UUID(str(request_id)),
                PRUNED_PAYLOAD,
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
                "payload = CASE WHEN attempts < max_attempts AND NOT cancel_requested "
                "THEN payload ELSE $1 END, "
                "claim_token = NULL, lease_expires_at = NULL, updated_at = now() "
                "WHERE status = 'claimed' AND lease_expires_at < now()",
                PRUNED_PAYLOAD,
            )
        return int(str(result).split()[-1]) if result else 0

    async def claim(
        self,
        launcher: str,
        *,
        lease_seconds: int = 900,
        caps: Sequence[str] = (),
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Claim the oldest pending request this launcher can run (with its payload), or None.

        ``caps`` are the capabilities the launcher advertised on ``GET /next`` (neura-review
        LIVE-CONTRACT A5). A request labelled ``requires`` (a shallow wire mirror) goes only to a
        launcher that advertised that capability. Every claim also records ``launcher_caps`` in
        the row's labels, for audit; the worker's gate reads :meth:`latest_launcher_caps`.
        """
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"UPDATE {self.TABLE} SET status = 'claimed', claimed_by = $1, "
                "claim_token = gen_random_uuid(), attempts = attempts + 1, "
                "lease_expires_at = now() + make_interval(secs => $2), updated_at = now(), "
                "labels = labels || jsonb_build_object('launcher_caps', to_jsonb($3::text[])) "
                f"WHERE id = (SELECT id FROM {self.TABLE} WHERE status = 'pending' "
                "AND NOT cancel_requested "
                "AND (NOT (labels ? 'requires') OR labels->>'requires' = ANY($3::text[])) "
                "ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED) "
                f"RETURNING {_PUBLIC}, payload",
                launcher,
                float(lease_seconds),
                sorted(set(caps)),
            )
        row = _row(record)
        if row is not None:
            row["payload"] = json.loads(row["payload"])
        return row

    PRESENCE_TABLE = "review_launcher_presence"
    PRESENCE_FRESH_SECONDS = 120
    """A launcher counts for the shallow-mirror gate while seen this recently (A5): four
    ``GET /next`` waits (30 s) and two launcher heartbeats (60 s)."""

    async def record_presence(
        self, launcher: str, caps: Sequence[str], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> None:
        """Upsert what ``launcher`` advertised on this ``GET /next`` poll (A5, migration 096)."""
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                f"INSERT INTO {self.PRESENCE_TABLE} (tenant_id, launcher, caps, last_seen_at) "
                "VALUES ($1, $2, $3::text[], now()) ON CONFLICT (tenant_id, launcher) "
                "DO UPDATE SET caps = EXCLUDED.caps, last_seen_at = EXCLUDED.last_seen_at",
                tenant_id,
                launcher,
                sorted(set(caps)),
            )

    async def touch_presence(self, launcher: str, *, tenant_id: str = DEFAULT_TENANT_ID) -> None:
        """Refresh ``launcher``'s ``last_seen_at`` (a heartbeat: the launcher is busy, not gone)."""
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                f"UPDATE {self.PRESENCE_TABLE} SET last_seen_at = now() "
                "WHERE tenant_id = $1 AND launcher = $2",
                tenant_id,
                launcher,
            )

    async def latest_launcher_caps(
        self, *, fresh_seconds: float | None = None, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[str] | None:
        """The capabilities of every launcher seen recently (their union), or None when none is.

        None (no launcher polled or heartbeated within ``PRESENCE_FRESH_SECONDS``) means
        unknown, and the caller ships the full mirror.
        """
        window = float(self.PRESENCE_FRESH_SECONDS if fresh_seconds is None else fresh_seconds)
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                "SELECT count(*) AS launchers, "
                "coalesce(array_agg(DISTINCT c ORDER BY c) FILTER (WHERE c IS NOT NULL), "
                "'{}'::text[]) AS caps "
                f"FROM {self.PRESENCE_TABLE} p LEFT JOIN LATERAL unnest(p.caps) AS c ON true "
                "WHERE p.last_seen_at > now() - make_interval(secs => $1)",
                window,
            )
        if not record or not record["launchers"]:
            return None
        return [str(c) for c in record["caps"] or []]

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
        """Give a claim back without spending an attempt (launcher-side quota).

        A request the worker already asked to cancel is cancelled (and pruned)
        instead: :meth:`claim` skips cancel-requested rows, so returning it to
        ``pending`` would strand it, payload and all, forever.
        """
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(
                f"UPDATE {self.TABLE} SET "
                "status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'pending' END, "
                "status_reason = CASE WHEN cancel_requested THEN 'cancelled' ELSE $3 END, "
                "payload = CASE WHEN cancel_requested THEN $4 ELSE payload END, "
                "attempts = GREATEST(attempts - 1, 0), claim_token = NULL, "
                "lease_expires_at = NULL, claimed_by = NULL, updated_at = now() "
                "WHERE id = $1 AND claim_token = $2 AND status = 'claimed' RETURNING id",
                uuid.UUID(str(request_id)),
                uuid.UUID(str(claim_token)),
                reason[:200],
                PRUNED_PAYLOAD,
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
                "status_reason = $6, payload = $7, claim_token = NULL, lease_expires_at = NULL, "
                "updated_at = now() WHERE id = $1 AND claim_token = $2 AND status = 'claimed' "
                "RETURNING id",
                uuid.UUID(str(request_id)),
                uuid.UUID(str(claim_token)),
                status,
                None if result is None else json.dumps(result),
                None if error is None else json.dumps(dict(error)),
                (error or {}).get("reason") if error else None,
                PRUNED_PAYLOAD,
            )
        return record is not None
