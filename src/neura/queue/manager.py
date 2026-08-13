"""Queue manager wrapping arq for async job enqueuing.

Provides deduplication and per-PR locking via Redis.
"""

from __future__ import annotations

import logging
import uuid

from arq import ArqRedis, create_pool
from arq.connections import RedisSettings

from neura.config import get_settings
from neura.events.normalized import NormalizedEvent
from neura.redis_keys import _prefix, queue_dedup_key, queue_pr_lock_key

logger = logging.getLogger(__name__)

# Default dedup TTL: 5 minutes
DEDUP_TTL_SECONDS = 300
# Default PR lock TTL: 10 minutes (safety expiry)
PR_LOCK_TTL_SECONDS = 600


def _redis_settings() -> RedisSettings:
    """Build arq RedisSettings from the application REDIS_URL."""
    url = get_settings().REDIS_URL
    return RedisSettings.from_dsn(url)


class QueueManager:
    """Manages job enqueuing, deduplication, and per-PR locking via Redis."""

    def __init__(self, pool: ArqRedis | None = None) -> None:
        self._pool = pool

    async def _get_pool(self) -> ArqRedis:
        if self._pool is None:
            self._pool = await create_pool(
                _redis_settings(), default_queue_name=_prefix("arq:queue")
            )
        return self._pool

    # ------------------------------------------------------------------
    # Enqueue
    # ------------------------------------------------------------------

    async def enqueue(
        self,
        job_name: str,
        event: NormalizedEvent,
        **kwargs: object,
    ) -> str:
        """Enqueue a job, returning the job id.

        The event is serialised to a dict so it is JSON-safe for Redis.
        """
        pool = await self._get_pool()
        job_id = str(uuid.uuid4())
        repo_full = f"{event.repo_owner}/{event.repo_name}"
        job = await pool.enqueue_job(
            job_name,
            _event=event.model_dump(mode="json"),
            _job_id=job_id,
            **kwargs,
        )
        logger.info("Enqueued job %s (%s) for %s", job_id, job_name, repo_full)
        return job.job_id if job else job_id

    async def enqueue_job(
        self,
        job_name: str,
        *,
        job_id: str | None = None,
        **kwargs: object,
    ) -> str | None:
        """Enqueue an arbitrary job by name, returning the job id.

        Unlike :meth:`enqueue`, this does not require a ``NormalizedEvent``
        and can be used for any job type (e.g. browser test execution).

        Returns ``None`` when arq rejects the enqueue — typically because
        ``job_id`` is already queued, in-flight, or retained in
        ``keep_result``. Callers that pass a stable id must treat ``None``
        as "not newly queued", not success.
        """
        pool = await self._get_pool()
        _job_id = job_id or str(uuid.uuid4())
        job = await pool.enqueue_job(job_name, _job_id=_job_id, **kwargs)
        if job is None:
            logger.warning("Enqueue rejected for %s (%s)", _job_id, job_name)
            return None
        logger.info("Enqueued job %s (%s)", job.job_id, job_name)
        return job.job_id

    # ------------------------------------------------------------------
    # Automations (project 014)
    # ------------------------------------------------------------------

    async def enqueue_automation_run(self, run_id: str) -> str:
        """Enqueue ``process_automation_run`` for one ``automation_runs`` row.

        Idempotent by run_id at the *enqueue* layer via a dedicated
        Redis dedup key (``automation_run_id:<run_id>``). The arq job
        itself is also safe to run twice — the run row's status
        transitions are monotonic and ``ON CONFLICT DO NOTHING`` on
        creation guarantees a single canonical row per
        ``(automation_id, scheduled_for, fan_out_key)`` — but the dedup
        key keeps duplicate enqueues out of the queue entirely so the
        worker doesn't waste a slot rejecting the second copy.
        """
        pool = await self._get_pool()
        dedup_key = _prefix(f"automation_run_dedup:{run_id}")
        already_seen = await pool.get(dedup_key)
        if already_seen is not None:
            logger.debug("automation_run already enqueued: %s", run_id)
            return run_id
        await pool.set(dedup_key, b"1", px=DEDUP_TTL_SECONDS * 1000)
        job_id = f"automation_run:{run_id}"
        job = await pool.enqueue_job(
            "process_automation_run",
            run_id=run_id,
            _job_id=job_id,
        )
        logger.info("Enqueued automation_run %s", run_id)
        return job.job_id if job else job_id

    # ------------------------------------------------------------------
    # Deduplication
    # ------------------------------------------------------------------

    def _dedup_key(self, event: NormalizedEvent) -> str:
        repo_full = f"{event.repo_owner}/{event.repo_name}"
        return queue_dedup_key(repo_full, event.pr_number, event.event_type, event.action)

    async def is_duplicate(self, event: NormalizedEvent) -> bool:
        """Return True if an identical event was recently enqueued."""
        pool = await self._get_pool()
        key = self._dedup_key(event)
        existing = await pool.get(key)
        return existing is not None

    async def mark_seen(self, event: NormalizedEvent, ttl: int = DEDUP_TTL_SECONDS) -> None:
        """Mark an event as seen for dedup purposes."""
        pool = await self._get_pool()
        key = self._dedup_key(event)
        await pool.set(key, b"1", px=ttl * 1000)

    # ------------------------------------------------------------------
    # PR Lock
    # ------------------------------------------------------------------

    def _pr_lock_key(self, pr_key: str) -> str:
        return queue_pr_lock_key(pr_key)

    async def acquire_pr_lock(
        self,
        pr_key: str,
        ttl: int = PR_LOCK_TTL_SECONDS,
    ) -> bool:
        """Try to acquire an exclusive lock for *pr_key*.

        Returns True on success, False if the lock is already held.
        """
        pool = await self._get_pool()
        key = self._pr_lock_key(pr_key)
        acquired = await pool.set(key, b"1", nx=True, px=ttl * 1000)
        if acquired:
            logger.debug("Acquired PR lock: %s", pr_key)
        return bool(acquired)

    async def release_pr_lock(self, pr_key: str) -> None:
        """Release a previously-acquired PR lock."""
        pool = await self._get_pool()
        key = self._pr_lock_key(pr_key)
        await pool.delete(key)
        logger.debug("Released PR lock: %s", pr_key)

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.aclose()
            self._pool = None
