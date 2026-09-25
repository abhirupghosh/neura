"""Per-user Codex credential API (project 015 — P2 / NEURA-639).

Three authenticated, per-user endpoints backing the ``neura codex
connect`` / ``status`` / ``disconnect`` CLI (spec §Per-user Codex
credentials). Each employee registers their own ChatGPT-account Codex auth
so that a background coding session runs on the *actor's* subscription and
attributes PRs to them.

| Method | Path                     | Purpose                                  |
|--------|--------------------------|------------------------------------------|
| POST   | ``/api/codex/credentials`` | Validate + encrypt + store auth.json    |
| GET    | ``/api/codex/credentials`` | Connection status (no secrets)          |
| DELETE | ``/api/codex/credentials`` | Soft-revoke (disconnect)                |

Auth posture: behind ``api_auth_dependency``, but every handler resolves a
concrete ``request.state.user`` via :func:`_get_user_id` — a shared-token
call without a user identity is rejected (401). This enforces the
"per-user only, never the shared service token" rule for credential
writes. The request never logs token material; only the secrets-free
status dict is returned.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from neura.codex import auth_store
from neura.errors import CodexAuthError
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    require_verified_identity,
)

logger = structlog.get_logger(__name__)

codex_credentials_router = APIRouter(
    prefix="/api/codex",
    tags=["codex-credentials"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


class CodexCredentialUpload(BaseModel):
    """Upload body for ``POST /api/codex/credentials``.

    ``auth_json`` is the contents of the user's local ``~/.codex/auth.json``
    (sent as a JSON object or the raw file string). ``consent`` must be
    explicitly ``true`` — registering uploads the user's ChatGPT-account
    tokens to Neura, so we require an affirmative acknowledgement.
    """

    auth_json: dict[str, Any] | str
    consent: bool = Field(default=False)


class CodexCredentialStatus(BaseModel):
    """Secrets-free credential status returned by all three endpoints."""

    connected: bool
    revoked: bool = False
    account_id: str | None = None
    last_refresh: str | None = None
    updated_at: str | None = None


def _get_user_id(request: Request) -> str:
    """Extract the authenticated user ID; 401 for shared-token-only calls."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Per-user authentication required for Codex credentials")
    if hasattr(user, "id"):
        return user.id
    if isinstance(user, dict) and "id" in user:
        return user["id"]
    raise HTTPException(401, "Per-user authentication required for Codex credentials")


def _get_codex_auth_repo(request: Request) -> Any:
    """Resolve the per-user Codex credential repo from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "user_codex_auth_repo", None) if ctx else None
    if repo is None:
        raise HTTPException(503, "Codex credential store unavailable")
    return repo


def _serialize(status: dict[str, Any]) -> CodexCredentialStatus:
    """Coerce datetime fields to ISO strings for the response model."""

    def _iso(value: Any) -> str | None:
        if value is None:
            return None
        isoformat = getattr(value, "isoformat", None)
        return isoformat() if callable(isoformat) else str(value)

    return CodexCredentialStatus(
        connected=bool(status.get("connected")),
        revoked=bool(status.get("revoked")),
        account_id=status.get("account_id"),
        last_refresh=_iso(status.get("last_refresh")),
        updated_at=_iso(status.get("updated_at")),
    )


@codex_credentials_router.post("/credentials", response_model=CodexCredentialStatus)
async def connect_codex_credentials(
    request: Request,
    body: CodexCredentialUpload,
) -> CodexCredentialStatus:
    """Validate, encrypt, and store the caller's ChatGPT-account Codex auth."""
    if not body.consent:
        raise HTTPException(
            400,
            "Consent required: set consent=true to upload your Codex credentials to Neura.",
        )
    require_verified_identity(request)
    user_id = _get_user_id(request)
    repo = _get_codex_auth_repo(request)
    try:
        status = await auth_store.store_auth(repo, user_id, body.auth_json)
    except CodexAuthError as exc:
        raise HTTPException(400, str(exc)) from exc
    return _serialize(status)


@codex_credentials_router.get("/credentials", response_model=CodexCredentialStatus)
async def get_codex_credentials(request: Request) -> CodexCredentialStatus:
    """Return the caller's Codex credential status (no secrets)."""
    user_id = _get_user_id(request)
    repo = _get_codex_auth_repo(request)
    status = await auth_store.get_status(repo, user_id)
    return _serialize(status)


@codex_credentials_router.delete("/credentials", response_model=CodexCredentialStatus)
async def disconnect_codex_credentials(request: Request) -> CodexCredentialStatus:
    """Soft-revoke (disconnect) the caller's Codex credential. Idempotent."""
    require_verified_identity(request)
    user_id = _get_user_id(request)
    repo = _get_codex_auth_repo(request)
    status = await auth_store.revoke_auth(repo, user_id)
    return _serialize(status)
