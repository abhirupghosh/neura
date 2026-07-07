"""Tests for the provider-neutral source refresh automation kind."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from neura.automations.kinds.source_refresh import SourceRefresh, SourceRefreshInputs
from neura.automations.registry import KIND_REGISTRY


class _RecordingChat:
    def __init__(self) -> None:
        self.tool_results: list[dict[str, object]] = []

    async def write_tool_result(
        self,
        *,
        call_id: str,
        result: object,
        error: dict[str, object] | None = None,
    ) -> None:
        self.tool_results.append({"call_id": call_id, "result": result, "error": error})


class _FakeIngestRepository:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.events: list[Any] = []

    async def enqueue_event(self, event: Any) -> object:
        if self._fail:
            raise RuntimeError("queue unavailable")
        self.events.append(event)
        return SimpleNamespace(id=len(self.events), source_event_id=event.source_event_id)


def test_source_refresh_kind_registers_public_contract() -> None:
    assert KIND_REGISTRY[("source_refresh", 1)] is SourceRefresh
    assert SourceRefresh.default_tool_grants.mcp_servers == []
    assert SourceRefresh.default_tool_grants.dollar_cap == 0.0


def test_source_refresh_inputs_require_safe_explicit_sources() -> None:
    inputs = SourceRefreshInputs(
        source_key="notion",
        source_keys=["github", "notion"],
        managed_schedule_key="Notion-Meeting-Autofill",
        project_id="project-1",
        repo_full_name="abhirupghosh/neura",
        max_repos=2,
        max_bindings=3,
        max_pages=40,
        max_conversations=50,
        calendar_user_id="calendar-user@abhirupghosh.com",
        calendar_window_days=30,
        max_events=80,
        circleback_window_days=6,
        max_meetings=12,
    )

    assert inputs.source_key == "notion"
    assert inputs.source_keys == ["github", "notion"]
    assert inputs.managed_schedule_key == "notion-meeting-autofill"
    assert inputs.project_id == "project-1"
    assert inputs.repo_full_name == "abhirupghosh/neura"
    assert inputs.max_repos == 2
    assert inputs.max_bindings == 3
    assert inputs.max_pages == 40
    assert inputs.max_conversations == 50
    assert inputs.calendar_user_id == "calendar-user@abhirupghosh.com"
    assert inputs.calendar_window_days == 30
    assert inputs.max_events == 80
    assert inputs.circleback_window_days == 6
    assert inputs.max_meetings == 12
    assert inputs.meeting_participant_domains == []

    meeting_inputs = SourceRefreshInputs(
        source_key="circleback",
        meeting_participant_domains=[
            "Neura.AI",
            "team.abhirupghosh.com",
            "abhirupghosh.com",
        ],
    )

    assert meeting_inputs.meeting_participant_domains == [
        "abhirupghosh.com",
        "team.abhirupghosh.com",
    ]

    with pytest.raises(ValidationError, match="at least one source key is required"):
        SourceRefreshInputs()

    with pytest.raises(ValidationError, match="safe Neura schedule key"):
        SourceRefreshInputs(source_key="notion", managed_schedule_key="/home/abhirup/private")

    with pytest.raises(ValidationError, match="safe Neura project id"):
        SourceRefreshInputs(source_key="github", project_id="/home/abhirup/private")

    with pytest.raises(ValidationError, match="owner/repo"):
        SourceRefreshInputs(source_key="github", repo_full_name="not-a-repo")

    with pytest.raises(ValidationError):
        SourceRefreshInputs(source_key="notion", max_pages=101)

    with pytest.raises(ValidationError):
        SourceRefreshInputs(source_key="slack", max_conversations=1001)

    with pytest.raises(ValidationError, match="safe Microsoft Graph user id"):
        SourceRefreshInputs(source_key="calendar", calendar_user_id="users/private")

    with pytest.raises(ValidationError, match="requires calendar_user_id"):
        SourceRefreshInputs(source_key="calendar")

    with pytest.raises(ValidationError, match="explicit Microsoft Graph user id"):
        SourceRefreshInputs(
            source_key="calendar",
            calendar_user_id="me",
        )
    with pytest.raises(ValidationError, match="worker-backed sources"):
        SourceRefreshInputs(source_key="briefs", ingest_mode="manual_request")

    with pytest.raises(ValidationError, match="worker-backed sources"):
        SourceRefreshInputs(
            source_keys=["github", "knowledge"],
            ingest_mode="manual_request",
            project_id="project-1",
        )

    with pytest.raises(ValidationError):
        SourceRefreshInputs(source_key="calendar", calendar_window_days=366)

    with pytest.raises(ValidationError):
        SourceRefreshInputs(source_key="calendar", max_events=1001)

    with pytest.raises(ValidationError):
        SourceRefreshInputs(source_key="circleback", circleback_window_days=31)

    with pytest.raises(ValidationError):
        SourceRefreshInputs(source_key="circleback", max_meetings=101)

    with pytest.raises(ValidationError, match="safe domains"):
        SourceRefreshInputs(
            source_key="circleback",
            meeting_participant_domains=["/home/abhirup/private"],
        )

    with pytest.raises(ValidationError, match="meeting refresh"):
        SourceRefreshInputs(
            source_key="github",
            meeting_participant_domains=["abhirupghosh.com"],
        )

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        SourceRefreshInputs(
            source_key="notion",
            managed_schedule_key="notion-meeting-autofill",
            prompt="Hermes Gbrain TOKEN must-not-surface",  # type: ignore[call-arg]
        )


async def test_source_refresh_run_returns_metadata_only_brief() -> None:
    chat = _RecordingChat()
    inputs = SourceRefreshInputs(
        source_keys=["notion", "github"],
        managed_schedule_key="notion-meeting-autofill",
    )
    ctx = SimpleNamespace(inputs=inputs, chat=chat)

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert brief.model_dump(mode="json") == {
        "blocks": [
            {
                "type": "source_refresh.status",
                "source_keys": ["notion", "github"],
                "source_labels": ["Notion", "GitHub"],
                "managed_schedule_key": "notion-meeting-autofill",
                "execution_state": "accepted",
                "source_fetch_started": False,
                "ingest_request_recorded": False,
                "ingest_request_count": 0,
                "ingest_request_source_keys": [],
                "persisted_payload": "metadata_only",
            }
        ]
    }
    assert chat.tool_results == [
        {
            "call_id": "source_refresh.accepted",
            "result": brief.blocks[0].model_dump(mode="json"),
            "error": None,
        }
    ]


async def test_source_refresh_non_worker_sources_remain_metadata_only() -> None:
    chat = _RecordingChat()
    repo = _FakeIngestRepository()
    inputs = SourceRefreshInputs(
        source_keys=["briefs", "knowledge", "operations"],
        managed_schedule_key="daily-intelligence",
    )
    ctx = SimpleNamespace(
        automation_id="auto-daily-intelligence",
        automation_run_id="run-daily-intelligence",
        inputs=inputs,
        chat=chat,
        db_pool=repo,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert repo.events == []
    assert brief.model_dump(mode="json") == {
        "blocks": [
            {
                "type": "source_refresh.status",
                "source_keys": ["briefs", "knowledge", "operations"],
                "source_labels": ["Briefs", "Knowledge", "Operations"],
                "managed_schedule_key": "daily-intelligence",
                "execution_state": "accepted",
                "source_fetch_started": False,
                "ingest_request_recorded": False,
                "ingest_request_count": 0,
                "ingest_request_source_keys": [],
                "persisted_payload": "metadata_only",
            }
        ]
    }
    assert chat.tool_results == [
        {
            "call_id": "source_refresh.accepted",
            "result": brief.blocks[0].model_dump(mode="json"),
            "error": None,
        }
    ]


async def test_source_refresh_manual_request_enqueues_supported_metadata_only_events() -> None:
    chat = _RecordingChat()
    repo = _FakeIngestRepository()
    inputs = SourceRefreshInputs(
        source_keys=["github", "linear", "notion", "slack"],
        managed_schedule_key="github-pr-comment-ingest",
        ingest_mode="manual_request",
        project_id="project-1",
        repo_full_name="abhirupghosh/neura",
        max_bindings=2,
        max_conversations=25,
    )
    ctx = SimpleNamespace(
        automation_id="auto-github-refresh",
        automation_run_id="run-github-refresh",
        inputs=inputs,
        chat=chat,
        db_pool=repo,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert len(repo.events) == 4
    github_event = repo.events[0]
    linear_event = repo.events[1]
    notion_event = repo.events[2]
    slack_event = repo.events[3]
    assert github_event.source == "github"
    assert linear_event.source == "linear"
    assert notion_event.source == "notion"
    assert slack_event.source == "slack"
    assert github_event.event_type == "manual_refresh_request"
    assert linear_event.event_type == "manual_refresh_request"
    assert notion_event.event_type == "manual_refresh_request"
    assert slack_event.event_type == "manual_refresh_request"
    assert github_event.status == "manual_request"
    assert linear_event.status == "manual_request"
    assert notion_event.status == "manual_request"
    assert slack_event.status == "manual_request"
    assert github_event.source_event_id == "github:manual_refresh_request:run-github-refresh:github"
    assert linear_event.source_event_id == "linear:manual_refresh_request:run-github-refresh:linear"
    assert notion_event.source_event_id == "notion:manual_refresh_request:run-github-refresh:notion"
    assert slack_event.source_event_id == "slack:manual_refresh_request:run-github-refresh:slack"
    assert github_event.source_ref == "neura:source_refresh:github"
    assert linear_event.source_ref == "neura:source_refresh:linear"
    assert notion_event.source_ref == "neura:source_refresh:notion"
    assert slack_event.source_ref == "neura:source_refresh:slack"
    assert github_event.payload == {
        "normalized_event": {
            "source": "github",
            "event_type": "manual_refresh_request",
            "action": "requested",
            "payload": {
                "source_key": "github",
                "managed_schedule_key": "github-pr-comment-ingest",
                "project_id": "project-1",
                "repo_full_name": "abhirupghosh/neura",
                "max_repos": 1,
                "requested_at": github_event.payload["request"]["requested_at"],
            },
        },
        "request": {
            "source_key": "github",
            "managed_schedule_key": "github-pr-comment-ingest",
            "project_id": "project-1",
            "repo_full_name": "abhirupghosh/neura",
            "max_repos": 1,
            "requested_at": github_event.payload["request"]["requested_at"],
        },
    }
    assert linear_event.payload["request"] == {
        "source_key": "linear",
        "managed_schedule_key": "github-pr-comment-ingest",
        "project_id": "project-1",
        "max_bindings": 2,
        "requested_at": linear_event.payload["request"]["requested_at"],
    }
    assert notion_event.payload["request"] == {
        "source_key": "notion",
        "managed_schedule_key": "github-pr-comment-ingest",
        "project_id": "project-1",
        "max_bindings": 2,
        "max_pages": 25,
        "requested_at": notion_event.payload["request"]["requested_at"],
    }
    assert slack_event.payload["request"] == {
        "source_key": "slack",
        "managed_schedule_key": "github-pr-comment-ingest",
        "project_id": "project-1",
        "max_conversations": 25,
        "requested_at": slack_event.payload["request"]["requested_at"],
    }
    assert github_event.provenance == {
        "adapter": "source_refresh",
        "source_key": "github",
        "source_event_id": "github:manual_refresh_request:run-github-refresh:github",
        "source_ref": "neura:source_refresh:github",
        "automation_kind": "source_refresh",
        "automation_id": "auto-github-refresh",
        "automation_run_id": "run-github-refresh",
        "managed_schedule_key": "github-pr-comment-ingest",
        "project_id": "project-1",
        "repo_full_name": "abhirupghosh/neura",
        "max_repos": 1,
        "data_classification": "metadata_only",
    }
    assert linear_event.provenance["source_key"] == "linear"
    assert linear_event.provenance["source_ref"] == "neura:source_refresh:linear"
    assert linear_event.provenance["max_bindings"] == 2
    assert "repo_full_name" not in linear_event.provenance
    assert "max_repos" not in linear_event.provenance
    assert notion_event.provenance["source_key"] == "notion"
    assert notion_event.provenance["source_ref"] == "neura:source_refresh:notion"
    assert notion_event.provenance["max_bindings"] == 2
    assert notion_event.provenance["max_pages"] == 25
    assert "repo_full_name" not in notion_event.provenance
    assert "max_repos" not in notion_event.provenance
    assert slack_event.provenance["source_key"] == "slack"
    assert slack_event.provenance["source_ref"] == "neura:source_refresh:slack"
    assert slack_event.provenance["max_conversations"] == 25
    assert "repo_full_name" not in slack_event.provenance
    assert "max_repos" not in slack_event.provenance
    assert "max_bindings" not in slack_event.provenance
    assert "max_pages" not in slack_event.provenance
    assert brief.model_dump(mode="json") == {
        "blocks": [
            {
                "type": "source_refresh.status",
                "source_keys": ["github", "linear", "notion", "slack"],
                "source_labels": ["GitHub", "Linear", "Notion", "Slack"],
                "managed_schedule_key": "github-pr-comment-ingest",
                "execution_state": "accepted",
                "source_fetch_started": False,
                "ingest_request_recorded": True,
                "ingest_request_count": 4,
                "ingest_request_source_keys": ["github", "linear", "notion", "slack"],
                "persisted_payload": "metadata_only",
            }
        ]
    }
    assert chat.tool_results[0] == {
        "call_id": "source_refresh.github.ingest_request",
        "result": {
            "source_key": "github",
            "event_type": "manual_refresh_request",
            "recorded": True,
        },
        "error": None,
    }
    assert chat.tool_results[1] == {
        "call_id": "source_refresh.linear.ingest_request",
        "result": {
            "source_key": "linear",
            "event_type": "manual_refresh_request",
            "recorded": True,
        },
        "error": None,
    }
    assert chat.tool_results[2] == {
        "call_id": "source_refresh.notion.ingest_request",
        "result": {
            "source_key": "notion",
            "event_type": "manual_refresh_request",
            "recorded": True,
        },
        "error": None,
    }
    assert chat.tool_results[3] == {
        "call_id": "source_refresh.slack.ingest_request",
        "result": {
            "source_key": "slack",
            "event_type": "manual_refresh_request",
            "recorded": True,
        },
        "error": None,
    }
    assert chat.tool_results[4]["call_id"] == "source_refresh.accepted"


async def test_source_refresh_manual_request_enqueues_calendar_event_scope() -> None:
    chat = _RecordingChat()
    repo = _FakeIngestRepository()
    inputs = SourceRefreshInputs(
        source_key="calendar",
        managed_schedule_key="calendar-refresh",
        ingest_mode="manual_request",
        calendar_user_id="calendar-user@abhirupghosh.com",
        calendar_window_days=14,
        max_events=20,
    )
    ctx = SimpleNamespace(
        automation_id="auto-calendar-refresh",
        automation_run_id="run-calendar-refresh",
        inputs=inputs,
        chat=chat,
        db_pool=repo,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert len(repo.events) == 1
    event = repo.events[0]
    assert event.source == "calendar"
    assert event.event_type == "manual_refresh_request"
    assert event.source_event_id == "calendar:manual_refresh_request:run-calendar-refresh:calendar"
    assert event.source_ref == "neura:source_refresh:calendar"
    assert event.payload["request"] == {
        "source_key": "calendar",
        "managed_schedule_key": "calendar-refresh",
        "project_id": None,
        "calendar_user_id": "calendar-user@abhirupghosh.com",
        "calendar_window_days": 14,
        "max_events": 20,
        "requested_at": event.payload["request"]["requested_at"],
    }
    assert event.provenance == {
        "adapter": "source_refresh",
        "source_key": "calendar",
        "source_event_id": "calendar:manual_refresh_request:run-calendar-refresh:calendar",
        "source_ref": "neura:source_refresh:calendar",
        "automation_kind": "source_refresh",
        "automation_id": "auto-calendar-refresh",
        "automation_run_id": "run-calendar-refresh",
        "managed_schedule_key": "calendar-refresh",
        "project_id": None,
        "calendar_user_id": "calendar-user@abhirupghosh.com",
        "calendar_window_days": 14,
        "max_events": 20,
        "data_classification": "metadata_only",
    }
    assert brief.model_dump(mode="json")["blocks"][0]["ingest_request_source_keys"] == ["calendar"]
    assert chat.tool_results[0] == {
        "call_id": "source_refresh.calendar.ingest_request",
        "result": {
            "source_key": "calendar",
            "event_type": "manual_refresh_request",
            "recorded": True,
        },
        "error": None,
    }


async def test_source_refresh_manual_request_enqueues_circleback_meeting_scope() -> None:
    chat = _RecordingChat()
    repo = _FakeIngestRepository()
    inputs = SourceRefreshInputs(
        source_key="circleback",
        managed_schedule_key="circleback-incremental-import",
        ingest_mode="manual_request",
        circleback_window_days=5,
        max_meetings=10,
        meeting_participant_domains=["Neura.AI", "team.abhirupghosh.com"],
    )
    ctx = SimpleNamespace(
        automation_id="auto-circleback-refresh",
        automation_run_id="run-circleback-refresh",
        inputs=inputs,
        chat=chat,
        db_pool=repo,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert len(repo.events) == 1
    event = repo.events[0]
    assert event.source == "circleback"
    assert event.event_type == "manual_refresh_request"
    assert (
        event.source_event_id
        == "circleback:manual_refresh_request:run-circleback-refresh:circleback"
    )
    assert event.source_ref == "neura:source_refresh:circleback"
    assert event.payload["request"] == {
        "source_key": "circleback",
        "managed_schedule_key": "circleback-incremental-import",
        "project_id": None,
        "circleback_window_days": 5,
        "max_meetings": 10,
        "meeting_participant_domains": ["abhirupghosh.com", "team.abhirupghosh.com"],
        "requested_at": event.payload["request"]["requested_at"],
    }
    assert event.provenance == {
        "adapter": "source_refresh",
        "source_key": "circleback",
        "source_event_id": "circleback:manual_refresh_request:run-circleback-refresh:circleback",
        "source_ref": "neura:source_refresh:circleback",
        "automation_kind": "source_refresh",
        "automation_id": "auto-circleback-refresh",
        "automation_run_id": "run-circleback-refresh",
        "managed_schedule_key": "circleback-incremental-import",
        "project_id": None,
        "circleback_window_days": 5,
        "max_meetings": 10,
        "meeting_participant_domain_count": 2,
        "data_classification": "metadata_only",
    }
    assert "meeting_participant_domains" not in event.provenance
    assert brief.model_dump(mode="json")["blocks"][0]["ingest_request_source_keys"] == [
        "circleback"
    ]
    assert chat.tool_results[0] == {
        "call_id": "source_refresh.circleback.ingest_request",
        "result": {
            "source_key": "circleback",
            "event_type": "manual_refresh_request",
            "recorded": True,
        },
        "error": None,
    }


async def test_source_refresh_manual_request_degrades_without_ingest_repository() -> None:
    chat = _RecordingChat()
    inputs = SourceRefreshInputs(source_key="github", ingest_mode="manual_request")
    ctx = SimpleNamespace(
        automation_id="auto-github-refresh",
        automation_run_id="run-github-refresh",
        inputs=inputs,
        chat=chat,
        db_pool=None,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert brief.model_dump(mode="json")["blocks"][0]["ingest_request_count"] == 0
    assert chat.tool_results[0] == {
        "call_id": "source_refresh.ingest_request",
        "result": {"requested_source_keys": ["github"], "recorded": 0},
        "error": {"type": "ingest_repository_missing"},
    }


async def test_source_refresh_manual_request_degrades_without_db_pool_attribute() -> None:
    chat = _RecordingChat()
    inputs = SourceRefreshInputs(source_key="github", ingest_mode="manual_request")
    ctx = SimpleNamespace(
        automation_id="auto-github-refresh",
        automation_run_id="run-github-refresh",
        inputs=inputs,
        chat=chat,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert brief.model_dump(mode="json")["blocks"][0]["ingest_request_count"] == 0
    assert chat.tool_results[0]["error"] == {"type": "ingest_repository_missing"}


async def test_source_refresh_manual_request_repo_failure_does_not_fail_brief() -> None:
    chat = _RecordingChat()
    repo = _FakeIngestRepository(fail=True)
    inputs = SourceRefreshInputs(source_key="github", ingest_mode="manual_request")
    ctx = SimpleNamespace(
        automation_id="auto-github-refresh",
        automation_run_id="run-github-refresh",
        inputs=inputs,
        chat=chat,
        db_pool=repo,
    )

    brief = await SourceRefresh().run(ctx)  # type: ignore[arg-type]

    assert repo.events == []
    assert brief.model_dump(mode="json")["blocks"][0]["ingest_request_count"] == 0
    assert chat.tool_results[0] == {
        "call_id": "source_refresh.github.ingest_request",
        "result": {
            "source_key": "github",
            "event_type": "manual_refresh_request",
        },
        "error": {"type": "ingest_request_failed"},
    }
    assert chat.tool_results[1]["call_id"] == "source_refresh.accepted"
