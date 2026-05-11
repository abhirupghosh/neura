"""Tests for Phase 3 Meeting Intelligence seams."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from neura.meetings import MeetingIntelligenceService
from neura.meetings.slack_templates import (
    build_pre_meeting_brief_blocks,
    pre_meeting_brief_fallback_text,
)


class RecordingSlackClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def post_blocks(
        self,
        *,
        channel: str,
        text: str,
        blocks: list[dict[str, Any]],
        thread_ts: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "channel": channel,
                "text": text,
                "blocks": blocks,
                "thread_ts": thread_ts,
            }
        )
        return {"ok": True, "channel": channel, "ts": "1710000000.000100"}


class RecordingLinearConfigRepo:
    async def get_workspace_api_key(self) -> str:
        return "linear-token"


class RecordingLinearClient:
    calls: list[dict[str, Any]] = []

    def __init__(self, token: str) -> None:
        self.token = token

    async def create_issue(self, input_data: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"token": self.token, "input": input_data})
        return {
            "success": True,
            "issue": {
                "id": "linear-issue-1",
                "identifier": "NEURA-123",
                "title": input_data["title"],
                "url": "https://linear.app/platform/issue/NEURA-123/identity-resolver",
                "state": {"name": "Triage"},
                "labels": {"nodes": [{"name": "from-neura"}]},
            },
        }


class RecordingMeetingRepository:
    def __init__(self) -> None:
        self.meetings: dict[tuple[str, str], dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_meeting(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        asker_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        self.calls.append(
            (
                "get_meeting",
                {
                    "tenant_id": tenant_id,
                    "meeting_id": meeting_id,
                    "asker_user_id": asker_user_id,
                },
            )
        )
        meeting = self.meetings.get((tenant_id, meeting_id))
        return json.loads(json.dumps(meeting)) if meeting is not None else None

    async def upsert_meeting(self, *, tenant_id: str, meeting: dict[str, Any]) -> None:
        self.calls.append(("upsert_meeting", {"tenant_id": tenant_id, "meeting": meeting}))
        self.meetings[(tenant_id, str(meeting["id"]))] = json.loads(json.dumps(meeting))

    async def list_meetings_starting_between(
        self,
        *,
        tenant_id: str,
        starts_after: datetime,
        starts_before: datetime,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            (
                "list_meetings_starting_between",
                {
                    "tenant_id": tenant_id,
                    "starts_after": starts_after.isoformat(),
                    "starts_before": starts_before.isoformat(),
                },
            )
        )
        meetings = []
        for row_tenant_id, _meeting_id in self.meetings:
            if row_tenant_id != tenant_id:
                continue
            meeting = self.meetings[(row_tenant_id, _meeting_id)]
            starts_at = datetime.fromisoformat(str(meeting["starts_at"]))
            if starts_after <= starts_at <= starts_before:
                meetings.append(json.loads(json.dumps(meeting)))
        return meetings


class RecordingMeetingPreferencesRepository:
    def __init__(self) -> None:
        self.preferences: dict[tuple[str, str], bool] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_briefs_enabled(self, *, tenant_id: str, user_id: str) -> bool | None:
        self.calls.append(("get_briefs_enabled", {"tenant_id": tenant_id, "user_id": user_id}))
        return self.preferences.get((tenant_id, user_id))

    async def set_briefs_enabled(self, *, tenant_id: str, user_id: str, enabled: bool) -> None:
        self.calls.append(
            (
                "set_briefs_enabled",
                {"tenant_id": tenant_id, "user_id": user_id, "enabled": enabled},
            )
        )
        self.preferences[(tenant_id, user_id)] = enabled


@pytest.mark.asyncio
async def test_meeting_ingest_seeds_meeting_with_action_loop_context() -> None:
    service = MeetingIntelligenceService()

    result = await service.run_now(
        name="meeting-ingest",
        tenant_id="tenant-e2e",
        args={
            "meeting_id": "phase3-identity-resolver",
            "minutes": (
                "Decision: keep write-back gated.\n"
                "TODO: Priya to confirm pricing by Tuesday."
            ),
        },
    )
    meeting = await service.get_meeting(meeting_id="phase3-identity-resolver")

    assert result["status"] == "completed"
    assert result["processed"] == 1
    assert meeting["tenant_id"] == "tenant-e2e"
    assert meeting["minutes"] == (
        "Decision: keep write-back gated.\nTODO: Priya to confirm pricing by Tuesday."
    )
    assert meeting["action_items"][0]["id"] == "action-priya-to-confirm-pricing-by-tuesday"
    assert meeting["action_items"][0]["title"] == "Priya to confirm pricing by Tuesday"
    assert meeting["action_items"][0]["assignee"] == "Priya"
    assert meeting["action_items"][0]["due"] == "Tuesday"
    assert {link["source_system"] for link in meeting["source_links"]} == {"notion", "slack"}


@pytest.mark.asyncio
async def test_meeting_ingest_is_idempotent_for_extracted_actions() -> None:
    service = MeetingIntelligenceService()
    args = {
        "meeting_id": "phase3-identity-resolver",
        "minutes": "TODO: Priya to confirm pricing by Tuesday.",
    }

    await service.run_now(name="meeting-ingest", tenant_id="tenant-e2e", args=args)
    await service.run_now(name="meeting-ingest", tenant_id="tenant-e2e", args=args)
    meeting = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
    )

    assert [action["id"] for action in meeting["action_items"]] == [
        "action-priya-to-confirm-pricing-by-tuesday"
    ]


@pytest.mark.asyncio
async def test_meeting_ingest_preserves_reviewed_extracted_action_state() -> None:
    service = MeetingIntelligenceService()
    args = {
        "meeting_id": "phase3-identity-resolver",
        "minutes": "TODO: Priya to confirm pricing by Tuesday.",
    }

    await service.run_now(name="meeting-ingest", tenant_id="tenant-e2e", args=args)
    await service.approve_action_item(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        action_item_id="action-priya-to-confirm-pricing-by-tuesday",
    )
    await service.run_now(name="meeting-ingest", tenant_id="tenant-e2e", args=args)
    meeting = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
    )

    assert meeting["action_items"][0]["status"] == "approved"
    assert meeting["action_items"][0]["linear_issue"]["identifier"] == "NEURA-DRAFT-1"


@pytest.mark.asyncio
async def test_meeting_state_persists_through_repository() -> None:
    repo = RecordingMeetingRepository()
    service = MeetingIntelligenceService(meeting_repository=repo)

    await service.run_now(
        name="meeting-ingest",
        tenant_id="tenant-e2e",
        args={
            "meeting_id": "phase3-identity-resolver",
            "title": "Repository-backed meeting",
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
            "source_links": [{"label": "Slack canvas", "source_system": "slack"}],
        },
    )
    approved = await service.approve_action_item(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )
    reloaded = await MeetingIntelligenceService(meeting_repository=repo).get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
    )

    assert approved["action_item"]["status"] == "approved"
    assert reloaded["title"] == "Repository-backed meeting"
    assert reloaded["action_items"][0]["status"] == "approved"
    assert reloaded["action_items"][0]["linear_issue"]["identifier"] == "NEURA-DRAFT-1"
    assert [name for name, _payload in repo.calls].count("upsert_meeting") == 2


@pytest.mark.asyncio
async def test_pre_meeting_brief_posts_blocks_and_low_data_copy() -> None:
    slack = RecordingSlackClient()
    service = MeetingIntelligenceService(slack_client=slack)

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={
            "meeting_id": "phase3-identity-resolver",
            "user_id": "person-priya-acme",
            "slack_channel": "D123",
            "low_data": True,
        },
    )

    assert result["delivered"] == 1
    assert result["suppressed"] == 0
    assert result["delivery_status"] == "delivered"
    assert result["brief"]["low_data"] is True
    assert "We're still learning about Priya" in result["blocks"][2]["text"]["text"]
    assert slack.calls[0]["channel"] == "D123"
    assert slack.calls[0]["blocks"] == result["blocks"]


@pytest.mark.asyncio
async def test_pre_meeting_brief_cron_scans_seeded_calendar_events() -> None:
    slack = RecordingSlackClient()
    service = MeetingIntelligenceService(slack_client=slack)
    now = datetime(2030, 1, 1, 17, 54, tzinfo=UTC)
    await service.seed_test_data(
        tenant_id="tenant-e2e",
        scenario="outlook-calendar-event",
        args={
            "meeting_id": "calendar-event-1",
            "starts_at": (now + timedelta(minutes=6)).isoformat(),
            "user_id": "person-priya-acme",
            "slack_channel": "D123",
        },
    )

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"now": now.isoformat(), "window_minutes": 30},
    )

    assert result["delivered"] == 1
    assert result["suppressed"] == 0
    assert result["delivery_status"] == "delivered"
    assert len(result["results"]) == 1
    assert result["results"][0]["brief"]["meeting_id"] == "calendar-event-1"
    assert [block["type"] for block in result["blocks"]] == [
        "header",
        "context",
        "section",
        "context",
        "actions",
    ]
    assert slack.calls[0]["channel"] == "D123"


@pytest.mark.asyncio
async def test_pre_meeting_brief_cron_scans_repository_backed_meetings() -> None:
    slack = RecordingSlackClient()
    repo = RecordingMeetingRepository()
    now = datetime(2030, 1, 1, 17, 54, tzinfo=UTC)
    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "repo-calendar-event",
            "title": "Repository calendar event",
            "starts_at": (now + timedelta(minutes=5)).isoformat(),
            "duration_minutes": 30,
            "location": "Zoom",
            "attendees": [
                {
                    "id": "person-priya-acme",
                    "name": "Priya from Acme",
                    "slack_channel": "D456",
                }
            ],
            "brief": {
                "opener": "Quick context check before the meeting?",
                "bullets": ["Repository-backed event", "Slack DM fan-out", "Brief scan"],
            },
            "source_links": [],
        },
    )
    service = MeetingIntelligenceService(slack_client=slack, meeting_repository=repo)

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"now": now.isoformat(), "window_minutes": 30},
    )

    assert result["delivered"] == 1
    assert result["results"][0]["brief"]["meeting_id"] == "repo-calendar-event"
    assert slack.calls[0]["channel"] == "D456"
    assert "list_meetings_starting_between" in [name for name, _payload in repo.calls]


@pytest.mark.asyncio
async def test_pre_meeting_brief_respects_opt_out() -> None:
    service = MeetingIntelligenceService()
    await service.seed_test_data(
        scenario="pre-meeting-brief-opt-out",
        args={"user_id": "person-priya-acme"},
    )

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"user_id": "person-priya-acme"},
    )

    assert result["delivered"] == 0
    assert result["suppressed"] == 1
    assert result["reason"] == "user_opted_out"


@pytest.mark.asyncio
async def test_pre_meeting_brief_persists_opt_out_through_repository() -> None:
    preferences_repo = RecordingMeetingPreferencesRepository()
    service = MeetingIntelligenceService(meeting_preferences_repository=preferences_repo)
    await service.seed_test_data(
        tenant_id="tenant-e2e",
        scenario="pre-meeting-brief-opt-out",
        args={"user_id": "person-priya-acme"},
    )

    restarted = MeetingIntelligenceService(meeting_preferences_repository=preferences_repo)
    result = await restarted.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"user_id": "person-priya-acme", "slack_channel": "D123"},
    )
    meeting = await restarted.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        user={"id": "person-priya-acme"},
    )

    assert result["delivered"] == 0
    assert result["suppressed"] == 1
    assert result["reason"] == "user_opted_out"
    assert meeting["preferences"]["briefs_enabled"] is False
    assert ("tenant-e2e", "person-priya-acme") in preferences_repo.preferences


@pytest.mark.asyncio
async def test_set_brief_preference_updates_repository_and_meeting_payload() -> None:
    preferences_repo = RecordingMeetingPreferencesRepository()
    service = MeetingIntelligenceService(meeting_preferences_repository=preferences_repo)

    disabled = await service.set_brief_preference(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        user_id="person-priya-acme",
        enabled=False,
    )
    suppressed = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"user_id": "person-priya-acme", "slack_channel": "D123"},
    )
    enabled = await service.set_brief_preference(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        user_id="person-priya-acme",
        enabled=True,
    )

    assert disabled["preferences"]["briefs_enabled"] is False
    assert suppressed["suppressed"] == 1
    assert suppressed["reason"] == "user_opted_out"
    assert enabled["preferences"]["briefs_enabled"] is True
    assert preferences_repo.preferences[("tenant-e2e", "person-priya-acme")] is True


@pytest.mark.asyncio
async def test_pre_meeting_brief_accepts_null_run_opt_out_list() -> None:
    service = MeetingIntelligenceService()

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"user_id": "person-priya-acme", "opt_out_user_ids": None},
    )

    assert result["delivered"] == 0
    assert result["suppressed"] == 0
    assert result["delivery_status"] == "missing_slack_channel"


@pytest.mark.asyncio
async def test_pre_meeting_brief_does_not_count_missing_slack_client_as_delivered() -> None:
    service = MeetingIntelligenceService()

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"user_id": "person-priya-acme", "slack_channel": "D123"},
    )

    assert result["delivered"] == 0
    assert result["suppressed"] == 0
    assert result["delivery_status"] == "missing_slack_client"
    assert result["blocks"]


@pytest.mark.asyncio
async def test_action_item_approval_and_discard_are_review_gated() -> None:
    service = MeetingIntelligenceService()

    approved = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )
    discarded = await service.discard_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    assert approved["action_item"]["status"] == "approved"
    assert approved["action_item"]["linear_issue"]["identifier"] == "NEURA-DRAFT-1"
    assert "from-neura" in approved["action_item"]["linear_issue"]["labels"]
    assert discarded["action_item"]["status"] == "discarded"


@pytest.mark.asyncio
async def test_action_item_approval_can_create_real_linear_issue() -> None:
    RecordingLinearClient.calls = []
    service = MeetingIntelligenceService(
        linear_oauth_config_repo=RecordingLinearConfigRepo(),
        linear_client_factory=RecordingLinearClient,
    )

    approved = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
        linear_team_id="team-1",
        linear_project_id="project-1",
        linear_label_ids=["label-from-neura"],
        description="Write-back from Phase 3 E2E.",
    )

    assert approved["action_item"]["linear_issue"] == {
        "id": "linear-issue-1",
        "identifier": "NEURA-123",
        "title": "Sapna to ship identity resolver by Friday",
        "url": "https://linear.app/platform/issue/NEURA-123/identity-resolver",
        "labels": ["from-neura"],
        "state": "Triage",
    }
    assert RecordingLinearClient.calls == [
        {
            "token": "linear-token",
            "input": {
                "teamId": "team-1",
                "title": "Sapna to ship identity resolver by Friday",
                "description": "Write-back from Phase 3 E2E.",
                "projectId": "project-1",
                "labelIds": ["label-from-neura"],
            },
        }
    ]


def test_pre_meeting_brief_template_snapshot() -> None:
    brief = {
        "title": "Identity resolver ship review starts soon",
        "context": ":calendar: 30 min - Zoom",
        "opener": "Quick follow-up on the identity resolver ship path?",
        "bullets": [
            "Sapna owns the identity resolver follow-through",
            "The open ask is a Friday ship checkpoint",
            "Linear write-back stays draft until approved",
        ],
        "source_links": ":page_facing_up: Notion notes - :speech_balloon: Slack canvas",
        "meeting_url": "https://neura.abhirupghosh.com/meetings/phase3-identity-resolver",
    }

    blocks = build_pre_meeting_brief_blocks(brief)
    payload = json.dumps(blocks, sort_keys=True, separators=(",", ":")).encode()

    assert [block["type"] for block in blocks] == [
        "header",
        "context",
        "section",
        "context",
        "actions",
    ]
    assert pre_meeting_brief_fallback_text(brief).startswith(
        "Identity resolver ship review starts soon"
    )
    assert hashlib.sha256(payload).hexdigest()[:32] == "24ac00d9a3b685b61485b57f430ff21d"
