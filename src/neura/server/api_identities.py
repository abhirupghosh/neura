"""FastAPI routes for the user identity-link surface.

Routes (all under ``/api/identities``, bearer-auth + rate-limit):

* ``GET    /api/identities`` — list the current user's identity links.
* ``DELETE /api/identities/notion`` — unlink the current user's Notion
  identity.

The manual ``POST /notion/begin`` + ``POST /notion/verify`` click-through
was removed (PR G — auto-link on first sign-in). The Notion link is now
materialised implicitly by
:func:`neura.notion.identity_auto_linker.auto_link_notion_identity`,
scheduled from the auth layer the first time we create a Neura
``users`` row for a Better Auth identity. Users who don't want the
link can still call ``DELETE /api/identities/notion``; the auto-linker
will not re-create it because it only fires on user creation, not on
every sign-in.

The ``user_identity_link_repo`` itself is still used by the Phase 4b
fan-out resolver (project 014, Phase 4) — the table is unchanged, only
the write path moved server-side.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

log = structlog.get_logger(__name__)

identities_router = APIRouter(
    prefix="/api/identities",
    tags=["identities"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class IdentityLinkResponse(BaseModel):
    """One identity link row exposed over the API."""

    id: str
    provider: str
    external_id: str
    external_email: str | None = None
    verified_at: str | None = None
    created_at: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _identity_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "user_identity_link_repo", None)
    if repo is None:
        raise HTTPException(503, "Identity link repo not available")
    return repo


def _request_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Not authenticated")
    return user


def _user_attr(user: Any, key: str) -> Any:
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _user_id(user: Any) -> str:
    uid = _user_attr(user, "id")
    if not isinstance(uid, str) or not uid:
        raise HTTPException(401, "Authenticated user has no id")
    return uid


def _row_to_response(row: dict[str, Any]) -> IdentityLinkResponse:
    """Coerce a repo row into the API response shape.

    Timestamps are passed through as ISO strings so the response is
    JSON-serializable regardless of whether asyncpg returned a
    ``datetime`` or the test double returned a string.
    """
    verified_at = row.get("verified_at")
    created_at = row.get("created_at")
    return IdentityLinkResponse(
        id=str(row.get("id", "")),
        provider=str(row.get("provider", "")),
        external_id=str(row.get("external_id", "")),
        external_email=row.get("external_email"),
        verified_at=verified_at.isoformat() if hasattr(verified_at, "isoformat") else verified_at,
        created_at=created_at.isoformat() if hasattr(created_at, "isoformat") else created_at,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@identities_router.get("", response_model=list[IdentityLinkResponse])
async def list_identities(request: Request) -> list[IdentityLinkResponse]:
    """List every identity link belonging to the authenticated user."""
    user = _request_user(request)
    user_id = _user_id(user)
    repo = _identity_repo(request)
    rows = await repo.list_for_user(user_id)
    return [_row_to_response(r) for r in rows]


@identities_router.delete("/notion", status_code=204)
async def unlink_notion(request: Request) -> None:
    """Remove the authenticated user's Notion identity link.

    Idempotent — deleting a nonexistent link is a no-op. The link is
    not automatically re-created on the next sign-in; the auto-linker
    only fires when a fresh ``users`` row is materialised. Users who
    want to re-link must delete-then-recreate-account, or wait for
    the (future) manual relink endpoint.
    """
    user = _request_user(request)
    user_id = _user_id(user)
    repo = _identity_repo(request)
    await repo.unlink(user_id, "notion")
