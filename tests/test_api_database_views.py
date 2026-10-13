"""Tests for Neura database-view API routes and validation."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.models.user import User
from neura.server.api_auth import api_auth_dependency
from neura.server.api_database_views import database_view_router


def _user(user_id: str = "u1") -> User:
    return User(
        id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        password_hash="x",
        api_token=None,
        role="agent",
        agent_slot=None,
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


class UserMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user_id: str = "u1") -> None:
        super().__init__(app)
        self.user_id = user_id

    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = _user(self.user_id)
        return await call_next(request)


class FakeProjectMemberRepo:
    def __init__(self, roles: dict[tuple[str, str], str | None] | None = None) -> None:
        self.roles = {("p1", "u1"): "editor"} if roles is None else roles

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.roles.get((project_id, user_id))


class FakeDatabaseViewRepo:
    def __init__(self) -> None:
        self.saved_views: dict[str, dict[str, Any]] = {
            "personal-view": {
                "id": "personal-view",
                "scope": "personal",
                "project_id": None,
                "owner_user_id": "u1",
                "name": "Mine",
                "description": "",
                "resource_families": ["code_session"],
                "filter_json": {},
                "sort_json": [],
                "group_json": {},
                "display_json": {},
                "layout": "table",
            },
            "project-view": {
                "id": "project-view",
                "scope": "project",
                "project_id": "p1",
                "owner_user_id": None,
                "name": "Shared",
                "description": "",
                "resource_families": ["code_session"],
                "filter_json": {"field": "status", "op": "eq", "value": "failed"},
                "sort_json": [{"field": "started_or_created_at", "direction": "desc"}],
                "group_json": {},
                "display_json": {"visible_fields": ["status"]},
                "layout": "table",
            },
        }
        self.overrides: dict[tuple[str, str], dict[str, Any]] = {}
        self.row_calls: list[dict[str, Any]] = []
        self.created_views: list[dict[str, Any]] = []
        self.annotation_value_writes: list[dict[str, Any]] = []
        self.annotation_fields: dict[str, dict[str, Any]] = {
            "field-text": {
                "id": "field-text",
                "scope": "personal",
                "owner_user_id": "u1",
                "project_id": None,
                "resource_family": "code_session",
                "slug": "review_note",
                "label": "Review Note",
                "value_type": "text",
                "validation_json": {},
            },
            "field-project": {
                "id": "field-project",
                "scope": "project",
                "owner_user_id": None,
                "project_id": "p1",
                "resource_family": "code_session",
                "slug": "qa_note",
                "label": "QA Note",
                "value_type": "text",
                "validation_json": {},
            },
        }

    async def list_personal_saved_views(self, owner_user_id: str) -> list[dict[str, Any]]:
        return [
            row
            for row in self.saved_views.values()
            if row["scope"] == "personal" and row["owner_user_id"] == owner_user_id
        ]

    async def list_project_saved_views(self, project_id: str) -> list[dict[str, Any]]:
        return [
            row
            for row in self.saved_views.values()
            if row["scope"] == "project" and row["project_id"] == project_id
        ]

    async def create_saved_view(self, **kwargs: Any) -> dict[str, Any]:
        row = {
            "id": f"view-{len(self.saved_views) + 1}",
            "scope": kwargs["scope"],
            "project_id": kwargs.get("project_id"),
            "owner_user_id": kwargs.get("owner_user_id"),
            "name": kwargs["name"],
            "description": kwargs.get("description", ""),
            "resource_families": kwargs["resource_families"],
            "filter_json": kwargs.get("filter_json") or {},
            "sort_json": kwargs.get("sort_json") or [],
            "group_json": kwargs.get("group_json") or {},
            "display_json": kwargs.get("display_json") or {},
            "layout": kwargs.get("layout", "table"),
        }
        self.saved_views[row["id"]] = row
        self.created_views.append(row)
        return row

    async def get_saved_view(self, saved_view_id: str) -> dict[str, Any] | None:
        return self.saved_views.get(saved_view_id)

    async def update_saved_view(
        self,
        saved_view_id: str,
        *,
        updated_by_user_id: str,
        **fields: Any,
    ) -> dict[str, Any] | None:
        del updated_by_user_id
        row = self.saved_views.get(saved_view_id)
        if row is None:
            return None
        row.update(fields)
        return row

    async def delete_saved_view(self, saved_view_id: str) -> None:
        self.saved_views.pop(saved_view_id, None)

    async def get_override(self, saved_view_id: str, user_id: str) -> dict[str, Any] | None:
        return self.overrides.get((saved_view_id, user_id))

    async def upsert_override(
        self, saved_view_id: str, user_id: str, **fields: Any
    ) -> dict[str, Any]:
        row = {
            "saved_view_id": saved_view_id,
            "user_id": user_id,
            "filter_json": fields.get("filter_json"),
            "sort_json": fields.get("sort_json"),
            "group_json": fields.get("group_json"),
            "display_json": fields.get("display_json"),
            "layout": fields.get("layout"),
        }
        self.overrides[(saved_view_id, user_id)] = row
        return row

    async def delete_override(self, saved_view_id: str, user_id: str) -> None:
        self.overrides.pop((saved_view_id, user_id), None)

    async def effective_saved_view(self, saved_view_id: str, user_id: str) -> dict[str, Any] | None:
        row = self.saved_views.get(saved_view_id)
        if row is None:
            return None
        effective = dict(row)
        override = self.overrides.get((saved_view_id, user_id))
        if override:
            if override.get("filter_json") is not None:
                effective["filter_json"] = override["filter_json"]
            if override.get("sort_json") is not None:
                effective["sort_json"] = override["sort_json"]
            if override.get("group_json") is not None:
                effective["group_json"] = override["group_json"]
            if override.get("display_json") is not None:
                effective["display_json"] = override["display_json"]
            effective["override"] = override
        return effective

    async def list_execution_rows(self, **kwargs: Any) -> dict[str, Any]:
        self.row_calls.append(kwargs)
        annotation_fields = await self.list_annotation_fields(
            owner_user_id=kwargs["user_id"],
            project_id=kwargs.get("project_id"),
            resource_families=kwargs.get("resource_families"),
        )
        field_ids = {field["id"] for field in annotation_fields}
        values = {"status": "running"}
        annotations: dict[str, Any] = {}
        if "field-text" in field_ids:
            values["annotation:field-text"] = "needs review"
            annotations["field-text"] = "needs review"
        return {
            "rows": [
                {
                    "id": "code_session:cs1",
                    "resource_family": "code_session",
                    "resource_id": "cs1",
                    "project_id": kwargs.get("project_id"),
                    "values": values,
                    "annotations": annotations,
                }
            ],
            "total": 1,
            "groups": [],
            "annotation_fields": annotation_fields,
            "facets": {"status": [{"value": "running", "label": "running", "count": 1}]},
        }

    async def list_annotation_fields(self, **kwargs: Any) -> list[dict[str, Any]]:
        owner_user_id = kwargs.get("owner_user_id")
        project_id = kwargs.get("project_id")
        resource_families = set(kwargs.get("resource_families") or [])
        rows: list[dict[str, Any]] = []
        for field in self.annotation_fields.values():
            if resource_families and field["resource_family"] not in resource_families:
                continue
            if (
                field["scope"] == "personal"
                and owner_user_id is not None
                and field["owner_user_id"] == owner_user_id
            ):
                rows.append(field)
            if (
                field["scope"] == "project"
                and project_id is not None
                and field["project_id"] == project_id
            ):
                rows.append(field)
        return rows

    async def create_annotation_field(self, **kwargs: Any) -> dict[str, Any]:
        row = {"id": "field-new", **kwargs, "validation_json": kwargs.get("validation_json") or {}}
        self.annotation_fields[row["id"]] = row
        return row

    async def get_annotation_field(self, field_id: str) -> dict[str, Any] | None:
        return self.annotation_fields.get(field_id)

    async def upsert_annotation_value(self, **kwargs: Any) -> dict[str, Any]:
        self.annotation_value_writes.append(kwargs)
        return kwargs

    async def get_execution_row_evidence(self, **kwargs: Any) -> dict[str, Any] | None:
        self.row_calls.append({"evidence": kwargs})
        if kwargs["resource_id"] == "missing":
            return None
        return {
            "resource_family": kwargs["resource_family"],
            "resource_id": kwargs["resource_id"],
            "row": {"status": "running"},
            "events": [{"seq": 0, "type": "started"}],
        }


def _client(
    *,
    repo: FakeDatabaseViewRepo | None = None,
    member_repo: FakeProjectMemberRepo | None = None,
    user_id: str = "u1",
    override_auth: bool = True,
    user_middleware: bool = True,
) -> tuple[TestClient, FakeDatabaseViewRepo]:
    app = FastAPI()
    database_view_repo = repo or FakeDatabaseViewRepo()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "database_view_repo": database_view_repo,
            "project_member_repo": member_repo or FakeProjectMemberRepo(),
        },
    )()
    if user_middleware:
        app.add_middleware(UserMiddleware, user_id=user_id)
    if override_auth:
        app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.include_router(database_view_router)
    return TestClient(app), database_view_repo


def _signed_proxy_headers(*, token: str, user_id: str = "u1") -> dict[str, str]:
    signature = hmac.new(token.encode(), user_id.encode(), "sha256").hexdigest()
    return {
        "Authorization": f"Bearer {token}",
        "X-User-Id": user_id,
        "X-User-Id-Signature": signature,
        "X-User-Email": f"{user_id}@example.com",
        "X-User-Name": user_id,
        "X-User-Role": "agent",
        "X-User-Is-Active": "true",
    }


def test_database_views_accept_proxy_signed_user_headers(monkeypatch) -> None:
    token = "shared-token"
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("API_AUTH_TOKEN", token)
    get_settings.cache_clear()
    try:
        client, _repo = _client(override_auth=False, user_middleware=False)

        response = client.get("/api/database-views", headers=_signed_proxy_headers(token=token))

        assert response.status_code == 200
        assert [view["id"] for view in response.json()["views"]] == ["personal-view"]
    finally:
        get_settings.cache_clear()


def test_rejects_invalid_filter_field() -> None:
    client, repo = _client()

    response = client.post(
        "/api/database-views",
        json={
            "name": "Bad",
            "resource_families": ["code_session"],
            "filters": {"field": "not_a_field", "op": "eq", "value": "x"},
        },
    )

    assert response.status_code == 422
    assert repo.created_views == []


def test_project_shared_create_requires_editor_role() -> None:
    client, repo = _client(member_repo=FakeProjectMemberRepo({("p1", "u1"): "viewer"}))

    response = client.post(
        "/api/projects/p1/database-views",
        json={"name": "Shared", "resource_families": ["code_session"]},
    )

    assert response.status_code == 404
    assert repo.created_views == []


def test_project_shared_rows_are_project_scoped() -> None:
    client, repo = _client()

    response = client.post(
        "/api/database-rows/query",
        json={"resource_families": ["code_session"], "project_id": "p1"},
    )

    assert response.status_code == 200
    assert repo.row_calls[-1]["project_id"] == "p1"
    assert response.json()["rows"][0]["project_id"] == "p1"


def test_query_response_includes_facets() -> None:
    client, _repo = _client()

    response = client.post(
        "/api/database-rows/query",
        json={"resource_families": ["code_session"], "project_id": "p1"},
    )

    assert response.status_code == 200
    body = response.json()
    assert "facets" in body
    assert body["facets"]["status"] == [{"value": "running", "label": "running", "count": 1}]


def test_saved_view_rows_response_includes_facets() -> None:
    client, _repo = _client()

    response = client.get("/api/database-views/personal-view/rows")

    assert response.status_code == 200
    body = response.json()
    assert "facets" in body
    assert body["facets"]["status"][0]["count"] == 1
    # Existing keys remain present and unchanged.
    for key in ("rows", "total", "groups", "view", "field_catalog", "annotation_fields"):
        assert key in body


def test_field_catalog_includes_annotation_fields() -> None:
    client, _repo = _client()

    response = client.get("/api/database-views/field-catalog?resource_families=code_session")

    assert response.status_code == 200
    fields = response.json()["fields"]
    assert any(field["slug"] == "annotation:field-text" for field in fields)
    annotation_field = next(field for field in fields if field["slug"] == "annotation:field-text")
    assert annotation_field["edit_policy"] == "annotation"
    assert annotation_field["label"] == "Review Note"


def test_project_query_catalog_includes_personal_and_project_annotations() -> None:
    client, _repo = _client()

    response = client.post(
        "/api/database-rows/query",
        json={"resource_families": ["code_session"], "project_id": "p1"},
    )

    assert response.status_code == 200
    field_slugs = {field["slug"] for field in response.json()["field_catalog"]}
    assert "annotation:field-text" in field_slugs
    assert "annotation:field-project" in field_slugs


def test_project_saved_view_rejects_personal_annotation_field_in_baseline() -> None:
    client, repo = _client()

    response = client.post(
        "/api/projects/p1/database-views",
        json={
            "name": "Shared",
            "resource_families": ["code_session"],
            "display": {"visible_fields": ["annotation:field-text"]},
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Display field is not allowed: 'annotation:field-text'"
    assert repo.created_views == []


def test_project_saved_view_accepts_project_annotation_field_in_baseline() -> None:
    client, repo = _client()

    response = client.post(
        "/api/projects/p1/database-views",
        json={
            "name": "Shared",
            "resource_families": ["code_session"],
            "display": {"visible_fields": ["annotation:field-project"]},
        },
    )

    assert response.status_code == 201
    assert repo.created_views[-1]["display_json"] == {
        "visible_fields": ["annotation:field-project"]
    }


def test_personal_saved_view_rejects_project_annotation_field() -> None:
    client, repo = _client()

    response = client.post(
        "/api/database-views",
        json={
            "name": "Mine",
            "resource_families": ["code_session"],
            "display": {"visible_fields": ["annotation:field-project"]},
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Display field is not allowed: 'annotation:field-project'"
    assert repo.created_views == []


def test_saved_view_accepts_board_layout() -> None:
    client, repo = _client()

    response = client.post(
        "/api/database-views",
        json={
            "name": "Board",
            "resource_families": ["code_session"],
            "grouping": {"field": "status"},
            "layout": "board",
        },
    )

    assert response.status_code == 201
    assert repo.created_views[-1]["layout"] == "board"


def test_saved_view_rejects_unknown_layout() -> None:
    client, repo = _client()

    response = client.post(
        "/api/database-views",
        json={
            "name": "Bad",
            "resource_families": ["code_session"],
            "layout": "kanban",
        },
    )

    assert response.status_code == 422
    assert repo.created_views == []


def test_annotation_field_can_filter_rows() -> None:
    client, repo = _client()

    response = client.post(
        "/api/database-rows/query",
        json={
            "resource_families": ["code_session"],
            "filters": {
                "field": "annotation:field-text",
                "op": "contains",
                "value": "review",
            },
        },
    )

    assert response.status_code == 200
    assert repo.row_calls[-1]["filters"] == {
        "field": "annotation:field-text",
        "op": "contains",
        "value": "review",
    }
    assert response.json()["rows"][0]["annotations"] == {"field-text": "needs review"}


def test_non_member_cannot_query_project_rows() -> None:
    client, repo = _client(member_repo=FakeProjectMemberRepo({}))

    response = client.post(
        "/api/database-rows/query",
        json={"resource_families": ["code_session"], "project_id": "p1"},
    )

    assert response.status_code == 404
    assert repo.row_calls == []


def test_project_row_evidence_requires_project_membership() -> None:
    client, repo = _client(member_repo=FakeProjectMemberRepo({}))

    response = client.get(
        "/api/database-rows/code_session/cs1/evidence?project_id=p1",
    )

    assert response.status_code == 404
    assert repo.row_calls == []


def test_row_evidence_loads_lazily_for_visible_row() -> None:
    client, repo = _client()

    response = client.get(
        "/api/database-rows/code_session/cs1/evidence?project_id=p1&limit=25",
    )

    assert response.status_code == 200
    assert response.json()["events"] == [{"seq": 0, "type": "started"}]
    assert repo.row_calls[-1] == {
        "evidence": {
            "user_id": "u1",
            "resource_family": "code_session",
            "resource_id": "cs1",
            "project_id": "p1",
            "limit": 25,
        }
    }


def test_saved_view_override_takes_precedence_for_rows() -> None:
    client, repo = _client()

    override_response = client.put(
        "/api/database-views/project-view/override",
        json={"filters": {"field": "status", "op": "eq", "value": "running"}},
    )
    rows_response = client.get("/api/database-views/project-view/rows")

    assert override_response.status_code == 200
    assert rows_response.status_code == 200
    assert repo.row_calls[-1]["filters"] == {"field": "status", "op": "eq", "value": "running"}
    assert repo.row_calls[-1]["project_id"] == "p1"


def test_source_owned_field_write_is_rejected() -> None:
    client, _repo = _client()

    response = client.patch("/api/database-rows/code_session/cs1/source-fields/status")

    assert response.status_code == 422
    assert "read-only" in response.json()["detail"]


def test_annotation_field_rejects_event_level_resource_family() -> None:
    client, _repo = _client()

    response = client.post(
        "/api/database-annotation-fields",
        json={
            "scope": "personal",
            "resource_family": "agent_action",
            "slug": "note",
            "label": "Note",
            "value_type": "text",
        },
    )

    assert response.status_code == 422


def test_annotation_value_validates_type() -> None:
    client, _repo = _client()

    response = client.put(
        "/api/database-annotation-values/field-text",
        json={"resource_family": "code_session", "resource_id": "cs1", "value": 123},
    )

    assert response.status_code == 422
    assert "must be a string" in response.json()["detail"]


def test_annotation_value_requires_visible_target_row() -> None:
    client, repo = _client()

    response = client.put(
        "/api/database-annotation-values/field-text",
        json={"resource_family": "code_session", "resource_id": "missing", "value": "note"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Annotation target row not found"
    assert repo.annotation_value_writes == []
    assert repo.row_calls[-1] == {
        "evidence": {
            "user_id": "u1",
            "resource_family": "code_session",
            "resource_id": "missing",
            "project_id": None,
            "limit": 1,
        }
    }


def test_project_annotation_value_checks_project_scoped_target() -> None:
    client, repo = _client()

    response = client.put(
        "/api/database-annotation-values/field-project",
        json={"resource_family": "code_session", "resource_id": "cs1", "value": "ship"},
    )

    assert response.status_code == 200
    assert repo.row_calls[-1] == {
        "evidence": {
            "user_id": "u1",
            "resource_family": "code_session",
            "resource_id": "cs1",
            "project_id": "p1",
            "limit": 1,
        }
    }
    assert repo.annotation_value_writes[-1] == {
        "field_id": "field-project",
        "resource_family": "code_session",
        "resource_id": "cs1",
        "value": "ship",
        "updated_by_user_id": "u1",
    }


def test_rows_endpoints_pass_the_cursor_through() -> None:
    client, repo = _client()

    saved = client.get("/api/database-views/personal-view/rows", params={"cursor": "abc"})
    transient = client.post(
        "/api/database-rows/query",
        json={"resource_families": ["code_session"], "cursor": "def"},
    )

    assert saved.status_code == 200 and transient.status_code == 200
    assert [call.get("cursor") for call in repo.row_calls[-2:]] == ["abc", "def"]


def test_saved_view_rows_map_a_bad_cursor_to_422() -> None:
    from neura.database_views.field_catalog import FieldValidationError

    class BadCursorRepo(FakeDatabaseViewRepo):
        async def list_execution_rows(self, **kwargs: Any) -> dict[str, Any]:
            raise FieldValidationError("Invalid cursor")

    client, _repo = _client(repo=BadCursorRepo())

    response = client.get("/api/database-views/personal-view/rows", params={"cursor": "zz"})

    assert response.status_code == 422
    assert "Invalid cursor" in response.text


def test_a_view_that_times_out_is_a_503_with_a_hint() -> None:
    from neura.db.repositories.database_views_telemetry import DatabaseViewTimeoutError

    class SlowRepo(FakeDatabaseViewRepo):
        async def list_execution_rows(self, **kwargs: Any) -> dict[str, Any]:
            raise DatabaseViewTimeoutError("slow")

    client, _repo = _client(repo=SlowRepo())

    saved = client.get("/api/database-views/personal-view/rows")
    transient = client.post(
        "/api/database-rows/query", json={"resource_families": ["telemetry_event"]}
    )

    assert saved.status_code == transient.status_code == 503
    assert "narrow it with a filter" in saved.text


def test_annotation_value_is_stored_under_the_canonical_row_id() -> None:
    class CanonicalRepo(FakeDatabaseViewRepo):
        async def get_execution_row_evidence(self, **kwargs: Any) -> dict[str, Any] | None:
            evidence = await super().get_execution_row_evidence(**kwargs)
            return {**evidence, "resource_id": "cs1-canonical"} if evidence else None

    client, repo = _client(repo=CanonicalRepo())

    response = client.put(
        "/api/database-annotation-values/field-project",
        json={"resource_family": "code_session", "resource_id": "CS1", "value": "ship"},
    )

    assert response.status_code == 200
    assert repo.annotation_value_writes[-1]["resource_id"] == "cs1-canonical"


def test_evidence_on_an_unreachable_telemetry_db_is_a_503() -> None:
    from neura.db.repositories.database_views_telemetry import DatabaseViewUnavailableError

    class DownRepo(FakeDatabaseViewRepo):
        async def get_execution_row_evidence(self, **kwargs: Any) -> dict[str, Any] | None:
            raise DatabaseViewUnavailableError("down")

    client, _repo = _client(repo=DownRepo())

    response = client.get("/api/database-rows/telemetry_session/abc/evidence")

    assert response.status_code == 503
    assert "unavailable" in response.text
