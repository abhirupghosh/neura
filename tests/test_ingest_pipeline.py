"""Tests for org-brain ingest event queue retrofit."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from neura.entities.compiled_truth import (
    COMPILED_TRUTH_REGEN_DEBOUNCE_SECONDS,
    PHASE_1_COMPILED_TRUTH_REGEN_SOURCES,
)
from neura.ingest.event_processor import EventProcessor
from neura.ingest.models import IngestEventDraft, IngestEventRecord
from neura.ingest.repository import (
    MANUAL_REFRESH_PROCESSING_STATUS,
    PROCESSING_STATUS,
    IngestEventRepository,
)
from neura.server.adapters.github import record_github_ingest_event
from neura.server.adapters.linear import record_linear_ingest_event
from neura.server.adapters.slack import record_slack_ingest_event


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, str], IngestEventDraft] = {}

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        key = (event.tenant_id, event.source, event.idempotency_key)
        self.rows.setdefault(key, event)
        return self.rows[key]


@pytest.mark.asyncio
async def test_slack_signal_writes_one_normalized_ingest_event() -> None:
    repo = RecordingIngestRepository()
    event = {
        "type": "app_mention",
        "text": "<@UBOT> ship this",
        "channel": "C001",
        "user": "U123",
        "team": "T001",
        "ts": "1710000000.000001",
    }

    await record_slack_ingest_event(event, repo)

    row = next(iter(repo.rows.values()))
    assert row.tenant_id == "platform"
    assert row.source == "slack"
    assert row.source_event_id == "slack:T001:C001:1710000000.000001"
    assert row.event_type == "app_mention"
    assert row.status == "pending"
    assert row.payload["normalized_event"]["payload"]["text"] == "ship this"
    assert row.provenance["adapter"] == "slack"


@pytest.mark.asyncio
async def test_linear_signal_writes_one_normalized_ingest_event() -> None:
    repo = RecordingIngestRepository()
    payload = {
        "webhookId": "lin-delivery-1",
        "organizationId": "org-1",
        "type": "Issue",
        "action": "create",
        "data": {
            "id": "issue-1",
            "title": "Build org brain",
            "team": {"id": "team-1", "key": "SAI"},
            "url": "https://linear.app/platform/issue/NEURA-1",
        },
    }

    await record_linear_ingest_event(payload, repo)

    row = next(iter(repo.rows.values()))
    assert row.tenant_id == "platform"
    assert row.source == "linear"
    assert row.source_event_id == "lin-delivery-1"
    assert row.source_ref == "https://linear.app/platform/issue/NEURA-1"
    assert row.event_type == "issue"
    assert row.payload["normalized_event"]["payload"]["title"] == "Build org brain"
    assert row.provenance["organization_id"] == "org-1"


@pytest.mark.asyncio
async def test_github_signal_writes_one_normalized_ingest_event() -> None:
    repo = RecordingIngestRepository()
    headers = {"x-github-event": "pull_request", "x-github-delivery": "gh-delivery-1"}
    payload = {
        "action": "opened",
        "repository": {
            "full_name": "abhirupghosh/neura",
            "html_url": "https://github.com/abhirupghosh/neura",
        },
        "sender": {"login": "alice"},
        "pull_request": {
            "id": 123,
            "number": 42,
            "html_url": "https://github.com/abhirupghosh/neura/pull/42",
        },
    }

    await record_github_ingest_event(headers, payload, repo)

    row = next(iter(repo.rows.values()))
    assert row.tenant_id == "platform"
    assert row.source == "github"
    assert row.source_event_id == "gh-delivery-1"
    assert row.source_ref == "https://github.com/abhirupghosh/neura/pull/42"
    assert row.event_type == "pull_request"
    assert row.payload["normalized_event"]["pr_number"] == 42
    assert row.provenance["repo_name"] == "neura"


@pytest.mark.asyncio
async def test_adapter_event_writes_are_idempotent_by_source_event_id() -> None:
    repo = RecordingIngestRepository()
    headers = {"x-github-event": "pull_request", "x-github-delivery": "same-delivery"}
    payload = {
        "action": "opened",
        "repository": {"full_name": "owner/repo"},
        "sender": {"login": "alice"},
        "pull_request": {"number": 1},
    }

    await record_github_ingest_event(headers, payload, repo)
    await record_github_ingest_event(headers, payload, repo)

    assert len(repo.rows) == 1


class FakeEventStore:
    def __init__(self, events: list[IngestEventRecord]) -> None:
        self.events = {event.id: event for event in events}
        self.enrichment_jobs: list[IngestEventRecord] = []

    async def lease_pending_events(
        self,
        *,
        tenant_id: str,
        worker_id: str,
        limit: int = 10,
    ) -> list[IngestEventRecord]:
        del worker_id
        now = datetime.now(UTC).replace(tzinfo=None)
        leased = [
            event
            for event in self.events.values()
            if event.tenant_id == tenant_id
            and event.status in {"pending", "retry"}
            and (event.next_attempt_at is None or event.next_attempt_at <= now)
        ]
        leased = sorted(leased, key=lambda event: event.id)[:limit]
        for event in leased:
            self.events[event.id] = replace(event, status="processing")
        return leased

    async def enqueue_enrichment(self, event: IngestEventRecord) -> int:
        self.enrichment_jobs.append(event)
        return len(self.enrichment_jobs)

    async def mark_processed(self, event: IngestEventRecord) -> None:
        self.events[event.id] = replace(event, status="processed")

    async def mark_failed_or_retry(
        self,
        event: IngestEventRecord,
        *,
        error_message: str,
        max_retries: int,
    ) -> None:
        attempts = event.attempts + 1
        terminal = attempts >= max_retries
        status = "failed" if terminal else "retry"
        self.events[event.id] = replace(
            event,
            status=status,
            attempts=attempts,
            next_attempt_at=None
            if terminal
            else datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=5),
            error_message=error_message,
        )


def _record(
    event_id: int,
    *,
    payload: dict[str, Any] | None = None,
    attempts: int = 0,
) -> IngestEventRecord:
    return IngestEventRecord(
        id=event_id,
        tenant_id="platform",
        source="github",
        source_event_id=f"event-{event_id}",
        source_ref=f"https://example.test/{event_id}",
        event_type="pull_request",
        idempotency_key=f"event-{event_id}",
        payload=payload
        if payload is not None
        else {
            "normalized_event": {
                "source": "github",
                "event_type": "pull_request",
                "action": "opened",
                "payload": {"number": event_id},
            }
        },
        provenance={"adapter": "github"},
        status="pending",
        attempts=attempts,
    )


def _manual_refresh_record(event_id: int) -> IngestEventRecord:
    return IngestEventRecord(
        id=event_id,
        tenant_id="platform",
        source="github",
        source_event_id=f"manual-refresh-{event_id}",
        source_ref="neura:source_refresh:github",
        event_type="manual_refresh_request",
        idempotency_key=f"manual-refresh-{event_id}",
        payload={
            "request": {
                "source_key": "github",
                "project_id": "project-1",
                "repo_full_name": "owner/repo",
                "max_repos": 1,
            }
        },
        provenance={"adapter": "source_refresh"},
        status=MANUAL_REFRESH_PROCESSING_STATUS,
    )


@pytest.mark.asyncio
async def test_event_processor_enqueues_enrichment_and_marks_processed() -> None:
    store = FakeEventStore([_record(1)])
    processor = EventProcessor(store, worker_id="test-worker")

    result = await processor.process_once()

    assert result.leased == 1
    assert result.processed == 1
    assert result.failed == 0
    assert len(store.enrichment_jobs) == 1
    assert store.events[1].status == "processed"


@pytest.mark.asyncio
async def test_poison_message_reaches_terminal_failure_and_does_not_block_later_events() -> None:
    store = FakeEventStore(
        [
            _record(1, payload={"not_normalized": True}),
            _record(2),
        ]
    )
    processor = EventProcessor(store, worker_id="test-worker", max_retries=2)

    first = await processor.process_once()

    assert first.leased == 2
    assert first.processed == 1
    assert first.failed == 1
    assert store.events[1].status == "retry"
    assert store.events[1].attempts == 1
    assert store.events[1].next_attempt_at is not None
    assert store.events[1].next_attempt_at > datetime.now(UTC).replace(tzinfo=None)
    assert store.events[2].status == "processed"
    assert len(store.enrichment_jobs) == 1

    second = await processor.process_once()

    assert second.leased == 0
    assert second.failed == 0
    assert store.events[1].status == "retry"


@pytest.mark.asyncio
async def test_event_processor_terminal_failure_clears_retry_schedule() -> None:
    store = FakeEventStore([_record(1, payload={"not_normalized": True}, attempts=1)])
    processor = EventProcessor(store, worker_id="test-worker", max_retries=2)

    result = await processor.process_once()

    assert result.leased == 1
    assert result.failed == 1
    assert store.events[1].status == "failed"
    assert store.events[1].attempts == 2
    assert store.events[1].next_attempt_at is None


class RecordingIngestEventRepository(IngestEventRepository):
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], str]] = []

    @property
    def _dialect(self) -> str:
        return "mysql"

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        self.calls.append((query, args, tenant_id))
        return []


class RecordingEnrichmentRepository(IngestEventRepository):
    def __init__(self) -> None:
        self.inserts: list[tuple[str, tuple[Any, ...]]] = []

    @property
    def _dialect(self) -> str:
        return "mysql"

    async def _execute_insert(self, query: str, args: tuple = ()) -> int:
        self.inserts.append((query, args))
        return len(self.inserts)


class RecordingLeaseCursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple[Any, ...]) -> None:
        self.calls.append((query, args))

    async def fetchall(self) -> list[dict[str, Any]]:
        return []


class RecordingLeaseRepository(IngestEventRepository):
    def __init__(self) -> None:
        self.cursor = RecordingLeaseCursor()

    @property
    def _dialect(self) -> str:
        return "mysql"

    @asynccontextmanager
    async def _transaction(self):
        yield object(), self.cursor


@pytest.mark.asyncio
async def test_repository_schedules_retry_in_the_future() -> None:
    repo = RecordingIngestEventRepository()
    before = datetime.now(UTC).replace(tzinfo=None)

    await repo.mark_failed_or_retry(
        _record(1),
        error_message="transient database timeout",
        max_retries=3,
    )

    query, args, tenant_id = repo.calls[0]
    assert "next_attempt_at = %s" in query
    assert tenant_id == "platform"
    assert args[0] == "retry"
    assert args[1] == 1
    assert isinstance(args[2], datetime)
    assert args[2] > before
    assert args[3] == "transient database timeout"


@pytest.mark.asyncio
async def test_repository_schedules_manual_refresh_retry_without_generic_retry_status() -> None:
    repo = RecordingIngestEventRepository()
    before = datetime.now(UTC).replace(tzinfo=None)

    await repo.mark_manual_refresh_failed_or_retry(
        _manual_refresh_record(1),
        error_message="manual refresh timeout",
        max_retries=3,
        result={"status": "failed", "source": "github"},
    )

    query, args, tenant_id = repo.calls[0]
    metadata = json.loads(args[4])
    assert "next_attempt_at = %s" in query
    assert tenant_id == "platform"
    assert args[0] == "manual_retry"
    assert args[1] == 1
    assert isinstance(args[2], datetime)
    assert args[2] > before
    assert args[3] == "manual refresh timeout"
    assert metadata["manual_refresh_result"] == {"status": "failed", "source": "github"}


@pytest.mark.asyncio
async def test_phase_1_sources_schedule_compiled_truth_regen_with_same_debounce() -> None:
    repo = RecordingEnrichmentRepository()

    for event_id, source in enumerate(sorted(PHASE_1_COMPILED_TRUTH_REGEN_SOURCES), start=1):
        await repo.enqueue_enrichment(_phase_1_record(event_id, source=source))

    assert len(repo.inserts) == len(PHASE_1_COMPILED_TRUTH_REGEN_SOURCES)
    for _, args in repo.inserts:
        payload = json.loads(args[6])
        metadata = json.loads(args[7])

        assert args[2] == "source_event_enrichment"
        assert payload["source"] in PHASE_1_COMPILED_TRUTH_REGEN_SOURCES
        assert metadata["compiled_truth_regen"] == {
            "enabled": True,
            "source": payload["source"],
            "debounce_seconds": COMPILED_TRUTH_REGEN_DEBOUNCE_SECONDS,
        }


@pytest.mark.asyncio
async def test_repository_reclaims_stale_processing_leases() -> None:
    repo = RecordingLeaseRepository()
    before = datetime.now(UTC).replace(tzinfo=None)

    leased = await repo.lease_pending_events(
        tenant_id="platform",
        worker_id="worker-2",
        limit=5,
    )

    assert leased == []
    query, args = repo.cursor.calls[0]
    assert "status = %s" in query
    assert "locked_at <= %s" in query
    assert args[3] == PROCESSING_STATUS
    assert isinstance(args[4], datetime)
    assert args[4] < before
    assert args[5] == PROCESSING_STATUS


@pytest.mark.asyncio
async def test_repository_leases_manual_refresh_requests_separately() -> None:
    repo = RecordingLeaseRepository()
    before = datetime.now(UTC).replace(tzinfo=None)

    leased = await repo.lease_manual_refresh_requests(
        tenant_id="platform",
        worker_id="worker-2",
        source="github",
        limit=5,
    )

    assert leased == []
    query, args = repo.cursor.calls[0]
    assert "event_type = 'manual_refresh_request'" in query
    assert "status IN (%s, %s)" in query
    assert "locked_at <= %s" in query
    assert args[0] == "platform"
    assert args[1] == "github"
    assert args[2] == "manual_request"
    assert args[3] == "manual_retry"
    assert args[4] == MANUAL_REFRESH_PROCESSING_STATUS
    assert isinstance(args[5], datetime)
    assert args[5] < before
    assert args[6] == MANUAL_REFRESH_PROCESSING_STATUS


def _phase_1_record(event_id: int, *, source: str) -> IngestEventRecord:
    return IngestEventRecord(
        id=event_id,
        tenant_id="platform",
        source=source,
        source_event_id=f"{source}-event-{event_id}",
        source_ref=f"{source}/event/{event_id}",
        event_type="source_signal",
        idempotency_key=f"{source}-event-{event_id}",
        payload={
            "normalized_event": {
                "source": source,
                "event_type": "source_signal",
                "action": "changed",
                "payload": {"id": event_id},
            }
        },
        provenance={"adapter": source},
        status="pending",
    )
