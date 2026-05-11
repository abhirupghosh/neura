"""Tests for the Figma ingest adapter."""

from __future__ import annotations

from neura.ingest.models import IngestEventDraft
from neura.server.adapters.figma import (
    build_figma_ingest_event,
    parse_figma_event,
    record_figma_ingest_event,
)


class RecordingIngestRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


def test_parse_figma_file_update_keeps_file_visibility_scope() -> None:
    event = {
        "key": "file-1",
        "name": "Neura V1",
        "last_modified": "2026-05-10T12:00:00Z",
        "user": {"id": "user-1", "handle": "Sapna"},
    }

    normalized = parse_figma_event(
        event,
        kind="update",
        team_id="team-1",
        project_id="project-1",
    )

    assert normalized.source == "figma"
    assert normalized.event_type == "figma_update"
    assert normalized.action == "updated"
    assert normalized.repo_owner == "team-1"
    assert normalized.repo_name == "file/file-1"
    assert normalized.sender == "user-1"
    assert normalized.payload["team_id"] == "team-1"
    assert normalized.payload["project_id"] == "project-1"
    assert normalized.payload["file_key"] == "file-1"
    assert normalized.payload["source_ref"] == "figma/files/file-1"
    assert normalized.payload["updated_at"] == "2026-05-10T12:00:00+00:00"
    assert normalized.payload["actor"] == {"id": "user-1", "handle": "Sapna", "email": ""}
    assert normalized.payload["visibility_scope"] == {
        "scope": "figma_file",
        "source": "figma",
        "team_id": "team-1",
        "project_id": "project-1",
        "file_key": "file-1",
        "restricted": True,
    }


def test_parse_figma_comment_includes_node_comment_and_actor_metadata() -> None:
    event = {
        "id": "comment-1",
        "node_id": "12:34",
        "message": "Use the dense layout",
        "created_at": "2026-05-10T12:01:00Z",
        "user": {"id": "user-2", "handle": "Naveen", "email": "naveen@abhirupghosh.com"},
    }

    normalized = parse_figma_event(
        event,
        kind="comment",
        team_id="team-1",
        project_id="project-1",
        file_key="file-1",
    )

    assert normalized.event_type == "figma_comment"
    assert normalized.action == "polled"
    assert normalized.payload["node_id"] == "12:34"
    assert normalized.payload["comment_id"] == "comment-1"
    assert normalized.payload["actor"]["email"] == "naveen@abhirupghosh.com"
    assert normalized.payload["source_ref"] == "figma/files/file-1/comments/comment-1"
    assert normalized.payload["visibility_scope"]["scope"] == "figma_file"


def test_build_figma_ingest_event_wraps_normalized_event_and_provenance() -> None:
    event = {
        "id": "version-1",
        "label": "handoff",
        "created_at": "2026-05-10T12:02:00Z",
        "user": {"id": "user-1", "handle": "Sapna"},
    }

    row = build_figma_ingest_event(
        event,
        kind="version",
        team_id="team-1",
        project_id="project-1",
        file_key="file-1",
    )

    assert row.tenant_id == "platform"
    assert row.source == "figma"
    assert row.event_type == "figma_version"
    assert row.source_event_id == "figma:version:file-1:version-1"
    assert row.source_ref == "figma/files/file-1/versions/version-1"
    assert row.payload["normalized_event"]["source"] == "figma"
    assert row.payload["raw_event"] is event
    assert row.provenance["adapter"] == "figma"
    assert row.provenance["team_id"] == "team-1"
    assert row.provenance["project_id"] == "project-1"
    assert row.provenance["file_key"] == "file-1"
    assert row.provenance["version_id"] == "version-1"
    assert row.provenance["visibility_scope"]["scope"] == "figma_file"


async def test_record_figma_ingest_event_uses_repository() -> None:
    repo = RecordingIngestRepository()
    event = {"key": "file-1", "last_modified": "2026-05-10T12:00:00Z"}

    await record_figma_ingest_event(
        event,
        repo,
        kind="update",
        team_id="team-1",
        project_id="project-1",
    )

    assert len(repo.rows) == 1
    assert repo.rows[0].source == "figma"
    assert repo.rows[0].source_event_id == "figma:update:file-1:2026-05-10T12:00:00+00:00"


def test_figma_unknown_visibility_is_restricted_not_workspace_wide() -> None:
    normalized = parse_figma_event({}, kind="file")

    assert normalized.payload["visibility_scope"] == {
        "scope": "figma_unknown",
        "source": "figma",
        "restricted": True,
    }
