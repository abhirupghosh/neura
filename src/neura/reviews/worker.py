"""The live review worker: ``python -m neura.reviews.worker`` (LIVE-CONTRACT 1, 3.5).

``REVIEW_MAX_SANDBOXES`` (5) slots each loop: requeue expired leases, claim a
job (``FOR UPDATE SKIP LOCKED``, at most one live job per PR), mark it running,
heartbeat every 60 s while the handler runs, then close it. A handler that
raises fails the job (its lease is gone, so nothing retries it twice); a worker
that dies leaves the lease to expire and :meth:`requeue_expired` returns the
job to ``pending`` while attempts remain. A reaper deletes leaked sandboxes
every 10 minutes. SIGTERM / SIGINT stop claiming and let running jobs finish.

Process headroom (2026-11-20, :mod:`neura.reviews.resources`): every minute the worker reads its
container's process counts, logs them every 10 minutes, and drains when it nears the limit. A
job that fails because a fork or thread could not start is deferred, not failed, and the worker
drains. Draining stops claiming, waits up to ``DRAIN_S`` for running jobs, then exits with
``EXIT_RESTART`` so Railway's ON_FAILURE policy starts a fresh container; a job still running
then keeps its lease, which expires and requeues it.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import socket
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import structlog

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.reviews import resources
from neura.reviews.handlers import JobContext, JobResult, resolve_handler
from neura.reviews.limits import rate_caps
from neura.reviews.reaper import INTERVAL_S, SandboxReaper
from neura.reviews.runner_bridge import RunnerBridge

log = structlog.get_logger(__name__)

HEARTBEAT_S = 60
LEASE_S = 15 * 60
IDLE_POLL_S = 5.0
HEALTH_S = 60.0
RESOURCES_LOG_S = 600.0
DRAIN_S = 900.0
EXHAUSTED_DEFER_S = 30
EXIT_RESTART = 75  # EX_TEMPFAIL: a restart fixes it


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


async def log_review_after_close(
    jobs_repo: Any, job: dict[str, Any], result: JobResult, now: datetime, tenant_id: str
) -> None:
    """``reviews.review_finished_after_close``: a review that ended after its PR closed.

    Owner decision 1 of 2026-11-16: a PR that merges or closes while its review runs keeps
    today's behaviour (the review still posts; running jobs are never cancelled). This line only
    measures how often that happens and what it costs. Logged when the PR's newest
    ``pr_closed`` event is later than the job's creation. Never raises.
    """
    lookup = getattr(jobs_repo, "latest_pr_closed", None)
    if not callable(lookup):
        return
    try:
        closed = await lookup(job["repo"], job["pr_number"], tenant_id=tenant_id)
        closed_at = _aware((closed or {}).get("created_at"))
        created_at = _aware(job.get("created_at"))
        if closed_at is None or (created_at is not None and closed_at < created_at):
            return
        usage = dict(result.usage or {})
        log.info(
            "reviews.review_finished_after_close",
            job_id=str(job["id"]),
            repo=job["repo"],
            pr=job["pr_number"],
            merged=bool(((closed or {}).get("payload") or {}).get("merged")),
            seconds_after_close=round((now - closed_at).total_seconds(), 1),
            job_status=result.status,
            job_reason=result.reason,
            tokens_in=usage.get("tokens_in"),
            tokens_out=usage.get("tokens_out"),
            cache_read_tokens=usage.get("cache_read_tokens"),
            cost_usd=usage.get("cost_usd"),
        )
    except Exception:
        log.warning("reviews.close_race_log_failed", job_id=str(job.get("id")), exc_info=True)


async def resume_cross_layer_repair(ctx: JobContext) -> None:
    """A cross-layer repair that waited for this PR's review runs now (owner decision 4).

    ``neura.reviews.cross_layer.resume_repair``: nothing happens unless the PR's newest reviewed
    run is marked ``cross_layer_repair_pending``. Never raises.
    """
    from neura.reviews import cross_layer
    from neura.reviews.handlers import _ingest

    with contextlib.suppress(Exception):
        await cross_layer.resume_repair(ctx, int(ctx.job["pr_number"]), ingest=_ingest)


@dataclass
class ReviewWorker:
    jobs_repo: Any
    review_repo: Any
    sessions: Any
    poster: Any
    runner: RunnerBridge = field(default_factory=RunnerBridge)
    reaper: SandboxReaper | None = None
    worker_id: str = field(
        default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    )
    tenant_id: str = DEFAULT_TENANT_ID
    concurrency: int = field(default_factory=lambda: rate_caps().max_sandboxes)
    heartbeat_s: float = HEARTBEAT_S
    lease_s: int = LEASE_S
    idle_poll_s: float = IDLE_POLL_S
    reaper_interval_s: float = INTERVAL_S
    resolve: Callable[[str], Any] = resolve_handler
    now: Callable[[], datetime] = field(default_factory=lambda: lambda: datetime.now(UTC))
    snapshot: Callable[[], resources.Snapshot] = resources.snapshot
    health_s: float = HEALTH_S
    resources_log_s: float = RESOURCES_LOG_S
    drain_s: float = DRAIN_S
    exit_code: int = 0
    _stop: asyncio.Event = field(default_factory=asyncio.Event)

    def stop(self) -> None:
        self._stop.set()

    def drain(self, reason: str, **fields: Any) -> None:
        """Stop claiming; exit with ``EXIT_RESTART`` once running jobs finish (or ``drain_s``)."""
        if self.exit_code:
            return
        self.exit_code = EXIT_RESTART
        log.error("reviews.worker_draining", worker_id=self.worker_id, reason=reason, **fields)
        self.stop()

    # ------------------------------------------------------------ one job

    async def _context(self, job: dict[str, Any]) -> JobContext:
        tenant = self.tenant_id
        run = None
        if job.get("run_id"):
            run = await self.jobs_repo.get_run(job["run_id"], tenant_id=tenant)
        extras: dict[str, Any] = {}
        installation = run.get("github_installation_id") if run else None
        if run is None:
            latest = await self.jobs_repo.latest_run_for_head(
                job["repo"], job["pr_number"], job["head_sha"], tenant_id=tenant
            )
            if latest:
                extras["base_sha"] = latest.get("base_sha")
                installation = latest.get("github_installation_id")
        if installation is None:
            installation = await self.jobs_repo.latest_installation(job["repo"], tenant_id=tenant)
        inbox = None
        if job.get("inbox_id"):
            inbox = await self.jobs_repo.get_inbox(job["inbox_id"], tenant_id=tenant)
        findings = await self.review_repo.list_findings(
            repo=job["repo"], pr_number=job["pr_number"], tenant_id=tenant
        )
        settings = await self.jobs_repo.get_settings(job["repo"], tenant_id=tenant)
        return JobContext(
            job=job,
            run=run,
            findings=findings,
            inbox=inbox,
            settings=settings,
            installation_id=installation,
            runner=self.runner,
            poster=self.poster,
            sessions=self.sessions,
            now=self.now(),
            jobs_repo=self.jobs_repo,
            review_repo=self.review_repo,
            tenant_id=tenant,
            worker_id=self.worker_id,
            extras=extras,
        )

    async def _heartbeat(self, job_id: str, lost: asyncio.Event) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_s)
            try:
                ok = await self.jobs_repo.heartbeat(
                    job_id, self.worker_id, lease_seconds=self.lease_s, tenant_id=self.tenant_id
                )
            except Exception:
                log.warning("reviews.worker_heartbeat_failed", job_id=job_id, exc_info=True)
                continue
            if not ok:
                lost.set()
                return

    async def run_job(self, job: dict[str, Any]) -> JobResult:
        """Run one claimed job to a terminal state. Never raises."""
        job_id, kind = job["id"], job["kind"]
        bound = log.bind(job_id=job_id, kind=kind, repo=job["repo"], pr_number=job["pr_number"])
        handler = self.resolve(kind)
        if handler is None:
            result = JobResult("skipped", "handler_missing")
            await self._finish(job, result)
            bound.info("reviews.worker_job_skipped", reason=result.reason)
            return result
        await self.jobs_repo.mark_running(job_id, self.worker_id, tenant_id=self.tenant_id)
        lost = asyncio.Event()
        beat = asyncio.create_task(self._heartbeat(job_id, lost))
        ctx: JobContext | None = None
        try:
            ctx = await self._context(job)
            ctx = replace(ctx, extras={**ctx.extras, "lease_lost": lost})
            result = await handler(ctx)
        except NotImplementedError as exc:
            result = JobResult("skipped", "handler_missing", result={"detail": str(exc)[:300]})
        except Exception as exc:
            if resources.is_exhaustion(exc):
                # Out of process slots: the job is fine, this container is not. A fresh worker
                # retries it, spending an attempt each time, so a job that keeps failing this way
                # still ends failed at max_attempts instead of restarting workers forever.
                spent = int(job.get("attempts") or 0) >= int(job.get("max_attempts") or 1)
                bound.error(
                    "reviews.worker_job_exhausted", error=str(exc)[:300], attempts_spent=spent
                )
                if spent:
                    result = JobResult("failed", "worker_resources", result={"error": "exhausted"})
                else:
                    result = JobResult(
                        "deferred",
                        "worker_resources",
                        result={"defer_s": EXHAUSTED_DEFER_S, "refund_attempt": False},
                    )
                self.drain("job_exhausted", job_id=job_id)
            else:
                bound.warning("reviews.worker_job_crashed", exc_info=True)
                result = JobResult("failed", "error", result={"error": type(exc).__name__})
            if result.status == "failed" and kind == "review" and job.get("run_id"):
                with contextlib.suppress(Exception):
                    await self.jobs_repo.set_run_status(
                        job["run_id"], "failed", reason="worker_error", tenant_id=self.tenant_id
                    )
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
        if lost.is_set():
            bound.warning("reviews.worker_lease_lost")
        if result.status == "deferred":
            deferred = await self._defer(job, result)
            if deferred is None:
                # The deferral write failed: leave the job claimed so its lease expires and
                # requeue_expired retries it, rather than ending a PR's first review skipped.
                bound.warning("reviews.worker_defer_left_to_lease")
                return result
            if deferred:
                bound.info("reviews.worker_job_deferred", reason=result.reason)
                return result
        await self._finish(job, result)
        if kind == "review":
            await log_review_after_close(self.jobs_repo, job, result, self.now(), self.tenant_id)
            if ctx is not None:
                await resume_cross_layer_repair(ctx)
        bound.info(
            "reviews.worker_job_done",
            status=result.status,
            reason=result.reason,
            usage=dict(result.usage or {}),
        )
        return result

    async def _defer(self, job: dict[str, Any], result: JobResult) -> bool | None:
        """Back to ``pending`` for ``result.result["defer_s"]``.

        False (the job is no longer ours, or the repository cannot defer) ends the job as
        ``skipped``; None means the write failed and the lease is left to expire.
        """
        defer = getattr(self.jobs_repo, "defer", None)
        if not callable(defer):
            return False
        seconds = int((result.result or {}).get("defer_s") or 120)
        refund = (result.result or {}).get("refund_attempt", True)
        extra = {} if refund else {"refund_attempt": False}
        try:
            return bool(
                await defer(
                    job["id"],
                    self.worker_id,
                    seconds=seconds,
                    reason=result.reason or "deferred",
                    tenant_id=self.tenant_id,
                    **extra,
                )
            )
        except Exception:
            log.warning("reviews.worker_defer_failed", job_id=job["id"], exc_info=True)
            return None

    async def _finish(self, job: dict[str, Any], result: JobResult) -> None:
        error = None
        status = "skipped" if result.status == "deferred" else result.status
        if result.status == "failed":
            error = {"reason": result.reason, **dict(result.result or {})}
        try:
            await self.jobs_repo.finish(
                job["id"],
                self.worker_id,
                status,
                reason=result.reason,
                usage=result.usage,
                actions=result.actions,
                result=dict(result.result or {}) | {"actions_applied": result.actions_applied},
                error=error,
                tenant_id=self.tenant_id,
            )
        except Exception:
            log.warning("reviews.worker_finish_failed", job_id=job["id"], exc_info=True)

    # ---------------------------------------------------------------- loop

    async def poll_once(self) -> JobResult | None:
        """Requeue expired leases, claim one job and run it. None when idle."""
        try:
            await self.jobs_repo.requeue_expired(tenant_id=self.tenant_id)
            job = await self.jobs_repo.claim(
                self.worker_id, lease_seconds=self.lease_s, tenant_id=self.tenant_id
            )
        except Exception:
            log.warning("reviews.worker_claim_failed", exc_info=True)
            return None
        if job is None:
            return None
        return await self.run_job(job)

    async def _slot(self, n: int) -> None:
        while not self._stop.is_set():
            result = await self.poll_once()
            if result is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=self.idle_poll_s)

    async def _reap_loop(self) -> None:
        if self.reaper is None:
            return
        while not self._stop.is_set():
            await self.reaper.reap()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=self.reaper_interval_s)

    def check_resources(self, *, log_it: bool, may_drain: bool = True) -> None:
        """Log the container's process counts when asked or under pressure; drain on pressure.

        The first check after start only logs: pressure in a fresh container is its baseline,
        and draining on it would restart the worker in a loop."""
        try:
            snap = self.snapshot()
        except Exception:
            log.warning("reviews.worker_resources_failed", exc_info=True)
            return
        pressure = snap.pressure()
        if log_it or pressure:
            log.info("reviews.worker_resources", pressure=pressure, **snap.fields())
        if pressure and may_drain:
            self.drain(pressure, **snap.fields())

    async def _health_loop(self) -> None:
        last_log: float | None = None
        loop = asyncio.get_running_loop()
        while not self._stop.is_set():
            now = loop.time()
            due = last_log is None or now - last_log >= self.resources_log_s
            self.check_resources(log_it=due, may_drain=last_log is not None)
            if due:
                last_log = now
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=self.health_s)

    async def run_forever(self) -> None:
        log.info("reviews.worker_started", worker_id=self.worker_id, slots=self.concurrency)
        work = asyncio.gather(
            *(self._slot(i) for i in range(max(1, self.concurrency))),
            self._reap_loop(),
            self._health_loop(),
        )
        stopped = asyncio.ensure_future(self._stop.wait())
        try:
            await asyncio.wait({work, stopped}, return_when=asyncio.FIRST_COMPLETED)
            # A plain stop (SIGTERM) waits for running jobs as before; a drain waits at most
            # drain_s, since a container out of process slots may never finish them.
            done, _ = await asyncio.wait({work}, timeout=self.drain_s if self.exit_code else None)
            if done:
                work.result()
            else:
                log.warning("reviews.worker_drain_timeout", worker_id=self.worker_id)
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await work
        finally:
            stopped.cancel()
        log.info("reviews.worker_stopped", worker_id=self.worker_id, exit_code=self.exit_code)


async def _main() -> int:  # pragma: no cover - process entry point
    from neura.config import get_settings
    from neura.db.connection import DatabasePool
    from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
    from neura.db.repositories.review_jobs_repo import ReviewJobsRepository
    from neura.db.repositories.review_repo import ReviewRepository
    from neura.db.repositories.review_sessions_repo import ReviewSessionsRepository
    from neura.github.app_auth import load_app_credentials, set_config_repo_getter
    from neura.logging_config import setup_logging
    from neura.reviews.handlers import build_poster
    from neura.reviews.session_store import SessionStore

    settings = get_settings()
    # JSON lines with plain tracebacks. Without this structlog's dev renderer prints every
    # frame's locals (job payloads, git env), past Railway's 500 lines/s, which drops lines.
    setup_logging(settings.LOG_LEVEL)
    pool = DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
    )
    await pool.connect()
    try:
        # The standalone process does not run API bootstrap. Register its own
        # DB-backed App config so the manifest's encrypted key remains the
        # source of truth, with the existing environment fallback preserved.
        app_config = GitHubAppConfigRepo(pool)
        set_config_repo_getter(lambda: app_config)
        await load_app_credentials()
        jobs = ReviewJobsRepository(pool)
        reviews = ReviewRepository(pool)
        # LIVE-CONTRACT A1: the host launcher creates and reaps sandboxes in
        # remote mode, so this process holds no Daytona key or model seats.
        remote = os.environ.get("REVIEW_RUNNER", "local").strip().lower() == "remote"
        if remote:
            from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository
            from neura.reviews.runner_bridge import RemoteRunnerBridge

            runner: RunnerBridge = RemoteRunnerBridge(launcher_repo=ReviewLauncherRepository(pool))
        else:
            runner = RunnerBridge()
        worker = ReviewWorker(
            jobs_repo=jobs,
            review_repo=reviews,
            sessions=SessionStore(ReviewSessionsRepository(pool)),
            poster=build_poster(db_pool=pool, jobs_repo=jobs, review_repo=reviews),
            runner=runner,
            reaper=None if remote else SandboxReaper(),
        )
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, worker.stop)
        await worker.run_forever()
        return worker.exit_code
    finally:
        set_config_repo_getter(None)
        await pool.disconnect()
        from neura.db.telemetry_pool import close_telemetry_pool

        with contextlib.suppress(Exception):
            await close_telemetry_pool()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(asyncio.run(_main()))
