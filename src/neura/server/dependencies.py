"""Shared FastAPI dependency helpers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from fastapi import HTTPException, Request

from neura.server.authz import is_admin

ProjectRole = Literal["viewer", "editor", "owner"]
ROLE_RANK: dict[str, int] = {"viewer": 1, "editor": 2, "owner": 3}


def get_current_user_id(request: Request) -> str:
    """Return the authenticated user id from request.state.user."""
    user = getattr(request.state, "user", None)
    is_active = _user_value(user, "is_active")
    if is_active is None:
        is_active = _user_value(user, "isActive")
    if is_active is False:
        raise HTTPException(403, "Account is inactive")
    user_id = getattr(user, "id", None) or (user.get("id") if isinstance(user, dict) else None)
    if not user_id:
        raise HTTPException(401, "Not authenticated")
    return str(user_id)


def _user_value(user: object, key: str) -> object | None:
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _ctx(request: Request):
    return getattr(request.app.state, "ctx", None)


def get_project_member_repo(request: Request):
    ctx = _ctx(request)
    return getattr(ctx, "project_member_repo", None) if ctx else None


async def require_project_role_for_request(
    request: Request,
    project_id: str,
    min_role: ProjectRole,
    *,
    not_found_on_denied: bool = False,
) -> str:
    """Require the current user to have at least min_role for a project."""
    repo = get_project_member_repo(request)
    user_id = get_current_user_id(request)
    if not repo:
        user = getattr(request.state, "user", None)
        # Stored role only — see neura.server.authz.
        if is_admin(user):
            return "owner"
        raise HTTPException(503, "Project membership repository not available")

    role = await repo.get_role(project_id, user_id)
    if role and ROLE_RANK.get(role, 0) >= ROLE_RANK[min_role]:
        return str(role)
    raise HTTPException(404 if not_found_on_denied else 403, "Project not accessible")


def require_project_role(min_role: ProjectRole) -> Callable:
    """FastAPI dependency factory for routes with a project_id path parameter."""

    async def _dependency(project_id: str, request: Request) -> str:
        return await require_project_role_for_request(request, project_id, min_role)

    return _dependency
