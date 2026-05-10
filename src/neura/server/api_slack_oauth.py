"""Slack OAuth integration API router.

Provides OAuth flow and admin config endpoints for Slack.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

slack_oauth_router = APIRouter(
    prefix="/api/slack",
    tags=["slack"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Public router for endpoints that must NOT require Bearer auth
# (e.g. OAuth callback — browser redirect from Slack has no token).
slack_oauth_public_router = APIRouter(
    prefix="/api/slack",
    tags=["slack"],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class SlackOAuthStatusResponse(BaseModel):
    """OAuth connection status for the current user."""

    connected: bool
    slack_user_id: str = ""
    slack_team_id: str = ""
    slack_team_name: str = ""


class SlackOAuthAuthorizeResponse(BaseModel):
    """OAuth authorize URL."""

    authorize_url: str


class SlackAdminConfigRequest(BaseModel):
    """Admin Slack OAuth config request."""

    client_id: str
    client_secret: str = ""
    signing_secret: str = ""
    redirect_uri: str = ""
    bot_scopes: str = ""
    user_scopes: str = ""
    bot_access_token: str = ""
    app_token: str = ""


class SlackAdminConfigResponse(BaseModel):
    """Admin Slack OAuth config response (no secrets)."""

    client_id: str = ""
    redirect_uri: str = ""
    signing_secret_configured: bool = False
    bot_access_token_configured: bool = False
    app_token_configured: bool = False
    bot_scopes: str = ""
    user_scopes: str = ""
    configured: bool = False


class SlackChannelResponse(BaseModel):
    """A Slack channel returned by the channels list endpoint."""

    id: str
    name: str
    is_private: bool = False
    num_members: int = 0


# ---------------------------------------------------------------------------
# Helper: get repos from app context
# ---------------------------------------------------------------------------


def _get_slack_repos(request: Request) -> dict[str, Any]:
    """Extract Slack-related repos from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    return {
        "slack_oauth_config_repo": getattr(ctx, "slack_oauth_config_repo", None),
        "user_slack_tokens_repo": getattr(ctx, "user_slack_tokens_repo", None),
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


def _get_slack_oauth_callback_uri(request: Request, config: dict[str, Any]) -> str:
    """Build the OAuth callback URI that Slack redirects the browser to.

    The redirect must point to the **frontend** callback page, not the backend
    API directly.  The frontend page at ``/settings/slack/callback`` receives
    ``code`` + ``state`` from Slack and proxies them to the backend for token
    exchange.  This keeps the registered redirect URI stable per frontend domain
    and avoids exposing internal API hosts to Slack.

    Priority:
    1. Explicit redirect_uri from DB config (admin-set override)
    2. SLACK_OAUTH_REDIRECT_URI env var
    3. Derived from the frontend origin (FRONTEND_URL / request headers)
    """
    stored = config.get("redirect_uri", "")
    if stored:
        return stored

    from neura.config import get_settings

    env_uri = get_settings().SLACK_OAUTH_REDIRECT_URI
    if env_uri:
        return env_uri

    # Derive from the frontend origin so the redirect goes through the
    # frontend callback page, which then proxies back to the backend.
    frontend = _get_frontend_origin(request)
    if frontend:
        return f"{frontend}/settings/slack/callback"

    # Last resort: derive from the proxy-forwarded headers (the proxy sets
    # X-Forwarded-Host to the frontend host).
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "localhost:7891")
    scheme = request.headers.get("x-forwarded-proto", "http")
    return f"{scheme}://{host}/settings/slack/callback"


def _get_frontend_origin(request: Request) -> str:
    """Determine the frontend origin for OAuth redirects.

    Priority:
    1. Explicit return_to query param
    2. FRONTEND_URL from settings (works on any domain including custom ones)
    3. Origin/Referer header with allowlist validation (fallback)
    """
    from urllib.parse import urlparse

    from neura.config import get_settings

    def sanitize(candidate: str) -> str:
        parsed = urlparse(candidate)
        host = parsed.hostname or ""
        if parsed.scheme not in {"http", "https"}:
            return ""
        if (
            host.endswith(".up.railway.app")
            or host.endswith(".abhirupghosh.com")
            or host == "localhost"
            or host == "127.0.0.1"
        ):
            return f"{parsed.scheme}://{parsed.netloc}"
        return ""

    explicit_return_to = request.query_params.get("return_to", "")
    if explicit_return_to:
        sanitized = sanitize(explicit_return_to)
        if sanitized:
            return sanitized

    frontend_url = getattr(get_settings(), "FRONTEND_URL", "") or ""
    if frontend_url:
        return frontend_url.rstrip("/")

    # Fallback: extract from request headers
    candidate = ""
    origin = request.headers.get("origin") or ""
    if origin:
        candidate = origin
    else:
        referer = request.headers.get("referer") or ""
        if referer:
            parsed = urlparse(referer)
            candidate = f"{parsed.scheme}://{parsed.netloc}"

    if not candidate:
        return ""

    return sanitize(candidate)


def _require_admin(request: Request) -> None:
    """Raise 403 if the current user is not an admin."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Not authenticated")
    role = getattr(user, "role", None) or (user.get("role") if isinstance(user, dict) else None)
    if role != "admin":
        raise HTTPException(403, "Admin access required")
    is_active = getattr(user, "is_active", None)
    if is_active is None and isinstance(user, dict):
        is_active = user.get("is_active", True)
    if is_active is False:
        raise HTTPException(403, "Admin account is inactive")


# ---------------------------------------------------------------------------
# OAuth endpoints
# ---------------------------------------------------------------------------


@slack_oauth_router.get("/oauth/status", response_model=SlackOAuthStatusResponse)
async def slack_oauth_status(request: Request) -> SlackOAuthStatusResponse:
    """Get the current user's Slack OAuth connection status."""
    repos = _get_slack_repos(request)
    token_repo = repos["user_slack_tokens_repo"]
    if not token_repo:
        return SlackOAuthStatusResponse(connected=False)

    user_id = _get_user_id(request)
    token_row = await token_repo.get_by_user(user_id)
    if not token_row:
        return SlackOAuthStatusResponse(connected=False)

    return SlackOAuthStatusResponse(
        connected=True,
        slack_user_id=token_row.get("slack_user_id", ""),
        slack_team_id=token_row.get("slack_team_id", ""),
        slack_team_name=token_row.get("slack_team_name", ""),
    )


@slack_oauth_router.get("/oauth/authorize", response_model=SlackOAuthAuthorizeResponse)
async def slack_oauth_authorize(request: Request) -> SlackOAuthAuthorizeResponse:
    """Generate a Slack OAuth authorize URL with CSRF state token."""
    repos = _get_slack_repos(request)
    config_repo = repos["slack_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Slack OAuth not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "Slack OAuth is not configured. Ask an admin to set it up.")

    from neura.slack.crypto import decrypt_token
    from neura.slack.oauth import SlackOAuth

    redirect_uri = _get_slack_oauth_callback_uri(request, config)

    oauth = SlackOAuth(
        client_id=config["client_id"],
        client_secret=decrypt_token(config["client_secret"]),
        redirect_uri=redirect_uri,
        bot_scopes=config.get("bot_scopes", ""),
        user_scopes=config.get("user_scopes", ""),
    )

    state = secrets.token_urlsafe(32)

    try:
        from redis.asyncio import Redis

        from neura.config import get_settings
        from neura.redis_keys import slack_oauth_state

        settings = get_settings()
        redis = Redis.from_url(settings.REDIS_URL)
        try:
            state_payload = json.dumps(
                {
                    "user_id": _get_user_id(request),
                    "redirect_uri": redirect_uri,
                    "return_to": _get_frontend_origin(request),
                }
            )
            await redis.setex(slack_oauth_state(state), 600, state_payload)
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("slack.oauth_state_redis_failed", exc_info=True)
        raise HTTPException(
            503, "Cannot initiate OAuth — Redis unavailable for state storage"
        ) from exc

    authorize_url = oauth.get_authorize_url(state)
    return SlackOAuthAuthorizeResponse(authorize_url=authorize_url)


@slack_oauth_public_router.get("/oauth/callback")
async def slack_oauth_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
) -> Any:
    """Handle the OAuth callback from Slack.

    Slack redirects the browser here. We validate the state, exchange the code
    for tokens, store encrypted tokens under a short-lived confirmation code
    in Redis, then redirect the browser back to the frontend.
    """
    from urllib.parse import urlencode

    from starlette.responses import RedirectResponse

    # --- 1. Validate CSRF state from Redis ---
    state_redirect_uri = ""
    return_to = ""
    state_user_id = ""
    try:
        from redis.asyncio import Redis

        from neura.config import get_settings
        from neura.redis_keys import slack_oauth_confirm, slack_oauth_state

        settings = get_settings()
        redis = Redis.from_url(settings.REDIS_URL)
        try:
            stored_data = await redis.get(slack_oauth_state(state))
            if stored_data:
                await redis.delete(slack_oauth_state(state))
                raw = stored_data.decode()
                try:
                    payload = json.loads(raw)
                    state_redirect_uri = payload.get("redirect_uri", "")
                    return_to = payload.get("return_to", "")
                    state_user_id = payload.get("user_id", "")
                except (json.JSONDecodeError, KeyError):
                    pass
            else:
                raise HTTPException(400, "Invalid or expired OAuth state")
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("slack.oauth_state_redis_check_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate OAuth state — Redis unavailable") from exc

    repos = _get_slack_repos(request)
    config_repo = repos["slack_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Slack OAuth not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "Slack OAuth is not configured")

    from neura.slack.crypto import decrypt_token, encrypt_token
    from neura.slack.oauth import SlackOAuth

    redirect_uri = state_redirect_uri or _get_slack_oauth_callback_uri(request, config)

    oauth = SlackOAuth(
        client_id=config["client_id"],
        client_secret=decrypt_token(config["client_secret"]),
        redirect_uri=redirect_uri,
        bot_scopes=config.get("bot_scopes", ""),
        user_scopes=config.get("user_scopes", ""),
    )

    # --- 2. Exchange code for tokens ---
    try:
        token_data = await oauth.exchange_code(code)
    except Exception as exc:
        logger.error("slack.token_exchange_failed", exc_info=True)
        if return_to:
            params = urlencode({"slack": "error", "message": "Token exchange failed"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(400, "Token exchange failed") from exc

    # Parse Slack V2 response
    bot_access_token = token_data.get("access_token", "")
    bot_scopes = token_data.get("scope", "")

    authed_user = token_data.get("authed_user", {})
    slack_user_id = authed_user.get("id", "")
    user_access_token = authed_user.get("access_token", "")
    user_scopes = authed_user.get("scope", "")

    team = token_data.get("team", {})
    slack_team_id = team.get("id", "")
    slack_team_name = team.get("name", "")

    # --- 3. Store encrypted tokens under a one-time confirmation code ---
    confirm_code = secrets.token_urlsafe(32)
    confirm_payload = json.dumps(
        {
            "state_user_id": state_user_id,
            "slack_user_id": slack_user_id,
            "slack_team_id": slack_team_id,
            "slack_team_name": slack_team_name,
            "bot_access_token": encrypt_token(bot_access_token),
            "user_access_token": encrypt_token(user_access_token) if user_access_token else "",
            "bot_scopes": bot_scopes,
            "user_scopes": user_scopes,
        }
    )

    try:
        redis = Redis.from_url(get_settings().REDIS_URL)
        try:
            await redis.setex(slack_oauth_confirm(confirm_code), 300, confirm_payload)
        finally:
            await redis.aclose()
    except Exception as exc:
        logger.error("slack.oauth_confirm_store_failed", exc_info=True)
        raise HTTPException(503, "Cannot store OAuth result") from exc

    # --- 4. Redirect browser back to the frontend with confirmation code ---
    if return_to:
        params = urlencode({"slack": "confirm", "oauth_code": confirm_code})
        return RedirectResponse(f"{return_to}/settings?{params}")

    return {"status": "pending_confirmation", "oauth_code": confirm_code}


@slack_oauth_router.post("/oauth/confirm")
async def slack_oauth_confirm(
    request: Request,
    body: dict[str, str],
) -> dict[str, str]:
    """Finalize OAuth by persisting tokens under the authenticated user."""
    oauth_code = body.get("oauth_code", "")
    if not oauth_code:
        raise HTTPException(400, "Missing oauth_code")

    from redis.asyncio import Redis

    from neura.config import get_settings
    from neura.redis_keys import slack_oauth_confirm as slack_confirm_key

    try:
        redis = Redis.from_url(get_settings().REDIS_URL)
        try:
            raw = await redis.get(slack_confirm_key(oauth_code))
            if not raw:
                raise HTTPException(400, "Invalid or expired confirmation code")
            await redis.delete(slack_confirm_key(oauth_code))
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("slack.oauth_confirm_redis_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate confirmation code") from exc

    try:
        payload = json.loads(raw.decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error("slack.oauth_confirm_payload_malformed", exc_info=True)
        raise HTTPException(400, "Corrupted confirmation data") from exc

    repos = _get_slack_repos(request)
    token_repo = repos["user_slack_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Slack OAuth not available")

    user_id = _get_user_id(request)

    # Validate that the confirming user is the same user who initiated the OAuth flow
    state_user_id = payload.get("state_user_id", "")
    if state_user_id and state_user_id != user_id:
        logger.warning(
            "slack.oauth_confirm_user_mismatch",
            state_user_id=state_user_id,
            confirm_user_id=user_id,
        )
        raise HTTPException(403, "OAuth session was initiated by a different user")

    try:
        await token_repo.upsert(
            user_id=user_id,
            slack_user_id=payload["slack_user_id"],
            slack_team_id=payload["slack_team_id"],
            slack_team_name=payload["slack_team_name"],
            bot_access_token=payload["bot_access_token"],
            user_access_token=payload.get("user_access_token", ""),
            bot_scopes=payload.get("bot_scopes", ""),
            user_scopes=payload.get("user_scopes", ""),
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    # Auto-promote: if the workspace config has no bot_access_token yet, store
    # the first user's bot token as the workspace-level token so Bolt can start.
    try:
        config_repo = repos.get("slack_oauth_config_repo")
        if config_repo:
            config = await config_repo.get()
            if config and not config.get("bot_access_token"):
                await config_repo.upsert(
                    client_id=config.get("client_id", ""),
                    client_secret=config.get("client_secret", ""),
                    signing_secret=config.get("signing_secret", ""),
                    redirect_uri=config.get("redirect_uri", ""),
                    bot_scopes=config.get("bot_scopes", ""),
                    user_scopes=config.get("user_scopes", ""),
                    bot_access_token=payload["bot_access_token"],
                    app_token=config.get("app_token", ""),
                )
                logger.info("slack.bot_token_auto_promoted", user_id=user_id)
    except Exception:
        logger.warning("slack.bot_token_auto_promote_failed", exc_info=True)

    # Clear any stale negative cache entry so the new connection is picked up
    # immediately without waiting for a process restart.
    from neura.slack.thread_store import invalidate_user_cache

    invalidate_user_cache(payload["slack_user_id"])

    logger.info(
        "slack.oauth_connected",
        user_id=user_id,
        slack_user_id=payload["slack_user_id"],
        slack_team_name=payload["slack_team_name"],
    )

    return {
        "status": "connected",
        "slack_user_id": payload["slack_user_id"],
        "slack_team_name": payload["slack_team_name"],
    }


@slack_oauth_router.delete("/oauth/disconnect")
async def slack_oauth_disconnect(request: Request) -> dict[str, str]:
    """Disconnect the current user's Slack account."""
    repos = _get_slack_repos(request)
    token_repo = repos["user_slack_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Slack OAuth not available")

    user_id = _get_user_id(request)

    # Retrieve the token row first to get the slack_user_id for cache invalidation
    token_row = await token_repo.get_by_user(user_id)
    await token_repo.delete(user_id)

    # Invalidate the in-memory user cache so stale mappings aren't served
    if token_row:
        from neura.slack.thread_store import invalidate_user_cache

        invalidate_user_cache(token_row.get("slack_user_id", ""))

    logger.info("slack.oauth_disconnected", user_id=user_id)
    return {"status": "disconnected"}


# ---------------------------------------------------------------------------
# Admin config endpoints
# ---------------------------------------------------------------------------


@slack_oauth_router.get("/admin/config", response_model=SlackAdminConfigResponse)
async def get_slack_admin_config(request: Request) -> SlackAdminConfigResponse:
    """Get the current Slack OAuth admin config (no secrets)."""
    _require_admin(request)
    repos = _get_slack_repos(request)
    config_repo = repos["slack_oauth_config_repo"]
    if not config_repo:
        return SlackAdminConfigResponse(configured=False)

    config = await config_repo.get()
    if not config:
        return SlackAdminConfigResponse(configured=False)

    return SlackAdminConfigResponse(
        client_id=config.get("client_id", ""),
        redirect_uri=config.get("redirect_uri", ""),
        signing_secret_configured=bool(config.get("signing_secret")),
        bot_access_token_configured=bool(config.get("bot_access_token")),
        app_token_configured=bool(config.get("app_token")),
        bot_scopes=config.get("bot_scopes", ""),
        user_scopes=config.get("user_scopes", ""),
        configured=True,
    )


@slack_oauth_router.put("/admin/config", response_model=SlackAdminConfigResponse)
async def save_slack_admin_config(
    body: SlackAdminConfigRequest,
    request: Request,
) -> SlackAdminConfigResponse:
    """Save Slack OAuth admin config (admin only)."""
    _require_admin(request)
    repos = _get_slack_repos(request)
    config_repo = repos["slack_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Slack OAuth not available")

    from neura.slack.crypto import encrypt_token

    existing = await config_repo.get()
    upsert_kwargs: dict[str, str] = {
        "client_id": body.client_id,
        "redirect_uri": body.redirect_uri,
        "bot_scopes": body.bot_scopes,
        "user_scopes": body.user_scopes,
    }
    if body.client_secret:
        upsert_kwargs["client_secret"] = encrypt_token(body.client_secret)
    elif existing:
        upsert_kwargs["client_secret"] = existing.get("client_secret", "")
    else:
        raise HTTPException(400, "client_secret is required for initial setup")

    if body.signing_secret:
        upsert_kwargs["signing_secret"] = encrypt_token(body.signing_secret)
    else:
        upsert_kwargs["signing_secret"] = existing.get("signing_secret", "") if existing else ""

    if body.bot_access_token:
        upsert_kwargs["bot_access_token"] = encrypt_token(body.bot_access_token)
    else:
        upsert_kwargs["bot_access_token"] = existing.get("bot_access_token", "") if existing else ""

    if body.app_token:
        upsert_kwargs["app_token"] = encrypt_token(body.app_token)
    else:
        upsert_kwargs["app_token"] = existing.get("app_token", "") if existing else ""

    await config_repo.upsert(**upsert_kwargs)

    logger.info("slack.admin_config_saved")
    return SlackAdminConfigResponse(
        client_id=body.client_id,
        redirect_uri=body.redirect_uri,
        signing_secret_configured=bool(upsert_kwargs["signing_secret"]),
        bot_access_token_configured=bool(upsert_kwargs["bot_access_token"]),
        app_token_configured=bool(upsert_kwargs["app_token"]),
        bot_scopes=body.bot_scopes,
        user_scopes=body.user_scopes,
        configured=True,
    )


# ---------------------------------------------------------------------------
# Channel listing
# ---------------------------------------------------------------------------


@slack_oauth_router.get("/channels", response_model=list[SlackChannelResponse])
async def list_slack_channels(request: Request) -> list[SlackChannelResponse]:
    """List available Slack channels using the workspace bot token."""
    repos = _get_slack_repos(request)
    config_repo = repos["slack_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Slack OAuth not configured")

    config = await config_repo.get()
    if not config:
        raise HTTPException(503, "Slack workspace is not configured")

    encrypted_token = config.get("bot_access_token", "")
    if not encrypted_token:
        raise HTTPException(401, "No bot access token configured for this workspace")

    from slack_sdk.web.async_client import AsyncWebClient

    from neura.slack.crypto import decrypt_token

    try:
        bot_token = decrypt_token(encrypted_token)
    except Exception as exc:
        logger.error("slack.channels_decrypt_failed", exc_info=True)
        raise HTTPException(500, "Failed to decrypt bot token") from exc

    client = AsyncWebClient(token=bot_token)

    channels: list[SlackChannelResponse] = []
    cursor: str | None = None

    try:
        while True:
            kwargs: dict[str, Any] = {
                "types": "public_channel,private_channel",
                "exclude_archived": True,
                "limit": 1000,
            }
            if cursor:
                kwargs["cursor"] = cursor

            response = await client.conversations_list(**kwargs)

            for ch in response.get("channels", []):
                channels.append(
                    SlackChannelResponse(
                        id=ch.get("id", ""),
                        name=ch.get("name", ""),
                        is_private=ch.get("is_private", False),
                        num_members=ch.get("num_members", 0),
                    )
                )

            next_cursor = response.get("response_metadata", {}).get("next_cursor", "")
            if not next_cursor:
                break
            cursor = next_cursor

    except Exception as exc:
        logger.error("slack.channels_list_failed", exc_info=True)
        raise HTTPException(502, "Failed to fetch channels from Slack") from exc

    channels.sort(key=lambda c: c.name)

    logger.info("slack.channels_listed", count=len(channels))
    return channels
