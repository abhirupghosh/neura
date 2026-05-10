"""Tests for Figma polling and backfill seam."""

from __future__ import annotations

import pytest

from neura.figma.polling import (
    FIGMA_POLL_INTERVAL_SECONDS,
    FigmaPollingRunner,
    FigmaPollingScope,
)
from neura.ingest.models import IngestEventDraft


class FakeFigmaClient:
    def __init__(self) -> None:
        self.project_files = {
            "project-1": [
                {"key": "file-1", "name": "Neura V1", "last_modified": "2026-05-10T12:00:00Z"}
            ]
        }
        self.files = {
            "file-1": {
                "name": "Neura V1",
                "last_modified": "2026-05-10T12:03:00Z",
                "user": {"id": "designer-1", "handle": "Sapna"},
            }
        }
        self.comments = {
            "file-1": [
                {
                    "id": "comment-1",
                    "node_id": "1:2",
                    "created_at": "2026-05-10T12:04:00Z",
                    "user": {"id": "designer-2", "handle": "Naveen"},
                }
            ]
        }
        self.versions = {
            "file-1": [
                {
                    "id": "version-1",
                    "created_at": "2026-05-10T12:05:00Z",
                    "user": {"id": "designer-1", "handle": "Sapna"},
                }
            ]
        }
        self.calls: list[tuple[str, str, int | None]] = []

    async def list_project_files(self, project_id: str, *, limit: int) -> list[dict]:
        self.calls.append(("list_project_files", project_id, limit))
        return self.project_files.get(project_id, [])[:limit]

    async def fetch_file(self, file_key: str) -> dict:
        self.calls.append(("fetch_file", file_key, None))
        return self.files[file_key]

    async def fetch_comments(self, file_key: str, *, limit: int) -> list[dict]:
        self.calls.append(("fetch_comments", file_key, limit))
        return self.comments.get(file_key, [])[:limit]

    async def fetch_versions(self, file_key: str, *, limit: int) -> list[dict]:
        self.calls.append(("fetch_versions", file_key, limit))
        return self.versions.get(file_key, [])[:limit]

    async def aclose(self) -> None:
        return None


class RecordingRepository:
    def __init__(self) -> None:
        self.rows: list[IngestEventDraft] = []

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventDraft:
        self.rows.append(event)
        return event


@pytest.mark.asyncio
async def test_figma_polling_dry_run_fetches_without_enqueueing() -> None:
    client = FakeFigmaClient()
    repo = RecordingRepository()
    runner = FigmaPollingRunner(client, repo)

    summary = await runner.run(
        [FigmaPollingScope(team_id="team-1", project_ids=("project-1",))],
        dry_run=True,
        max_files_per_project=10,
        max_comments_per_file=10,
        max_versions_per_file=10,
    )

    assert summary.to_dict() == {
        "source": "figma",
        "dry_run": True,
        "interval_seconds": FIGMA_POLL_INTERVAL_SECONDS,
        "scopes": 1,
        "fetched_events": 3,
        "enqueued_events": 0,
        "event_ids": [
            "figma:update:file-1:2026-05-10T12:03:00+00:00",
            "figma:comment:file-1:comment-1:2026-05-10T12:04:00+00:00",
            "figma:version:file-1:version-1",
        ],
    }
    assert repo.rows == []
    assert client.calls == [
        ("list_project_files", "project-1", 10),
        ("fetch_file", "file-1", None),
        ("fetch_comments", "file-1", 10),
        ("fetch_versions", "file-1", 10),
    ]


@pytest.mark.asyncio
async def test_figma_polling_can_enqueue_explicit_file_without_comments_or_versions() -> None:
    client = FakeFigmaClient()
    repo = RecordingRepository()
    runner = FigmaPollingRunner(client, repo, tenant_id="tenant-1")

    summary = await runner.run(
        [
            FigmaPollingScope(
                team_id="team-1",
                file_keys=("file-1",),
                include_comments=False,
                include_versions=False,
            )
        ],
        dry_run=False,
    )

    assert summary.fetched_events == 1
    assert summary.enqueued_events == 1
    assert repo.rows[0].tenant_id == "tenant-1"
    assert repo.rows[0].source == "figma"
    assert repo.rows[0].source_ref == "figma/files/file-1"
    assert repo.rows[0].provenance["visibility_scope"] == {
        "scope": "figma_file",
        "source": "figma",
        "team_id": "team-1",
        "project_id": "",
        "file_key": "file-1",
        "restricted": True,
    }


@pytest.mark.asyncio
async def test_figma_polling_requires_repository_when_not_dry_run() -> None:
    runner = FigmaPollingRunner(FakeFigmaClient())

    with pytest.raises(ValueError, match="repository is required"):
        await runner.run(
            [FigmaPollingScope(team_id="team-1", file_keys=("file-1",))],
            dry_run=False,
        )


def test_figma_polling_scope_is_bounded_to_configured_projects_or_files() -> None:
    with pytest.raises(ValueError, match="at least one project_id or file_key"):
        FigmaPollingScope(team_id="team-1").validate()

    with pytest.raises(ValueError, match="team_id"):
        FigmaPollingScope(team_id="", file_keys=("file-1",)).validate()
