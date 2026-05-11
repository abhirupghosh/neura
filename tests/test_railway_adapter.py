"""Tests for the Railway deployment ingest adapter."""

from __future__ import annotations

from neura.ingest.models import IngestEventDraft
from neura.server.adapters.railway import (
    build_railway_ingest_event,
    parse_railway_deployment_event,
    record_railway_ingest_event,
)


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


def _deployment_payload() -> dict:
    return {
        "id": "deploy-1",
        "status": "SUCCESS",
        "createdAt": "2026-05-10T12:00:00Z",
        "updatedAt": "2026-05-10T12:05:00Z",
        "url": "https://railway.app/project/proj-1/service/svc-1/deployments/deploy-1",
        "project": {"id": "proj-1", "name": "neura"},
        "environment": {"id": "env-prod", "name": "production"},
        "service": {"id": "svc-api", "name": "neura-api"},
        "creator": {
            "id": "actor-1",
            "name": "Alice Builder",
            "email": "alice@abhirupghosh.com",
        },
        "meta": {
            "commitSha": "abc123",
            "commitMessage": "Ship deploy ingest",
            "branch": "main",
            "repo": "abhirupghosh/neura",
        },
    }


def test_parse_railway_deployment_event_keeps_project_environment_scope() -> None:
    event = parse_railway_deployment_event(_deployment_payload())

    assert event.source == "railway"
    assert event.event_type == "deployment"
    assert event.action == "success"
    assert event.repo_owner == "abhirupghosh"
    assert event.repo_name == "neura"
    assert event.sender == "alice@abhirupghosh.com"
    assert event.payload["project_id"] == "proj-1"
    assert event.payload["environment_id"] == "env-prod"
    assert event.payload["service_id"] == "svc-api"
    assert event.payload["deployment_id"] == "deploy-1"
    assert event.payload["status"] == "SUCCESS"
    assert event.payload["commit"] == {
        "sha": "abc123",
        "message": "Ship deploy ingest",
        "branch": "main",
    }
    assert event.payload["repository"] == {
        "full_name": "abhirupghosh/neura",
        "branch": "main",
    }
    assert event.payload["visibility_scope"] == {
        "scope": "railway_project_environment",
        "source": "railway",
        "project_id": "proj-1",
        "environment_id": "env-prod",
        "service_id": "svc-api",
        "restricted": True,
    }


def test_build_railway_ingest_event_wraps_normalized_event_and_provenance() -> None:
    row = build_railway_ingest_event(_deployment_payload(), tenant_id="tenant-1")

    assert row.tenant_id == "tenant-1"
    assert row.source == "railway"
    assert row.event_type == "deployment"
    assert (
        row.source_event_id
        == "railway:proj-1:env-prod:svc-api:deploy-1:SUCCESS:2026-05-10T12:05:00Z"
    )
    assert row.source_ref == "https://railway.app/project/proj-1/service/svc-1/deployments/deploy-1"
    assert row.payload["normalized_event"]["source"] == "railway"
    assert row.payload["raw_event"]["id"] == "deploy-1"
    assert row.provenance["adapter"] == "railway"
    assert row.provenance["deployment_id"] == "deploy-1"
    assert row.provenance["commit"]["sha"] == "abc123"
    assert row.provenance["visibility_scope"]["scope"] == "railway_project_environment"


async def test_record_railway_ingest_event_uses_repository() -> None:
    repo = RecordingIngestRepository()

    await record_railway_ingest_event(_deployment_payload(), repo)

    assert len(repo.rows) == 1
    assert repo.rows[0].source == "railway"
