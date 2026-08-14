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
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.identity_oauth import (
    assert_provider,
    authorize_url,
    callback_url,
    consume_state,
    exchange_github,
    exchange_slack,
    new_state,
    popup_html,
    require_company_email,
    store_state,
)

log = structlog.get_logger(__name__)

identities_router = APIRouter(
    prefix="/api/identities",
    tags=["identities"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

identities_public_router = APIRouter(
    prefix="/api/identities",
    tags=["identities"],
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


@identities_router.delete("/{provider}", status_code=204)
async def unlink_identity(provider: str, request: Request) -> None:
    """Remove the authenticated user's Slack or GitHub identity link."""
    assert_provider(provider)
    user = _request_user(request)
    user_id = _user_id(user)
    repo = _identity_repo(request)
    await repo.unlink(user_id, provider)


@identities_router.get("/{provider}/begin")
async def begin_identity_oauth(provider: str, request: Request) -> RedirectResponse:
    """Open the provider's native OAuth popup (GitHub or Slack)."""
    provider = assert_provider(provider)
    user = _request_user(request)
    email = require_company_email(_user_attr(user, "email"))
    user_id = _user_id(user)
    state = new_state()
    redirect_uri = callback_url(str(request.base_url), provider)
    await store_state(
        state,
        {"user_id": user_id, "email": email, "provider": provider, "redirect_uri": redirect_uri},
    )
    return RedirectResponse(
        authorize_url(provider=provider, state=state, redirect_uri=redirect_uri)
    )


@identities_public_router.get("/{provider}/callback", response_class=HTMLResponse)
async def identity_oauth_callback(
    provider: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    """Provider redirects here. Write the identity link and close the popup."""
    provider = assert_provider(provider)
    if error or not code or not state:
        return HTMLResponse(
            popup_html(provider=provider, ok=False, message=error or "Authorization was cancelled"),
            status_code=400,
        )
    stored = await consume_state(state)
    if stored is None or stored.get("provider") != provider:
        return HTMLResponse(
            popup_html(provider=provider, ok=False, message="OAuth state expired. Try again."),
            status_code=400,
        )
    redirect_uri = str(stored.get("redirect_uri") or callback_url(str(request.base_url), provider))
    try:
        if provider == "github":
            external_id, external_email = await exchange_github(code, redirect_uri)
        else:
            external_id, external_email = await exchange_slack(code, redirect_uri)
            if external_email:
                require_company_email(external_email)
            else:
                require_company_email(str(stored.get("email")))
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else "Could not verify identity"
        return HTMLResponse(
            popup_html(provider=provider, ok=False, message=detail),
            status_code=exc.status_code,
        )
    except Exception:  # noqa: BLE001
        log.warning("identity_oauth.exchange_failed", provider=provider, exc_info=True)
        return HTMLResponse(
            popup_html(provider=provider, ok=False, message="Identity exchange failed"),
            status_code=502,
        )

    repo = _identity_repo(request)
    try:
        await repo.link(
            user_id=str(stored["user_id"]),
            provider=provider,
            external_id=external_id,
            external_email=external_email or stored.get("email"),
        )
    except Exception:  # noqa: BLE001
        log.warning("identity_oauth.link_failed", provider=provider, exc_info=True)
        return HTMLResponse(
            popup_html(provider=provider, ok=False, message="Could not save the identity link"),
            status_code=500,
        )
    label = f"{provider} ({external_id})"
    return HTMLResponse(popup_html(provider=provider, ok=True, message=f"Connected {label}"))
