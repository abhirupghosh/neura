"""Tests for shared FastAPI dependencies."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from neura.server.api_projects_members import delete_project_member
from neura.server.dependencies import get_current_user_id, require_project_role_for_request


class FakeMemberRepo:
    def __init__(self, role: str | None) -> None:
        self.role = role

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        assert project_id == "p1"
        assert user_id == "u1"
        return self.role


def _request(role: str | None, user_role: str = "agent") -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(user=SimpleNamespace(id="u1", role=user_role)),
        app=SimpleNamespace(
            state=SimpleNamespace(ctx=SimpleNamespace(project_member_repo=FakeMemberRepo(role)))
        ),
    )


def test_get_current_user_id_rejects_inactive_object_user() -> None:
    request = SimpleNamespace(
        state=SimpleNamespace(user=SimpleNamespace(id="u1", is_active=False)),
    )

    with pytest.raises(HTTPException) as exc_info:
        get_current_user_id(request)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Account is inactive"


def test_get_current_user_id_rejects_inactive_dict_user() -> None:
    request = SimpleNamespace(
        state=SimpleNamespace(user={"id": "u1", "isActive": False}),
    )

    with pytest.raises(HTTPException) as exc_info:
        get_current_user_id(request)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Account is inactive"


async def test_require_project_role_allows_sufficient_role() -> None:
    request = _request("editor")

    role = await require_project_role_for_request(request, "p1", "viewer")

    assert role == "editor"


async def test_require_project_role_blocks_insufficient_role() -> None:
    request = _request("viewer")

    with pytest.raises(HTTPException) as exc_info:
        await require_project_role_for_request(request, "p1", "editor")

    assert exc_info.value.status_code == 403


async def test_require_project_role_can_hide_denied_project() -> None:
    request = _request(None)

    with pytest.raises(HTTPException) as exc_info:
        await require_project_role_for_request(
            request,
            "p1",
            "viewer",
            not_found_on_denied=True,
        )

    assert exc_info.value.status_code == 404


async def test_missing_repo_allows_admin_fallback() -> None:
    request = SimpleNamespace(
        state=SimpleNamespace(user=SimpleNamespace(id="u1", role="admin")),
        app=SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(project_member_repo=None))),
    )

    role = await require_project_role_for_request(request, "p1", "owner")

    assert role == "owner"


async def test_last_owner_protection_409() -> None:
    class ProjectRepo:
        async def get(self, project_id: str):
            return {"project_id": project_id}

    class MemberRepo:
        removed = False

        async def get_role(self, project_id: str, user_id: str) -> str:
            assert (project_id, user_id) == ("p1", "u1")
            return "owner"

        async def remove_member_if_not_last_owner(self, project_id: str, user_id: str) -> bool:
            assert (project_id, user_id) == ("p1", "u1")
            return False

    member_repo = MemberRepo()
    request = SimpleNamespace(
        state=SimpleNamespace(user=SimpleNamespace(id="u1", role="agent")),
        app=SimpleNamespace(
            state=SimpleNamespace(
                ctx=SimpleNamespace(
                    project_repo=ProjectRepo(),
                    project_member_repo=member_repo,
                )
            )
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await delete_project_member("p1", "u1", request)  # type: ignore[arg-type]

    assert exc_info.value.status_code == 409
    assert member_repo.removed is False
