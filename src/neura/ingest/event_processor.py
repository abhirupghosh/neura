"""Worker that moves normalized ingest events into enrichment work."""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import Protocol

import structlog

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventRecord

logger = structlog.get_logger(__name__)


class IngestEventStore(Protocol):
    """Repository contract consumed by :class:`EventProcessor`."""

    async def lease_pending_events(
        self,
        *,
        tenant_id: str,
        worker_id: str,
        limit: int = 10,
    ) -> list[IngestEventRecord]: ...

    async def enqueue_enrichment(self, event: IngestEventRecord) -> int: ...

    async def mark_processed(self, event: IngestEventRecord) -> None: ...

    async def mark_failed_or_retry(
        self,
        event: IngestEventRecord,
        *,
        error_message: str,
        max_retries: int,
    ) -> None: ...


@dataclass(frozen=True)
class EventProcessorResult:
    leased: int = 0
    processed: int = 0
    failed: int = 0


class MalformedIngestEventError(ValueError):
    """Raised when a queued event cannot be converted into enrichment work."""


class EventProcessor:
    """Lease ingest events and enqueue independent enrichment jobs."""

    def __init__(
        self,
        store: IngestEventStore,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
        worker_id: str | None = None,
        batch_size: int = 10,
        max_retries: int = 3,
    ) -> None:
        self._store = store
        self._tenant_id = tenant_id
        self._worker_id = worker_id or f"event-processor-{socket.gethostname()}"
        self._batch_size = batch_size
        self._max_retries = max_retries

    async def process_once(self) -> EventProcessorResult:
        """Process one leased batch and keep going after poison messages."""
        events = await self._store.lease_pending_events(
            tenant_id=self._tenant_id,
            worker_id=self._worker_id,
            limit=self._batch_size,
        )
        processed = 0
        failed = 0
        for event in events:
            try:
                _validate_event(event)
                await self._store.enqueue_enrichment(event)
                await self._store.mark_processed(event)
                processed += 1
            except Exception as exc:
                failed += 1
                logger.warning(
                    "ingest.event_processor.event_failed",
                    ingest_event_id=event.id,
                    source=event.source,
                    attempts=event.attempts + 1,
                    error=str(exc),
                )
                await self._store.mark_failed_or_retry(
                    event,
                    error_message=str(exc),
                    max_retries=self._max_retries,
                )
        return EventProcessorResult(leased=len(events), processed=processed, failed=failed)


def _validate_event(event: IngestEventRecord) -> None:
    normalized = event.payload.get("normalized_event")
    if not isinstance(normalized, dict):
        raise MalformedIngestEventError("missing normalized_event payload")
    if normalized.get("source") != event.source:
        raise MalformedIngestEventError("normalized_event source mismatch")
    if not normalized.get("event_type"):
        raise MalformedIngestEventError("normalized_event event_type missing")
    if not isinstance(normalized.get("payload"), dict):
        raise MalformedIngestEventError("normalized_event payload missing")
