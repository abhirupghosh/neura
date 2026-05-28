"""Tests for Phase 3 Meeting Intelligence seams."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from neura.config import get_settings
from neura.meetings import MeetingIntelligenceService
from neura.meetings.intelligence import (
    ActionItemStateConflictError,
    LinearWritebackUnavailableError,
    MeetingNotFoundError,
)
from neura.meetings.slack_templates import (
    build_pre_meeting_brief_blocks,
    pre_meeting_brief_fallback_text,
)


class RecordingSlackClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.email_to_user = {"priya@abhirupghosh.com": "U123"}
        self.opened_dms: list[str] = []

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

    async def lookup_user_by_email(self, email: str) -> str | None:
        return self.email_to_user.get(email)

    async def open_dm(self, user_id: str) -> str | None:
        self.opened_dms.append(user_id)
        return f"D-{user_id}"


class FlakySlackClient(RecordingSlackClient):
    def __init__(self) -> None:
        super().__init__()
        self._remaining_failures = 1

    async def post_blocks(
        self,
        *,
        channel: str,
        text: str,
        blocks: list[dict[str, Any]],
        thread_ts: str | None = None,
    ) -> dict[str, Any]:
        await super().post_blocks(channel=channel, text=text, blocks=blocks, thread_ts=thread_ts)
        if self._remaining_failures:
            self._remaining_failures -= 1
            return {"ok": False, "channel": channel}
        return {"ok": True, "channel": channel, "ts": "1710000000.000200"}


class ExplodingSlackClient(RecordingSlackClient):
    async def post_blocks(
        self,
        *,
        channel: str,
        text: str,
        blocks: list[dict[str, Any]],
        thread_ts: str | None = None,
    ) -> dict[str, Any]:
        await super().post_blocks(channel=channel, text=text, blocks=blocks, thread_ts=thread_ts)
        raise RuntimeError("slack unavailable")


class RecordingLinearClient:
    calls: list[dict[str, Any]] = []
    label_calls: list[str] = []

    def __init__(self, token: str) -> None:
        self.token = token

    async def get_labels(self, team_id: str) -> list[dict[str, Any]]:
        self.label_calls.append(team_id)
        return [
            {"id": "label-from-neura", "name": "from-neura"},
            {"id": "label-other", "name": "triage"},
        ]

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
        if meeting is not None and _hidden_from_asker(meeting, asker_user_id):
            return None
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
            if _hidden_from_asker(meeting, None):
                continue
            starts_at = datetime.fromisoformat(str(meeting["starts_at"]))
            if starts_after <= starts_at <= starts_before:
                meetings.append(json.loads(json.dumps(meeting)))
        return meetings

    async def list_meetings_for_brief_delivery(
        self,
        *,
        tenant_id: str,
        starts_after: datetime,
        starts_before: datetime,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            (
                "list_meetings_for_brief_delivery",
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


def _hidden_from_asker(meeting: dict[str, Any], asker_user_id: str | None) -> bool:
    visibility = meeting.get("visibility_scope")
    if not isinstance(visibility, dict):
        return False
    if visibility.get("scope") == "calendar_participants":
        return asker_user_id not in set(visibility.get("participant_user_ids") or [])
    if visibility.get("scope") != "private_dm":
        return False
    return asker_user_id not in set(visibility.get("user_ids") or [])


class RecordingMeetingPreferencesRepository:
    def __init__(self) -> None:
        self.preferences: dict[tuple[str, str], bool] = {}
        self.email_to_user_id: dict[tuple[str, str], str] = {}
        self.delivery_claims: set[tuple[str, str, str, str]] = set()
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

    async def resolve_user_id_for_email(self, *, tenant_id: str, email: str) -> str | None:
        self.calls.append(("resolve_user_id_for_email", {"tenant_id": tenant_id, "email": email}))
        return self.email_to_user_id.get((tenant_id, email.lower()))

    async def try_claim_brief_delivery(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        user_id: str,
        starts_at: str,
    ) -> bool:
        self.calls.append(
            (
                "try_claim_brief_delivery",
                {
                    "tenant_id": tenant_id,
                    "meeting_id": meeting_id,
                    "user_id": user_id,
                    "starts_at": starts_at,
                },
            )
        )
        key = (tenant_id, meeting_id, user_id, starts_at)
        if key in self.delivery_claims:
            return False
        self.delivery_claims.add(key)
        return True

    async def release_brief_delivery_claim(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        user_id: str,
        starts_at: str,
    ) -> None:
        self.calls.append(
            (
                "release_brief_delivery_claim",
                {
                    "tenant_id": tenant_id,
                    "meeting_id": meeting_id,
                    "user_id": user_id,
                    "starts_at": starts_at,
                },
            )
        )
        self.delivery_claims.discard((tenant_id, meeting_id, user_id, starts_at))


@pytest.mark.asyncio
async def test_meeting_ingest_seeds_meeting_with_action_loop_context() -> None:
    service = MeetingIntelligenceService()

    result = await service.run_now(
        name="meeting-ingest",
        tenant_id="tenant-e2e",
        args={
            "meeting_id": "phase3-identity-resolver",
            "minutes": (
                "Decision: keep write-back gated.\nTODO: Priya to confirm pricing by Tuesday."
            ),
        },
    )
    meeting = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
    )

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
async def test_meeting_ingest_allows_action_text_with_empty_action_items() -> None:
    service = MeetingIntelligenceService()

    result = await service.run_now(
        name="meeting-ingest",
        tenant_id="tenant-e2e",
        args={
            "meeting_id": "phase3-empty-actions",
            "minutes": "Decision: no follow-up actions.",
            "action_items": [],
            "action_text": "This should not be indexed into an empty list",
        },
    )
    meeting = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-empty-actions",
    )

    assert result["status"] == "completed"
    assert meeting["action_items"] == []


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
    assert (
        meeting["action_items"][0]["linear_issue"]["identifier"]
        == "NEURA-DRAFT-action-priya-to-confirm-pricing-by-tuesday"
    )


@pytest.mark.asyncio
async def test_meeting_state_persists_through_repository() -> None:
    repo = RecordingMeetingRepository()
    service = MeetingIntelligenceService(meeting_repository=repo)
    user = {"id": "user-reviewer"}

    await service.run_now(
        name="meeting-ingest",
        tenant_id="tenant-e2e",
        user=user,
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
        user=user,
    )
    reloaded = await MeetingIntelligenceService(meeting_repository=repo).get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="phase3-identity-resolver",
        user=user,
    )

    assert approved["action_item"]["status"] == "approved"
    assert reloaded["title"] == "Repository-backed meeting"
    assert reloaded["action_items"][0]["status"] == "approved"
    assert (
        reloaded["action_items"][0]["linear_issue"]["identifier"]
        == "NEURA-DRAFT-action-identity-resolver"
    )
    assert [name for name, _payload in repo.calls].count("upsert_meeting") == 2


@pytest.mark.asyncio
async def test_seeded_calendar_meeting_persists_participant_visibility() -> None:
    repo = RecordingMeetingRepository()
    service = MeetingIntelligenceService(meeting_repository=repo)

    await service.seed_test_data(
        tenant_id="tenant-e2e",
        scenario="phase-3-calendar-event",
        args={
            "meeting_id": "visible-calendar-meeting",
            "attendees": [
                {"id": "person-priya", "user_id": "user-priya", "name": "Priya"},
                {"id": "person-sapna", "user_id": "user-sapna", "name": "Sapna"},
            ],
        },
    )

    meeting = repo.meetings[("tenant-e2e", "visible-calendar-meeting")]

    assert meeting["visibility_scope"] == {
        "scope": "calendar_participants",
        "participant_user_ids": [
            "person-priya",
            "person-sapna",
            "user-priya",
            "user-sapna",
        ],
    }
    visible = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="visible-calendar-meeting",
        user={"id": "user-priya"},
    )
    assert visible["id"] == "visible-calendar-meeting"
    with pytest.raises(MeetingNotFoundError):
        await service.get_meeting(
            tenant_id="tenant-e2e",
            meeting_id="visible-calendar-meeting",
            user={"id": "other-user"},
        )


@pytest.mark.asyncio
async def test_meeting_ingest_persists_caller_visibility() -> None:
    repo = RecordingMeetingRepository()
    service = MeetingIntelligenceService(meeting_repository=repo)

    await service.run_now(
        name="meeting-ingest",
        tenant_id="tenant-e2e",
        user={"id": "user-reviewer"},
        args={
            "meeting_id": "reviewer-visible-meeting",
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
        },
    )

    meeting = repo.meetings[("tenant-e2e", "reviewer-visible-meeting")]

    assert meeting["visibility_scope"] == {
        "scope": "calendar_participants",
        "participant_user_ids": ["person-priya-acme", "person-sapna-g", "user-reviewer"],
    }
    visible = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="reviewer-visible-meeting",
        user={"id": "user-reviewer"},
    )
    assert visible["id"] == "reviewer-visible-meeting"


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
                    "user_id": "user-priya-acme",
                    "name": "Priya from Acme",
                    "email": "priya@abhirupghosh.com",
                }
            ],
            "minutes": "TODO: Priya to confirm pricing by Tuesday.",
            "action_items": [
                {
                    "id": "action-pricing",
                    "title": "Priya to confirm pricing by Tuesday",
                    "status": "draft",
                }
            ],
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
    assert "Priya to confirm pricing by Tuesday" in result["blocks"][2]["text"]["text"]
    assert slack.opened_dms == ["U123"]
    assert slack.calls[0]["channel"] == "D-U123"
    assert "list_meetings_for_brief_delivery" in [name for name, _payload in repo.calls]


@pytest.mark.asyncio
async def test_pre_meeting_brief_cron_ignores_scan_wide_slack_channel_override() -> None:
    slack = RecordingSlackClient()
    slack.email_to_user = {}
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
                    "user_id": "user-priya-acme",
                    "name": "Priya from Acme",
                }
            ],
            "minutes": "TODO: Priya to confirm pricing by Tuesday.",
            "action_items": [],
            "source_links": [],
        },
    )
    service = MeetingIntelligenceService(slack_client=slack, meeting_repository=repo)

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={
            "now": now.isoformat(),
            "window_minutes": 30,
            "slack_channel": "C-scan-wide-should-not-be-used",
        },
    )

    assert result["delivered"] == 0
    assert result["delivery_status"] == "no_upcoming_meetings"
    assert result["results"] == []
    assert slack.calls == []


@pytest.mark.asyncio
async def test_pre_meeting_brief_delivery_is_idempotent_per_meeting_user_window() -> None:
    slack = RecordingSlackClient()
    service = MeetingIntelligenceService(slack_client=slack)
    args = {
        "meeting_id": "phase3-identity-resolver",
        "user_id": "person-priya-acme",
        "slack_channel": "D123",
    }

    first = await service.run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)
    second = await service.run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)

    assert first["delivery_status"] == "delivered"
    assert second["delivery_status"] == "already_delivered"
    assert second["suppressed"] == 1
    assert len(slack.calls) == 1


@pytest.mark.asyncio
async def test_pre_meeting_brief_delivery_claim_persists_across_service_restart() -> None:
    slack = RecordingSlackClient()
    repo = RecordingMeetingRepository()
    preferences_repo = RecordingMeetingPreferencesRepository()
    starts_at = datetime(2030, 1, 1, 18, 0, tzinfo=UTC).isoformat()
    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "restart-safe-meeting",
            "title": "Restart safe meeting",
            "starts_at": starts_at,
            "duration_minutes": 30,
            "location": "Zoom",
            "attendees": [],
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
            "action_items": [
                {
                    "id": "action-identity-resolver",
                    "title": "Sapna to ship identity resolver by Friday",
                    "status": "draft",
                }
            ],
        },
    )
    args = {
        "meeting_id": "restart-safe-meeting",
        "user_id": "person-priya-acme",
        "slack_channel": "D123",
    }

    first = await MeetingIntelligenceService(
        slack_client=slack,
        meeting_repository=repo,
        meeting_preferences_repository=preferences_repo,
    ).run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)
    second = await MeetingIntelligenceService(
        slack_client=slack,
        meeting_repository=repo,
        meeting_preferences_repository=preferences_repo,
    ).run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)

    assert first["delivery_status"] == "delivered"
    assert second["delivery_status"] == "already_delivered"
    assert len(slack.calls) == 1
    assert len(preferences_repo.delivery_claims) == 1


@pytest.mark.asyncio
async def test_pre_meeting_brief_retries_after_failed_slack_delivery() -> None:
    slack = FlakySlackClient()
    repo = RecordingMeetingRepository()
    preferences_repo = RecordingMeetingPreferencesRepository()
    starts_at = datetime(2030, 1, 1, 18, 0, tzinfo=UTC).isoformat()
    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "retry-safe-meeting",
            "title": "Retry safe meeting",
            "starts_at": starts_at,
            "duration_minutes": 30,
            "location": "Zoom",
            "attendees": [],
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
            "action_items": [
                {
                    "id": "action-identity-resolver",
                    "title": "Sapna to ship identity resolver by Friday",
                    "status": "draft",
                }
            ],
        },
    )
    service = MeetingIntelligenceService(
        slack_client=slack,
        meeting_repository=repo,
        meeting_preferences_repository=preferences_repo,
    )
    args = {
        "meeting_id": "retry-safe-meeting",
        "user_id": "person-priya-acme",
        "slack_channel": "D123",
    }

    failed = await service.run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)
    retried = await service.run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)

    assert failed["delivery_status"] == "failed"
    assert retried["delivery_status"] == "delivered"
    assert len(slack.calls) == 2
    assert "release_brief_delivery_claim" in [name for name, _payload in preferences_repo.calls]


@pytest.mark.asyncio
async def test_pre_meeting_brief_releases_claim_when_slack_delivery_raises() -> None:
    slack = ExplodingSlackClient()
    repo = RecordingMeetingRepository()
    preferences_repo = RecordingMeetingPreferencesRepository()
    starts_at = datetime(2030, 1, 1, 18, 0, tzinfo=UTC).isoformat()
    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "raise-safe-meeting",
            "title": "Raise safe meeting",
            "starts_at": starts_at,
            "duration_minutes": 30,
            "location": "Zoom",
            "attendees": [],
            "minutes": "TODO: Sapna to ship identity resolver by Friday.",
            "action_items": [],
        },
    )
    service = MeetingIntelligenceService(
        slack_client=slack,
        meeting_repository=repo,
        meeting_preferences_repository=preferences_repo,
    )
    args = {
        "meeting_id": "raise-safe-meeting",
        "user_id": "person-priya-acme",
        "slack_channel": "D123",
    }

    with pytest.raises(RuntimeError, match="slack unavailable"):
        await service.run_now(name="pre-meeting-brief", tenant_id="tenant-e2e", args=args)

    assert not preferences_repo.delivery_claims
    assert "release_brief_delivery_claim" in [name for name, _payload in preferences_repo.calls]


@pytest.mark.asyncio
async def test_pre_meeting_brief_cron_scans_restricted_calendar_meeting_for_attendees() -> None:
    slack = RecordingSlackClient()
    repo = RecordingMeetingRepository()
    preferences_repo = RecordingMeetingPreferencesRepository()
    preferences_repo.email_to_user_id[("tenant-e2e", "priya@abhirupghosh.com")] = "user-priya"
    now = datetime(2030, 1, 1, 17, 54, tzinfo=UTC)
    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "restricted-calendar-event",
            "title": "Restricted calendar event",
            "starts_at": (now + timedelta(minutes=5)).isoformat(),
            "duration_minutes": 30,
            "location": "Zoom",
            "visibility_scope": {
                "scope": "calendar_participants",
                "participant_user_ids": ["user-priya"],
                "attendee_emails": ["priya@abhirupghosh.com"],
                "restricted": True,
            },
            "attendees": [{"id": "person-priya", "email": "priya@abhirupghosh.com"}],
            "minutes": "TODO: Priya to confirm pricing by Tuesday.",
            "action_items": [],
        },
    )
    service = MeetingIntelligenceService(
        slack_client=slack,
        meeting_repository=repo,
        meeting_preferences_repository=preferences_repo,
    )

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"now": now.isoformat(), "window_minutes": 30},
    )

    assert result["delivered"] == 1
    assert result["results"][0]["brief"]["user_id"] == "user-priya"
    assert slack.opened_dms == ["U123"]
    delivery_starts_at = (now + timedelta(minutes=5)).isoformat()
    assert preferences_repo.delivery_claims == {
        ("tenant-e2e", "restricted-calendar-event", "user-priya", delivery_starts_at)
    }


@pytest.mark.asyncio
async def test_pre_meeting_brief_email_attendee_uses_canonical_user_opt_out() -> None:
    slack = RecordingSlackClient()
    repo = RecordingMeetingRepository()
    preferences_repo = RecordingMeetingPreferencesRepository()
    preferences_repo.email_to_user_id[("tenant-e2e", "priya@abhirupghosh.com")] = "user-priya"
    preferences_repo.preferences[("tenant-e2e", "user-priya")] = False
    now = datetime(2030, 1, 1, 17, 54, tzinfo=UTC)
    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "opted-out-email-attendee",
            "title": "Opted out email attendee",
            "starts_at": (now + timedelta(minutes=5)).isoformat(),
            "duration_minutes": 30,
            "location": "Zoom",
            "attendees": [{"id": "person-priya", "email": "priya@abhirupghosh.com"}],
            "minutes": "TODO: Priya to confirm pricing by Tuesday.",
            "action_items": [],
        },
    )
    service = MeetingIntelligenceService(
        slack_client=slack,
        meeting_repository=repo,
        meeting_preferences_repository=preferences_repo,
    )

    result = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-e2e",
        args={"now": now.isoformat(), "window_minutes": 30},
    )

    assert result["delivered"] == 0
    assert result["suppressed"] == 1
    assert result["results"][0]["reason"] == "user_opted_out"
    assert slack.calls == []


@pytest.mark.asyncio
async def test_pre_meeting_brief_respects_opt_out() -> None:
    service = MeetingIntelligenceService()
    await service.seed_test_data(
        tenant_id="tenant-e2e",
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
async def test_in_memory_meeting_fixtures_are_tenant_scoped() -> None:
    service = MeetingIntelligenceService()
    starts_at = datetime(2030, 1, 1, 18, 0, tzinfo=UTC).isoformat()

    await service.seed_test_data(
        tenant_id="tenant-a",
        scenario="phase-3-calendar-event",
        args={
            "meeting_id": "shared-meeting",
            "starts_at": starts_at,
            "attendees": [{"id": "person-a", "user_id": "user-a", "name": "Tenant A"}],
        },
    )
    await service.seed_test_data(
        tenant_id="tenant-b",
        scenario="phase-3-calendar-event",
        args={
            "meeting_id": "shared-meeting",
            "starts_at": starts_at,
            "attendees": [{"id": "person-b", "user_id": "user-b", "name": "Tenant B"}],
        },
    )

    tenant_a_meeting = await service.get_meeting(
        tenant_id="tenant-a",
        meeting_id="shared-meeting",
        user={"id": "user-a"},
    )
    tenant_b_meeting = await service.get_meeting(
        tenant_id="tenant-b",
        meeting_id="shared-meeting",
        user={"id": "user-b"},
    )

    assert tenant_a_meeting["tenant_id"] == "tenant-a"
    assert tenant_a_meeting["attendees"] == [
        {"id": "person-a", "user_id": "user-a", "name": "Tenant A"}
    ]
    assert tenant_b_meeting["tenant_id"] == "tenant-b"
    assert tenant_b_meeting["attendees"] == [
        {"id": "person-b", "user_id": "user-b", "name": "Tenant B"}
    ]


@pytest.mark.asyncio
async def test_in_memory_opt_outs_are_tenant_scoped() -> None:
    service = MeetingIntelligenceService()
    await service.seed_test_data(
        tenant_id="tenant-a",
        scenario="pre-meeting-brief-opt-out",
        args={"user_id": "person-priya-acme"},
    )

    suppressed = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-a",
        args={"user_id": "person-priya-acme"},
    )
    allowed = await service.run_now(
        name="pre-meeting-brief",
        tenant_id="tenant-b",
        args={"user_id": "person-priya-acme"},
    )

    assert suppressed["suppressed"] == 1
    assert suppressed["reason"] == "user_opted_out"
    assert allowed["suppressed"] == 0
    assert allowed["delivery_status"] == "missing_slack_channel"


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
async def test_set_brief_preference_missing_repository_meeting_fails_before_persisting() -> None:
    meeting_repo = RecordingMeetingRepository()
    preferences_repo = RecordingMeetingPreferencesRepository()
    service = MeetingIntelligenceService(
        meeting_repository=meeting_repo,
        meeting_preferences_repository=preferences_repo,
    )

    with pytest.raises(MeetingNotFoundError):
        await service.set_brief_preference(
            tenant_id="tenant-e2e",
            meeting_id="missing-meeting",
            user_id="person-priya-acme",
            enabled=False,
        )

    assert preferences_repo.preferences == {}
    assert "set_briefs_enabled" not in [name for name, _payload in preferences_repo.calls]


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
    discarded = await MeetingIntelligenceService().discard_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    assert approved["action_item"]["status"] == "approved"
    assert (
        approved["action_item"]["linear_issue"]["identifier"]
        == "NEURA-DRAFT-action-identity-resolver"
    )
    assert approved["action_item"]["linear_issue"]["url"] is None
    assert "from-neura" in approved["action_item"]["linear_issue"]["labels"]
    assert discarded["action_item"]["status"] == "discarded"


@pytest.mark.asyncio
async def test_approved_action_item_cannot_be_discarded_after_linear_writeback() -> None:
    service = MeetingIntelligenceService()

    await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    with pytest.raises(ActionItemStateConflictError):
        await service.discard_action_item(
            meeting_id="phase3-identity-resolver",
            action_item_id="action-identity-resolver",
        )

    meeting = await service.get_meeting(meeting_id="phase3-identity-resolver")
    assert meeting["action_items"][0]["status"] == "approved"
    assert (
        meeting["action_items"][0]["linear_issue"]["identifier"]
        == "NEURA-DRAFT-action-identity-resolver"
    )


@pytest.mark.asyncio
async def test_discarded_action_item_cannot_be_approved_later() -> None:
    service = MeetingIntelligenceService()

    await service.discard_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    with pytest.raises(ActionItemStateConflictError):
        await service.approve_action_item(
            meeting_id="phase3-identity-resolver",
            action_item_id="action-identity-resolver",
        )

    meeting = await service.get_meeting(meeting_id="phase3-identity-resolver")
    assert meeting["action_items"][0]["status"] == "discarded"
    assert meeting["action_items"][0]["linear_issue"] is None


def test_find_action_treats_missing_action_items_as_empty_action_list() -> None:
    with pytest.raises(KeyError, match="Unknown action item: action-1"):
        MeetingIntelligenceService._find_action({"id": "malformed-meeting"}, "action-1")


@pytest.mark.asyncio
async def test_repository_backed_meeting_missing_or_hidden_fails_closed() -> None:
    repo = RecordingMeetingRepository()
    service = MeetingIntelligenceService(meeting_repository=repo)

    with pytest.raises(MeetingNotFoundError):
        await service.get_meeting(tenant_id="tenant-e2e", meeting_id="missing-meeting")

    await repo.upsert_meeting(
        tenant_id="tenant-e2e",
        meeting={
            "id": "private-meeting",
            "title": "Private meeting",
            "visibility_scope": {"scope": "private_dm", "user_ids": ["allowed-user"]},
            "action_items": [{"id": "action-1", "title": "Private action", "status": "draft"}],
        },
    )

    with pytest.raises(MeetingNotFoundError):
        await service.approve_action_item(
            tenant_id="tenant-e2e",
            meeting_id="private-meeting",
            action_item_id="action-1",
            user={"id": "blocked-user"},
        )

    visible = await service.get_meeting(
        tenant_id="tenant-e2e",
        meeting_id="private-meeting",
        user={"id": "allowed-user"},
    )
    assert visible["id"] == "private-meeting"


@pytest.mark.asyncio
async def test_action_item_approval_can_create_real_linear_issue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LINEAR_API_KEY", "linear-token")
    RecordingLinearClient.calls = []
    RecordingLinearClient.label_calls = []
    service = MeetingIntelligenceService(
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
    assert RecordingLinearClient.label_calls == []
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_action_item_approval_uses_default_linear_team_and_from_neura_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LINEAR_API_KEY", "linear-token")
    RecordingLinearClient.calls = []
    RecordingLinearClient.label_calls = []
    service = MeetingIntelligenceService(
        linear_client_factory=RecordingLinearClient,
        default_linear_team_id="team-default",
    )

    approved = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    assert approved["action_item"]["linear_issue"]["identifier"] == "NEURA-123"
    assert "from-neura" in approved["action_item"]["linear_issue"]["labels"]
    assert RecordingLinearClient.label_calls == ["team-default"]
    assert RecordingLinearClient.calls == [
        {
            "token": "linear-token",
            "input": {
                "teamId": "team-default",
                "title": "Sapna to ship identity resolver by Friday",
                "description": (
                    "Created from Neura Meeting Action Loop for Identity resolver ship review.\n\n"
                    "Assignee: Sapna G\n"
                    "Due: Friday\n\n"
                    "Minutes excerpt:\n"
                    "TODO: Sapna to ship identity resolver by Friday."
                ),
                "labelIds": ["label-from-neura"],
            },
        }
    ]
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_action_item_approval_fails_without_fake_issue_when_linear_writeback_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LINEAR_API_KEY", "")
    service = MeetingIntelligenceService(
        linear_client_factory=RecordingLinearClient,
        default_linear_team_id="team-default",
    )

    with pytest.raises(LinearWritebackUnavailableError):
        await service.approve_action_item(
            meeting_id="phase3-identity-resolver",
            action_item_id="action-identity-resolver",
        )

    meeting = await service.get_meeting(meeting_id="phase3-identity-resolver")
    assert meeting["action_items"][0]["status"] == "draft"
    assert meeting["action_items"][0].get("linear_issue") is None
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_action_item_approval_uses_local_draft_when_linear_repo_has_no_team_or_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LINEAR_API_KEY", "")
    RecordingLinearClient.calls = []
    service = MeetingIntelligenceService(
        linear_client_factory=RecordingLinearClient,
    )

    approved = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    assert approved["action_item"]["status"] == "approved"
    assert approved["action_item"]["linear_issue"]["state"] == "draft"
    assert (
        approved["action_item"]["linear_issue"]["identifier"]
        == "NEURA-DRAFT-action-identity-resolver"
    )
    assert RecordingLinearClient.calls == []
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_action_item_approval_uses_env_linear_api_key_when_oauth_config_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LINEAR_API_KEY", "linear-env-token")
    RecordingLinearClient.calls = []
    RecordingLinearClient.label_calls = []
    service = MeetingIntelligenceService(
        linear_client_factory=RecordingLinearClient,
        default_linear_team_id="team-default",
    )

    approved = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    assert approved["action_item"]["linear_issue"]["identifier"] == "NEURA-123"
    assert RecordingLinearClient.calls[0]["token"] == "linear-env-token"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_action_item_approval_with_existing_linear_issue_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LINEAR_API_KEY", "linear-token")
    RecordingLinearClient.calls = []
    RecordingLinearClient.label_calls = []
    service = MeetingIntelligenceService(
        linear_client_factory=RecordingLinearClient,
        default_linear_team_id="team-default",
    )

    first = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )
    second = await service.approve_action_item(
        meeting_id="phase3-identity-resolver",
        action_item_id="action-identity-resolver",
    )

    assert first["action_item"]["linear_issue"]["identifier"] == "NEURA-123"
    assert second["action_item"]["linear_issue"]["identifier"] == "NEURA-123"
    assert len(RecordingLinearClient.calls) == 1
    get_settings.cache_clear()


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
    assert hashlib.sha256(payload).hexdigest()[:32] == "499af4dc1b6debbe70073b192aa6551b"


@pytest.mark.asyncio
async def test_pre_meeting_brief_uses_configured_frontend_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FRONTEND_URL", "https://preview.neura.example/")
    get_settings.cache_clear()
    slack = RecordingSlackClient()
    service = MeetingIntelligenceService(slack_client=slack)

    try:
        await service.run_now(
            name="pre-meeting-brief",
            tenant_id="tenant-e2e",
            args={
                "meeting_id": "phase3-identity-resolver",
                "user_id": "person-priya-acme",
                "slack_channel": "D123",
            },
        )
    finally:
        get_settings.cache_clear()

    actions = slack.calls[0]["blocks"][4]["elements"]
    assert {action["url"] for action in actions} == {
        "https://preview.neura.example/meetings/phase3-identity-resolver"
    }
