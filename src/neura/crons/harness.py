"""Reusable org-brain cron harness.

The Phase 0 crons are deliberately small: a named job leases one run, claims
idempotency keys for work items or alerts, advances a checkpoint cursor, and
stops when the per-run budget is exhausted.
"""

from __future__ import annotations

import socket
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol

from neura.db.tenant_context import DEFAULT_TENANT_ID


class CronRunStatus(StrEnum):
    """Terminal state for one cron invocation."""

    COMPLETED = "completed"
    FAILED = "failed"
    LEASE_UNAVAILABLE = "lease_unavailable"
    SKIPPED_QUIET_HOURS = "skipped_quiet_hours"


@dataclass(frozen=True)
class CronCheckpoint:
    """Persisted cursor and opaque job state."""

    cursor: str | None = None
    state: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CronLease:
    """Exclusive lease for one named cron and tenant."""

    job_name: str
    tenant_id: str
    run_id: str
    worker_id: str
    acquired_at: datetime
    expires_at: datetime


@dataclass
class CronBudget:
    """Simple per-run item budget."""

    max_items: int
    consumed: int = 0
    exhausted: bool = False

    def consume(self, amount: int = 1) -> bool:
        """Reserve budget for one unit of work."""
        if amount <= 0:
            return True
        if self.consumed + amount > self.max_items:
            self.exhausted = True
            return False
        self.consumed += amount
        return True


@dataclass(frozen=True)
class CronJobResult:
    """Job-level result before harness status is added."""

    processed: int = 0
    enqueued: int = 0
    news_count: int = 0
    checkpoint: CronCheckpoint | None = None
    alerts: tuple[Any, ...] = ()
    findings: tuple[Any, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CronRunResult:
    """Harness-level result returned to callers."""

    job_name: str
    tenant_id: str
    run_id: str | None
    status: CronRunStatus
    lease_acquired: bool
    processed: int = 0
    enqueued: int = 0
    news_count: int = 0
    alerts: tuple[Any, ...] = ()
    findings: tuple[Any, ...] = ()
    checkpoint: CronCheckpoint | None = None
    budget_consumed: int = 0
    budget_exhausted: bool = False
    notifications_suppressed: bool = False
    error_message: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class CronStateStore(Protocol):
    """Lease, checkpoint, and idempotency persistence contract."""

    async def acquire_lease(
        self,
        *,
        job_name: str,
        tenant_id: str,
        worker_id: str,
        lease_ttl_seconds: int,
        now: datetime,
    ) -> CronLease | None: ...

    async def release_lease(self, lease: CronLease) -> None: ...

    async def fail_lease(self, lease: CronLease, *, error_message: str) -> None: ...

    async def get_checkpoint(self, *, job_name: str, tenant_id: str) -> CronCheckpoint: ...

    async def save_checkpoint(
        self,
        *,
        job_name: str,
        tenant_id: str,
        checkpoint: CronCheckpoint,
    ) -> None: ...

    async def claim_idempotency_key(
        self,
        *,
        job_name: str,
        tenant_id: str,
        key: str,
        metadata: dict[str, Any] | None = None,
    ) -> bool: ...


class QuietHoursPolicy(Protocol):
    """User-specific quiet-hours gate for notification-owning crons."""

    async def is_quiet_hours(
        self,
        *,
        tenant_id: str,
        user_id: str,
        now: datetime,
    ) -> bool: ...


class CronJob(Protocol):
    """A named cron job executable by :class:`CronHarness`."""

    name: str
    default_budget: int
    lease_ttl_seconds: int

    async def run(self, context: CronRunContext) -> CronJobResult: ...


@dataclass
class CronRunContext:
    """Context and helper methods exposed to cron jobs."""

    job_name: str
    tenant_id: str
    worker_id: str
    run_id: str
    now: datetime
    checkpoint: CronCheckpoint
    budget: CronBudget
    state_store: CronStateStore

    def consume_budget(self, amount: int = 1) -> bool:
        return self.budget.consume(amount)

    async def claim_idempotency_key(
        self,
        key: str,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        return await self.state_store.claim_idempotency_key(
            job_name=self.job_name,
            tenant_id=self.tenant_id,
            key=key,
            metadata=metadata,
        )


class CronHarness:
    """Run named crons with leases, checkpoints, idempotency, and budgets."""

    def __init__(
        self,
        state_store: CronStateStore,
        *,
        quiet_hours_policy: QuietHoursPolicy | None = None,
        worker_id: str | None = None,
    ) -> None:
        self._state_store = state_store
        self._quiet_hours_policy = quiet_hours_policy
        self._worker_id = worker_id or f"cron-{socket.gethostname()}"

    async def run_once(
        self,
        job: CronJob,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
        budget_limit: int | None = None,
        notification_user_id: str | None = None,
        now: datetime | None = None,
    ) -> CronRunResult:
        """Run one named job if quiet-hours and lease checks allow it."""
        run_now = now or datetime.now(UTC)
        if notification_user_id and self._quiet_hours_policy is not None:
            is_quiet = await self._quiet_hours_policy.is_quiet_hours(
                tenant_id=tenant_id,
                user_id=notification_user_id,
                now=run_now,
            )
            if is_quiet:
                return CronRunResult(
                    job_name=job.name,
                    tenant_id=tenant_id,
                    run_id=None,
                    status=CronRunStatus.SKIPPED_QUIET_HOURS,
                    lease_acquired=False,
                    notifications_suppressed=True,
                )

        lease = await self._state_store.acquire_lease(
            job_name=job.name,
            tenant_id=tenant_id,
            worker_id=self._worker_id,
            lease_ttl_seconds=job.lease_ttl_seconds,
            now=run_now,
        )
        if lease is None:
            return CronRunResult(
                job_name=job.name,
                tenant_id=tenant_id,
                run_id=None,
                status=CronRunStatus.LEASE_UNAVAILABLE,
                lease_acquired=False,
            )

        budget = CronBudget(max_items=budget_limit or job.default_budget)
        checkpoint = await self._state_store.get_checkpoint(
            job_name=job.name,
            tenant_id=tenant_id,
        )
        context = CronRunContext(
            job_name=job.name,
            tenant_id=tenant_id,
            worker_id=self._worker_id,
            run_id=lease.run_id,
            now=run_now,
            checkpoint=checkpoint,
            budget=budget,
            state_store=self._state_store,
        )
        try:
            result = await job.run(context)
            if result.checkpoint is not None:
                await self._state_store.save_checkpoint(
                    job_name=job.name,
                    tenant_id=tenant_id,
                    checkpoint=result.checkpoint,
                )
            await self._state_store.release_lease(lease)
            return CronRunResult(
                job_name=job.name,
                tenant_id=tenant_id,
                run_id=lease.run_id,
                status=CronRunStatus.COMPLETED,
                lease_acquired=True,
                processed=result.processed,
                enqueued=result.enqueued,
                news_count=result.news_count,
                alerts=result.alerts,
                findings=result.findings,
                checkpoint=result.checkpoint,
                budget_consumed=budget.consumed,
                budget_exhausted=budget.exhausted,
                notifications_suppressed=result.news_count == 0,
                metadata=result.metadata,
            )
        except Exception as exc:
            await self._state_store.fail_lease(lease, error_message=str(exc))
            return CronRunResult(
                job_name=job.name,
                tenant_id=tenant_id,
                run_id=lease.run_id,
                status=CronRunStatus.FAILED,
                lease_acquired=True,
                budget_consumed=budget.consumed,
                budget_exhausted=budget.exhausted,
                error_message=str(exc),
            )


class InMemoryCronStateStore:
    """Deterministic state store used by unit tests and local dry runs."""

    def __init__(self) -> None:
        self.leases: dict[tuple[str, str], CronLease] = {}
        self.released: list[CronLease] = []
        self.failed: list[tuple[CronLease, str]] = []
        self.checkpoints: dict[tuple[str, str], CronCheckpoint] = {}
        self.idempotency_keys: dict[tuple[str, str, str], dict[str, Any]] = {}

    async def acquire_lease(
        self,
        *,
        job_name: str,
        tenant_id: str,
        worker_id: str,
        lease_ttl_seconds: int,
        now: datetime,
    ) -> CronLease | None:
        key = (job_name, tenant_id)
        active = self.leases.get(key)
        if active is not None and active.expires_at > now:
            return None
        lease = CronLease(
            job_name=job_name,
            tenant_id=tenant_id,
            run_id=str(uuid.uuid4()),
            worker_id=worker_id,
            acquired_at=now,
            expires_at=now + timedelta(seconds=lease_ttl_seconds),
        )
        self.leases[key] = lease
        return lease

    async def release_lease(self, lease: CronLease) -> None:
        self.leases.pop((lease.job_name, lease.tenant_id), None)
        self.released.append(lease)

    async def fail_lease(self, lease: CronLease, *, error_message: str) -> None:
        self.leases.pop((lease.job_name, lease.tenant_id), None)
        self.failed.append((lease, error_message))

    async def get_checkpoint(self, *, job_name: str, tenant_id: str) -> CronCheckpoint:
        return self.checkpoints.get((job_name, tenant_id), CronCheckpoint())

    async def save_checkpoint(
        self,
        *,
        job_name: str,
        tenant_id: str,
        checkpoint: CronCheckpoint,
    ) -> None:
        self.checkpoints[(job_name, tenant_id)] = replace(
            checkpoint,
            state=dict(checkpoint.state),
        )

    async def claim_idempotency_key(
        self,
        *,
        job_name: str,
        tenant_id: str,
        key: str,
        metadata: dict[str, Any] | None = None,
    ) -> bool:
        record_key = (job_name, tenant_id, key)
        if record_key in self.idempotency_keys:
            return False
        self.idempotency_keys[record_key] = dict(metadata or {})
        return True
