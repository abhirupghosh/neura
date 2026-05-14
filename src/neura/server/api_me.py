"""Self-service endpoints for the authenticated user's personal account state.

Currently exposes the user's ``api_token``:

- ``GET /api/me/api-token`` — describe current key state (no raw token).
- ``POST /api/me/api-token`` — mint or rotate; returns the raw token once.
- ``DELETE /api/me/api-token`` — revoke. Idempotent.

The raw token is returned exactly once (on mint/rotate). Subsequent GETs only
expose the sha256[:12] fingerprint and the issuance timestamp. Calls made with
the shared workspace token (no per-user proxy identity) are rejected with 403 —
there is no "me" without a per-user session.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel

from neura.db.models.user import User
from neura.db.repositories.user_repo import UserRepository
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import get_current_user_id

logger = structlog.get_logger(__name__)

me_router = APIRouter(
    prefix="/api/me",
    tags=["account"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class ApiTokenStateResponse(BaseModel):
    """Returned by ``GET /api/me/api-token``. Never includes the raw token."""

    exists: bool
    fingerprint: str | None = None
    issued_at: datetime | None = None


class ApiTokenMintResponse(BaseModel):
    """Returned by ``POST /api/me/api-token``. The only place the raw token appears."""

    token: str
    fingerprint: str
    issued_at: datetime


class ApiTokenRevokeResponse(BaseModel):
    """Returned by ``DELETE /api/me/api-token``."""

    revoked: bool = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fingerprint(token: str) -> str:
    """Stable 12-char identifier for a token. Safe to display."""
    return hashlib.sha256(token.encode()).hexdigest()[:12]


def _require_per_user_session(request: Request) -> str:
    """Resolve the per-user identity for the current request.

    Rejects shared-token callers (where ``request.state.user`` was never set
    because the proxy did not forward a signed X-User-Id) — those have no
    notion of "me".
    """
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(
            status_code=403,
            detail="this endpoint requires a per-user session",
        )
    # ``get_current_user_id`` enforces is_active and 401s on missing id.
    return get_current_user_id(request)


def _get_user_repo(request: Request) -> UserRepository:
    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="Database not available")
    repo = getattr(ctx, "user_repo", None)
    if repo is not None:
        return repo
    return UserRepository(db=db_pool)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@me_router.get("/api-token", response_model=ApiTokenStateResponse)
async def get_api_token_state(request: Request) -> ApiTokenStateResponse:
    """Describe the current personal API token state (never returns raw token)."""
    user_id = _require_per_user_session(request)
    repo = _get_user_repo(request)
    user = await repo.get_by_id(user_id)
    if user is None or not user.api_token:
        return ApiTokenStateResponse(exists=False, fingerprint=None, issued_at=None)
    return ApiTokenStateResponse(
        exists=True,
        fingerprint=_fingerprint(user.api_token),
        issued_at=user.api_token_issued_at,
    )


@me_router.post("/api-token", response_model=ApiTokenMintResponse)
async def mint_api_token(request: Request) -> ApiTokenMintResponse:
    """Mint or rotate the personal API token. The raw token is returned ONCE."""
    user_id = _require_per_user_session(request)
    repo = _get_user_repo(request)

    new_token = User.generate_api_token()
    issued_at = datetime.now(UTC)
    await repo.update_api_token(user_id, new_token)
    logger.info(
        "api.me.token_minted",
        user_id=user_id[:8],
        fingerprint=_fingerprint(new_token),
    )
    return ApiTokenMintResponse(
        token=new_token,
        fingerprint=_fingerprint(new_token),
        issued_at=issued_at,
    )


@me_router.delete("/api-token", response_model=ApiTokenRevokeResponse)
async def revoke_api_token(request: Request) -> ApiTokenRevokeResponse:
    """Revoke the personal API token. Idempotent — returns 200 even when absent."""
    user_id = _require_per_user_session(request)
    repo = _get_user_repo(request)
    await repo.clear_api_token(user_id)
    logger.info("api.me.token_revoked", user_id=user_id[:8])
    return ApiTokenRevokeResponse(revoked=True)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_api_me(app: FastAPI) -> None:
    """Attach the /api/me router to *app*. Called from ``neura.main.create_app``."""
    app.include_router(me_router)
