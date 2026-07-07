"""Tests for org-brain admin and proxy orchestration API routes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.meetings import MeetingIntelligenceService
from neura.meetings.intelligence import ActionItemStateConflictError
from neura.server.api import api_router
from neura.server.api_admin_orchestration import (
    _hydrate_workbench_evidence_urls,
    _json_loads,
    _pr_companion_payload,
    _proxy_visible_to_asker,
)
from neura.server.api_auth import get_rate_limiter


@dataclass
class MockUser:
    id: str = "admin-1"
    email: str = "admin@abhirupghosh.com"
    role: str = "admin"
    is_active: bool = True


class RecordingAdminService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def run_now(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("run_now", kwargs))
        return {"run_id": "cron-run-1", "status": "queued", "cron": kwargs["name"]}

    async def revoke_notion_access(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("revoke_notion_access", kwargs))
        return {"audit_hits": [{"retrieval_id": "audit-1"}], "refreshed": True}

    async def merge_persons(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("merge_persons", kwargs))
        return {"merged_person_id": kwargs["winner"], "audit_id": "merge-audit-1"}

    async def get_pr(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_pr", kwargs))
        return {"number": kwargs["number"], "sections": [{"title": "Summary"}]}

    async def get_onboarding_state(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_onboarding_state", kwargs))
        return {"user_id": kwargs["user_id"], "step": "connectors"}

    async def seed_test_data(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("seed_test_data", kwargs))
        return {"seed_id": "seed-1", "created": {"persons": 2, "edges": 1}}


class RecordingProxyService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_entity_projection(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_entity_projection", kwargs))
        return {
            "id": kwargs["entity_id"],
            "compiled_truth": {"title": "Sapna G"},
            "addenda": [{"source": "slack"}],
        }

    async def get_meeting(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_meeting", kwargs))
        return {"id": kwargs["meeting_id"], "action_items": [], "decisions": []}

    async def approve_action_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("approve_action_item", kwargs))
        return {
            "meeting_id": kwargs["meeting_id"],
            "action_item": {
                "id": kwargs["action_item_id"],
                "status": "approved",
                "linear_issue": {"identifier": f"NEURA-DRAFT-{kwargs['action_item_id']}"},
            },
        }

    async def discard_action_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("discard_action_item", kwargs))
        return {
            "meeting_id": kwargs["meeting_id"],
            "action_item": {"id": kwargs["action_item_id"], "status": "discarded"},
        }

    async def set_brief_preference(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("set_brief_preference", kwargs))
        return {
            "meeting_id": kwargs["meeting_id"],
            "preferences": {"briefs_enabled": kwargs["enabled"]},
        }


class ConflictProxyService(RecordingProxyService):
    async def approve_action_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("approve_action_item", kwargs))
        raise ActionItemStateConflictError("Discarded action items cannot be approved")

    async def discard_action_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("discard_action_item", kwargs))
        raise ActionItemStateConflictError("Approved action items cannot be discarded")


class UnknownActionProxyService(RecordingProxyService):
    async def approve_action_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("approve_action_item", kwargs))
        raise KeyError(f"Unknown action item: {kwargs['action_item_id']}")

    async def discard_action_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("discard_action_item", kwargs))
        raise KeyError(f"Unknown action item: {kwargs['action_item_id']}")


class MissingMeetingPreferenceService(RecordingProxyService):
    async def set_brief_preference(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("set_brief_preference", kwargs))
        raise LookupError(f"Meeting not found: {kwargs['meeting_id']}")


class RecordingEntityReadRepository:
    def __init__(self, entity: dict[str, Any] | None) -> None:
        self.entity = entity
        self.calls: list[dict[str, Any]] = []

    async def get_entity(self, **kwargs: Any) -> dict[str, Any] | None:
        self.calls.append(kwargs)
        return self.entity


def test_admin_proxy_json_loads_falls_back_on_malformed_json() -> None:
    assert _json_loads("{", {"safe": True}) == {"safe": True}


def test_proxy_visible_to_asker_denies_dict_scope_without_user_keys() -> None:
    assert not _proxy_visible_to_asker({"scope": "personal"}, "user-1")
    assert not _proxy_visible_to_asker({"scope": "personal", "visible_to_user_ids": []}, "user-1")


def test_proxy_visible_to_asker_allows_dict_owner_and_member_matches() -> None:
    assert _proxy_visible_to_asker({"scope": "personal", "owner_user_id": "user-1"}, "user-1")
    assert _proxy_visible_to_asker(
        {"scope": "restricted", "visible_to_user_ids": ["user-1"]}, "user-1"
    )


class RecordingSeedDb:
    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.pool = _RecordingPool(self)

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return []


class _RecordingPool:
    def __init__(self, db: Any) -> None:
        self._db = db

    def acquire(self) -> _RecordingAcquire:
        return _RecordingAcquire(_RecordingConn(self._db))


class _RecordingAcquire:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _RecordingConn:
        return self._conn

    async def __aexit__(self, *args: Any) -> None:
        return None


class _RecordingTransaction:
    def __init__(self, conn: _RecordingConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _RecordingTransaction:
        self._conn.in_transaction = True
        return self

    async def __aexit__(self, *args: Any) -> None:
        self._conn.in_transaction = False


class _RecordingConn:
    def __init__(self, db: Any) -> None:
        self._db = db
        self.in_transaction = False

    def transaction(self) -> _RecordingTransaction:
        return _RecordingTransaction(self)

    def is_in_transaction(self) -> bool:
        return self.in_transaction

    async def fetchval(self, _query: str, *_args: Any) -> None:
        return None

    async def execute(self, query: str, *args: Any) -> None:
        self._db.calls.append((query, args))

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        return await self._db.execute(query, args)


class RecordingPrCompanionDb:
    dialect = "postgres"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.pool = _RecordingPool(self)

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if "FROM entities" in query and "source_id LIKE" in query:
            return [
                {
                    "id": "artifact-pr-42",
                    "tenant_id": "tenant-e2e",
                    "slug": "github-pr-abhirupghosh-neura-42",
                    "display_name": "abhirupghosh/neura #42: Ship PR Companion",
                    "properties": {
                        "subtype": "github_pr",
                        "pr": {
                            "number": 42,
                            "title": "Ship PR Companion",
                            "state": "open",
                            "created_at": "2026-05-10T20:00:00Z",
                            "updated_at": "2026-05-10T20:01:00Z",
                            "draft": False,
                            "merged": False,
                            "commits": 3,
                            "author": {"login": "codex"},
                            "urls": {
                                "html": "https://github.com/abhirupghosh/neura/pull/42"
                            },
                            "base": {
                                "ref": "main",
                                "repo_full_name": "abhirupghosh/neura",
                            },
                            "head": {"ref": "feat/pr-companion"},
                        },
                        "repository": {"full_name": "abhirupghosh/neura"},
                        "decision_references": [
                            {"reference": "ADR-004", "reference_type": "token"}
                        ],
                        "decision_reference_state": {
                            "status": "explicit_refs_found",
                            "count": 1,
                        },
                        "cross_source_trace": {
                            "discussed_in": [
                                {
                                    "id": "slack-pr-42",
                                    "title": "#neura-dev PR review thread",
                                    "location": "Slack",
                                    "url": "https://slack.example.com/thread/pr-42",
                                    "asker_visibility": {},
                                }
                            ]
                        },
                    },
                    "metadata": {},
                    "source": "github",
                    "source_id": "github-pr:abhirupghosh/neura#42",
                    "source_ref": "https://github.com/abhirupghosh/neura/pull/42",
                    "visibility_scope": {"scope": "workspace"},
                    "created_at": "2026-05-10T20:00:00Z",
                    "updated_at": "2026-05-10T20:01:00Z",
                }
            ]
        if "FROM edges" in query:
            return [
                {
                    "edge_id": "edge-pr-decision",
                    "edge_properties": {"reference": "ADR-004", "reference_type": "token"},
                    "decision_id": "decision-adr-004",
                    "decision_slug": "decision-adr-004",
                    "decision_display_name": "Decision ADR-004",
                    "decision_properties": {"reference": "ADR-004"},
                    "decision_source_ref": "https://github.com/abhirupghosh/neura/pull/42",
                }
            ]
        return []


@pytest.fixture(autouse=True)
def _mock_auth() -> None:
    limiter = get_rate_limiter()
    original_max_requests = limiter.max_requests
    original_window_seconds = limiter.window_seconds
    limiter.reset()
    with patch("neura.server.api_auth._get_api_auth_token", return_value="test-api-token"):
        yield
    limiter.max_requests = original_max_requests
    limiter.window_seconds = original_window_seconds
    limiter.reset()


def _client(
    ctx: Any | None = None,
    *,
    role: str | None = "admin",
    is_active: bool = True,
    tenant_id: str = "platform",
) -> TestClient:
    app = FastAPI()
    if ctx is not None:
        app.state.ctx = ctx
    app.include_router(api_router)

    if role is not None:

        class InjectUserMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = MockUser(role=role, is_active=is_active)
                request.state.tenant_id = tenant_id
                return await call_next(request)

        app.add_middleware(InjectUserMiddleware)

    return TestClient(app, headers={"Authorization": "Bearer test-api-token"})


def test_run_cron_now_returns_202_and_delegates_to_service() -> None:
    service = RecordingAdminService()
    client = _client(SimpleNamespace(admin_orchestration_service=service))

    response = client.post(
        "/api/admin/cron/pre-meeting-brief/run-now?tenant_id=tenant-e2e",
        json={"args": {"meeting_id": "meeting-1"}},
    )

    assert response.status_code == 202
    assert response.json()["run_id"] == "cron-run-1"
    assert service.calls[0][0] == "run_now"
    call = service.calls[0][1]
    assert call["tenant_id"] == "platform"
    assert call["name"] == "pre-meeting-brief"
    assert call["args"] == {"meeting_id": "meeting-1"}
    assert call["user"].role == "admin"


def test_admin_routes_use_request_tenant_over_query_override() -> None:
    service = RecordingAdminService()
    client = _client(SimpleNamespace(admin_orchestration_service=service), tenant_id="tenant-auth")

    response = client.post(
        "/api/admin/cron/pre-meeting-brief/run-now?tenant_id=attacker-tenant",
        json={"args": {}},
    )

    assert response.status_code == 202
    assert service.calls[0][1]["tenant_id"] == "tenant-auth"


def test_admin_notion_revoke_person_merge_and_seed_delegate_to_service() -> None:
    service = RecordingAdminService()
    client = _client(SimpleNamespace(admin_orchestration_service=service))

    revoke = client.post("/api/admin/notion/revoke?user=user-1&page=page-1")
    merge = client.post(
        "/api/admin/persons/merge",
        json={"a": "person-a", "b": "person-b", "winner": "person-a"},
    )
    seed = client.post(
        "/api/proxy/admin/seed-test-data",
        json={"scenario": "phase-4-profile", "args": {"fixture": "minimal"}},
    )

    assert revoke.status_code == 200
    assert revoke.json()["audit_hits"] == [{"retrieval_id": "audit-1"}]
    assert merge.status_code == 200
    assert merge.json()["merged_person_id"] == "person-a"
    assert seed.status_code == 200
    assert seed.json()["created"] == {"persons": 2, "edges": 1}
    assert [name for name, _kwargs in service.calls] == [
        "revoke_notion_access",
        "merge_persons",
        "seed_test_data",
    ]
    assert service.calls[0][1]["target_user"] == "user-1"
    assert service.calls[1][1]["body"] == {"a": "person-a", "b": "person-b", "winner": "person-a"}
    assert service.calls[2][1]["scenario"] == "phase-4-profile"


def test_seed_test_data_falls_back_to_db_fixture_when_service_is_unavailable() -> None:
    db = RecordingSeedDb()
    client = _client(SimpleNamespace(db_pool=db))

    response = client.post(
        "/api/proxy/admin/seed-test-data",
        json={"scenario": "phase-1-profile", "args": {"seed_id": "phase-1-e2e"}},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["seed_id"] == "phase-1-e2e"
    assert data["created"] == {"persons": 1, "artifacts": 2, "meetings": 1, "edges": 3}
    assert data["result"]["profile_slug"] == "sapna-g"
    assert len(db.calls) == 7
    assert db.calls[0][1][3] == "sapna-g"


def test_person_merge_rejects_winner_outside_requested_pair() -> None:
    service = RecordingAdminService()
    client = _client(SimpleNamespace(admin_orchestration_service=service))

    response = client.post(
        "/api/admin/persons/merge",
        json={"a": "person-a", "b": "person-b", "winner": "person-z"},
    )

    assert response.status_code == 422
    assert service.calls == []


def test_admin_endpoints_require_admin_role() -> None:
    client = _client(
        SimpleNamespace(admin_orchestration_service=RecordingAdminService()), role="viewer"
    )

    cron = client.post("/api/admin/cron/daily-brief/run-now", json={"args": {}})
    merge = client.post(
        "/api/admin/persons/merge",
        json={"a": "person-a", "b": "person-b", "winner": "person-a"},
    )
    seed = client.post("/api/proxy/admin/seed-test-data", json={"args": {}})

    assert cron.status_code == 403
    assert merge.status_code == 403
    assert seed.status_code == 403


def test_admin_endpoints_reject_inactive_admin() -> None:
    client = _client(
        SimpleNamespace(admin_orchestration_service=RecordingAdminService()),
        is_active=False,
    )

    response = client.post("/api/admin/cron/daily-brief/run-now", json={"args": {}})

    assert response.status_code == 403
    assert response.json()["detail"] == "Account is inactive"


def test_proxy_reads_require_authenticated_user_but_not_admin() -> None:
    admin_service = RecordingAdminService()
    proxy_service = RecordingProxyService()
    client = _client(
        SimpleNamespace(
            admin_orchestration_service=admin_service, org_brain_proxy_service=proxy_service
        ),
        role="viewer",
    )

    entity = client.get("/api/proxy/entities/entity-1")
    pr = client.get("/api/proxy/prs/42")
    onboarding = client.get("/api/proxy/onboarding/admin-1/state")
    meeting = client.get("/api/proxy/meetings/meeting-1")

    assert entity.status_code == 200
    assert entity.json()["compiled_truth"] == {"title": "Sapna G"}
    assert pr.status_code == 200
    assert pr.json()["number"] == 42
    assert onboarding.status_code == 200
    assert onboarding.json()["step"] == "connectors"
    assert meeting.status_code == 200
    assert meeting.json()["id"] == "meeting-1"
    assert proxy_service.calls[0][1]["user"].role == "viewer"
    assert admin_service.calls[0][0] == "get_pr"


def test_meeting_action_loop_mutations_delegate_to_service() -> None:
    service = RecordingProxyService()
    client = _client(SimpleNamespace(meeting_action_service=service), role="viewer")

    approved = client.post(
        "/api/proxy/meetings/meeting-1/action-items/action-1/approve",
    )
    discarded = client.post(
        "/api/proxy/meetings/meeting-1/action-items/action-1/discard",
    )

    assert approved.status_code == 200
    assert approved.json()["action_item"]["status"] == "approved"
    assert approved.json()["action_item"]["linear_issue"]["identifier"] == "NEURA-DRAFT-action-1"
    assert discarded.status_code == 200
    assert discarded.json()["action_item"]["status"] == "discarded"
    assert [name for name, _kwargs in service.calls] == [
        "approve_action_item",
        "discard_action_item",
    ]
    assert service.calls[0][1]["tenant_id"] == "platform"
    assert service.calls[0][1]["user"].role == "viewer"


@pytest.mark.parametrize(
    ("action", "detail"),
    [
        ("approve", "Discarded action items cannot be approved"),
        ("discard", "Approved action items cannot be discarded"),
    ],
)
def test_meeting_action_loop_conflict_returns_409(action: str, detail: str) -> None:
    service = ConflictProxyService()
    client = _client(SimpleNamespace(meeting_action_service=service), role="viewer")

    response = client.post(
        f"/api/proxy/meetings/meeting-1/action-items/action-1/{action}",
    )

    assert response.status_code == 409
    assert response.json()["detail"] == detail
    assert service.calls[0][0] == f"{action}_action_item"


@pytest.mark.parametrize("action", ["approve", "discard"])
def test_meeting_action_loop_unknown_action_returns_specific_404(action: str) -> None:
    service = UnknownActionProxyService()
    client = _client(SimpleNamespace(meeting_action_service=service), role="viewer")

    response = client.post(
        f"/api/proxy/meetings/meeting-1/action-items/missing-action/{action}",
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Action item not found"
    assert service.calls[0][0] == f"{action}_action_item"


def test_meeting_brief_preference_mutation_delegates_to_service() -> None:
    service = RecordingProxyService()
    client = _client(SimpleNamespace(meeting_preferences_service=service), role="viewer")

    response = client.post(
        "/api/proxy/meetings/meeting-1/preferences/briefs",
        json={"enabled": False},
    )

    assert response.status_code == 200
    assert response.json() == {
        "meeting_id": "meeting-1",
        "preferences": {"briefs_enabled": False},
    }
    assert service.calls == [
        (
            "set_brief_preference",
            {
                "tenant_id": "platform",
                "user": service.calls[0][1]["user"],
                "user_id": "admin-1",
                "meeting_id": "meeting-1",
                "enabled": False,
            },
        )
    ]
    assert service.calls[0][1]["user"].role == "viewer"


def test_meeting_brief_preference_missing_meeting_returns_404() -> None:
    service = MissingMeetingPreferenceService()
    client = _client(SimpleNamespace(meeting_preferences_service=service), role="viewer")

    response = client.post(
        "/api/proxy/meetings/missing-meeting/preferences/briefs",
        json={"enabled": False},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Meeting not found"
    assert service.calls[0][0] == "set_brief_preference"


def test_meeting_intelligence_cron_to_proxy_action_loop() -> None:
    service = MeetingIntelligenceService()
    client = _client(
        SimpleNamespace(
            cron_orchestration_service=service,
            meeting_proxy_service=service,
            meeting_action_service=service,
        ),
        role="admin",
        tenant_id="tenant-e2e",
    )

    ingest = client.post(
        "/api/admin/cron/meeting-ingest/run-now",
        json={
            "args": {
                "meeting_id": "phase3-identity-resolver",
                "minutes": (
                    "Decision: keep write-back gated.\nTODO: Priya to confirm pricing by Tuesday."
                ),
                "notion_page_id": "notion-page-1",
                "slack_canvas_id": "canvas-1",
            }
        },
    )
    meeting = client.get("/api/proxy/meetings/phase3-identity-resolver")
    action_id = meeting.json()["action_items"][0]["id"]
    approved = client.post(
        f"/api/proxy/meetings/phase3-identity-resolver/action-items/{action_id}/approve",
        json={},
    )

    assert ingest.status_code == 202
    assert ingest.json()["result"]["processed"] == 1
    assert meeting.status_code == 200
    assert meeting.json()["source"] == {
        "notion_page_id": "notion-page-1",
        "slack_canvas_id": "canvas-1",
    }
    assert meeting.json()["action_items"][0]["title"] == "Priya to confirm pricing by Tuesday"
    assert approved.status_code == 200
    assert approved.json()["action_item"]["status"] == "approved"
    assert (
        approved.json()["action_item"]["linear_issue"]["identifier"]
        == "NEURA-DRAFT-action-priya-to-confirm-pricing-by-tuesday"
    )


def test_proxy_entity_falls_back_to_db_reader_when_service_is_unavailable() -> None:
    repo = RecordingEntityReadRepository(
        {
            "id": "person-sapna-g",
            "slug": "sapna-g",
            "compiled_truth": {"display_name": "Sapna G"},
            "addenda": [],
        }
    )
    client = _client(SimpleNamespace(entity_read_repo=repo), role="viewer", tenant_id="tenant-e2e")

    response = client.get("/api/proxy/entities/sapna-g")

    assert response.status_code == 200
    assert response.json()["slug"] == "sapna-g"
    assert repo.calls == [
        {
            "tenant_id": "tenant-e2e",
            "entity_id": "sapna-g",
            "asker_user_id": "admin-1",
        }
    ]


def test_proxy_pr_falls_back_to_materialized_github_pr_artifact() -> None:
    db = RecordingPrCompanionDb()
    client = _client(SimpleNamespace(db_pool=db), role="viewer", tenant_id="tenant-e2e")

    with patch(
        "neura.server.api_admin_orchestration._read_pr_workbench_evidence",
        new=AsyncMock(return_value=[]),
    ):
        response = client.get("/api/proxy/prs/42")

    assert response.status_code == 200
    data = response.json()
    assert data["number"] == 42
    assert data["title"] == "Ship PR Companion"
    assert data["repository"] == "abhirupghosh/neura"
    assert data["author"] == "codex"
    assert data["github_url"] == "https://github.com/abhirupghosh/neura/pull/42"
    assert data["readiness"]["status"] == "awaiting_approval"
    assert data["artifacts"][0]["title"] == "Decision ADR-004"
    assert data["discussed_in"][0]["title"] == "#neura-dev PR review thread"
    assert data["discussed_in"][0]["location"] == "Slack"
    assert data["discussed_in"][0]["asker_visibility"] == {}
    assert data["decision_reference_state"]["status"] == "explicit_refs_found"
    assert [call[1] for call in db.calls] == [
        ("tenant-e2e", "artifact", "github", "%#42"),
        ("tenant-e2e", "artifact-pr-42", "REFERENCES_DECISION", "decision"),
    ]


def test_pr_companion_payload_projects_public_workbench_evidence() -> None:
    pr_row = {
        "id": "artifact-pr-42",
        "display_name": "abhirupghosh/neura #42: Ship PR Companion",
        "properties": {
            "subtype": "github_pr",
            "pr": {
                "number": 42,
                "title": "Ship PR Companion",
                "state": "open",
                "created_at": "2026-05-10T20:00:00Z",
                "updated_at": "2026-05-10T20:01:00Z",
                "author": {"login": "codex"},
                "urls": {
                    "html": "https://github.com/abhirupghosh/neura/pull/42",
                },
                "base": {"ref": "main", "repo_full_name": "abhirupghosh/neura"},
                "head": {"ref": "feat/pr-companion"},
            },
            "repository": {"full_name": "abhirupghosh/neura"},
        },
        "metadata": {},
        "source_ref": "https://github.com/abhirupghosh/neura/pull/42",
        "source_id": "github-pr:abhirupghosh/neura#42",
    }
    payload = _pr_companion_payload(
        pr_row,
        decision_rows=[],
        evidence_rows=[
            {
                "id": "ev-png",
                "agent_id": "codex",
                "kind": "screenshot",
                "title": "Login screenshot",
                "description": "Successful login state.",
                "filename": "login.png",
                "content_type": "image/png",
                "public_url": "https://r2.example.com/login.png",
                "metadata": {"media_kind": "image"},
                "created_at": "2026-05-10T20:02:00Z",
            },
            {
                "id": "ev-webm",
                "agent_id": "codex",
                "kind": "video",
                "title": "Browser replay",
                "description": "End-to-end run video.",
                "filename": "run.webm",
                "content_type": "video/webm",
                "public_url": "https://r2.example.com/run.webm",
                "metadata": {"media_kind": "video"},
                "created_at": "2026-05-10T20:03:00Z",
            },
            {
                "id": "ev-log",
                "agent_id": "codex",
                "kind": "log",
                "title": "Server log",
                "description": "Backend trace.",
                "filename": "server.log",
                "content_type": "text/plain",
                "public_url": "https://r2.example.com/server.log",
                "metadata": {},
                "created_at": "2026-05-10T20:04:00Z",
            },
        ],
    )

    assert [item["media_kind"] for item in payload["test_media"]] == ["image", "video"]
    assert payload["test_media"][0]["media_url"] == "https://r2.example.com/login.png"
    assert payload["test_media"][1]["content_type"] == "video/webm"
    assert [item["title"] for item in payload["artifacts"]] == ["Server log"]
    assert payload["artifacts"][0]["url"] == "https://r2.example.com/server.log"


def test_pr_companion_hydrates_private_r2_api_urls_for_display() -> None:
    class _Storage:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int]] = []

        async def presign_get(self, key: str, ttl_seconds: int) -> str:
            self.calls.append((key, ttl_seconds))
            return f"https://signed.example.com/{key}?ttl={ttl_seconds}"

    rows = [
        {
            "id": "ev-webm",
            "agent_id": "codex",
            "kind": "video",
            "title": "Browser replay",
            "filename": "run.webm",
            "content_type": "video/webm",
            "public_url": (
                "https://account-id.r2.cloudflarestorage.com/neura-agent-workbench/"
                "agents/owner/repo/42/codex/video/run.webm"
            ),
            "r2_key": "agents/owner/repo/42/codex/video/run.webm",
            "metadata": {"media_kind": "video"},
            "created_at": "2026-05-10T20:03:00Z",
        }
    ]
    storage = _Storage()

    asyncio.run(_hydrate_workbench_evidence_urls(rows, storage=storage, ttl_seconds=900))
    payload = _pr_companion_payload(
        {
            "id": "artifact-pr-42",
            "display_name": "owner/repo #42",
            "properties": {
                "pr": {"number": 42, "title": "Evidence PR"},
                "repository": {"full_name": "owner/repo"},
            },
        },
        decision_rows=[],
        evidence_rows=rows,
    )

    assert storage.calls == [("agents/owner/repo/42/codex/video/run.webm", 900)]
    assert payload["test_media"][0]["media_url"] == (
        "https://signed.example.com/agents/owner/repo/42/codex/video/run.webm?ttl=900"
    )
    assert payload["test_media"][0]["sources"][0]["source_url"] == (
        "https://signed.example.com/agents/owner/repo/42/codex/video/run.webm?ttl=900"
    )


def test_repo_aware_proxy_pr_filters_db_lookup_by_owner_and_repo() -> None:
    """The new ``/proxy/prs/{owner}/{repo}/{number}`` endpoint must filter on
    the exact ``(owner, repo, number)`` tuple — no LIKE wildcard, no
    cross-repo fallback."""
    db = RecordingPrCompanionDb()
    client = _client(SimpleNamespace(db_pool=db), role="viewer", tenant_id="tenant-e2e")

    with patch(
        "neura.server.api_admin_orchestration._read_pr_workbench_evidence",
        new=AsyncMock(return_value=[]),
    ):
        response = client.get("/api/proxy/prs/abhirupghosh/neura/42")

    assert response.status_code == 200
    assert response.json()["number"] == 42
    assert db.calls[0][1] == (
        "tenant-e2e",
        "artifact",
        "github",
        "github-pr:abhirupghosh/neura#42",
    )


def test_repo_aware_proxy_pr_returns_404_when_repo_does_not_match() -> None:
    """If a caller asks for the wrong repo at a known number, return 404
    rather than the most-recent match — disambiguation is the whole point."""
    db = RecordingPrCompanionDb()
    client = _client(SimpleNamespace(db_pool=db), role="viewer", tenant_id="tenant-e2e")

    response = client.get("/api/proxy/prs/abhirupghosh/design-system-schema/42")

    assert response.status_code == 404
    assert response.json()["detail"] == "PR Companion not found"


def test_repo_aware_proxy_pr_delegates_owner_repo_to_service() -> None:
    """When a service implements get_pr, it must receive owner and repo
    kwargs so the service can disambiguate without re-parsing the URL."""
    service = RecordingAdminService()
    client = _client(SimpleNamespace(admin_orchestration_service=service), role="viewer")

    response = client.get("/api/proxy/prs/abhirupghosh/neura/42")

    assert response.status_code == 200
    assert service.calls[0][0] == "get_pr"
    assert service.calls[0][1]["owner"] == "abhirupghosh"
    assert service.calls[0][1]["repo"] == "neura"
    assert service.calls[0][1]["number"] == 42


def test_legacy_proxy_pr_emits_warning_when_falling_back_to_number_only() -> None:
    """Legacy callers still resolve, but must trip a ``legacy_pr_lookup``
    warning so we can audit how often this path is hit in production."""
    db = RecordingPrCompanionDb()
    client = _client(SimpleNamespace(db_pool=db), role="viewer", tenant_id="tenant-e2e")
    recorded: list[dict[str, Any]] = []

    class _Recorder:
        def warning(self, event: str, **kwargs: Any) -> None:
            recorded.append({"event": event, **kwargs})

    with (
        patch(
            "neura.server.api_admin_orchestration._get_pr_lookup_logger",
            return_value=_Recorder(),
        ),
        patch(
            "neura.server.api_admin_orchestration._read_pr_workbench_evidence",
            new=AsyncMock(return_value=[]),
        ),
    ):
        response = client.get("/api/proxy/prs/42")

    assert response.status_code == 200
    legacy_warnings = [entry for entry in recorded if entry["event"] == "legacy_pr_lookup"]
    assert len(legacy_warnings) == 1
    assert legacy_warnings[0]["number"] == 42
    assert legacy_warnings[0]["source_id"] == "github-pr:abhirupghosh/neura#42"


def test_proxy_entity_db_reader_fallback_returns_404_when_missing() -> None:
    repo = RecordingEntityReadRepository(None)
    client = _client(SimpleNamespace(entity_read_repo=repo), role="viewer")

    response = client.get("/api/proxy/entities/missing-person")

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found"


def test_proxy_reads_reject_inactive_user() -> None:
    client = _client(
        SimpleNamespace(org_brain_proxy_service=RecordingProxyService()),
        role="viewer",
        is_active=False,
    )

    response = client.get("/api/proxy/entities/entity-1")

    assert response.status_code == 403
    assert response.json()["detail"] == "Account is inactive"


def test_onboarding_proxy_rejects_other_users_for_non_admin() -> None:
    service = RecordingAdminService()
    client = _client(SimpleNamespace(admin_orchestration_service=service), role="viewer")

    response = client.get("/api/proxy/onboarding/someone-else/state")

    assert response.status_code == 403
    assert response.json()["detail"] == "Cannot read another user's onboarding state"
    assert service.calls == []


def test_proxy_reads_return_401_without_request_user() -> None:
    client = _client(SimpleNamespace(org_brain_proxy_service=RecordingProxyService()), role=None)

    response = client.get("/api/proxy/entities/entity-1")

    assert response.status_code == 401


def test_missing_service_returns_503() -> None:
    response = _client(SimpleNamespace()).post(
        "/api/admin/cron/pre-meeting-brief/run-now",
        json={"args": {}},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Cron orchestration service unavailable"


# ---------------------------------------------------------------------------
# NEURA-500 phase 1: PR review page passthrough endpoints
# ---------------------------------------------------------------------------


class _FakePRClient:
    """Test double matching the slice of GitHubClient the PR routes use.

    Acts as its own async context manager so the route code can keep using
    ``async with client:`` without needing to know whether the underlying
    client is real or stubbed.
    """

    def __init__(
        self,
        *,
        diff: Any = None,
        files: Any = None,
        inline_comments: Any = None,
        issue_comments: Any = None,
        reviews: Any = None,
        pr_meta: dict[str, Any] | None = None,
        check_runs: list[dict[str, Any]] | None = None,
        review_threads: Any = None,
        open_prs_index: Any = None,
    ) -> None:
        self.diff = diff
        self.files = files
        self.inline_comments = inline_comments
        self.issue_comments = issue_comments
        self.reviews = reviews
        self.pr_meta = pr_meta or {}
        self.check_runs = check_runs or []
        self.review_threads = review_threads
        self.open_prs_index = open_prs_index
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def __aenter__(self) -> _FakePRClient:
        return self

    async def __aexit__(self, *exc: object) -> None:  # pragma: no cover - trivial
        return None

    async def get_pr_diff_with_shas(self, owner: str, repo: str, number: int) -> Any:
        self.calls.append(("get_pr_diff_with_shas", (owner, repo, number)))
        return self.diff

    async def list_pr_files_paginated(self, owner: str, repo: str, number: int) -> Any:
        self.calls.append(("list_pr_files_paginated", (owner, repo, number)))
        return self.files

    async def get_pr_review_comments(self, owner: str, repo: str, number: int) -> Any:
        self.calls.append(("get_pr_review_comments", (owner, repo, number)))
        return self.inline_comments

    async def get_pr_issue_comments(self, owner: str, repo: str, number: int) -> Any:
        self.calls.append(("get_pr_issue_comments", (owner, repo, number)))
        return self.issue_comments

    async def list_pr_reviews_paginated(self, owner: str, repo: str, number: int) -> Any:
        self.calls.append(("list_pr_reviews_paginated", (owner, repo, number)))
        return self.reviews

    async def get_pr_status(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        self.calls.append(("get_pr_status", (owner, repo, number)))
        if getattr(self, "_get_pr_status_raises", None) is not None:
            raise self._get_pr_status_raises  # type: ignore[misc]
        return self.pr_meta

    async def get_check_runs(self, owner: str, repo: str, sha: str) -> list[dict[str, Any]]:
        self.calls.append(("get_check_runs", (owner, repo, sha)))
        if getattr(self, "_get_check_runs_raises", None) is not None:
            raise self._get_check_runs_raises  # type: ignore[misc]
        return self.check_runs

    def configure_get_check_runs(
        self,
        *,
        raises: BaseException | None = None,
    ) -> None:
        self._get_check_runs_raises = raises

    async def get_review_threads(self, owner: str, repo: str, number: int) -> Any:
        self.calls.append(("get_review_threads", (owner, repo, number)))
        return self.review_threads

    async def list_open_prs_index(self, owner: str, repo: str) -> Any:
        self.calls.append(("list_open_prs_index", (owner, repo)))
        return self.open_prs_index

    # ------------------------------------------------------------------
    # Write helpers (NEURA-500 phase 7a). The route resolves head SHA via
    # get_pr_status, then calls post_review_comment / reply_to_review_comment /
    # post_issue_comment. Each method optionally raises a configured exception
    # so individual tests can simulate GitHub 4xx / 5xx responses.
    # ------------------------------------------------------------------
    def configure_post_review_comment(
        self,
        *,
        returns: dict[str, Any] | None = None,
        raises: BaseException | None = None,
    ) -> None:
        self._post_review_returns = returns
        self._post_review_raises = raises

    def configure_reply_to_review_comment(
        self,
        *,
        returns: dict[str, Any] | None = None,
        raises: BaseException | None = None,
    ) -> None:
        self._reply_returns = returns
        self._reply_raises = raises

    def configure_post_issue_comment(
        self,
        *,
        returns: dict[str, Any] | None = None,
        raises: BaseException | None = None,
    ) -> None:
        self._post_issue_returns = returns
        self._post_issue_raises = raises

    def configure_get_pr_status(
        self,
        *,
        raises: BaseException | None = None,
    ) -> None:
        self._get_pr_status_raises = raises

    async def post_review_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        commit_id: str,
        path: str,
        line: int,
        *,
        side: str | None = None,
        start_line: int | None = None,
        start_side: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "post_review_comment",
                (
                    owner,
                    repo,
                    pr_number,
                    body,
                    commit_id,
                    path,
                    line,
                    side,
                    start_line,
                    start_side,
                ),
            )
        )
        if getattr(self, "_post_review_raises", None) is not None:
            raise self._post_review_raises  # type: ignore[misc]
        return getattr(self, "_post_review_returns", None) or {}

    async def reply_to_review_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        comment_id: int,
        body: str,
    ) -> dict[str, Any]:
        self.calls.append(("reply_to_review_comment", (owner, repo, pr_number, comment_id, body)))
        if getattr(self, "_reply_raises", None) is not None:
            raise self._reply_raises  # type: ignore[misc]
        return getattr(self, "_reply_returns", None) or {}

    async def post_issue_comment(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        body: str,
    ) -> dict[str, Any]:
        self.calls.append(("post_issue_comment", (owner, repo, issue_number, body)))
        if getattr(self, "_post_issue_raises", None) is not None:
            raise self._post_issue_raises  # type: ignore[misc]
        return getattr(self, "_post_issue_returns", None) or {}


def _patch_github_resolver(client: _FakePRClient) -> Any:
    """Patch the resolver used by the PR routes to return our fake client."""
    from unittest.mock import AsyncMock

    return patch(
        "neura.github.app_auth.resolve_github_client_for_repo",
        new=AsyncMock(return_value=client),
    )


def test_proxy_pr_diff_returns_diff_and_shas() -> None:
    from neura.github.client import PRDiff

    fake = _FakePRClient(
        diff=PRDiff(diff="diff --git a/f b/f\n+x", head_sha="head1", base_sha="base1")
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/abhirupghosh/neura/84/diff")

    assert response.status_code == 200
    body = response.json()
    assert body == {"diff": "diff --git a/f b/f\n+x", "head_sha": "head1", "base_sha": "base1"}
    assert fake.calls == [("get_pr_diff_with_shas", ("abhirupghosh", "neura", 84))]


def test_proxy_pr_files_returns_files_and_has_more_flag() -> None:
    from neura.github.client import PaginatedResult

    fake = _FakePRClient(
        files=PaginatedResult(items=[{"filename": "a.py"}, {"filename": "b.py"}], has_more=True)
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/files")

    assert response.status_code == 200
    body = response.json()
    assert [f["filename"] for f in body["files"]] == ["a.py", "b.py"]
    assert body["has_more"] is True


def test_proxy_pr_comments_returns_inline_and_conversation_with_placeholders() -> None:
    """Inline shape: outdated comment (line=null) flows through. GraphQL overlay
    fields stay ``null`` when no matching thread exists for the REST comment id."""
    from neura.github.client import PaginatedResult, ReviewThreadsResult

    inline = PaginatedResult(
        items=[
            {
                "id": 1,
                "node_id": "PRRC_abc",
                "pull_request_review_id": 100,
                "in_reply_to_id": None,
                "path": "src/a.py",
                "line": None,
                "original_line": 539,
                "side": "RIGHT",
                "start_line": None,
                "start_side": None,
                "diff_hunk": "@@ -1 +1 @@\n+x",
                "commit_id": "head1",
                "original_commit_id": "head0",
                "subject_type": "line",
                "body": "nit: rename",
                "user": {"login": "alice", "type": "User", "id": 42},
                "created_at": "2026-05-14T10:00:00Z",
                "updated_at": "2026-05-14T10:01:00Z",
                "reactions": {"total_count": 0},
                "html_url": "https://github.com/o/r/pull/1#discussion_r1",
                "_links": {"self": {"href": "..."}},  # noisy fields are dropped
            }
        ],
        has_more=False,
    )
    issue = PaginatedResult(
        items=[
            {
                "id": 2,
                "node_id": "IC_def",
                "body": "LGTM",
                "user": {"login": "bob", "type": "User", "id": 7},
                "created_at": "2026-05-14T11:00:00Z",
                "updated_at": "2026-05-14T11:00:00Z",
                "reactions": {"total_count": 1},
                "html_url": "https://github.com/o/r/pull/1#issuecomment-2",
            }
        ],
        has_more=False,
    )
    # No matching thread for inline comment id=1; no matching issue-comment
    # state for id=2. Overlay fields must stay ``null``.
    threads = ReviewThreadsResult(threads=[], issue_comments=[], has_more=False)
    fake = _FakePRClient(inline_comments=inline, issue_comments=issue, review_threads=threads)
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/comments")

    assert response.status_code == 200
    body = response.json()
    # Inline shape: outdated line passed through; overlay keys present as null.
    [inline_view] = body["inline"]
    assert inline_view["line"] is None
    assert inline_view["original_line"] == 539
    assert inline_view["review_id"] == 100  # renamed from pull_request_review_id
    assert inline_view["author"] == {"login": "alice", "type": "User", "id": 42}
    assert inline_view["thread_id"] is None
    assert inline_view["resolved"] is None
    assert inline_view["minimized"] is None
    assert "_links" not in inline_view  # noisy passthrough fields excluded
    # Conversation shape: minimized fields null when no GraphQL state matches.
    [conv_view] = body["conversation"]
    assert conv_view["body"] == "LGTM"
    assert conv_view["minimized"] is None
    assert conv_view["minimized_reason"] is None
    assert body["pagination"] == {
        "inline_has_more": False,
        "conversation_has_more": False,
        "threads_has_more": False,
    }


def test_proxy_pr_comments_merges_graphql_thread_state_into_inline_and_conversation() -> None:
    """REST + GraphQL merge: resolved/outdated/minimized fields land on the
    right comments. Mirrors the shape observed against real PR #84."""
    from neura.github.client import PaginatedResult, ReviewThreadsResult

    inline = PaginatedResult(
        items=[
            # Resolved thread (the parent thread is resolved by octocat).
            {
                "id": 3239064362,
                "pull_request_review_id": 100,
                "path": "src/a.py",
                "line": 10,
                "user": {"login": "alice", "type": "User", "id": 42},
            },
            # Outdated thread (line is null in REST because the diff moved).
            {
                "id": 3239069112,
                "pull_request_review_id": 100,
                "path": "src/b.py",
                "line": None,
                "original_line": 539,
                "user": {"login": "alice", "type": "User", "id": 42},
            },
            # No matching thread — overlay fields must stay null.
            {
                "id": 9999999999,
                "pull_request_review_id": 100,
                "path": "src/c.py",
                "line": 1,
                "user": {"login": "alice", "type": "User", "id": 42},
            },
        ],
        has_more=False,
    )
    issue = PaginatedResult(
        items=[
            {
                "id": 4447502996,
                "body": "LGTM",
                "user": {"login": "bob", "type": "User", "id": 7},
            },
            {
                "id": 4447505579,
                "body": "spam",
                "user": {"login": "spammer", "type": "User", "id": 8},
            },
        ],
        has_more=False,
    )
    review_threads = ReviewThreadsResult(
        threads=[
            {
                "id": "PRRT_abc",
                "isResolved": True,
                "isOutdated": False,
                "isCollapsed": True,
                "resolvedBy": {"login": "octocat"},
                "comments": {
                    "nodes": [
                        {
                            "databaseId": 3239064362,
                            "isMinimized": True,
                            "minimizedReason": "OUTDATED",
                            "replyTo": None,
                        }
                    ]
                },
            },
            {
                "id": "PRRT_def",
                "isResolved": False,
                "isOutdated": True,
                "isCollapsed": False,
                # Bot-resolved threads can have resolvedBy=null even when
                # isResolved=true; we still pass it through.
                "resolvedBy": None,
                "comments": {
                    "nodes": [
                        {
                            "databaseId": 3239069112,
                            "isMinimized": False,
                            "minimizedReason": None,
                            "replyTo": None,
                        }
                    ]
                },
            },
        ],
        issue_comments=[
            {"databaseId": 4447502996, "isMinimized": False, "minimizedReason": None},
            {"databaseId": 4447505579, "isMinimized": True, "minimizedReason": "SPAM"},
        ],
        has_more=False,
    )
    fake = _FakePRClient(
        inline_comments=inline,
        issue_comments=issue,
        review_threads=review_threads,
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/abhirupghosh/neura/84/comments")

    assert response.status_code == 200
    body = response.json()
    inline_by_id = {c["id"]: c for c in body["inline"]}

    # Resolved-by-human thread: thread_id + resolved=true + resolved_by=octocat,
    # plus the per-comment isMinimized/minimizedReason.
    resolved = inline_by_id[3239064362]
    assert resolved["thread_id"] == "PRRT_abc"
    assert resolved["resolved"] is True
    assert resolved["outdated"] is False
    assert resolved["collapsed"] is True
    assert resolved["resolved_by"] == {"login": "octocat"}
    assert resolved["minimized"] is True
    assert resolved["minimized_reason"] == "OUTDATED"

    # Outdated thread (no resolvedBy yet but isOutdated=true).
    outdated = inline_by_id[3239069112]
    assert outdated["thread_id"] == "PRRT_def"
    assert outdated["resolved"] is False
    assert outdated["outdated"] is True
    assert outdated["resolved_by"] is None
    assert outdated["minimized"] is False

    # Inline comment with no matching thread keeps all overlay fields null.
    orphan = inline_by_id[9999999999]
    assert orphan["thread_id"] is None
    assert orphan["resolved"] is None
    assert orphan["outdated"] is None
    assert orphan["resolved_by"] is None
    assert orphan["minimized"] is None

    # Conversation (issue) comments pick up minimized state from the same
    # GraphQL round-trip.
    conv_by_id = {c["id"]: c for c in body["conversation"]}
    assert conv_by_id[4447502996]["minimized"] is False
    assert conv_by_id[4447502996]["minimized_reason"] is None
    assert conv_by_id[4447505579]["minimized"] is True
    assert conv_by_id[4447505579]["minimized_reason"] == "SPAM"

    # The GraphQL call was actually issued.
    assert ("get_review_threads", ("abhirupghosh", "neura", 84)) in fake.calls
    assert body["pagination"]["threads_has_more"] is False


def test_proxy_pr_reviews_groups_inline_comment_ids_by_review() -> None:
    from neura.github.client import PaginatedResult

    reviews = PaginatedResult(
        items=[
            {
                "id": 100,
                "node_id": "PRR_a",
                "user": {"login": "alice", "type": "User", "id": 1},
                "state": "CHANGES_REQUESTED",
                "body": "Please address inline comments",
                "commit_id": "head1",
                "submitted_at": "2026-05-14T10:00:00Z",
                "html_url": "https://github.com/o/r/pull/1#pullrequestreview-100",
            },
            {
                "id": 200,
                "node_id": "PRR_b",
                "user": {"login": "bob", "type": "User", "id": 2},
                "state": "APPROVED",
                "body": "",
                "commit_id": "head2",
                "submitted_at": "2026-05-14T12:00:00Z",
                "html_url": "https://github.com/o/r/pull/1#pullrequestreview-200",
            },
        ],
        has_more=False,
    )
    inline = PaginatedResult(
        items=[
            {"id": 1001, "pull_request_review_id": 100},
            {"id": 1002, "pull_request_review_id": 100},
            {"id": 1003, "pull_request_review_id": 200},
        ],
        has_more=False,
    )
    fake = _FakePRClient(reviews=reviews, inline_comments=inline)
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/reviews")

    assert response.status_code == 200
    body = response.json()
    by_id = {r["id"]: r for r in body["reviews"]}
    assert by_id[100]["state"] == "CHANGES_REQUESTED"
    assert by_id[100]["inline_comment_ids"] == [1001, 1002]
    assert by_id[200]["inline_comment_ids"] == [1003]
    assert by_id[100]["author"] == {"login": "alice", "type": "User", "id": 1}


def test_proxy_pr_checks_uses_head_sha_from_pr_meta() -> None:
    fake = _FakePRClient(
        pr_meta={"head": {"sha": "head-sha-xyz"}},
        check_runs=[
            {"id": 1, "name": "lint", "conclusion": "success"},
            {"id": 2, "name": "test", "conclusion": "failure"},
        ],
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/checks")

    assert response.status_code == 200
    body = response.json()
    assert body["head_sha"] == "head-sha-xyz"
    assert [run["name"] for run in body["check_runs"]] == ["lint", "test"]
    assert ("get_check_runs", ("o", "r", "head-sha-xyz")) in fake.calls


def test_proxy_pr_checks_returns_502_when_pr_meta_has_no_head_sha() -> None:
    fake = _FakePRClient(pr_meta={"head": {}})
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/checks")

    assert response.status_code == 502


def test_proxy_pr_checks_missing_app_permission_maps_to_403_with_hint() -> None:
    """GitHub 403 'Resource not accessible by integration' surfaces as HTTP
    403 with a remediation hint so the frontend toast points at App settings.

    This is the NEURA-500 phase-10 finding F-3: previously the bare-raised
    ``GitHubAPIError(403, ...)`` leaked as opaque ``500 Internal Server
    Error`` and the frontend rendered a generic error toast.
    """
    from neura.github.client import GitHubAPIError

    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-xyz"}})
    fake.configure_get_check_runs(
        raises=GitHubAPIError(403, "Resource not accessible by integration"),
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/checks")

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "GitHub App is missing the permission" in detail


def test_proxy_pr_checks_generic_403_bubbles_message() -> None:
    """Non-permission GitHub 403s (rate limit, blocked endpoint) bubble as
    HTTP 403 with GitHub's original message preserved."""
    from neura.github.client import GitHubAPIError

    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-xyz"}})
    fake.configure_get_check_runs(
        raises=GitHubAPIError(403, "API rate limit exceeded"),
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/1/checks")

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "API rate limit exceeded" in detail
    assert "missing the permission" not in detail


def test_proxy_pr_stack_returns_ordered_chain_with_is_current_and_position() -> None:
    """Three-PR Graphite stack — query the middle, get all three root→tip with
    the queried PR flagged is_current and position increasing from the root."""
    from neura.github.client import OpenPRsIndex

    def _pr(num: int, head: str, base: str, title: str) -> dict[str, Any]:
        return {
            "number": num,
            "title": title,
            "state": "open",
            "html_url": f"https://github.com/o/r/pull/{num}",
            "user": {"login": "alice"},
            "head": {"ref": head},
            "base": {"ref": base, "repo": {"default_branch": "main"}},
        }

    root = _pr(100, "feat/foo-base", "main", "feat: foundation")
    middle = _pr(101, "feat/foo-middle", "feat/foo-base", "feat: middle")
    tip = _pr(102, "feat/foo-tip", "feat/foo-middle", "feat: tip")

    open_index = OpenPRsIndex(
        by_head_ref={"feat/foo-base": root, "feat/foo-middle": middle, "feat/foo-tip": tip},
        by_base_ref={"main": [root], "feat/foo-base": [middle], "feat/foo-middle": [tip]},
        has_more=False,
    )
    fake = _FakePRClient(pr_meta=middle, open_prs_index=open_index)
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.get("/api/proxy/prs/o/r/101/stack")

    assert response.status_code == 200
    body = response.json()
    assert body["default_branch"] == "main"
    assert body["truncated_parents"] is False
    assert body["truncated_children"] is False
    assert [e["number"] for e in body["entries"]] == [100, 101, 102]
    assert [e["position"] for e in body["entries"]] == [0, 1, 2]
    assert [e["is_current"] for e in body["entries"]] == [False, True, False]
    assert body["entries"][1]["author"] == {"login": "alice"}
    assert body["entries"][1]["head_ref"] == "feat/foo-middle"
    assert body["entries"][1]["base_ref"] == "feat/foo-base"


def test_proxy_pr_diff_returns_503_when_no_installation_found() -> None:
    """Owner with no GitHub App installation surfaces as 503, not 500."""
    from unittest.mock import AsyncMock

    test_client = _client(SimpleNamespace())
    with patch(
        "neura.github.app_auth.resolve_github_client_for_repo",
        new=AsyncMock(return_value=None),
    ):
        response = test_client.get("/api/proxy/prs/some-org/some-repo/1/diff")

    assert response.status_code == 503
    assert "installation" in response.json()["detail"].lower()


def test_proxy_pr_endpoints_require_authentication() -> None:
    """Unauthenticated callers get 401 before any GitHub client is resolved."""
    app = FastAPI()
    app.state.ctx = SimpleNamespace()
    app.include_router(api_router)
    unauth = TestClient(app, headers={"Authorization": "Bearer test-api-token"})
    response = unauth.get("/api/proxy/prs/o/r/1/diff")
    assert response.status_code == 401


def test_orchestration_endpoints_are_rate_limited() -> None:
    limiter = get_rate_limiter()
    limiter.max_requests = 1
    limiter.reset()
    client = _client(SimpleNamespace(admin_orchestration_service=RecordingAdminService()))

    first = client.post("/api/admin/cron/daily-brief/run-now", json={"args": {}})
    second = client.post("/api/admin/cron/daily-brief/run-now", json={"args": {}})

    assert first.status_code == 202
    assert second.status_code == 429


# --------------------------------------------------------------------------
# PR Companion write path (NEURA-500 phase 7a)
# --------------------------------------------------------------------------


def _inline_github_response(**overrides: Any) -> dict[str, Any]:
    """Minimal REST inline-comment response GitHub returns from a POST."""
    base = {
        "id": 9001,
        "node_id": "PRRC_new",
        "pull_request_review_id": None,
        "in_reply_to_id": None,
        "path": "src/a.py",
        "line": 42,
        "original_line": 42,
        "side": "RIGHT",
        "start_line": None,
        "start_side": None,
        "diff_hunk": "@@ -40,3 +40,3 @@\n-x\n+y",
        "commit_id": "head-sha-current",
        "original_commit_id": "head-sha-current",
        "subject_type": "line",
        "body": "looks off",
        "user": {"login": "alice", "type": "User", "id": 42},
        "created_at": "2026-05-15T10:00:00Z",
        "updated_at": "2026-05-15T10:00:00Z",
        "reactions": {"total_count": 0},
        "html_url": "https://github.com/o/r/pull/1#discussion_r9001",
    }
    base.update(overrides)
    return base


def _issue_github_response(**overrides: Any) -> dict[str, Any]:
    base = {
        "id": 9101,
        "node_id": "IC_new",
        "body": "thanks!",
        "user": {"login": "alice", "type": "User", "id": 42},
        "created_at": "2026-05-15T10:05:00Z",
        "updated_at": "2026-05-15T10:05:00Z",
        "reactions": {"total_count": 0},
        "html_url": "https://github.com/o/r/pull/1#issuecomment-9101",
    }
    base.update(overrides)
    return base


def test_create_proxy_pr_comment_inline_resolves_head_sha_server_side() -> None:
    """Inline POST: client cannot send commit_id. Server reads get_pr_status
    and forwards head.sha to post_review_comment; response mirrors GET shape."""
    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-current"}})
    fake.configure_post_review_comment(returns=_inline_github_response())
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "looks off",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
            },
        )

    assert response.status_code == 201
    body = response.json()
    # Shape matches _inline_comment_view: review_id renamed from
    # pull_request_review_id, overlay state stays null on a fresh comment.
    assert body["id"] == 9001
    assert body["review_id"] is None
    assert body["thread_id"] is None
    assert body["resolved"] is None
    assert body["minimized"] is None
    assert body["author"] == {"login": "alice", "type": "User", "id": 42}
    # Server resolved head SHA via get_pr_status, then forwarded it as
    # commit_id; no commit_id field exists in the request.
    method_calls = [c for c in fake.calls if c[0] in {"get_pr_status", "post_review_comment"}]
    assert method_calls[0][0] == "get_pr_status"
    post_args = method_calls[1][1]
    # Positional: owner, repo, pr, body, commit_id, path, line, side, start_line, start_side
    assert post_args[4] == "head-sha-current"
    assert post_args[5] == "src/a.py"
    assert post_args[6] == 42
    assert post_args[7] == "RIGHT"
    assert post_args[8] is None
    assert post_args[9] is None


def test_create_proxy_pr_comment_inline_multiline_forwards_start_fields() -> None:
    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-current"}})
    fake.configure_post_review_comment(returns=_inline_github_response(line=42, start_line=40))
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "block looks off",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
                "start_line": 40,
                "start_side": "RIGHT",
            },
        )

    assert response.status_code == 201
    post_call = next(c for c in fake.calls if c[0] == "post_review_comment")
    args = post_call[1]
    assert args[7] == "RIGHT"  # side
    assert args[8] == 40  # start_line
    assert args[9] == "RIGHT"  # start_side


def test_create_proxy_pr_comment_reply_uses_reply_endpoint() -> None:
    fake = _FakePRClient()
    fake.configure_reply_to_review_comment(
        returns=_inline_github_response(id=9002, in_reply_to_id=3239064362)
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={"kind": "reply", "body": "agree", "in_reply_to": 3239064362},
        )

    assert response.status_code == 201
    body = response.json()
    assert body["id"] == 9002
    assert body["in_reply_to_id"] == 3239064362
    reply_call = next(c for c in fake.calls if c[0] == "reply_to_review_comment")
    # Positional: owner, repo, pr_number, comment_id, body
    assert reply_call[1] == ("o", "r", 1, 3239064362, "agree")
    # We did not call get_pr_status for replies.
    assert not any(c[0] == "get_pr_status" for c in fake.calls)


def test_create_proxy_pr_comment_conversation_uses_issue_endpoint() -> None:
    fake = _FakePRClient()
    fake.configure_post_issue_comment(returns=_issue_github_response())
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={"kind": "conversation", "body": "thanks!"},
        )

    assert response.status_code == 201
    body = response.json()
    # _conversation_comment_view shape: no path/line fields, has minimized.
    assert body["id"] == 9101
    assert body["body"] == "thanks!"
    assert "path" not in body
    assert body["minimized"] is None
    assert body["minimized_reason"] is None
    issue_call = next(c for c in fake.calls if c[0] == "post_issue_comment")
    assert issue_call[1] == ("o", "r", 1, "thanks!")


def test_create_proxy_pr_comment_validation_rejects_empty_body() -> None:
    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-current"}})
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
            },
        )
    assert response.status_code == 422  # FastAPI/Pydantic validation
    # No GitHub call attempted on validation failure.
    assert not any(c[0] == "post_review_comment" for c in fake.calls)


def test_create_proxy_pr_comment_validation_rejects_partial_multiline() -> None:
    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-current"}})
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
                "start_line": 40,
                # start_side omitted on purpose
            },
        )
    assert response.status_code == 422


def test_create_proxy_pr_comment_validation_rejects_start_line_after_line() -> None:
    fake = _FakePRClient(pr_meta={"head": {"sha": "head-sha-current"}})
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 40,
                "side": "RIGHT",
                "start_line": 42,
                "start_side": "RIGHT",
            },
        )
    assert response.status_code == 422


def test_create_proxy_pr_comment_stale_sha_maps_to_409_retry() -> None:
    """GitHub 422 'commit_id is not a valid commit SHA' becomes HTTP 409
    so the frontend can refetch + retry."""
    from neura.github.client import GitHubAPIError

    fake = _FakePRClient(pr_meta={"head": {"sha": "stale-sha"}})
    fake.configure_post_review_comment(
        raises=GitHubAPIError(422, "commit_id is not a valid commit SHA"),
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
            },
        )

    assert response.status_code == 409
    assert "retry" in response.json()["detail"].lower()


def test_create_proxy_pr_comment_other_422_bubbles_message() -> None:
    """GitHub 422 for any other reason (line not in diff) bubbles as 422."""
    from neura.github.client import GitHubAPIError

    fake = _FakePRClient(pr_meta={"head": {"sha": "head1"}})
    fake.configure_post_review_comment(
        raises=GitHubAPIError(
            422, "pull_request_review_thread.line: line must be part of the diff"
        ),
    )
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 99999,
                "side": "RIGHT",
            },
        )

    assert response.status_code == 422
    assert "line must be part of the diff" in response.json()["detail"]


def test_create_proxy_pr_comment_404_pr_bubbles() -> None:
    """get_pr_status raising 404 bubbles as HTTP 404."""
    from neura.github.client import GitHubAPIError

    fake = _FakePRClient(pr_meta={"head": {"sha": "head1"}})
    fake.configure_get_pr_status(raises=GitHubAPIError(404, "Not Found"))
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
            },
        )

    assert response.status_code == 404


def test_create_proxy_pr_comment_upstream_500_maps_to_502() -> None:
    """GitHub 5xx collapses to 502 to mark the upstream failure boundary."""
    from neura.github.client import GitHubAPIError

    fake = _FakePRClient(pr_meta={"head": {"sha": "head1"}})
    fake.configure_post_review_comment(raises=GitHubAPIError(500, "Internal Server Error"))
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
            },
        )

    assert response.status_code == 502


def test_create_proxy_pr_comment_unknown_kind_rejected_before_github_call() -> None:
    """Discriminator rejects unknown kinds at the Pydantic boundary."""
    fake = _FakePRClient()
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={"kind": "totally-bogus", "body": "x"},
        )
    assert response.status_code == 422
    assert fake.calls == []


def test_create_proxy_pr_comment_inline_502_when_head_sha_missing() -> None:
    """If GitHub returns a PR without head.sha we surface 502 rather than
    forwarding an empty commit_id to post_review_comment."""
    fake = _FakePRClient(pr_meta={"head": {}})
    fake.configure_post_review_comment(returns=_inline_github_response())
    test_client = _client(SimpleNamespace())
    with _patch_github_resolver(fake):
        response = test_client.post(
            "/api/proxy/prs/o/r/1/comments",
            json={
                "kind": "inline",
                "body": "x",
                "path": "src/a.py",
                "line": 42,
                "side": "RIGHT",
            },
        )

    assert response.status_code == 502
    # We bail before issuing the POST.
    assert not any(c[0] == "post_review_comment" for c in fake.calls)


# --------------------------------------------------------------------------
# /api/proxy/linear/{identifier}/prs — reverse-link endpoint (NEURA-500 polish)
# --------------------------------------------------------------------------


class _LinearLinksDb:
    """db_pool double for the reverse-link endpoint tests."""

    dialect = "postgres"

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return list(self.rows)


def _linked_pr_row(
    *,
    number: int,
    owner: str = "abhirupghosh",
    repo: str = "neura",
    state: str = "open",
    merged: bool = False,
    updated_at: str = "2026-05-16T01:00:00Z",
) -> dict[str, Any]:
    import json as _json

    return {
        "id": f"pr-entity-{number}",
        "tenant_id": "platform",
        "display_name": f"{owner}/{repo} #{number}: hello",
        "properties": _json.dumps(
            {
                "subtype": "github_pr",
                "pr": {
                    "number": number,
                    "title": f"PR #{number}",
                    "state": state,
                    "merged": merged,
                    "merged_at": "2026-05-15T00:00:00Z" if merged else None,
                    "urls": {"html": f"https://github.com/{owner}/{repo}/pull/{number}"},
                    "author": {"login": "abhirupghosh"},
                    "updated_at": updated_at,
                },
                "repository": {"full_name": f"{owner}/{repo}"},
            }
        ),
        "source_id": f"github-pr:{owner}/{repo}#{number}",
        "source_ref": f"https://github.com/{owner}/{repo}/pull/{number}",
        "updated_at": updated_at,
    }


def test_proxy_linear_prs_happy_path_returns_linked_prs() -> None:
    db = _LinearLinksDb(rows=[_linked_pr_row(number=106)])
    client = _client(SimpleNamespace(db_pool=db))

    response = client.get("/api/proxy/linear/NEURA-500/prs")

    assert response.status_code == 200
    payload = response.json()
    assert payload["identifier"] == "NEURA-500"
    assert len(payload["prs"]) == 1
    pr = payload["prs"][0]
    assert pr["pr_number"] == 106
    assert pr["repo_owner"] == "abhirupghosh"
    assert pr["repo_name"] == "neura"
    assert pr["state"] == "open"
    assert pr["html_url"] == "https://github.com/abhirupghosh/neura/pull/106"
    assert pr["author_login"] == "abhirupghosh"
    # And the helper queried the marker edge type.
    assert db.calls
    _, args = db.calls[0]
    assert "PR_COMPANION_LINEAR_COMMENT_WRITEBACK" in args
    assert "linear-issue:NEURA-500" in args


def test_proxy_linear_prs_forwards_state_and_limit_query_params() -> None:
    db = _LinearLinksDb(
        rows=[
            _linked_pr_row(number=10, state="open"),
            _linked_pr_row(number=11, state="closed", merged=True),
        ]
    )
    client = _client(SimpleNamespace(db_pool=db))

    response = client.get("/api/proxy/linear/NEURA-500/prs?state=open&limit=25")

    assert response.status_code == 200
    payload = response.json()
    assert [pr["pr_number"] for pr in payload["prs"]] == [10]
    # SQL LIMIT bind comes from `effective_limit * 2`.
    _, args = db.calls[0]
    assert args[-1] == 50


def test_proxy_linear_prs_invalid_identifier_returns_400() -> None:
    db = _LinearLinksDb(rows=[])
    client = _client(SimpleNamespace(db_pool=db))

    response = client.get("/api/proxy/linear/neura-500/prs")

    assert response.status_code == 400
    # No DB round-trip on validation failure.
    assert db.calls == []


def test_proxy_linear_prs_state_query_param_validated_by_fastapi() -> None:
    """Invalid ``state`` values are rejected at the request boundary (422)."""
    db = _LinearLinksDb(rows=[])
    client = _client(SimpleNamespace(db_pool=db))

    response = client.get("/api/proxy/linear/NEURA-500/prs?state=pending")

    assert response.status_code == 422
    assert db.calls == []


def test_proxy_linear_prs_limit_bounds_enforced_at_request_boundary() -> None:
    """``limit`` is constrained 1..100 by FastAPI Query(ge=1, le=100)."""
    db = _LinearLinksDb(rows=[])
    client = _client(SimpleNamespace(db_pool=db))

    too_big = client.get("/api/proxy/linear/NEURA-500/prs?limit=10000")
    too_small = client.get("/api/proxy/linear/NEURA-500/prs?limit=0")

    assert too_big.status_code == 422
    assert too_small.status_code == 422
    assert db.calls == []


def test_proxy_linear_prs_503_when_db_pool_unavailable() -> None:
    client = _client(SimpleNamespace())  # no db_pool attr

    response = client.get("/api/proxy/linear/NEURA-500/prs")

    assert response.status_code == 503
    assert "PR linear-link" in response.json()["detail"]


def test_proxy_linear_prs_requires_authentication() -> None:
    db = _LinearLinksDb(rows=[])
    # role=None disables the InjectUserMiddleware so request.state.user is missing.
    client = _client(SimpleNamespace(db_pool=db), role=None)

    response = client.get("/api/proxy/linear/NEURA-500/prs")

    assert response.status_code in {401, 403}
