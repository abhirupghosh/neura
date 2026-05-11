"""Tests for Phase 1 live polling bootstrap wiring."""

from __future__ import annotations

from neura.config import Settings
from neura.ingest.phase1_polling import (
    figma_scopes_from_settings,
    railway_partitions_from_settings,
    start_phase1_polling_tasks,
)


class AppContext:
    ingest_event_repo = object()


def test_phase1_polling_scope_builders_require_real_boundaries() -> None:
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test",
        FIGMA_ACCESS_TOKEN="figma-token",
        FIGMA_TEAM_ID="team-1",
        FIGMA_PROJECT_IDS="project-1, project-2",
        FIGMA_FILE_KEYS="file-1",
        RAILWAY_API_TOKEN="railway-token",
        RAILWAY_PROJECT_ID="project-r",
        RAILWAY_ENVIRONMENT_ID="env-r",
        RAILWAY_SERVICE_IDS="svc-1, svc-2",
    )

    figma_scopes = figma_scopes_from_settings(settings)
    railway_partitions = railway_partitions_from_settings(settings)

    assert len(figma_scopes) == 1
    assert figma_scopes[0].team_id == "team-1"
    assert figma_scopes[0].project_ids == ("project-1", "project-2")
    assert figma_scopes[0].file_keys == ("file-1",)
    assert [partition.service_id for partition in railway_partitions] == ["svc-1", "svc-2"]


def test_phase1_polling_does_not_start_without_configured_scopes() -> None:
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test",
        FIGMA_ACCESS_TOKEN="figma-token",
        RAILWAY_API_TOKEN="railway-token",
    )

    assert start_phase1_polling_tasks(AppContext(), settings) == []
