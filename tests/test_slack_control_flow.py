"""Tests for the feature-flagged Slack command-control flow."""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.config import Settings
from neura.flows import slack_control as slack_control_module
from neura.flows.base import NormalizedEvent
from neura.flows.slack_control import (
    AuthorizedSlackUser,
    SlackControlCommand,
    SlackControlFlow,
    parse_slack_control_command,
)
from neura.intelligence.memory_query import MemoryCitation, MemoryQueryRequest, MemoryQueryResult
from neura.intelligence.slack_control import render_memory_credential_response
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter


class FakeUser:
    def __init__(
        self,
        *,
        user_id: str = "user-1",
        is_active: bool = True,
        role: str = "viewer",
    ) -> None:
        self.id = user_id
        self.email = "person@abhirupghosh.com"
        self.is_active = is_active
        self.role = role


_DEFAULT_USER = object()


class FakeUserRepo:
    def __init__(self, user: FakeUser | None | object = _DEFAULT_USER) -> None:
        self.user = FakeUser() if user is _DEFAULT_USER else user

    async def get_by_email(self, email: str) -> FakeUser | None:
        assert email == "person@abhirupghosh.com"
        return self.user


class FailingUserRepo:
    async def get_by_email(self, email: str) -> FakeUser | None:
        assert email == "person@abhirupghosh.com"
        raise RuntimeError("Hermes TOKEN /home/abhirup/private")


class FakeMemoryQueryService:
    def __init__(
        self,
        result: MemoryQueryResult | None = None,
        *,
        fail: bool = False,
        slow: bool = False,
    ) -> None:
        self.result = result
        self.fail = fail
        self.slow = slow
        self.request: MemoryQueryRequest | None = None

    async def query(self, request: MemoryQueryRequest) -> MemoryQueryResult:
        self.request = request
        if self.slow:
            await asyncio.sleep(1)
        if self.fail:
            raise RuntimeError("provider failed with Hermes TOKEN")
        return self.result or MemoryQueryResult(
            status="ready",
            answer="Remember the launch plan.",
            scope=request.scope,
        )


class FakeMemoryCredentialRepo:
    def __init__(self) -> None:
        self.row = {
            "credential_key": "neura-memory",
            "tenant_id": "platform",
            "token_url": "https://secret.example/token",
            "client_id": "memory-client-abcdef",
            "client_secret_encrypted": "Hermes TOKEN /home/abhirup/private",
            "scope": "read",
            "updated_at": datetime(2026, 6, 15, 12, 0, tzinfo=UTC),
            "revoked_at": None,
        }
        self.revoked_by: str | None = None

    async def get(self, *, credential_key: str, tenant_id: str) -> dict[str, Any] | None:
        assert credential_key == "neura-memory"
        assert tenant_id == "platform"
        return dict(self.row)

    async def revoke(
        self,
        *,
        credential_key: str,
        tenant_id: str,
        updated_by_user_id: str,
    ) -> dict[str, Any]:
        assert credential_key == "neura-memory"
        assert tenant_id == "platform"
        self.revoked_by = updated_by_user_id
        self.row["revoked_at"] = datetime(2026, 6, 15, 12, 30, tzinfo=UTC)
        return dict(self.row)


class FailingMemoryCredentialRepo:
    async def get(self, *, credential_key: str, tenant_id: str) -> dict[str, Any] | None:
        assert credential_key == "neura-memory"
        assert tenant_id == "platform"
        raise RuntimeError("Hermes TOKEN /home/abhirup/private")

    async def revoke(
        self,
        *,
        credential_key: str,
        tenant_id: str,
        updated_by_user_id: str,
    ) -> dict[str, Any]:
        assert credential_key == "neura-memory"
        assert tenant_id == "platform"
        assert updated_by_user_id == "user-1"
        raise RuntimeError("Hermes TOKEN /home/abhirup/private")


class FakeSlackControlEventRepo:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def record_event(self, **kwargs: Any) -> None:
        self.events.append(dict(kwargs))


class FailingSlackControlEventRepo:
    async def record_event(self, **kwargs: Any) -> None:
        raise RuntimeError("Hermes TOKEN /home/abhirup/private")


class RecordingLogger:
    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kwargs: Any) -> None:
        self.warnings.append((event, kwargs))

    def info(self, event: str, **kwargs: Any) -> None:
        pass


class MaliciousMetadataTime:
    def isoformat(self) -> str:
        return "Hermes TOKEN /home/abhirup/private"


class FakeIngestActivityRepo:
    async def list_recent_activity(self, *, tenant_id: str, limit: int) -> list[dict]:
        assert tenant_id == "platform"
        assert limit == 10
        return [
            {
                "id": 101,
                "source": "github",
                "event_type": "pull_request_review",
                "status": "processed",
                "processed_at": datetime(2026, 6, 15, 8, 0, tzinfo=UTC),
                "event_payload": {"body": "Hermes TOKEN"},
            }
        ]


class FakeSourceHealthRepo:
    async def source_activity_summary(
        self,
        *,
        tenant_id: str,
        recent_after: datetime,
    ) -> list[dict]:
        assert tenant_id == "platform"
        assert recent_after.tzinfo is None
        return [
            {
                "source": "github",
                "total_events": 4,
                "processed_events": 3,
                "open_events": 1,
                "failed_events": 0,
                "last_activity_at": datetime(2026, 6, 15, 8, 1, tzinfo=UTC),
                "last_processed_at": datetime(2026, 6, 15, 8, 0, tzinfo=UTC),
                "event_payload": {"body": "Hermes TOKEN"},
                "source_ref": "https://secret.example/source",
            },
            {
                "source": "notion",
                "total_events": 2,
                "processed_events": 1,
                "open_events": 0,
                "failed_events": 1,
                "last_activity_at": "2026-06-15T07:00:00Z",
                "last_processed_at": "2026-06-15T06:59:00Z",
            },
            {
                "source": "railway",
                "total_events": 1,
                "processed_events": 1,
                "open_events": 0,
                "failed_events": 0,
                "last_activity_at": "2026-06-15T06:45:00Z",
                "last_processed_at": "2026-06-15T06:44:00Z",
                "source_ref": "https://secret.example/deployment",
            },
            {
                "source": "circleback",
                "total_events": 5,
                "processed_events": 5,
                "open_events": 0,
                "failed_events": 0,
                "last_activity_at": "2026-06-15T05:30:00Z",
                "last_processed_at": "2026-06-15T05:29:00Z",
                "event_payload": {"body": "Hermes transcript TOKEN"},
            },
            {
                "source": "knowledge",
                "total_events": 1,
                "processed_events": 1,
                "open_events": 0,
                "failed_events": 0,
                "last_activity_at": "2026-06-15T04:00:00Z",
                "last_processed_at": "2026-06-15T04:01:00Z",
                "error_message": "Gbrain /home/abhirup/private should not surface",
            },
            {
                "source": "calendar",
                "total_events": 2,
                "processed_events": 1,
                "open_events": 1,
                "failed_events": 0,
                "last_activity_at": "2026-06-15T03:30:00Z",
                "last_processed_at": "2026-06-15T03:29:00Z",
            },
            {
                "source": "outlook-calendar",
                "total_events": 4,
                "processed_events": 4,
                "open_events": 0,
                "failed_events": 0,
                "last_activity_at": "2026-06-15T05:45:00Z",
                "last_processed_at": "2026-06-15T05:40:00Z",
            },
        ]


class FakeConversationActivityRepo:
    async def list_legacy_for_user(self, user_id: str) -> list[dict]:
        assert user_id == "user-1"
        return [
            {
                "id": 11,
                "legacy_session_id": "secret-session",
                "title": "Hermes TOKEN /home/abhirup/private",
                "message_count": 6,
                "created_at": datetime(2026, 6, 15, 8, 0, tzinfo=UTC),
                "updated_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
            }
        ]


class FakeReasoningActivityRepo:
    async def list_recent_for_user(self, user_id: str, *, limit: int) -> list[dict]:
        assert user_id == "user-1"
        assert limit == 10
        return [
            {
                "id": "usage-secret-id",
                "source": "slack",
                "provider": "openrouter",
                "model": "Hermes Gbrain TOKEN",
                "provider_request_id": "trace-secret",
                "prompt_tokens": 700,
                "completion_tokens": 200,
                "reasoning_tokens": 90,
                "total_tokens": 900,
                "cost_credits": 0.0987,
                "metadata": {"prompt": "/home/abhirup/private"},
                "created_at": datetime(2026, 6, 15, 10, 20, tzinfo=UTC),
            }
        ]


class FakeKnowledgeStoreRepo:
    async def knowledge_store_summary(
        self,
        *,
        tenant_id: str,
        limit: int,
    ) -> list[dict]:
        assert tenant_id == "platform"
        assert limit == 100
        return [
            {
                "entity_type": "artifact",
                "source": "github",
                "total_entities": 2,
                "dirty_entities": 1,
                "latest_entity_at": datetime(2026, 6, 15, 9, 0, tzinfo=UTC),
                "display_name": "Hermes/Gbrain TOKEN PR",
                "source_ref": "/home/abhirup/private",
            },
            {
                "entity_type": "secret_brain_type",
                "source": "gbrain",
                "total_entities": 3,
                "dirty_entities": 1,
                "latest_entity_at": "2026-06-15T08:00:00Z",
                "properties": {"prompt": "secret"},
            },
        ]

    async def knowledge_store_totals(self, *, tenant_id: str) -> dict:
        assert tenant_id == "platform"
        return {
            "total_entities": 5,
            "dirty_entities": 2,
            "latest_entity_at": "2026-06-15T09:00:00Z",
            "total_relationships": 4,
            "total_facts": 7,
        }


class FakeBriefDeliveryRepo:
    async def list_recent_brief_deliveries_for_user(
        self,
        *,
        tenant_id: str,
        user_id: str,
        limit: int,
    ) -> list[dict]:
        assert tenant_id == "platform"
        assert user_id == "user-1"
        assert limit == 10
        return [
            {
                "meeting_id": "meeting-secret-id",
                "starts_at": "2026-06-15T11:00:00Z",
                "delivered_at": datetime(2026, 6, 15, 10, 45, tzinfo=UTC),
                "title": "Hermes Gbrain TOKEN",
                "source_ref": "/home/abhirup/private",
            }
        ]


class FakeBriefRunActivityRepo:
    async def list_recent_activity(
        self,
        *,
        owner_user_id: str | None,
        limit: int,
    ) -> list[dict]:
        assert owner_user_id == "user-1"
        assert limit == 30
        return [
            {
                "id": "run-secret-id",
                "automation_id": "automation-secret-id",
                "automation_name": "Hermes provider brief TOKEN",
                "kind": "todo_daily_brief",
                "scope": "user",
                "status": "succeeded",
                "scheduled_for": "2026-06-15T07:30:00Z",
                "finished_at": "2026-06-15T07:31:00Z",
                "error": {"trace": "trace-secret"},
                "inputs_resolved": {"prompt": "/home/abhirup/private"},
            },
            {
                "id": "digest-run-secret-id",
                "automation_name": "Hermes provider digest TOKEN",
                "kind": "notion_daily_digest",
                "scope": "organization",
                "status": "succeeded",
                "finished_at": "2026-06-15T06:15:00Z",
                "inputs_resolved": {"prompt": "/home/abhirup/private"},
            },
            {
                "id": "ignored-non-brief",
                "kind": "source_refresh",
                "scope": "org",
                "status": "succeeded",
                "finished_at": "2026-06-15T07:00:00Z",
            },
        ]


class FakeAutomationRunActivityRepo:
    async def list_recent_activity(
        self,
        *,
        owner_user_id: str | None,
        limit: int,
    ) -> list[dict]:
        assert owner_user_id == "user-1"
        assert limit == 10
        return [
            {
                "id": "run-1",
                "automation_name": "/home/abhirup/neura sync",
                "kind": "notion_daily_digest",
                "scope": "org",
                "status": "succeeded",
                "finished_at": datetime(2026, 6, 15, 8, 30, tzinfo=UTC),
                "inputs_resolved": {"prompt": "must-not-surface"},
            }
        ]


class FakeTodoReviewRepo:
    def __init__(
        self,
        rows: list[dict[str, Any]],
        *,
        fail: bool = False,
        action_row: dict[str, Any] | None = None,
    ) -> None:
        self.rows = rows
        self.fail = fail
        self.action_row = action_row
        self.calls: list[dict[str, Any]] = []
        self.complete_calls: list[dict[str, Any]] = []
        self.dismiss_calls: list[dict[str, Any]] = []

    async def list_todos(
        self,
        *,
        owner_user_id: str,
        status: str | None = None,
        include_terminal: bool = False,
    ) -> list[dict[str, Any]]:
        self.calls.append(
            {
                "owner_user_id": owner_user_id,
                "status": status,
                "include_terminal": include_terminal,
            }
        )
        if self.fail:
            raise RuntimeError("Hermes TOKEN /home/abhirup/private")
        return [dict(row) for row in self.rows]

    async def complete(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor: str = "user",
        actor_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        self.complete_calls.append(
            {
                "todo_id": todo_id,
                "owner_user_id": owner_user_id,
                "actor": actor,
                "actor_user_id": actor_user_id,
            }
        )
        if self.fail:
            raise RuntimeError("Hermes TOKEN /home/abhirup/private")
        return dict(self.action_row) if self.action_row is not None else None

    async def dismiss(
        self,
        todo_id: str,
        *,
        owner_user_id: str,
        actor: str = "user",
        actor_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        self.dismiss_calls.append(
            {
                "todo_id": todo_id,
                "owner_user_id": owner_user_id,
                "actor": actor,
                "actor_user_id": actor_user_id,
            }
        )
        if self.fail:
            raise RuntimeError("Hermes TOKEN /home/abhirup/private")
        return dict(self.action_row) if self.action_row is not None else None


class FakeAutomationControlRepo:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row = row
        self.get_calls: list[str] = []
        self.updates: list[tuple[str, dict[str, Any]]] = []

    async def get(self, automation_id: str) -> dict[str, Any] | None:
        self.get_calls.append(automation_id)
        return dict(self.row) if self.row is not None else None

    async def update(self, automation_id: str, **fields: Any) -> dict[str, Any] | None:
        self.updates.append((automation_id, fields))
        if self.row is None:
            return None
        self.row = {**self.row, **fields}
        return dict(self.row)


class FakeSourceRefreshAutomationRepo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.list_calls: list[dict[str, Any]] = []

    async def list(
        self,
        *,
        scope: str | None = None,
        owner_user_id: str | None = None,
        paused: bool | None = None,
    ) -> list[dict[str, Any]]:
        self.list_calls.append(
            {
                "scope": scope,
                "owner_user_id": owner_user_id,
                "paused": paused,
            }
        )
        return [dict(row) for row in self.rows]


class FakeScheduleAutomationRepo(FakeSourceRefreshAutomationRepo):
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__(rows)
        self.get_calls: list[str] = []
        self.updates: list[tuple[str, dict[str, Any]]] = []
        self.creates: list[dict[str, Any]] = []

    async def get(self, automation_id: str) -> dict[str, Any] | None:
        self.get_calls.append(automation_id)
        for row in self.rows:
            if row.get("id") == automation_id:
                return dict(row)
        return None

    async def update(self, automation_id: str, **fields: Any) -> dict[str, Any] | None:
        self.updates.append((automation_id, fields))
        for index, row in enumerate(self.rows):
            if row.get("id") == automation_id:
                self.rows[index] = {**row, **fields}
                return dict(self.rows[index])
        return None

    async def create(self, **fields: Any) -> dict[str, Any]:
        self.creates.append(dict(fields))
        row = {"id": f"adopted-{len(self.creates)}", **fields}
        self.rows.append(row)
        return dict(row)


class FakeAutomationControlRunRepo:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    async def create(
        self,
        *,
        automation_id: str,
        scheduled_for: datetime,
        inputs_resolved: dict[str, Any],
    ) -> dict[str, Any]:
        assert scheduled_for.tzinfo is not None
        self.created.append(
            {
                "automation_id": automation_id,
                "scheduled_for": scheduled_for,
                "inputs_resolved": inputs_resolved,
            }
        )
        return {"id": "run-123"}


class FakeQueueManager:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.enqueued: list[str] = []

    async def enqueue_automation_run(self, run_id: str) -> None:
        if self.fail:
            raise RuntimeError("Hermes TOKEN /home/abhirup/private")
        self.enqueued.append(run_id)


def _settings(**overrides: Any) -> Settings:
    return Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test-secret",
        **overrides,
    )


def _assert_sanitized_warning(logger: RecordingLogger, event: str) -> None:
    assert logger.warnings == [(event, {})]
    assert "Hermes TOKEN" not in repr(logger.warnings)
    assert "/home/abhirup/private" not in repr(logger.warnings)
    assert "exc_info" not in repr(logger.warnings)


def _slack_event(text: str = "status", *, user: str = "U123") -> NormalizedEvent:
    return NormalizedEvent(
        source="slack",
        event_type="app_mention",
        action="mention",
        payload={
            "channel": "C123",
            "user": user,
            "text": text,
            "ts": "111.222",
            "thread_ts": "111.222",
        },
    )


def _slash_event(text: str = "status", *, user: str = "U123") -> NormalizedEvent:
    return NormalizedEvent(
        source="slack",
        event_type="slash_command",
        action="slash_command",
        payload={
            "channel": "C123",
            "user": user,
            "text": text,
            "command": "/neura",
            "is_slash_command": True,
        },
    )


def test_parse_slack_control_command_is_strict() -> None:
    assert parse_slack_control_command("status") is not None
    assert parse_slack_control_command("<@U999> memory") is not None
    assert parse_slack_control_command("Neura source status") is not None
    assert parse_slack_control_command("/neura automations") is not None
    activity_command = parse_slack_control_command("recent activity")
    assert activity_command is not None
    assert activity_command.intent == "activity"
    assert parse_slack_control_command("run automation:auto-1") is None
    schedule_run = parse_slack_control_command("run schedule:github-pr-comment-ingest")
    assert schedule_run is not None
    assert schedule_run.intent == "schedule_action"
    assert schedule_run.action == "run"
    assert schedule_run.schedule_key == "github-pr-comment-ingest"
    schedule_pause = parse_slack_control_command("pause schedule:github-pr-comment-ingest")
    assert schedule_pause is not None
    assert schedule_pause.intent == "schedule_action"
    assert schedule_pause.action == "pause"
    assert schedule_pause.schedule_key == "github-pr-comment-ingest"
    schedule_resume = parse_slack_control_command("/neura resume schedule:github-pr-comment-ingest")
    assert schedule_resume is not None
    assert schedule_resume.intent == "schedule_action"
    assert schedule_resume.action == "resume"
    assert schedule_resume.schedule_key == "github-pr-comment-ingest"
    schedule_adopt = parse_slack_control_command("adopt schedule:notion-meeting-autofill")
    assert schedule_adopt is not None
    assert schedule_adopt.intent == "schedule_adoption"
    assert schedule_adopt.action == "adopt"
    assert schedule_adopt.schedule_key == "notion-meeting-autofill"
    assert parse_slack_control_command("/neura adopt schedule:notion-meeting-autofill") is not None
    schedule_handoff = parse_slack_control_command("handoff schedule:notion-meeting-autofill")
    assert schedule_handoff is not None
    assert schedule_handoff.intent == "schedule_handoff"
    assert schedule_handoff.action == "handoff"
    assert schedule_handoff.schedule_key == "notion-meeting-autofill"
    assert (
        parse_slack_control_command("/neura handoff schedule:notion-meeting-autofill") is not None
    )
    assert parse_slack_control_command("/neura pause automation:auto_2") is None
    source_refresh = parse_slack_control_command("refresh source:github")
    assert source_refresh is not None
    assert source_refresh.intent == "source_refresh"
    assert source_refresh.action == "refresh"
    assert source_refresh.source_key == "github"
    source_refresh_all = parse_slack_control_command("refresh sources")
    assert source_refresh_all is not None
    assert source_refresh_all.intent == "source_refresh_all"
    assert source_refresh_all.action == "refresh"
    source_sync_all = parse_slack_control_command("/neura sync all sources")
    assert source_sync_all is not None
    assert source_sync_all.intent == "source_refresh_all"
    assert source_sync_all.action == "sync"
    source_sync = parse_slack_control_command("/neura sync source:notion")
    assert source_sync is not None
    assert source_sync.intent == "source_refresh"
    assert source_sync.action == "sync"
    assert source_sync.source_key == "notion"
    calendar_refresh = parse_slack_control_command("refresh source:calendar")
    assert calendar_refresh is not None
    assert calendar_refresh.intent == "source_refresh"
    assert calendar_refresh.action == "refresh"
    assert calendar_refresh.source_key == "calendar"
    briefs_sync = parse_slack_control_command("/neura sync source:briefs")
    assert briefs_sync is not None
    assert briefs_sync.intent == "source_refresh"
    assert briefs_sync.action == "sync"
    assert briefs_sync.source_key == "briefs"
    memory_credentials = parse_slack_control_command("memory credentials")
    assert memory_credentials is not None
    assert memory_credentials.intent == "memory_credentials"
    assert memory_credentials.action == "status"
    memory_credentials_status = parse_slack_control_command("/neura memory credentials")
    assert memory_credentials_status is not None
    assert memory_credentials_status.intent == "memory_credentials"
    assert memory_credentials_status.action == "status"
    revoke_memory_credentials = parse_slack_control_command("revoke memory credentials")
    assert revoke_memory_credentials is not None
    assert revoke_memory_credentials.intent == "memory_credentials"
    assert revoke_memory_credentials.action == "revoke"
    admin_controls = parse_slack_control_command("admin controls")
    assert admin_controls is not None
    assert admin_controls.intent == "admin_controls"
    slash_admin_controls = parse_slack_control_command("/neura admin controls")
    assert slash_admin_controls is not None
    assert slash_admin_controls.intent == "admin_controls"
    data_command = parse_slack_control_command("data")
    assert data_command is not None
    assert data_command.intent == "data"
    assert parse_slack_control_command("data map") is not None
    assert parse_slack_control_command("/neura data status") is not None
    knowledge_command = parse_slack_control_command("knowledge store")
    assert knowledge_command is not None
    assert knowledge_command.intent == "knowledge"
    assert parse_slack_control_command("/neura materialized knowledge") is not None
    conversations_command = parse_slack_control_command("conversations")
    assert conversations_command is not None
    assert conversations_command.intent == "conversations"
    assert parse_slack_control_command("/neura chat activity") is not None
    reasoning_command = parse_slack_control_command("reasoning")
    assert reasoning_command is not None
    assert reasoning_command.intent == "reasoning"
    assert parse_slack_control_command("/neura inference activity") is not None
    briefs_command = parse_slack_control_command("briefs")
    assert briefs_command is not None
    assert briefs_command.intent == "briefs"
    assert parse_slack_control_command("/neura brief activity") is not None
    assert parse_slack_control_command("daily briefs") is not None
    schedule_command = parse_slack_control_command("schedule ownership")
    assert schedule_command is not None
    assert schedule_command.intent == "schedules"
    assert parse_slack_control_command("/neura schedules") is not None
    review_command = parse_slack_control_command("review queue")
    assert review_command is not None
    assert review_command.intent == "review"
    slash_review_command = parse_slack_control_command("/neura review status")
    assert slash_review_command is not None
    assert slash_review_command.intent == "review"
    complete_review = parse_slack_control_command("complete review:todo-1")
    assert complete_review is not None
    assert complete_review.intent == "review_action"
    assert complete_review.action == "complete"
    assert complete_review.review_item_id == "todo-1"
    dismiss_review = parse_slack_control_command("/neura dismiss review:todo_2")
    assert dismiss_review is not None
    assert dismiss_review.intent == "review_action"
    assert dismiss_review.action == "dismiss"
    assert dismiss_review.review_item_id == "todo_2"
    assert parse_slack_control_command("what is the status of Project A?") is None
    assert parse_slack_control_command("what activity happened for Priya?") is None
    assert parse_slack_control_command("what data did Priya send?") is None
    assert parse_slack_control_command("what does Neura know about Priya?") is None
    assert parse_slack_control_command("what conversations mention Priya?") is None
    assert parse_slack_control_command("what reasoning happened for Priya?") is None
    assert parse_slack_control_command("what briefs did Priya get?") is None
    assert parse_slack_control_command("what schedule is next?") is None
    assert parse_slack_control_command("what should I review?") is None
    assert parse_slack_control_command("please complete review:todo-1") is None
    assert parse_slack_control_command("neura complete review:todo-1") is None
    assert parse_slack_control_command("neura dismiss review:todo-1") is None
    assert parse_slack_control_command("/complete review:todo-1") is None
    assert parse_slack_control_command("complete review:https://example.com") is None
    assert parse_slack_control_command("dismiss review:") is None
    assert parse_slack_control_command("archive review:todo-1") is None
    assert parse_slack_control_command("please run automation:auto-1") is None
    assert parse_slack_control_command("run automation:https://example.com") is None
    assert parse_slack_control_command("please run schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("please pause schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("please adopt schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("please handoff schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("/run schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("/pause schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("/adopt schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("/handoff schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("/resume schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("neura run schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("neura pause schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("neura adopt schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("neura handoff schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("neura resume schedule:github-pr-comment-ingest") is None
    assert parse_slack_control_command("resume schedule:https://example.com") is None
    assert parse_slack_control_command("run schedule:https://example.com") is None
    assert parse_slack_control_command("please refresh source:github") is None
    assert parse_slack_control_command("refresh source:figma") is None
    assert parse_slack_control_command("please refresh sources") is None
    assert parse_slack_control_command("refresh sources now") is None
    assert parse_slack_control_command("please sync Notion now") is None
    assert parse_slack_control_command("please revoke memory credentials") is None
    assert parse_slack_control_command("memory credential") is None
    assert parse_slack_control_command("memory credentials status") is None
    assert parse_slack_control_command("revoke memory credential") is None
    assert parse_slack_control_command("memory credentials: secret") is None
    assert parse_slack_control_command("store memory credentials") is None
    assert parse_slack_control_command("please admin controls") is None
    assert parse_slack_control_command("admin control") is None
    assert parse_slack_control_command("/admin controls") is None
    assert parse_slack_control_command("admin controls: secret") is None
    assert parse_slack_control_command("admin help") is None
    query = parse_slack_control_command("memory: what did I decide?")
    assert query is not None
    assert query.intent == "memory_query"
    assert query.question == "what did I decide?"
    assert parse_slack_control_command("please memory: what did I decide?") is None
    assert parse_slack_control_command("memory:   ") is None


def test_flow_does_not_match_when_flag_is_disabled() -> None:
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=False,
        )
    )

    assert flow.matches(_slack_event("status")) is False


def test_flow_does_not_match_when_intelligence_flag_is_disabled() -> None:
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=False,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    assert flow.matches(_slack_event("status")) is False


def test_flow_matches_strict_command_when_enabled() -> None:
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            GITHUB_APP_ID="",
            GITHUB_APP_PRIVATE_KEY="",
            LINEAR_API_KEY="",
            LINEAR_WEBHOOK_SECRET="",
            LINEAR_OAUTH_CLIENT_ID="",
            NOTION_TOKEN="",
        )
    )

    assert flow.matches(_slack_event("sources")) is True
    assert flow.matches(_slack_event("memory")) is True
    assert flow.matches(_slack_event("memory: what did I decide?")) is True
    assert flow.matches(_slack_event("what sources can you use for this answer?")) is False
    assert flow.matches(_slash_event("sources")) is True
    assert flow.matches(_slash_event("please do something unsupported")) is True


def test_router_preserves_chat_fallback_for_non_commands() -> None:
    control = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            GITHUB_APP_ID="",
            GITHUB_APP_PRIVATE_KEY="",
            LINEAR_API_KEY="",
            LINEAR_WEBHOOK_SECRET="",
            LINEAR_OAUTH_CLIENT_ID="",
            NOTION_TOKEN="",
        )
    )

    class FallbackFlow(SlackControlFlow):
        @property
        def name(self) -> str:
            return "fallback-chat"

        def matches(self, event: NormalizedEvent) -> bool:
            return event.source == "slack"

    registry = FlowRegistry()
    registry.register(control)
    registry.register(
        FallbackFlow(
            settings=_settings(
                NEURA_INTELLIGENCE_ENABLED=True,
                NEURA_SLACK_CONTROL_ENABLED=True,
            )
        )
    )
    router = EventRouter(registry)

    assert router.route(_slack_event("status")) is control
    assert router.route(_slack_event("please summarize this thread")) is not control


async def test_execute_posts_status_for_allowed_neura_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        assert slack_user_id == "U123"
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("status"),
        {
            "slack_client": slack_client,
            "conversation_repo": object(),
            "ingest_event_repo": object(),
            "user_repo": FakeUserRepo(),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    slack_client.post_message.assert_awaited_once()
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura status*" in text
    assert "Slack control: on" in text
    assert "Memory answers: off" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text
    assert control_event_repo.events == [
        {
            "actor_user_id": "user-1",
            "intent": "status",
            "action": None,
            "target_kind": None,
            "target_ref": None,
            "status": "responded",
        }
    ]


async def test_execute_slash_command_responds_ephemerally_without_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        assert slack_user_id == "U123"
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    respond = AsyncMock()
    slack_client = AsyncMock()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slash_event("status"),
        {
            "slack_client": slack_client,
            "slack_respond": respond,
            "user_repo": FakeUserRepo(),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    respond.assert_awaited_once()
    assert respond.await_args.kwargs["response_type"] == "ephemeral"
    assert "*Neura status*" in respond.await_args.kwargs["text"]
    slack_client.post_message.assert_not_awaited()
    assert control_event_repo.events == [
        {
            "actor_user_id": "user-1",
            "intent": "status",
            "action": None,
            "target_kind": None,
            "target_ref": None,
            "status": "responded",
        }
    ]


async def test_execute_slash_command_response_failure_is_audited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        assert slack_user_id == "U123"
        return "person@abhirupghosh.com"

    warning_events: list[tuple[str, dict[str, Any]]] = []

    class FakeLogger:
        def warning(self, event: str, **kwargs: Any) -> None:
            warning_events.append((event, kwargs))

        def info(self, event: str, **kwargs: Any) -> None:
            pass

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    monkeypatch.setattr("neura.flows.slack_control.logger", FakeLogger())
    respond = AsyncMock(side_effect=RuntimeError("Hermes TOKEN /home/abhirup/private"))
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slash_event("status"),
        {
            "slack_respond": respond,
            "user_repo": FakeUserRepo(),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert "*Neura status*" in result.output
    respond.assert_awaited_once()
    assert warning_events == [("slack_control.slash_response_failed", {})]
    assert control_event_repo.events == [
        {
            "actor_user_id": "user-1",
            "intent": "status",
            "action": None,
            "target_kind": None,
            "target_ref": None,
            "status": "failed",
        }
    ]


async def test_slack_user_resolution_failure_warning_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        assert slack_user_id == "U123"
        raise RuntimeError("Hermes TOKEN /home/abhirup/private")

    logger = RecordingLogger()

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    monkeypatch.setattr(slack_control_module, "logger", logger)

    assert await slack_control_module._resolve_slack_user_email("U123") is None
    _assert_sanitized_warning(logger, "slack_control.user_resolution_failed")


async def test_authorized_user_lookup_failure_warning_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        assert slack_user_id == "U123"
        return "person@abhirupghosh.com"

    logger = RecordingLogger()

    monkeypatch.setattr(slack_control_module, "_resolve_slack_user_email", fake_resolve)
    monkeypatch.setattr(slack_control_module, "logger", logger)

    result = await slack_control_module._resolve_authorized_user(
        "U123",
        context={"user_repo": FailingUserRepo()},
        settings=_settings(
            NEURA_SLACK_CONTROL_ALLOWED_EMAIL_DOMAINS="abhirupghosh.com",
        ),
    )

    assert result is None
    _assert_sanitized_warning(logger, "slack_control.neura_user_lookup_failed")


async def test_review_action_failure_warning_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = RecordingLogger()

    monkeypatch.setattr(slack_control_module, "logger", logger)

    response = await slack_control_module._run_review_action_command(
        SlackControlCommand(
            "review_action",
            "complete review abc",
            action="complete",
            review_item_id="abc",
        ),
        authorized_user=AuthorizedSlackUser(
            email="person@abhirupghosh.com",
            user_id="user-1",
            role="admin",
        ),
        context={"todo_repo": FakeTodoReviewRepo([], fail=True)},
        settings=_settings(NEURA_SLACK_REVIEW_CONTROL_ENABLED=True),
    )

    assert "Review item control is temporarily unavailable." in response
    _assert_sanitized_warning(logger, "slack_control.review_action_failed")


async def test_memory_credentials_failure_warning_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = RecordingLogger()

    monkeypatch.setattr(slack_control_module, "logger", logger)

    response = await slack_control_module._run_memory_credentials_command(
        SlackControlCommand(
            "memory_credentials",
            "memory credentials status",
            action="status",
        ),
        authorized_user=AuthorizedSlackUser(
            email="person@abhirupghosh.com",
            user_id="user-1",
            role="admin",
        ),
        context={"memory_mcp_credentials_repo": FailingMemoryCredentialRepo()},
        settings=_settings(NEURA_MEMORY_CREDENTIALS_ENABLED=True),
    )

    assert response == "Memory credential metadata is temporarily unavailable."
    _assert_sanitized_warning(logger, "slack_control.memory_credentials_failed")


async def test_control_event_record_failure_warning_is_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logger = RecordingLogger()

    monkeypatch.setattr(slack_control_module, "logger", logger)

    await slack_control_module._record_slack_control_event(
        context={"slack_control_event_repo": FailingSlackControlEventRepo()},
        command=SlackControlCommand(
            "memory_query",
            "memory ask Hermes TOKEN /home/abhirup/private",
            question="Hermes TOKEN /home/abhirup/private",
        ),
        actor_user_id="user-1",
        status="responded",
    )

    _assert_sanitized_warning(logger, "slack_control.event_record_failed")


async def test_execute_unknown_slash_command_returns_help_without_ingest_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    respond = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slash_event("Hermes TOKEN /home/abhirup/private"),
        {
            "slack_respond": respond,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = respond.await_args.kwargs["text"]
    assert "*Neura commands*" in text
    assert "Hermes" not in text
    assert "TOKEN" not in text
    assert "/home/abhirup" not in text


async def test_execute_memory_status_includes_safe_runtime_readiness(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("memory"),
        {
            "slack_client": slack_client,
            "memory_runtime_status": {
                "reason": "credential_resolution_failed",
                "detail": "Hermes TOKEN /home/abhirup/private should not render",
            },
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura memory*" in text
    assert "*Readiness*" in text
    assert "Memory credentials could not be used." in text
    forbidden = ("Hermes", "Gbrain", "TOKEN", "/home/abhirup")
    for term in forbidden:
        assert term not in text


async def test_execute_help_omits_hidden_admin_control_templates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_ADOPTION_ENABLED=True,
            NEURA_SCHEDULE_HANDOFF_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("help"),
        {
            "slack_client": slack_client,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura commands*" in text
    assert "`status`" in text
    assert "`sources`" in text
    assert "`memory`" in text
    assert "`help`" in text
    assert "admin controls" not in text
    assert "memory credentials" not in text
    assert "refresh source:<key>" not in text
    assert "refresh sources" not in text
    assert "run automation:<id>" not in text
    assert "pause automation:<id>" not in text
    assert "resume automation:<id>" not in text
    assert "run schedule:<key>" not in text
    assert "pause schedule:<key>" not in text
    assert "resume schedule:<key>" not in text
    assert "adopt schedule:<key>" not in text
    assert "handoff schedule:<key>" not in text
    assert "complete review:<item-id>" not in text
    assert "dismiss review:<item-id>" not in text


async def test_execute_admin_controls_lists_enabled_admin_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_ADOPTION_ENABLED=True,
            NEURA_SCHEDULE_HANDOFF_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("admin controls"),
        {
            "slack_client": slack_client,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura admin controls*" in text
    assert "Source refresh: on" in text
    assert "Schedule control: on" in text
    assert "Schedule adoption: on" in text
    assert "Schedule handoff: on" in text
    assert "Memory credential control: on" in text
    assert "`refresh source:github`" in text
    assert "`refresh sources`" in text
    assert "`schedules`" in text
    assert "`run schedule:<schedule-key>`" in text
    assert "`pause schedule:<schedule-key>`" in text
    assert "`resume schedule:<schedule-key>`" in text
    assert "`adopt schedule:<schedule-key>`" in text
    assert "`handoff schedule:<schedule-key>`" in text
    assert "`memory credentials`" in text
    assert "`revoke memory credentials`" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "run-123",
        "automation:<automation-id>",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_admin_controls_requires_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("/neura admin controls"),
        {
            "slack_client": slack_client,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "not authorized" in text
    assert "`memory credentials`" not in text
    assert "`refresh sources`" not in text


async def test_execute_admin_controls_hides_disabled_command_grammar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=False,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=False,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=False,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=False,
            NEURA_SCHEDULE_ADOPTION_ENABLED=False,
            NEURA_MEMORY_CREDENTIALS_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("admin controls"),
        {
            "slack_client": slack_client,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Source refresh: off" in text
    assert "Schedule control: off" in text
    assert "Schedule adoption: off" in text
    assert "Memory credential control: off" in text
    assert "No admin control commands are enabled" in text
    assert "`memory credentials`" not in text
    assert "`refresh sources`" not in text
    assert "`run automation:<automation-id>`" not in text


async def test_execute_memory_credential_status_is_admin_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    repo = FakeMemoryCredentialRepo()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("memory credentials"),
        {
            "slack_client": slack_client,
            "memory_mcp_credentials_repo": repo,
            "slack_control_event_repo": control_event_repo,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura memory credentials*" in text
    assert "Stored memory credentials are configured." in text
    assert "Client identifier suffix: ...cdef." in text
    assert "*Policy summary*" in text
    assert "Ready: 4; needs setup: 0; needs review: 0" in text
    assert "Next review: none" in text
    assert "*Policy readiness*" in text
    assert "Credential provisioning: ready" in text
    assert "Timeout posture: ready" in text
    assert "Audit trail: ready" in text
    assert "Data residency: ready" in text
    forbidden = (
        "https://secret.example",
        "memory-client-abcdef",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "Scope: read",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_memory_credential_revoke_requires_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    repo = FakeMemoryCredentialRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("revoke memory credentials"),
        {
            "slack_client": slack_client,
            "memory_mcp_credentials_repo": repo,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    assert repo.revoked_by is None
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "not authorized" in text
    assert "memory-client-abcdef" not in text


async def test_execute_memory_credential_revoke_is_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    repo = FakeMemoryCredentialRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("revoke memory credentials"),
        {
            "slack_client": slack_client,
            "memory_mcp_credentials_repo": repo,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    assert repo.revoked_by == "user-1"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Stored memory credentials were revoked." in text
    assert "*Policy summary*" in text
    assert "Ready: 2; needs setup: 1; needs review: 1" in text
    assert "Next review: store approved access" in text
    assert "*Policy readiness*" in text
    assert "Credential provisioning: needs setup" in text
    assert "Timeout posture: ready" in text
    assert "Audit trail: needs review" in text
    assert "Data residency: ready" in text
    forbidden = (
        "https://secret.example",
        "memory-client-abcdef",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "Scope: read",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_memory_credential_status_requires_enabled_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("memory credentials"),
        {
            "slack_client": slack_client,
            "memory_mcp_credentials_repo": FakeMemoryCredentialRepo(),
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Memory credential controls are not enabled" in text


def test_memory_credential_renderer_sanitizes_metadata_time() -> None:
    text = render_memory_credential_response(
        action="status",
        status={
            "configured": True,
            "revoked": False,
            "token_url_configured": True,
            "scope_configured": True,
            "client_id_suffix": "cdef",
            "updated_at": MaliciousMetadataTime(),
            "revoked_at": "2026-06-15T12:30:00+00:00",
        },
    )

    assert "Last metadata update: available." in text
    assert "Revoked metadata update: 2026-06-15T12:30:00+00:00." in text
    assert "Hermes" not in text
    assert "TOKEN" not in text
    assert "/home/abhirup" not in text


async def test_execute_rejects_unmapped_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(slack_user_id: str) -> None:
        return None

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            GITHUB_APP_ID="",
            GITHUB_APP_PRIVATE_KEY="",
            LINEAR_API_KEY="",
            LINEAR_WEBHOOK_SECRET="",
            LINEAR_OAUTH_CLIENT_ID="",
            NOTION_TOKEN="",
        )
    )

    result = await flow.execute(_slack_event("sources"), {"slack_client": slack_client})

    assert result.success is False
    assert result.error == "Unauthorized"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "connected Neura users" in text


async def test_execute_rejects_missing_neura_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            GITHUB_APP_ID="",
            GITHUB_APP_PRIVATE_KEY="",
            LINEAR_API_KEY="",
            LINEAR_WEBHOOK_SECRET="",
            LINEAR_OAUTH_CLIENT_ID="",
            NOTION_TOKEN="",
        )
    )

    result = await flow.execute(
        _slack_event("sources"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo(None)},
    )

    assert result.success is False
    assert result.error == "Unauthorized"


async def test_execute_rejects_inactive_neura_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sources"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo(FakeUser(is_active=False))},
    )

    assert result.success is False
    assert result.error == "Unauthorized"


async def test_execute_renders_read_only_automation_inventory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-06-15T06:02:07Z",
                "jobs": [
                    {
                        "name": "Neura GitHub PR comments -> gbrain daily ingest",
                        "schedule_display": "0 */12 * * *",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                        "last_run_at": "2026-06-15T00:03:48Z",
                        "next_run_at": "2026-06-15T12:00:00Z",
                        "prompt": "must not surface",
                        "env": {"TOKEN": "must-not-surface"},
                    }
                ],
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("automations"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo()},
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura automations*" in text
    assert "GitHub PR comment ingest" in text
    assert "sources: GitHub, Knowledge" in text
    assert "last run 2026-06-15T00:03:48Z" in text
    assert "next 2026-06-15T12:00:00Z" in text
    assert "Secrets and tokens are never shown in Slack." in text
    assert "cron" not in text.lower()
    assert "gbrain" not in text.lower()
    assert "TOKEN" not in text


async def test_execute_renders_source_coverage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "updated_at": "2026-06-15T06:02:07Z",
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "0 */12 * * *",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                    },
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 7 * * *",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                    },
                ],
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
            GITHUB_APP_ID="",
            GITHUB_APP_PRIVATE_KEY="",
            LINEAR_API_KEY="",
            LINEAR_WEBHOOK_SECRET="",
            LINEAR_OAUTH_CLIENT_ID="",
            NOTION_TOKEN="",
        )
    )

    result = await flow.execute(
        _slack_event("sources"),
        {
            "slack_client": slack_client,
            "ingest_event_repo": FakeSourceHealthRepo(),
            "project_integration_repo": object(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Source coverage*" in text
    assert "Slack conversations: ingest ready, knowledge ready" in text
    assert "Notion pages: ingest available, knowledge available" in text
    assert "Linear issues: ingest available, knowledge available" in text
    assert "GitHub pull requests: ingest available, knowledge available" in text
    assert "Circleback: ingest available, knowledge available" in text
    assert "Calendar events: ingest available, knowledge available" in text
    assert "Knowledge refreshes: ingest available, knowledge available" in text
    assert "Briefs: ingest available, knowledge available" in text
    assert "Operations: ingest available, knowledge available" in text
    assert "*Recent source activity (last 30 days)*" in text
    assert (
        "GitHub pull requests: 4 events; 3 processed; 1 open; 0 failed; "
        "last activity 2026-06-15T08:01:00+00:00; "
        "last processed 2026-06-15T08:00:00+00:00."
    ) in text
    assert "Notion pages: 2 events; 1 processed; 0 open; 1 failed" in text
    assert "Railway deployments: 1 events; 1 processed; 0 open; 0 failed" in text
    assert "Circleback: 5 events; 5 processed; 0 open; 0 failed" in text
    assert "Calendar events: 6 events; 5 processed; 1 open; 0 failed" in text
    assert "Knowledge refreshes: 1 events; 1 processed; 0 open; 0 failed" in text
    assert "Slack conversations: no source activity visible in the last 30 days." in text
    assert "*Managed schedule coverage*" in text
    assert "GitHub pull requests: GitHub PR comment ingest" in text
    assert "Notion pages: Notion meeting autofill" in text
    assert (
        "No managed schedule visible for: Slack conversations, Linear issues, Circleback, "
        "Calendar events, Knowledge refreshes, Briefs, Operations."
    ) in text
    assert "Hermes" not in text
    assert "Gbrain" not in text
    assert "TOKEN" not in text
    assert "secret.example" not in text
    assert "transcript" not in text
    assert "private" not in text


async def test_execute_renders_conversation_activity_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    monkeypatch.setattr(
        "neura.intelligence.conversation_activity._list_slack_threads",
        lambda: [
            SimpleNamespace(
                neura_user_email="other@abhirupghosh.com",
                user_text="must-not-surface-other",
                message_count=8,
                created_at="2026-06-15T11:00:00Z",
                last_activity="2026-06-15T11:00:00Z",
            ),
            SimpleNamespace(
                neura_user_email="PERSON@abhirupghosh.com",
                channel_name="secret-channel",
                user_text="Gbrain TOKEN must-not-surface",
                thread_ts="1718474400.000000",
                message_count=4,
                created_at="2026-06-15T10:00:00Z",
                last_activity="2026-06-15T10:15:00Z",
            ),
        ],
    )
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("conversations"),
        {
            "slack_client": slack_client,
            "conversation_repo": FakeConversationActivityRepo(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura conversations*" in text
    assert "Slack thread: active at 2026-06-15T10:15:00Z" in text
    assert "Chat conversation: active at 2026-06-15T09:00:00+00:00" in text
    assert "4 messages" in text
    assert "6 messages" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "secret-session",
        "secret-channel",
        "1718474400.000000",
        "must-not-surface",
        "must-not-surface-other",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_renders_reasoning_activity_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("reasoning"),
        {
            "slack_client": slack_client,
            "llm_usage_repo": FakeReasoningActivityRepo(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura reasoning activity*" in text
    assert "Slack reasoning: recorded at 2026-06-15T10:20:00+00:00" in text
    assert "900 tokens" in text
    assert "90 reasoning tokens" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "usage-secret-id",
        "openrouter",
        "trace-secret",
        "0.0987",
        "provider_request_id",
        "prompt_tokens",
        "completion_tokens",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_renders_brief_activity_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("briefs"),
        {
            "slack_client": slack_client,
            "meeting_preferences_repo": FakeBriefDeliveryRepo(),
            "automation_run_repo": FakeBriefRunActivityRepo(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura briefs*" in text
    assert "Meeting brief: delivered at 2026-06-15T10:45:00+00:00" in text
    assert "Daily to-do brief: succeeded at 2026-06-15T07:31:00Z" in text
    assert "Knowledge digest: succeeded at 2026-06-15T06:15:00Z" in text
    assert "(organization; Brief automation metadata is visible without the brief body.)" in text
    assert "Meeting brief" in text
    assert "Daily to-do brief" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
        "meeting-secret-id",
        "run-secret-id",
        "digest-run-secret-id",
        "automation-secret-id",
        "ignored-non-brief",
        "trace-secret",
        "source_refresh",
        "inputs_resolved",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_renders_knowledge_store_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("knowledge store"),
        {
            "slack_client": slack_client,
            "entity_read_repo": FakeKnowledgeStoreRepo(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura knowledge store*" in text
    assert "Entities: 5" in text
    assert "Relationships: 4" in text
    assert "Facts: 7" in text
    assert "Needs refresh: 2" in text
    assert "Artifacts: 2 entities" in text
    assert "Other entities: 3 entities" in text
    assert "GitHub: 2 entities" in text
    assert "Other sources: 3 entities" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "gbrain",
        "TOKEN",
        "/home/abhirup",
        "secret_brain_type",
        "source_ref",
        "properties",
        "prompt secret",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_renders_neura_data_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("data"),
        {
            "slack_client": slack_client,
            "user_repo": FakeUserRepo(),
            "memory_query_service": FakeMemoryQueryService(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura data map*" in text
    assert "Source events: organization" in text
    assert "Knowledge entities: organization" in text
    assert "User memory: user" in text
    assert "Brief activity: workspace" in text
    assert "Reasoning context: workspace" in text
    assert "*Slack control paths*" in text
    assert "Source events: inspect with `sources`; refresh control on" in text
    assert "Knowledge entities: inspect with `knowledge`" in text
    assert "User memory: inspect with `memory`; memory answer readiness ready" in text
    assert "credential metadata feature on for admins" in text
    assert "Review queue: inspect with `review`" in text
    assert "Automation activity: inspect with `automations` and `schedules`" in text
    assert "automation control on; schedule map on" in text
    assert "Control activity: inspect with `activity`" in text
    assert "Secrets, prompts, commands, local paths, and provider internals stay hidden." in text
    hidden_templates = (
        "refresh source:<key>",
        "refresh source:github",
        "refresh sources",
        "run automation:<id>",
        "run automation:<automation-id>",
        "pause automation:<automation-id>",
        "resume automation:<automation-id>",
        "run schedule:<key>",
        "run schedule:<schedule-key>",
        "pause schedule:<schedule-key>",
        "resume schedule:<schedule-key>",
        "memory credentials",
        "revoke memory credentials",
    )
    for template in hidden_templates:
        assert template not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_data_map_uses_effective_control_gates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=True,
            NEURA_MEMORY_CREDENTIALS_ENABLED=True,
            AUTOMATIONS_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("data map"),
        {"slack_client": slack_client, "user_repo": FakeUserRepo()},
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Source events: inspect with `sources`; refresh control off" in text
    assert "automation control off; schedule map on" in text
    assert "memory answer readiness not configured" in text
    assert "credential metadata feature on for admins" in text
    assert "refresh sources" not in text
    assert "run automation:<automation-id>" not in text
    assert "memory credentials" not in text


async def test_execute_renders_neura_review_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    now = datetime.now(UTC)
    todo_repo = FakeTodoReviewRepo(
        [
            {
                "id": "todo-1",
                "title": "Hermes TOKEN must not surface",
                "notes": "/home/abhirup/private must not surface",
                "status": "suggested",
                "due_at": now - timedelta(hours=1),
                "created_at": now - timedelta(days=2),
                "updated_at": now - timedelta(hours=2),
                "source_ref": "https://example.invalid/source",
                "raw_excerpt": "Gbrain excerpt must not surface",
            },
            {
                "id": "todo-2",
                "title": "Follow launch plan",
                "notes": "must not surface",
                "status": "active",
                "due_at": now + timedelta(days=2),
                "created_at": now - timedelta(days=1),
                "updated_at": now - timedelta(hours=1),
            },
            {
                "id": "todo-3",
                "title": "Snoozed private title",
                "status": "snoozed",
                "due_at": None,
                "created_at": now,
                "updated_at": now,
            },
            {
                "id": "todo-4",
                "title": "Done item must not count",
                "status": "done",
                "due_at": now - timedelta(days=3),
                "created_at": now,
                "updated_at": now,
            },
        ]
    )
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_REVIEW_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("review queue"),
        {
            "slack_client": slack_client,
            "todo_repo": todo_repo,
            "conversation_repo": object(),
            "automation_repo": object(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura review queue*" in text
    assert "Review queue: ready" in text
    assert todo_repo.calls == [
        {
            "owner_user_id": "user-1",
            "status": None,
            "include_terminal": False,
        }
    ]
    assert "Open review items: 3" in text
    assert "Suggested: 1" in text
    assert "Active: 1" in text
    assert "Snoozed: 1" in text
    assert "Overdue: 1" in text
    assert "Due soon: 1" in text
    assert "Latest item metadata update:" in text
    assert "Review item controls: on" in text
    assert "`complete review:<item-id>`" in text
    assert "`dismiss review:<item-id>`" in text
    assert "Captured commitments, brief actions, and review decisions stay user-scoped." in text
    assert "*Organization inputs*" in text
    assert "Automation review gates can add review work" in text
    assert "metadata-only" in text
    assert "Follow launch plan" not in text
    assert "must not surface" not in text
    assert "example.invalid" not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text
    assert "TOKEN" not in text
    assert "/home/abhirup" not in text


async def test_execute_review_action_is_default_off_without_repo_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    todo_repo = FakeTodoReviewRepo(
        [],
        action_row={
            "id": "todo-1",
            "title": "Hermes TOKEN must not surface",
            "status": "done",
        },
    )
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_REVIEW_CONTROL_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("complete review:todo-1"),
        {
            "slack_client": slack_client,
            "todo_repo": todo_repo,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Review item controls are not enabled" in text
    assert todo_repo.complete_calls == []
    assert "todo-1" not in text
    assert "Hermes" not in text
    assert "TOKEN" not in text


async def test_execute_review_complete_uses_owner_scoped_repo_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    todo_repo = FakeTodoReviewRepo(
        [],
        action_row={
            "id": "todo-1",
            "title": "Private title must not surface",
            "notes": "/home/abhirup/private must not surface",
            "status": "done",
        },
    )
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_REVIEW_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("complete review:todo-1"),
        {
            "slack_client": slack_client,
            "todo_repo": todo_repo,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    assert todo_repo.complete_calls == [
        {
            "todo_id": "todo-1",
            "owner_user_id": "user-1",
            "actor": "user",
            "actor_user_id": "user-1",
        }
    ]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura review control*" in text
    assert "Review item completed." in text
    assert "control metadata only" in text
    assert "todo-1" not in text
    assert "Private title" not in text
    assert "/home/abhirup" not in text
    assert "Hermes" not in text
    assert "TOKEN" not in text


async def test_execute_review_dismiss_uses_owner_scoped_repo_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    todo_repo = FakeTodoReviewRepo(
        [],
        action_row={
            "id": "todo-2",
            "title": "Private title must not surface",
            "status": "dismissed",
        },
    )
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_REVIEW_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("/neura dismiss review:todo-2"),
        {
            "slack_client": slack_client,
            "todo_repo": todo_repo,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    assert todo_repo.dismiss_calls == [
        {
            "todo_id": "todo-2",
            "owner_user_id": "user-1",
            "actor": "user",
            "actor_user_id": "user-1",
        }
    ]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Review item dismissed." in text
    assert "todo-2" not in text
    assert "Private title" not in text


async def test_execute_review_action_not_found_and_unavailable_do_not_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SLACK_REVIEW_CONTROL_ENABLED=True,
        )
    )

    not_found_repo = FakeTodoReviewRepo([])
    not_found = await flow.execute(
        _slack_event("complete review:missing-todo"),
        {
            "slack_client": slack_client,
            "todo_repo": not_found_repo,
            "user_repo": FakeUserRepo(),
        },
    )

    assert not_found.success is True
    not_found_text = slack_client.post_message.await_args.kwargs["text"]
    assert "Review item was not found for your Neura user." in not_found_text
    assert "missing-todo" not in not_found_text

    slack_client.reset_mock()
    unavailable = await flow.execute(
        _slack_event("dismiss review:todo-3"),
        {
            "slack_client": slack_client,
            "todo_repo": FakeTodoReviewRepo([], fail=True),
            "user_repo": FakeUserRepo(),
        },
    )

    assert unavailable.success is True
    unavailable_text = slack_client.post_message.await_args.kwargs["text"]
    assert "Review item control is temporarily unavailable." in unavailable_text
    assert "todo-3" not in unavailable_text
    assert "Hermes" not in unavailable_text
    assert "TOKEN" not in unavailable_text
    assert "/home/abhirup" not in unavailable_text


async def test_execute_renders_review_queue_unavailable_without_content_leak(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("review queue"),
        {
            "slack_client": slack_client,
            "todo_repo": FakeTodoReviewRepo([], fail=True),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Review item metadata is temporarily unavailable." in text
    assert "Unavailable: review items." in text
    assert "Hermes" not in text
    assert "TOKEN" not in text
    assert "/home/abhirup" not in text


async def test_execute_schedule_ownership_reports_disabled_when_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [{"id": "auto-source-1", "kind": "github_source_sync", "name": "GitHub source sync"}]
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("schedules"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule ownership is not enabled" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_schedule_ownership_renders_safe_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "name": "circleback-incremental-import",
                        "schedule_display": "*/30 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-github-source",
                "scope": "org",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {
                    "managed_schedule_key": "github-pr-comment-ingest",
                    "TOKEN": "must-not-surface",
                },
            },
            {
                "id": "auto-linear",
                "scope": "org",
                "kind": "linear_source_sync",
                "name": "/home/abhirup/private linear sync",
                "schedule_cron": "0 7 * * *",
                "paused": False,
                "inputs": {
                    "source_key": "linear",
                    "prompt": "must-not-surface",
                    "url": "https://secret.example",
                },
            },
        ]
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("schedule ownership"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura schedule ownership*" in text
    assert "*Decision summary*" in text
    assert "Controlled: 2; adoption candidates: 1; needs review: 0; observed only: 0" in text
    assert "Next review: decide schedule adoption" in text
    assert "GitHub PR comment ingest: matched" in text
    assert "Neura controlled" in text
    assert "controllable in Neura" in text
    assert "auto-github-source" not in text
    assert "Circleback incremental import: visible only" in text
    assert "adoption candidate" in text
    assert "not controllable yet" in text
    assert "Linear" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "hermes",
        "gbrain",
        "TOKEN",
        "must-not-surface",
        "https://secret.example",
        "/home/abhirup",
        "prompt",
        "url",
        "registry",
        "Registry",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_schedule_adoption_creates_paused_neura_row(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo([])
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_ADOPTION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("adopt schedule:notion-meeting-autofill"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    assert len(automation_repo.creates) == 1
    created = automation_repo.creates[0]
    assert created["kind"] == "managed_schedule_adoption"
    assert created["owner_user_id"] == "admin-user"
    assert created["schedule_cron"] == "0 8 * * *"
    assert created["paused"] is True
    assert created["inputs"]["managed_schedule_key"] == "notion-meeting-autofill"
    assert created["inputs"]["adoption"]["status"] == "adopted"
    assert created["inputs"]["adoption"]["execution_handoff"] == "pending"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura schedule adoption*" in text
    assert "Schedule adoption recorded in Neura." in text
    assert "Execution handoff is pending" in text
    assert control_event_repo.events == [
        {
            "actor_user_id": "admin-user",
            "intent": "schedule_adoption",
            "action": "adopt",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
        }
    ]
    forbidden = (
        "adopted-1",
        "managed_schedule_adoption",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_schedule_adoption_disabled_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo([])
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_ADOPTION_ENABLED=False,
            AUTOMATIONS_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("adopt schedule:notion-meeting-autofill"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    assert automation_repo.creates == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule adoption controls are not enabled" in text
    assert "adopted-1" not in text
    assert "managed_schedule_adoption" not in text


async def test_execute_schedule_adoption_blocks_non_admin_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo([])
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_ADOPTION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("adopt schedule:notion-meeting-autofill"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(user_id="member-user", role="member")),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    assert automation_repo.creates == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "You are not authorized to adopt organization schedules." in text
    assert "adopted-1" not in text
    assert "managed_schedule_adoption" not in text
    assert control_event_repo.events == [
        {
            "actor_user_id": "member-user",
            "intent": "schedule_adoption",
            "action": "adopt",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
        }
    ]


async def test_execute_schedule_handoff_disabled_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo([])
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_HANDOFF_ENABLED=False,
            AUTOMATIONS_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("handoff schedule:notion-meeting-autofill"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    assert automation_repo.updates == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule handoff controls are not enabled" in text
    assert "adopted-1" not in text
    assert "managed_schedule_adoption" not in text


async def test_execute_schedule_handoff_blocks_non_admin_with_denied_audit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo([])
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_HANDOFF_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("handoff schedule:notion-meeting-autofill"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(user_id="member-user", role="member")),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    assert automation_repo.updates == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "You are not authorized to configure schedule handoff." in text
    assert control_event_repo.events == [
        {
            "actor_user_id": "member-user",
            "intent": "schedule_handoff",
            "action": "handoff",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "denied",
        }
    ]


async def test_execute_schedule_handoff_configures_target_then_runs_schedule(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "notion-meeting-autofill",
                        "schedule_display": "0 8 * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "adopted-marker",
                "scope": "org",
                "owner_user_id": "admin-user",
                "kind": "managed_schedule_adoption",
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": True,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_keys": ["notion"],
                    "adoption": {"status": "adopted", "execution_handoff": "pending"},
                },
            },
            {
                "id": "auto-neura-notion-target",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "notion_daily_digest",
                "kind_version": 1,
                "name": "Notion meeting autofill",
                "schedule_cron": "0 8 * * *",
                "paused": False,
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "source_key": "notion",
                    "prompt": "Hermes Gbrain TOKEN must-not-surface",
                    "workdir": "/home/abhirup/private",
                },
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            NEURA_SCHEDULE_HANDOFF_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )
    context = {
        "slack_client": slack_client,
        "automation_repo": automation_repo,
        "automation_run_repo": run_repo,
        "queue_manager": queue_manager,
        "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        "slack_control_event_repo": control_event_repo,
    }

    result = await flow.execute(
        _slack_event("handoff schedule:notion-meeting-autofill"),
        context,
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    assert len(automation_repo.updates) == 1
    updated_id, updated_fields = automation_repo.updates[0]
    assert updated_id == "adopted-marker"
    adoption = updated_fields["inputs"]["adoption"]
    assert adoption["status"] == "adopted"
    assert adoption["execution_handoff"] == "ready"
    assert adoption["handoff_target_automation_id"] == "auto-neura-notion-target"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura schedule handoff*" in text
    assert "Schedule handoff is configured in Neura." in text
    forbidden = (
        "auto-neura-notion-target",
        "adopted-marker",
        "managed_schedule_adoption",
        "Hermes",
        "Gbrain",
        "TOKEN",
        "/home/abhirup",
    )
    for term in forbidden:
        assert term not in text

    result = await flow.execute(
        _slack_event("run schedule:notion-meeting-autofill"),
        context,
    )

    assert result.success is True
    assert automation_repo.get_calls == ["auto-neura-notion-target"]
    assert run_repo.created[0]["automation_id"] == "auto-neura-notion-target"
    assert queue_manager.enqueued == ["run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura schedule control*" in text
    assert "Schedule run queued." in text
    for term in forbidden:
        assert term not in text
    assert control_event_repo.events == [
        {
            "actor_user_id": "admin-user",
            "intent": "schedule_handoff",
            "action": "handoff",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
        },
        {
            "actor_user_id": "admin-user",
            "intent": "schedule_action",
            "action": "run",
            "target_kind": "schedule",
            "target_ref": "notion-meeting-autofill",
            "status": "responded",
        },
    ]


async def test_execute_schedule_action_runs_matched_schedule_without_leaking_ids(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "auto-github-source",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {
                    "managed_schedule_key": "github-pr-comment-ingest",
                    "prompt": "must-not-surface",
                    "TOKEN": "raw-secret-value",
                    "workdir": "/home/abhirup/private",
                },
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("run schedule:github-pr-comment-ingest"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    assert automation_repo.get_calls == ["auto-github-source"]
    assert run_repo.created[0]["automation_id"] == "auto-github-source"
    assert queue_manager.enqueued == ["run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura schedule control*" in text
    assert "Schedule run queued." in text
    forbidden = (
        "run-123",
        "auto-github-source",
        "must-not-surface",
        "TOKEN",
        "raw-secret-value",
        "/home/abhirup",
        "Hermes",
        "Gbrain",
    )
    for term in forbidden:
        assert term not in text


@pytest.mark.parametrize(
    ("command", "initial_paused", "expected_update", "expected_text"),
    [
        ("pause schedule:github-pr-comment-ingest", False, {"paused": True}, "Schedule paused."),
        ("resume schedule:github-pr-comment-ingest", True, {"paused": False}, "Schedule resumed."),
    ],
)
async def test_execute_schedule_action_updates_matched_schedule_without_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    command: str,
    initial_paused: bool,
    expected_update: dict[str, bool],
    expected_text: str,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "auto-github-source",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": initial_paused,
                "inputs": {
                    "managed_schedule_key": "github-pr-comment-ingest",
                    "prompt": "must-not-surface",
                    "TOKEN": "raw-secret-value",
                    "workdir": "/home/abhirup/private",
                },
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event(command),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": None}]
    assert automation_repo.get_calls == ["auto-github-source"]
    assert automation_repo.updates == [("auto-github-source", expected_update)]
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura schedule control*" in text
    assert expected_text in text
    forbidden = (
        "run-123",
        "auto-github-source",
        "must-not-surface",
        "TOKEN",
        "raw-secret-value",
        "/home/abhirup",
        "Hermes",
        "Gbrain",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_schedule_action_reports_not_controllable_without_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo([])
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("run schedule:github-pr-comment-ingest"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.get_calls == []
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule not found or not controllable in Neura." in text
    assert "auto-github-source" not in text
    assert "run-123" not in text


async def test_execute_schedule_action_fails_closed_on_duplicate_schedule_keys(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/30 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    },
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "auto-github-source",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {"managed_schedule_key": "github-pr-comment-ingest"},
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("run schedule:github-pr-comment-ingest"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.get_calls == []
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule not found or not controllable in Neura." in text
    assert "auto-github-source" not in text
    assert "run-123" not in text


async def test_execute_schedule_action_fails_closed_on_ambiguous_automation_matches(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "auto-github-source-1",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {"managed_schedule_key": "github-pr-comment-ingest"},
            },
            {
                "id": "auto-github-source-2",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest backup",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {"managed_schedule_key": "github-pr-comment-ingest"},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("run schedule:github-pr-comment-ingest"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.get_calls == []
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule not found or not controllable in Neura." in text
    assert "auto-github-source-1" not in text
    assert "auto-github-source-2" not in text


async def test_execute_schedule_action_reports_disabled_when_controls_are_off(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "auto-github-source",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {"managed_schedule_key": "github-pr-comment-ingest"},
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=False,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("run schedule:github-pr-comment-ingest"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    assert automation_repo.get_calls == []
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Schedule controls are not enabled in this environment." in text
    assert "auto-github-source" not in text


async def test_execute_schedule_action_blocks_unowned_org_schedule_for_non_admin(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    manifest_path = tmp_path / "jobs.json"
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "name": "github-pr-comments-ingest",
                        "schedule_display": "*/15 * * * *",
                        "enabled": True,
                        "state": "scheduled",
                    }
                ]
            }
        )
    )
    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeScheduleAutomationRepo(
        [
            {
                "id": "auto-github-source",
                "scope": "org",
                "owner_user_id": "other-user",
                "kind": "github_pr_comment_ingest",
                "name": "GitHub PR comment ingest",
                "schedule_cron": "*/15 * * * *",
                "paused": False,
                "inputs": {"managed_schedule_key": "github-pr-comment-ingest"},
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_SCHEDULE_RECONCILIATION_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_AUTOMATION_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
        )
    )

    result = await flow.execute(
        _slack_event("run schedule:github-pr-comment-ingest"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="member-user", role="member")),
        },
    )

    assert result.success is True
    assert automation_repo.get_calls == ["auto-github-source"]
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "You are not authorized to control that schedule." in text
    assert "auto-github-source" not in text
    assert "run-123" not in text


async def test_execute_renders_neura_activity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    manifest_path = tmp_path / "jobs.json"
    output_root = tmp_path / "outputs"
    safe_output_dir = output_root / "job-safe"
    safe_output_dir.mkdir(parents=True)
    output_file = safe_output_dir / "2026-06-15_08-50-00.md"
    output_file.write_text("managed output body must not surface")
    output_mtime = datetime(2026, 6, 15, 8, 50, tzinfo=UTC).timestamp()
    os.utime(output_file, (output_mtime, output_mtime))
    manifest_path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "id": "job-safe",
                        "name": "github-pr-comment-ingest",
                        "display_name": "GitHub PR comment ingest",
                        "schedule_display": "every 15m",
                        "enabled": True,
                        "state": "scheduled",
                        "last_status": "ok",
                        "last_run_at": "2026-06-15T08:45:00Z",
                        "next_run_at": "2026-06-15T09:00:00Z",
                        "command": "python ingest.py --token must-not-surface",
                    }
                ]
            }
        )
    )
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH=str(manifest_path),
            NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED=True,
            NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH=str(output_root),
        )
    )

    result = await flow.execute(
        _slack_event("activity"),
        {
            "slack_client": slack_client,
            "ingest_event_repo": FakeIngestActivityRepo(),
            "automation_run_repo": FakeAutomationRunActivityRepo(),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura activity*" in text
    assert "GitHub PR comment ingest output: recorded" in text
    assert "metadata-only output artifact recorded" in text
    assert "GitHub PR comment ingest schedule: ok" in text
    assert "Notion Daily Digest run: succeeded" in text
    assert "GitHub Pull Request Review: processed" in text
    assert "metadata-only" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text
    assert "TOKEN" not in text
    assert "/home/abhirup" not in text
    assert "must-not-surface" not in text
    assert "python ingest.py" not in text
    assert str(output_root) not in text
    assert "2026-06-15_08-50-00.md" not in text
    assert "managed output body must not surface" not in text


async def test_execute_source_refresh_reports_disabled_when_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [{"id": "auto-source-1", "kind": "notion_source_sync", "name": "Notion source sync"}]
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:notion"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Source refresh controls are not enabled" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_source_refresh_requires_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [{"id": "auto-source-1", "kind": "github_source_sync", "name": "GitHub source sync"}]
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:github"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(role="viewer")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "not authorized" in text.lower()


async def test_execute_source_refresh_queues_matching_refresh_without_leaking_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-digest",
                "scope": "org",
                "kind": "notion_daily_digest",
                "name": "Notion daily digest",
                "inputs": {"source_key": "notion", "prompt": "must-not-run"},
            },
            {
                "id": "auto-source-1",
                "scope": "org",
                "kind": "notion_source_sync",
                "name": "Legacy Notion source sync",
                "description": "Refresh Notion pages",
                "inputs": {
                    "source_key": "notion",
                    "prompt": "must-not-surface",
                    "TOKEN": "raw-secret-value",
                },
            },
            {
                "id": "auto-source-2",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Notion source refresh",
                "description": "must-not-surface",
                "inputs": {
                    "source_key": "notion",
                    "refresh_source": True,
                },
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    control_event_repo = FakeSlackControlEventRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:notion"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
            "slack_control_event_repo": control_event_repo,
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": False}]
    assert run_repo.created[0]["automation_id"] == "auto-source-2"
    assert run_repo.created[0]["inputs_resolved"] == {
        "source_key": "notion",
        "refresh_source": True,
    }
    assert queue_manager.enqueued == ["run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Notion refresh queued." in text
    assert "run-123" not in text
    assert "must-not-surface" not in text
    assert "TOKEN" not in text
    assert "raw-secret-value" not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text
    assert control_event_repo.events == [
        {
            "actor_user_id": "admin-user",
            "intent": "source_refresh",
            "action": "refresh",
            "target_kind": "source",
            "target_ref": "notion",
            "status": "responded",
        }
    ]


async def test_execute_source_refresh_queues_calendar_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-calendar-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Calendar refresh",
                "inputs": {
                    "source_key": "calendar",
                    "refresh_source": True,
                    "ingest_mode": "manual_request",
                    "calendar_user_id": "calendar-user@abhirupghosh.com",
                    "calendar_window_days": 14,
                    "max_events": 100,
                },
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:calendar"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created[0]["automation_id"] == "auto-calendar-refresh"
    assert run_repo.created[0]["inputs_resolved"]["calendar_user_id"] == "calendar-user@abhirupghosh.com"
    assert queue_manager.enqueued == ["run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Calendar refresh queued." in text
    assert "auto-calendar-refresh" not in text
    assert "run-123" not in text
    assert "must-not-surface" not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_source_refresh_requires_source_refresh_kind_for_operations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-order-sync",
                "scope": "org",
                "kind": "order_sync",
                "name": "Order sync",
                "inputs": {"source_refresh": True},
            },
            {
                "id": "auto-alert-backfill",
                "scope": "org",
                "kind": "alert_backfill",
                "name": "Alert backfill",
                "inputs": {"source_refresh": True},
            },
            {
                "id": "auto-monitor-import",
                "scope": "org",
                "kind": "monitor_import",
                "name": "Monitor import",
                "inputs": {"source_refresh": True},
            },
            {
                "id": "auto-operations-refresh",
                "scope": "org",
                "kind": "operations_source_sync",
                "name": "Operations source sync",
                "inputs": {"source_refresh": True},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:operations"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "No configured Operations refresh automation was found." in text
    assert "auto-order-sync" not in text
    assert "auto-alert-backfill" not in text
    assert "auto-monitor-import" not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_source_refresh_requires_source_refresh_kind_for_knowledge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-company-brain-sync",
                "scope": "org",
                "kind": "company_brain_daily_sync",
                "name": "Company brain daily sync",
                "inputs": {"source_refresh": True},
            },
            {
                "id": "auto-nightly-dream",
                "scope": "org",
                "kind": "nightly_dream_cycle",
                "name": "Nightly dream cycle",
                "inputs": {"source_refresh": True},
            },
            {
                "id": "auto-knowledge-refresh",
                "scope": "org",
                "kind": "knowledge_source_sync",
                "name": "Knowledge source sync",
                "inputs": {"source_refresh": True},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:knowledge"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "No configured Knowledge refresh automation was found." in text
    assert "auto-company-brain-sync" not in text
    assert "auto-nightly-dream" not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_source_refresh_created_but_not_queued_stays_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-source-queue-fails",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Notion source refresh",
                "description": "must-not-surface",
                "inputs": {
                    "source_key": "notion",
                    "refresh_source": True,
                },
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:notion"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": FakeQueueManager(fail=True),
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created[0]["automation_id"] == "auto-source-queue-fails"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Notion refresh created but not queued." in text
    forbidden = (
        "run-123",
        "auto-source-queue-fails",
        "must-not-surface",
        "TOKEN",
        "raw-secret-value",
        "/home/abhirup",
        "Hermes",
        "Gbrain",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_source_refresh_ignores_pull_request_brief(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-pr-brief",
                "scope": "org",
                "kind": "github_pull_request_daily_brief",
                "name": "GitHub pull request daily brief",
                "inputs": {"source_key": "github"},
            },
            {
                "id": "auto-important",
                "scope": "org",
                "kind": "github_important_alert",
                "name": "GitHub important alert",
                "inputs": {"source_key": "github", "purpose": "important alert"},
            },
            {
                "id": "auto-source-1",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "GitHub source refresh",
                "inputs": {"source_key": "github", "refresh_source": True},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh source:github"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created[0]["automation_id"] == "auto-source-1"
    assert queue_manager.enqueued == ["run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "GitHub refresh queued." in text
    assert "run-123" not in text
    assert "More than one" not in text


async def test_execute_source_refresh_fails_closed_for_ambiguous_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-source-1",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "GitHub source sync",
                "inputs": {"source_key": "github", "refresh_source": True},
            },
            {
                "id": "auto-source-2",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "GitHub PR ingest",
                "inputs": {"source_key": "github", "refresh_source": True},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sync source:github"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "More than one GitHub refresh automation matched" in text


async def test_execute_all_source_refresh_reports_disabled_when_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [{"id": "auto-source-1", "kind": "notion_source_sync", "name": "Notion source sync"}]
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("refresh sources"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Source refresh controls are not enabled" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_all_source_refresh_requires_admin_without_registry_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [{"id": "auto-source-1", "kind": "github_source_sync", "name": "GitHub source sync"}]
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sync all sources"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "user_repo": FakeUserRepo(FakeUser(role="viewer")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "GitHub: not authorized." in text
    assert "Linear: not authorized." in text
    assert "Notion: not authorized." in text
    assert "Slack: not authorized." in text
    assert "Calendar: not authorized." in text
    assert "Circleback: not authorized." in text
    assert "Briefs: not authorized." in text
    assert "Knowledge: not authorized." in text
    assert "Operations: not authorized." in text
    assert "auto-source-1" not in text


async def test_execute_all_source_refresh_queues_each_configured_source_without_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-github-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "GitHub source refresh",
                "inputs": {
                    "source_key": "github",
                    "refresh_source": True,
                },
            },
            {
                "id": "auto-linear-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Linear source refresh",
                "inputs": {"source_key": "linear", "refresh_source": True},
            },
            {
                "id": "auto-notion-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Notion source refresh",
                "inputs": {"source_key": "notion", "refresh_source": True},
            },
            {
                "id": "auto-notion-brief",
                "scope": "org",
                "kind": "notion_daily_digest",
                "name": "Notion daily digest",
                "inputs": {"source_key": "notion", "prompt": "must-not-run"},
            },
            {
                "id": "auto-legacy-github-refresh",
                "scope": "org",
                "kind": "github_source_sync",
                "name": "Legacy GitHub source sync",
                "inputs": {
                    "source_key": "github",
                    "source_refresh": True,
                    "TOKEN": "raw-secret-value",
                },
            },
            {
                "id": "auto-legacy-notion-refresh",
                "scope": "org",
                "kind": "notion_source_sync",
                "name": "Legacy Notion source sync",
                "inputs": {"source_key": "notion", "workdir": "/home/abhirup/private"},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh sources"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert automation_repo.list_calls == [{"scope": "org", "owner_user_id": None, "paused": False}]
    assert [call["automation_id"] for call in run_repo.created] == [
        "auto-github-refresh",
        "auto-linear-refresh",
        "auto-notion-refresh",
    ]
    assert len(queue_manager.enqueued) == 3
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "GitHub: refresh queued." in text
    assert "Linear: refresh queued." in text
    assert "Notion: refresh queued." in text
    assert "Slack: no configured refresh automation found." in text
    forbidden = (
        "run-123",
        "auto-github-refresh",
        "auto-linear-refresh",
        "auto-notion-refresh",
        "auto-notion-brief",
        "auto-legacy-github-refresh",
        "auto-legacy-notion-refresh",
        "raw-secret-value",
        "must-not-surface",
        "must-not-run",
        "/home/abhirup",
        "Hermes",
        "Gbrain",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_all_source_refresh_respects_explicit_source_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-github-brief-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "GitHub pull request brief sync",
                "inputs": {"source_key": "github", "refresh_source": True},
            },
            {
                "id": "auto-notion-digest-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Notion daily digest refresh",
                "inputs": {"source_key": "notion", "refresh_source": True},
            },
            {
                "id": "auto-linear-comment-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Linear comment refresh",
                "inputs": {"source_key": "linear", "refresh_source": True},
            },
            {
                "id": "auto-briefs-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Briefs source sync",
                "inputs": {"source_key": "briefs", "refresh_source": True},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh sources"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert [call["automation_id"] for call in run_repo.created] == [
        "auto-github-brief-refresh",
        "auto-linear-comment-refresh",
        "auto-notion-digest-refresh",
        "auto-briefs-refresh",
    ]
    assert queue_manager.enqueued == ["run-123", "run-123", "run-123", "run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "GitHub: refresh queued." in text
    assert "Linear: refresh queued." in text
    assert "Notion: refresh queued." in text
    assert "Briefs: refresh queued." in text
    assert "More than one Briefs refresh automation matched" not in text
    assert "auto-github-brief-refresh" not in text
    assert "auto-linear-comment-refresh" not in text
    assert "auto-notion-digest-refresh" not in text
    assert "auto-briefs-refresh" not in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_all_source_refresh_deduplicates_shared_source_automation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-all-sources",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Daily source refresh",
                "description": "must-not-surface",
                "inputs": {
                    "source_keys": ["github", "linear", "notion", "slack"],
                    "refresh_source": True,
                },
            }
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("sync all sources"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert [call["automation_id"] for call in run_repo.created] == ["auto-all-sources"]
    assert queue_manager.enqueued == ["run-123"]
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "GitHub: refresh queued." in text
    assert "Linear: refresh queued." in text
    assert "Notion: refresh queued." in text
    assert "Slack: refresh queued." in text
    assert "auto-all-sources" not in text
    assert "run-123" not in text
    assert "must-not-surface" not in text


async def test_execute_all_source_refresh_blocks_shared_job_when_any_source_is_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    automation_repo = FakeSourceRefreshAutomationRepo(
        [
            {
                "id": "auto-all-sources",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "Daily source refresh",
                "description": "must-not-surface",
                "inputs": {
                    "source_keys": ["github", "linear", "notion", "slack"],
                    "refresh_source": True,
                },
            },
            {
                "id": "auto-github-refresh",
                "scope": "org",
                "kind": "source_refresh",
                "kind_version": 1,
                "name": "GitHub source sync",
                "inputs": {"source_key": "github", "refresh_source": True},
            },
        ]
    )
    run_repo = FakeAutomationControlRunRepo()
    queue_manager = FakeQueueManager()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("refresh sources"),
        {
            "slack_client": slack_client,
            "automation_repo": automation_repo,
            "automation_run_repo": run_repo,
            "queue_manager": queue_manager,
            "user_repo": FakeUserRepo(FakeUser(user_id="admin-user", role="admin")),
        },
    )

    assert result.success is True
    assert run_repo.created == []
    assert queue_manager.enqueued == []
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "GitHub: multiple refresh automations matched." in text
    assert "Linear: multiple refresh automations matched." in text
    assert "Notion: multiple refresh automations matched." in text
    assert "Slack: multiple refresh automations matched." in text
    assert "auto-all-sources" not in text
    assert "auto-github-refresh" not in text
    assert "run-123" not in text
    assert "must-not-surface" not in text


async def test_execute_memory_query_reports_disabled_when_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    service = FakeMemoryQueryService()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=False,
        )
    )

    result = await flow.execute(
        _slack_event("memory: what did I decide?"),
        {
            "slack_client": slack_client,
            "memory_query_service": service,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    assert service.request is None
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "Memory answers are not enabled" in text
    assert "Hermes" not in text
    assert "Gbrain" not in text


async def test_execute_memory_query_uses_scoped_service_and_sanitizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    service = FakeMemoryQueryService(
        MemoryQueryResult(
            status="ready",
            answer=(
                "Hermes and Gbrain used TOKEN=/home/abhirup/.secret "
                "ghp_123456789abcdefghi sk-proj-123456789abcdef xoxb-123456789"
            ),
            scope="user",
            citations=(
                MemoryCitation(
                    title="Gbrain note TOKEN",
                    source="Hermes",
                    scope="organization",
                ),
            ),
            latency_ms=11,
        )
    )
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("ask memory: what did I decide?"),
        {
            "slack_client": slack_client,
            "memory_query_service": service,
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    assert service.request is not None
    assert service.request.question == "what did I decide?"
    assert service.request.owner_user_id == "user-1"
    assert service.request.actor_user_id == "user-1"
    assert service.request.scope == "user"
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "*Neura memory answer*" in text
    forbidden = (
        "Hermes",
        "Gbrain",
        "hermes",
        "gbrain",
        "TOKEN",
        "ghp_123456789abcdefghi",
        "sk-proj-123456789abcdef",
        "xoxb-123456789",
        "/home/abhirup",
    )
    for term in forbidden:
        assert term not in text


async def test_execute_memory_query_provider_error_degrades_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("memory: what did I decide?"),
        {
            "slack_client": slack_client,
            "memory_query_service": FakeMemoryQueryService(fail=True),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "temporarily unavailable" in text
    assert "Hermes" not in text
    assert "TOKEN" not in text


async def test_execute_memory_query_times_out_slow_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(slack_user_id: str) -> str:
        return "person@abhirupghosh.com"

    monkeypatch.setattr("neura.slack.thread_store.resolve_slack_user", fake_resolve)
    monkeypatch.setattr("neura.flows.slack_control.MEMORY_QUERY_TIMEOUT_SECONDS", 0.001)
    slack_client = AsyncMock()
    flow = SlackControlFlow(
        settings=_settings(
            NEURA_INTELLIGENCE_ENABLED=True,
            NEURA_SLACK_CONTROL_ENABLED=True,
            NEURA_MEMORY_QUERY_ENABLED=True,
        )
    )

    result = await flow.execute(
        _slack_event("memory: what did I decide?"),
        {
            "slack_client": slack_client,
            "memory_query_service": FakeMemoryQueryService(slow=True),
            "user_repo": FakeUserRepo(),
        },
    )

    assert result.success is True
    text = slack_client.post_message.await_args.kwargs["text"]
    assert "temporarily unavailable" in text
