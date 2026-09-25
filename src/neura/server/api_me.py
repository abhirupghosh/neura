"""Self-service endpoints for the authenticated user's personal account state.

Personal API tokens:

- ``GET /api/me/api-tokens`` — list active keys (no raw values).
- ``POST /api/me/api-tokens`` — mint; returns the raw token once.
- ``DELETE /api/me/api-tokens/{token_id}`` — revoke one. Idempotent.

Deprecated singleton aliases (``/api/me/api-token``) remain for one cycle:

- GET describes the newest active token.
- POST mints an *additional* token (no longer replaces the previous one).
- DELETE revokes every active token.

The raw token is returned exactly once (on mint). Subsequent GETs only
expose the sha256[:12] fingerprint and timestamps. Calls made with the
shared workspace token (no per-user proxy identity) are rejected with
403 — there is no "me" without a per-user session.
"""

from __future__ import annotations

from datetime import datetime

import structlog
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel

from neura.db.models.user import User
from neura.db.models.user_api_token import (
    MAX_ACTIVE_API_TOKENS,
    ApiTokenCapExceededError,
    UserApiToken,
    fingerprint_api_token,
    hash_api_token,
)
from neura.db.repositories.user_api_token_repo import UserApiTokenRepository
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
    """Returned by mint endpoints. The only place the raw token appears."""

    token: str
    fingerprint: str
    issued_at: datetime
    id: str | None = None
    name: str | None = None


class ApiTokenRevokeResponse(BaseModel):
    """Returned by revoke endpoints."""

    revoked: bool = True


class ApiTokenItem(BaseModel):
    """One active token in a list response. Never includes the raw value."""

    id: str
    name: str
    fingerprint: str
    issued_at: datetime
    last_used_at: datetime | None = None


class ApiTokenListResponse(BaseModel):
    """Returned by ``GET /api/me/api-tokens``."""

    tokens: list[ApiTokenItem]
    max_tokens: int = MAX_ACTIVE_API_TOKENS


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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
    if getattr(request.state, "identity_link_unverified", False):
        # The proxy adopted a legacy row by the unsigned X-User-Email. Minting
        # or managing that row's tokens would turn an unverified link into a
        # durable credential for it (with its stored role). An operator must
        # record the link in ``users.auth_user_id`` first.
        raise HTTPException(
            status_code=403,
            detail="API tokens require a verified account link; ask an admin",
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


def _get_token_repo(request: Request) -> UserApiTokenRepository:
    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(status_code=503, detail="Database not available")
    repo = getattr(ctx, "user_api_token_repo", None)
    if repo is not None:
        return repo
    return UserApiTokenRepository(db=db_pool)


def _item_from_row(row: UserApiToken) -> ApiTokenItem:
    return ApiTokenItem(
        id=row.id,
        name=row.name,
        fingerprint=row.fingerprint,
        issued_at=row.issued_at,
        last_used_at=row.last_used_at,
    )


async def _clear_legacy_if_same_secret(
    user_repo: UserRepository,
    user_id: str,
    token_hash: str,
) -> None:
    """Null ``users.api_token`` when it is the same secret as *token_hash*.

    Migration 071 backfills every existing bearer into ``user_api_tokens``
    and leaves the plaintext column set. Revoke-one must kill that leftover
    so a Settings delete of the Migrated row actually 401s the old MCP
    bearer. Unrelated leftover secrets are left alone.
    """
    user = await user_repo.get_by_id(user_id)
    if user is None or not user.api_token:
        return
    if hash_api_token(user.api_token) == token_hash:
        await user_repo.clear_api_token(user_id)


async def _mint_token(
    request: Request,
    *,
    name: str | None = None,
) -> ApiTokenMintResponse:
    user_id = _require_per_user_session(request)
    repo = _get_token_repo(request)
    new_token = User.generate_api_token()
    try:
        created = await repo.create(user_id=user_id, raw_token=new_token, name=name)
    except ApiTokenCapExceededError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"at most {exc.limit} active API tokens are allowed",
        ) from exc
    logger.info(
        "api.me.token_minted",
        user_id=user_id[:8],
        token_id=created.id,
        fingerprint=created.fingerprint,
    )
    return ApiTokenMintResponse(
        token=new_token,
        fingerprint=created.fingerprint,
        issued_at=created.issued_at,
        id=created.id,
        name=created.name,
    )


# ---------------------------------------------------------------------------
# Plural routes
# ---------------------------------------------------------------------------


@me_router.get("/api-tokens", response_model=ApiTokenListResponse)
async def list_api_tokens(request: Request) -> ApiTokenListResponse:
    """List active personal API tokens (never returns raw values)."""
    user_id = _require_per_user_session(request)
    repo = _get_token_repo(request)
    tokens = await repo.list_active(user_id)
    return ApiTokenListResponse(
        tokens=[_item_from_row(row) for row in tokens],
        max_tokens=MAX_ACTIVE_API_TOKENS,
    )


@me_router.post("/api-tokens", response_model=ApiTokenMintResponse)
async def mint_api_tokens(request: Request) -> ApiTokenMintResponse:
    """Mint an additional personal API token. The raw value is returned ONCE."""
    name: str | None = None
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            raw_body = await request.json()
        except Exception:
            raw_body = None
        if isinstance(raw_body, dict):
            candidate = raw_body.get("name")
            if candidate is not None and not isinstance(candidate, str):
                raise HTTPException(status_code=422, detail="name must be a string")
            name = candidate
    return await _mint_token(request, name=name)


@me_router.delete("/api-tokens/{token_id}", response_model=ApiTokenRevokeResponse)
async def revoke_one_api_token(token_id: str, request: Request) -> ApiTokenRevokeResponse:
    """Revoke one personal API token owned by the session user."""
    user_id = _require_per_user_session(request)
    repo = _get_token_repo(request)
    existing = await repo.get_for_user(token_id, user_id)
    result = await repo.revoke(token_id, user_id)
    if result is None or existing is None:
        raise HTTPException(status_code=404, detail="API token not found")
    await _clear_legacy_if_same_secret(_get_user_repo(request), user_id, existing.token_hash)
    logger.info("api.me.token_revoked", user_id=user_id[:8], token_id=token_id)
    return ApiTokenRevokeResponse(revoked=True)


# ---------------------------------------------------------------------------
# Deprecated singleton aliases
# ---------------------------------------------------------------------------


@me_router.get("/api-token", response_model=ApiTokenStateResponse)
async def get_api_token_state(request: Request) -> ApiTokenStateResponse:
    """Describe the newest active personal API token (never returns raw token)."""
    user_id = _require_per_user_session(request)
    token_repo = _get_token_repo(request)
    newest = await token_repo.get_newest_active(user_id)
    if newest is not None:
        return ApiTokenStateResponse(
            exists=True,
            fingerprint=newest.fingerprint,
            issued_at=newest.issued_at,
        )

    # Legacy fallback for rows not yet backfilled into user_api_tokens.
    user_repo = _get_user_repo(request)
    user = await user_repo.get_by_id(user_id)
    if user is None or not user.api_token:
        return ApiTokenStateResponse(exists=False, fingerprint=None, issued_at=None)
    return ApiTokenStateResponse(
        exists=True,
        fingerprint=fingerprint_api_token(user.api_token),
        issued_at=user.api_token_issued_at,
    )


@me_router.post("/api-token", response_model=ApiTokenMintResponse)
async def mint_api_token(request: Request) -> ApiTokenMintResponse:
    """Mint an additional personal API token. The raw token is returned ONCE.

    Deprecated: prefer ``POST /api/me/api-tokens``. This no longer replaces
    an existing token.
    """
    return await _mint_token(request)


@me_router.delete("/api-token", response_model=ApiTokenRevokeResponse)
async def revoke_api_token(request: Request) -> ApiTokenRevokeResponse:
    """Revoke every active personal API token. Idempotent.

    Deprecated: prefer ``DELETE /api/me/api-tokens/{token_id}``.
    """
    user_id = _require_per_user_session(request)
    token_repo = _get_token_repo(request)
    await token_repo.revoke_all(user_id)
    user_repo = _get_user_repo(request)
    await user_repo.clear_api_token(user_id)
    logger.info("api.me.token_revoked_all", user_id=user_id[:8])
    return ApiTokenRevokeResponse(revoked=True)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def register_api_me(app: FastAPI) -> None:
    """Attach the /api/me router to *app*. Called from ``neura.main.create_app``."""
    app.include_router(me_router)
