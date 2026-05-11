"""Tests for Railway deployment polling/backfill seam."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from neura.ingest.models import IngestEventDraft
from neura.railway.polling import RailwayDeployPoller, RailwayPollingPartition


class FakeRailwayClient:
    def __init__(self, deployments: list[dict]) -> None:
        self.deployments = deployments
        self.calls: list[tuple[RailwayPollingPartition, datetime, int]] = []

    async def fetch_deployments(
        self,
        partition: RailwayPollingPartition,
        *,
        updated_since: datetime,
        limit: int,
    ) -> list[dict]:
        self.calls.append((partition, updated_since, limit))
        return self.deployments[:limit]

    async def aclose(self) -> None:
        return None


class RecordingRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


def _deployment(deployment_id: str) -> dict:
    return {
        "id": deployment_id,
        "status": "BUILDING",
        "updatedAt": "2026-05-10T12:05:00Z",
        "meta": {
            "commitSha": "abc123",
            "repo": "abhirupghosh/neura",
        },
        "creator": {"id": "actor-1", "email": "alice@abhirupghosh.com"},
    }


@pytest.mark.asyncio
async def test_railway_polling_dry_run_uses_five_minute_default_window_without_enqueueing() -> None:
    now = datetime(2026, 5, 10, 12, 10, tzinfo=UTC)
    client = FakeRailwayClient([_deployment("deploy-1")])
    repo = RecordingRepository()
    runner = RailwayDeployPoller(client, repo, now=lambda: now)

    summary = await runner.run_once(
        [RailwayPollingPartition(project_id="proj-1", environment_id="env-prod")],
        dry_run=True,
        limit=10,
    )

    assert summary.dry_run is True
    assert summary.fetched_events == 1
    assert summary.enqueued_events == 0
    assert summary.window_start == now - timedelta(minutes=5)
    assert repo.rows == []
    partition, updated_since, limit = client.calls[0]
    assert partition.project_id == "proj-1"
    assert partition.environment_id == "env-prod"
    assert updated_since == now - timedelta(minutes=5)
    assert limit == 10


@pytest.mark.asyncio
async def test_railway_polling_can_enqueue_bounded_backfill_events() -> None:
    now = datetime(2026, 5, 10, 12, 10, tzinfo=UTC)
    since = datetime(2026, 5, 10, 11, 0, tzinfo=UTC)
    client = FakeRailwayClient([_deployment("deploy-1"), _deployment("deploy-2")])
    repo = RecordingRepository()
    runner = RailwayDeployPoller(client, repo, tenant_id="tenant-1", now=lambda: now)

    summary = await runner.run_once(
        [
            RailwayPollingPartition(
                project_id="proj-1",
                environment_id="env-prod",
                service_id="svc-api",
            )
        ],
        dry_run=False,
        limit=1,
        since=since,
    )

    assert summary.fetched_events == 1
    assert summary.enqueued_events == 1
    assert summary.window_start == since
    assert repo.rows[0].tenant_id == "tenant-1"
    assert repo.rows[0].source == "railway"
    assert repo.rows[0].source_event_id == (
        "railway:proj-1:env-prod:svc-api:deploy-1:BUILDING:2026-05-10T12:05:00Z"
    )
    assert repo.rows[0].provenance["visibility_scope"] == {
        "scope": "railway_project_environment",
        "source": "railway",
        "project_id": "proj-1",
        "environment_id": "env-prod",
        "service_id": "svc-api",
        "restricted": True,
    }
    assert client.calls[0][1] == since


@pytest.mark.asyncio
async def test_railway_polling_requires_repository_when_not_dry_run() -> None:
    runner = RailwayDeployPoller(FakeRailwayClient([]))

    with pytest.raises(ValueError, match="repository is required"):
        await runner.run_once(
            [RailwayPollingPartition(project_id="proj-1", environment_id="env-prod")],
            dry_run=False,
        )
