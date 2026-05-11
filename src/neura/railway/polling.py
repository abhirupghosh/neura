"""Bounded polling/backfill seam for Railway deployment ingest."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventDraft
from neura.server.adapters.railway import build_railway_ingest_event

DEFAULT_RAILWAY_POLL_INTERVAL = timedelta(minutes=5)


class RailwayDeployClient(Protocol):
    """Minimal client protocol for Railway deploy polling."""

    async def fetch_deployments(
        self,
        partition: RailwayPollingPartition,
        *,
        updated_since: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


@dataclass(frozen=True)
class RailwayPollingPartition:
    """A single Railway project/environment/service deployment stream."""

    project_id: str
    environment_id: str
    service_id: str = ""

    @property
    def label(self) -> str:
        if self.service_id:
            return (
                f"project:{self.project_id}:"
                f"environment:{self.environment_id}:"
                f"service:{self.service_id}"
            )
        return f"project:{self.project_id}:environment:{self.environment_id}"

    def validate(self) -> None:
        if not self.project_id:
            raise ValueError("Railway polling requires project_id")
        if not self.environment_id:
            raise ValueError("Railway polling requires environment_id")


@dataclass(frozen=True)
class RailwayPollingSummary:
    """Summary returned by a Railway polling/backfill run."""

    source: str = "railway"
    dry_run: bool = True
    partitions: int = 0
    fetched_events: int = 0
    enqueued_events: int = 0
    event_ids: list[str] = field(default_factory=list)
    window_start: datetime | None = None
    window_end: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dry_run": self.dry_run,
            "partitions": self.partitions,
            "fetched_events": self.fetched_events,
            "enqueued_events": self.enqueued_events,
            "event_ids": self.event_ids,
            "window_start": self.window_start.isoformat() if self.window_start else None,
            "window_end": self.window_end.isoformat() if self.window_end else None,
        }


class RailwayDeployPoller:
    """Fetch recent Railway deployment updates and optionally enqueue them."""

    def __init__(
        self,
        client: RailwayDeployClient,
        repository: Any | None = None,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = client
        self._repository = repository
        self._tenant_id = tenant_id
        self._now = now or (lambda: datetime.now(UTC))

    async def run_once(
        self,
        partitions: Sequence[RailwayPollingPartition],
        *,
        dry_run: bool = True,
        limit: int = 100,
        since: datetime | None = None,
        lookback: timedelta = DEFAULT_RAILWAY_POLL_INTERVAL,
    ) -> RailwayPollingSummary:
        if not dry_run and self._repository is None:
            raise ValueError("repository is required when dry_run is false")
        if limit < 0:
            raise ValueError("limit must be non-negative")

        window_end = self._now()
        window_start = since or (window_end - lookback)
        drafts: list[IngestEventDraft] = []
        for partition in partitions:
            partition.validate()
            deployments = await self._client.fetch_deployments(
                partition,
                updated_since=window_start,
                limit=limit,
            )
            drafts.extend(
                build_railway_ingest_event(
                    _partitioned_event(deployment, partition),
                    tenant_id=self._tenant_id,
                )
                for deployment in deployments
            )

        enqueued = 0
        if not dry_run and self._repository is not None:
            for draft in drafts:
                await self._repository.enqueue_event(draft)
                enqueued += 1

        return RailwayPollingSummary(
            dry_run=dry_run,
            partitions=len(partitions),
            fetched_events=len(drafts),
            enqueued_events=enqueued,
            event_ids=[draft.source_event_id for draft in drafts],
            window_start=window_start,
            window_end=window_end,
        )


def _partitioned_event(
    deployment: dict[str, Any],
    partition: RailwayPollingPartition,
) -> dict[str, Any]:
    event = dict(deployment)
    event.setdefault("projectId", partition.project_id)
    event.setdefault("environmentId", partition.environment_id)
    if partition.service_id:
        event.setdefault("serviceId", partition.service_id)
    return event
