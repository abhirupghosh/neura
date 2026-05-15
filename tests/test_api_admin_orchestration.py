"""Tests for org-brain admin and proxy orchestration API routes."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.meetings import MeetingIntelligenceService
from neura.meetings.intelligence import ActionItemStateConflictError
from neura.server.api import api_router
from neura.server.api_admin_orchestration import _json_loads, _proxy_visible_to_asker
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
    dialect = "mysql"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, query: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        return []


class RecordingPrCompanionDb:
    dialect = "mysql"

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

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


def test_repo_aware_proxy_pr_filters_db_lookup_by_owner_and_repo() -> None:
    """The new ``/proxy/prs/{owner}/{repo}/{number}`` endpoint must filter on
    the exact ``(owner, repo, number)`` tuple — no LIKE wildcard, no
    cross-repo fallback."""
    db = RecordingPrCompanionDb()
    client = _client(SimpleNamespace(db_pool=db), role="viewer", tenant_id="tenant-e2e")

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

    with patch(
        "neura.server.api_admin_orchestration._get_pr_lookup_logger",
        return_value=_Recorder(),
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


def test_orchestration_endpoints_are_rate_limited() -> None:
    limiter = get_rate_limiter()
    limiter.max_requests = 1
    limiter.reset()
    client = _client(SimpleNamespace(admin_orchestration_service=RecordingAdminService()))

    first = client.post("/api/admin/cron/daily-brief/run-now", json={"args": {}})
    second = client.post("/api/admin/cron/daily-brief/run-now", json={"args": {}})

    assert first.status_code == 202
    assert second.status_code == 429
