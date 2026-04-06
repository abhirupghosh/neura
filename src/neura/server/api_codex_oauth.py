"""Codex / ChatGPT OAuth integration API router.

Provides endpoints for connecting a user's ChatGPT subscription,
handling token refresh, and managing connection status.

Unlike Slack/Linear OAuth, ChatGPT uses a browser-side auth flow that
returns JWTs directly. The frontend handles the ChatGPT login popup and
POSTs the resulting tokens here.
"""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

codex_oauth_router = APIRouter(
    prefix="/api/codex",
    tags=["codex"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class CodexOAuthStatusResponse(BaseModel):
    """OAuth connection status for the current user."""

    connected: bool
    chatgpt_user_id: str = ""
    plan_type: str = ""


class CodexTokenSubmitRequest(BaseModel):
    """Tokens submitted by the frontend after ChatGPT browser auth."""

    id_token: str
    access_token: str


class CodexTokenRefreshRequest(BaseModel):
    """Fresh tokens submitted by the frontend during a refresh cycle."""

    id_token: str
    access_token: str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_codex_repos(request: Request) -> dict[str, Any]:
    """Extract Codex-related repos from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    return {
        "user_chatgpt_tokens_repo": getattr(ctx, "user_chatgpt_tokens_repo", None),
    }


def _get_user_id(request: Request) -> str:
    """Extract the current user ID from the request state."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Not authenticated")
    if hasattr(user, "id"):
        return user.id
    if isinstance(user, dict) and "id" in user:
        return user["id"]
    raise HTTPException(401, "Not authenticated")


def _decode_jwt_claims(token: str) -> dict[str, Any]:
    """Decode JWT payload without verification (we trust ChatGPT-issued tokens).

    Extracts ``sub`` (user ID) and ``exp`` (expiry timestamp) from the JWT.
    """
    import base64

    parts = token.split(".")
    if len(parts) != 3:
        return {}
    # Add padding
    payload_b64 = parts[1] + "=" * (4 - len(parts[1]) % 4)
    try:
        payload_bytes = base64.urlsafe_b64decode(payload_b64)
        return json.loads(payload_bytes)
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@codex_oauth_router.get("/oauth/status", response_model=CodexOAuthStatusResponse)
async def codex_oauth_status(request: Request) -> CodexOAuthStatusResponse:
    """Get the current user's ChatGPT connection status."""
    repos = _get_codex_repos(request)
    token_repo = repos["user_chatgpt_tokens_repo"]
    if not token_repo:
        return CodexOAuthStatusResponse(connected=False)

    user_id = _get_user_id(request)
    token_row = await token_repo.get_by_user(user_id)
    if not token_row:
        return CodexOAuthStatusResponse(connected=False)

    return CodexOAuthStatusResponse(
        connected=True,
        chatgpt_user_id=token_row.get("chatgpt_user_id", ""),
    )


@codex_oauth_router.post("/oauth/connect")
async def codex_oauth_connect(
    body: CodexTokenSubmitRequest,
    request: Request,
) -> dict[str, str]:
    """Connect the user's ChatGPT account by storing their JWTs.

    The frontend handles the ChatGPT browser-based auth flow and submits
    the resulting ``id_token`` and ``access_token`` here.
    """
    repos = _get_codex_repos(request)
    token_repo = repos["user_chatgpt_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Codex OAuth not available")

    user_id = _get_user_id(request)

    # Extract claims from the id_token
    claims = _decode_jwt_claims(body.id_token)
    chatgpt_user_id = claims.get("sub") or ""
    exp = claims.get("exp")

    token_expires_at: str | None = None
    if exp:
        with contextlib.suppress(ValueError, OSError):
            token_expires_at = datetime.fromtimestamp(exp, tz=UTC).isoformat()

    from neura.codex.crypto import encrypt_token

    try:
        await token_repo.upsert(
            user_id=user_id,
            chatgpt_user_id=chatgpt_user_id,
            id_token=encrypt_token(body.id_token),
            access_token=encrypt_token(body.access_token),
            token_expires_at=token_expires_at,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    logger.info(
        "codex.oauth_connected",
        user_id=user_id,
        chatgpt_user_id=chatgpt_user_id,
    )

    return {"status": "connected", "chatgpt_user_id": chatgpt_user_id}


@codex_oauth_router.post("/oauth/refresh")
async def codex_oauth_refresh(
    body: CodexTokenRefreshRequest,
    request: Request,
) -> dict[str, str]:
    """Supply fresh ChatGPT tokens during a refresh cycle.

    Called by the frontend when the backend requests a token refresh
    (via SSE or polling). Updates stored tokens and unblocks the waiting
    CodexProvider via the Redis refresh broker.
    """
    repos = _get_codex_repos(request)
    token_repo = repos["user_chatgpt_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Codex OAuth not available")

    user_id = _get_user_id(request)

    # Update stored tokens
    claims = _decode_jwt_claims(body.id_token)
    chatgpt_user_id = claims.get("sub") or ""
    exp = claims.get("exp")

    token_expires_at: str | None = None
    if exp:
        with contextlib.suppress(ValueError, OSError):
            token_expires_at = datetime.fromtimestamp(exp, tz=UTC).isoformat()

    from neura.codex.crypto import encrypt_token

    await token_repo.upsert(
        user_id=user_id,
        chatgpt_user_id=chatgpt_user_id,
        id_token=encrypt_token(body.id_token),
        access_token=encrypt_token(body.access_token),
        token_expires_at=token_expires_at,
    )

    # Unblock the waiting CodexProvider via Redis
    try:
        from neura.codex.token_refresh import TokenRefreshBroker
        from neura.config import get_settings

        broker = TokenRefreshBroker(redis_url=get_settings().REDIS_URL)
        await broker.supply_tokens(user_id, body.id_token, body.access_token)
    except Exception:
        logger.warning("codex.refresh_broker_failed", exc_info=True)

    logger.info("codex.oauth_refreshed", user_id=user_id)
    return {"status": "refreshed"}


@codex_oauth_router.delete("/oauth/disconnect")
async def codex_oauth_disconnect(request: Request) -> dict[str, str]:
    """Disconnect the current user's ChatGPT account."""
    repos = _get_codex_repos(request)
    token_repo = repos["user_chatgpt_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Codex OAuth not available")

    user_id = _get_user_id(request)
    await token_repo.delete(user_id)

    logger.info("codex.oauth_disconnected", user_id=user_id)
    return {"status": "disconnected"}
