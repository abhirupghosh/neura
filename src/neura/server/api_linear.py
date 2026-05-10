"""Linear integration API router.

Provides OAuth flow, admin config, and Linear data endpoints.
"""

from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

linear_router = APIRouter(
    prefix="/api/linear",
    tags=["linear"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Public router for endpoints that must NOT require Bearer auth
# (e.g. OAuth callback — browser redirect from Linear has no token).
linear_public_router = APIRouter(
    prefix="/api/linear",
    tags=["linear"],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class OAuthStatusResponse(BaseModel):
    """OAuth connection status for the current user."""

    connected: bool
    linear_user_id: str = ""
    expires_at: str | None = None


class OAuthAuthorizeResponse(BaseModel):
    """OAuth authorize URL."""

    authorize_url: str


class AdminConfigRequest(BaseModel):
    """Admin Linear OAuth config request."""

    client_id: str
    client_secret: str = ""
    redirect_uri: str = ""
    webhook_secret: str = ""
    workspace_api_key: str = ""


class AdminConfigResponse(BaseModel):
    """Admin Linear OAuth config response (no secrets)."""

    client_id: str = ""
    redirect_uri: str = ""
    webhook_secret_configured: bool = False
    workspace_api_key_configured: bool = False
    configured: bool = False


class LinearTeamResponse(BaseModel):
    """A Linear team."""

    id: str
    name: str = ""
    key: str = ""


class LinearProjectResponse(BaseModel):
    """A Linear project."""

    id: str
    name: str = ""
    description: str | None = None
    state: str = ""
    url: str = ""
    team_ids: list[str] = []
    team_names: list[str] = []


class LinearUserResponse(BaseModel):
    """A Linear user that can be shown in assignee selectors."""

    id: str
    name: str = ""
    email: str = ""
    display_name: str = ""
    avatar_url: str | None = None
    active: bool = True
    team_ids: list[str] = []


class LinearLabelResponse(BaseModel):
    """A Linear issue label."""

    id: str
    name: str = ""
    color: str = ""


class LinearWorkflowStateResponse(BaseModel):
    """A Linear workflow state."""

    id: str
    name: str = ""
    type: str = ""
    position: float = 0
    color: str = ""


class LinearIssueResponse(BaseModel):
    """A Linear issue."""

    id: str
    identifier: str = ""
    title: str = ""
    description: str | None = None
    state_id: str = ""
    state_name: str = ""
    state_type: str = ""
    assignee_id: str = ""
    assignee_name: str = ""
    priority: int = 0
    project_id: str = ""
    team_id: str = ""
    labels_json: str = ""
    url: str = ""
    sort_order: float = 0
    created_at: str | None = None
    updated_at: str | None = None


class BoardColumnResponse(BaseModel):
    """A kanban board column (workflow state with issues)."""

    state: LinearWorkflowStateResponse
    issues: list[LinearIssueResponse] = []


class BoardResponse(BaseModel):
    """Full kanban board data."""

    columns: list[BoardColumnResponse] = []
    syncing: bool = False


class IssueCreateRequest(BaseModel):
    """Request to create a new Linear issue."""

    title: str
    description: str = ""
    team_id: str
    state_id: str = ""
    assignee_id: str = ""
    priority: int = 0
    project_id: str = ""
    label_ids: list[str] = []


class IssueUpdateRequest(BaseModel):
    """Request to update a Linear issue."""

    title: str | None = None
    description: str | None = None
    state_id: str | None = None
    assignee_id: str | None = None
    priority: int | None = None
    label_ids: list[str] | None = None


class IssueMoveRequest(BaseModel):
    """Request to move an issue to a different state (kanban drag)."""

    state_id: str
    sort_order: float | None = None


# ---------------------------------------------------------------------------
# Helper: get repos from app context
# ---------------------------------------------------------------------------


def _get_repos(request: Request) -> dict[str, Any]:
    """Extract Linear-related repos from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    return {
        "db_pool": getattr(ctx, "db_pool", None),
        "linear_oauth_config_repo": getattr(ctx, "linear_oauth_config_repo", None),
        "user_linear_tokens_repo": getattr(ctx, "user_linear_tokens_repo", None),
        "linear_issue_repo": getattr(ctx, "linear_issue_repo", None),
        "linear_workflow_state_repo": getattr(ctx, "linear_workflow_state_repo", None),
        "linear_team_repo": getattr(ctx, "linear_team_repo", None),
        "project_repo": getattr(ctx, "project_repo", None),
    }


def _get_user_id(request: Request) -> str:
    """Extract the current user ID from the request state.

    Raises HTTPException 401 if no authenticated user is found.
    """
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Not authenticated")
    if hasattr(user, "id"):
        return user.id
    if isinstance(user, dict) and "id" in user:
        return user["id"]
    raise HTTPException(401, "Not authenticated")


def _project_data_to_response(project: dict[str, Any]) -> LinearProjectResponse:
    teams = (project.get("teams") or {}).get("nodes") or []
    return LinearProjectResponse(
        id=project.get("id", ""),
        name=project.get("name", ""),
        description=project.get("description"),
        state=project.get("state", ""),
        url=project.get("url", ""),
        team_ids=[team.get("id", "") for team in teams if team.get("id")],
        team_names=[team.get("name", "") for team in teams if team.get("name")],
    )


def _user_data_to_response(user: dict[str, Any]) -> LinearUserResponse:
    teams = (user.get("teams") or {}).get("nodes") or []
    return LinearUserResponse(
        id=user.get("id", ""),
        name=user.get("name", ""),
        email=user.get("email", ""),
        display_name=user.get("displayName", ""),
        avatar_url=user.get("avatarUrl"),
        active=user.get("active", True),
        team_ids=[team.get("id", "") for team in teams if team.get("id")],
    )


# ---------------------------------------------------------------------------
# OAuth endpoints
# ---------------------------------------------------------------------------


@linear_router.get("/oauth/status", response_model=OAuthStatusResponse)
async def oauth_status(request: Request) -> OAuthStatusResponse:
    """Get the current user's Linear OAuth connection status."""
    repos = _get_repos(request)
    token_repo = repos["user_linear_tokens_repo"]
    if not token_repo:
        return OAuthStatusResponse(connected=False)

    user_id = _get_user_id(request)
    token_row = await token_repo.get_by_user(user_id)
    if not token_row:
        return OAuthStatusResponse(connected=False)

    expires_at = token_row.get("token_expires_at")
    return OAuthStatusResponse(
        connected=True,
        linear_user_id=token_row.get("linear_user_id", ""),
        expires_at=str(expires_at) if expires_at else None,
    )


def _get_oauth_callback_uri(request: Request, config: dict[str, Any]) -> str:
    """Build the stable OAuth callback URI that Linear redirects to.

    Always points to the **backend's own public URL** so only one redirect URI
    needs to be registered in the Linear OAuth app — works for production AND
    every PR / ephemeral environment.

    Priority:
    1. Explicit redirect_uri from DB config (admin-set override)
    2. LINEAR_OAUTH_REDIRECT_URI env var
    3. Derived from RAILWAY_PUBLIC_DOMAIN (auto-set by Railway)
    4. Derived from the Host header of the current request
    """
    stored = config.get("redirect_uri", "")
    if stored:
        return stored

    import os

    from neura.config import get_settings

    env_uri = get_settings().LINEAR_OAUTH_REDIRECT_URI
    if env_uri:
        return env_uri

    # Railway sets RAILWAY_PUBLIC_DOMAIN on every service
    public_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "")
    if public_domain:
        return f"https://{public_domain}/api/linear/oauth/callback"

    # Local dev fallback — use the request's own host
    host = request.headers.get("host", "localhost:7892")
    scheme = request.headers.get("x-forwarded-proto", "http")
    return f"{scheme}://{host}/api/linear/oauth/callback"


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

    frontend_url = get_settings().FRONTEND_URL or ""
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


@linear_router.get("/oauth/authorize", response_model=OAuthAuthorizeResponse)
async def oauth_authorize(request: Request) -> OAuthAuthorizeResponse:
    """Generate a Linear OAuth authorize URL with CSRF state token."""
    repos = _get_repos(request)
    config_repo = repos["linear_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Linear OAuth not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "Linear OAuth is not configured. Ask an admin to set it up.")

    from neura.linear.crypto import decrypt_token
    from neura.linear.oauth import LinearOAuth

    # redirect_uri always points to this backend's public callback endpoint.
    # Only ONE URL needs to be registered in the Linear OAuth app settings.
    redirect_uri = _get_oauth_callback_uri(request, config)

    oauth = LinearOAuth(
        client_id=config["client_id"],
        client_secret=decrypt_token(config["client_secret"]),
        redirect_uri=redirect_uri,
    )

    state = secrets.token_urlsafe(32)

    # Store state in Redis with TTL.  Includes:
    #   user_id      — who initiated the flow
    #   redirect_uri — for the token exchange (must match authorize URL)
    #   return_to    — frontend origin to redirect the browser back to
    try:
        from redis.asyncio import Redis

        from neura.config import get_settings
        from neura.redis_keys import linear_oauth_state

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
            await redis.setex(linear_oauth_state(state), 600, state_payload)
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("linear.oauth_state_redis_failed", exc_info=True)
        raise HTTPException(
            503, "Cannot initiate OAuth — Redis unavailable for state storage"
        ) from exc

    authorize_url = oauth.get_authorize_url(state)
    return OAuthAuthorizeResponse(authorize_url=authorize_url)


@linear_public_router.get("/oauth/callback")
async def oauth_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
) -> Any:
    """Handle the OAuth callback from Linear.

    Linear redirects the browser here (the backend's public URL).  We validate
    the state, exchange the code for tokens, then store the encrypted tokens
    under a short-lived confirmation code in Redis.  The browser is redirected
    back to the frontend with this code as a query parameter.

    The frontend then calls the auth-required ``POST /oauth/confirm`` endpoint
    to finalize the connection.  This prevents OAuth flow hijacking: the
    confirmation uses the *currently authenticated* user's ID, not the ID
    baked into the original state token.
    """
    from urllib.parse import urlencode

    from starlette.responses import RedirectResponse

    # --- 1. Validate CSRF state from Redis ---
    state_redirect_uri = ""
    return_to = ""
    try:
        from redis.asyncio import Redis

        from neura.config import get_settings
        from neura.redis_keys import linear_oauth_confirm, linear_oauth_state

        settings = get_settings()
        redis = Redis.from_url(settings.REDIS_URL)
        try:
            stored_data = await redis.get(linear_oauth_state(state))
            if stored_data:
                await redis.delete(linear_oauth_state(state))
                raw = stored_data.decode()
                try:
                    payload = json.loads(raw)
                    state_redirect_uri = payload.get("redirect_uri", "")
                    return_to = payload.get("return_to", "")
                except (json.JSONDecodeError, KeyError):
                    pass  # Legacy: plain user_id string
            else:
                raise HTTPException(400, "Invalid or expired OAuth state")
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("linear.oauth_state_redis_check_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate OAuth state — Redis unavailable") from exc

    repos = _get_repos(request)
    config_repo = repos["linear_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Linear OAuth not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "Linear OAuth is not configured")

    from neura.linear.crypto import decrypt_token, encrypt_token
    from neura.linear.oauth import LinearOAuth

    # Use the same redirect_uri that was in the authorize URL
    redirect_uri = state_redirect_uri or _get_oauth_callback_uri(request, config)

    oauth = LinearOAuth(
        client_id=config["client_id"],
        client_secret=decrypt_token(config["client_secret"]),
        redirect_uri=redirect_uri,
    )

    # --- 2. Exchange code for tokens ---
    try:
        token_data = await oauth.exchange_code(code)
    except Exception as exc:
        logger.error("linear.token_exchange_failed", exc_info=True)
        if return_to:
            params = urlencode({"linear": "error", "message": "Token exchange failed"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(400, "Token exchange failed") from exc

    access_token = token_data["access_token"]
    refresh_token = token_data.get("refresh_token", "")
    expires_in = token_data.get("expires_in", 0)
    scopes = token_data.get("scope", "")

    expires_at_str = None
    if expires_in:
        expires_at = datetime.now(UTC) + timedelta(seconds=expires_in)
        expires_at_str = expires_at.isoformat()

    # Query viewer for linear_user_id
    linear_user_id = ""
    try:
        from neura.linear.client import LinearGraphQLClient

        async with LinearGraphQLClient(access_token) as client:
            viewer = await client.get_viewer()
            linear_user_id = viewer.get("id", "")
    except Exception:
        logger.warning("linear.viewer_query_failed", exc_info=True)

    # --- 3. Store encrypted tokens under a one-time confirmation code ---
    # The code is short-lived (5 min) and consumed by POST /oauth/confirm,
    # which uses the authenticated user's ID — not the state payload's.
    confirm_code = secrets.token_urlsafe(32)
    confirm_payload = json.dumps(
        {
            "linear_user_id": linear_user_id,
            "access_token": encrypt_token(access_token),
            "refresh_token": encrypt_token(refresh_token) if refresh_token else "",
            "token_expires_at": expires_at_str,
            "scopes": scopes,
        }
    )

    try:
        redis = Redis.from_url(get_settings().REDIS_URL)
        try:
            await redis.setex(linear_oauth_confirm(confirm_code), 300, confirm_payload)
        finally:
            await redis.aclose()
    except Exception as exc:
        logger.error("linear.oauth_confirm_store_failed", exc_info=True)
        raise HTTPException(503, "Cannot store OAuth result") from exc

    # --- 4. Redirect browser back to the frontend with confirmation code ---
    if return_to:
        params = urlencode({"linear": "confirm", "oauth_code": confirm_code})
        return RedirectResponse(f"{return_to}/settings?{params}")

    return {"status": "pending_confirmation", "oauth_code": confirm_code}


@linear_router.post("/oauth/confirm")
async def oauth_confirm(
    request: Request,
    body: dict[str, str],
) -> dict[str, str]:
    """Finalize OAuth by persisting tokens under the authenticated user.

    Requires the ``oauth_code`` returned by the callback redirect.  Because
    this endpoint sits on ``linear_router`` (auth-required), the tokens are
    always stored under the *currently signed-in* user, preventing the
    hijack vector where an attacker initiates the flow and tricks another
    user into completing it.
    """
    oauth_code = body.get("oauth_code", "")
    if not oauth_code:
        raise HTTPException(400, "Missing oauth_code")

    from redis.asyncio import Redis

    from neura.config import get_settings
    from neura.redis_keys import linear_oauth_confirm

    try:
        redis = Redis.from_url(get_settings().REDIS_URL)
        try:
            raw = await redis.get(linear_oauth_confirm(oauth_code))
            if not raw:
                raise HTTPException(400, "Invalid or expired confirmation code")
            await redis.delete(linear_oauth_confirm(oauth_code))
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("linear.oauth_confirm_redis_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate confirmation code") from exc

    payload = json.loads(raw.decode())  # type: ignore[union-attr]

    repos = _get_repos(request)
    token_repo = repos["user_linear_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Linear OAuth not available")

    user_id = _get_user_id(request)

    await token_repo.upsert(
        user_id=user_id,
        linear_user_id=payload["linear_user_id"],
        access_token=payload["access_token"],
        refresh_token=payload["refresh_token"],
        token_expires_at=payload.get("token_expires_at"),
        scopes=payload.get("scopes", ""),
    )

    logger.info(
        "linear.oauth_connected",
        user_id=user_id,
        linear_user_id=payload["linear_user_id"],
    )

    return {"status": "connected", "linear_user_id": payload["linear_user_id"]}


@linear_router.delete("/oauth/disconnect")
async def oauth_disconnect(request: Request) -> dict[str, str]:
    """Disconnect the current user's Linear account."""
    repos = _get_repos(request)
    token_repo = repos["user_linear_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "Linear OAuth not available")

    user_id = _get_user_id(request)
    await token_repo.delete(user_id)
    logger.info("linear.oauth_disconnected", user_id=user_id)
    return {"status": "disconnected"}


# ---------------------------------------------------------------------------
# Admin config endpoints
# ---------------------------------------------------------------------------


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


@linear_router.get("/admin/config", response_model=AdminConfigResponse)
async def get_admin_config(request: Request) -> AdminConfigResponse:
    """Get the current Linear OAuth admin config (client_id only, no secrets)."""
    _require_admin(request)
    repos = _get_repos(request)
    config_repo = repos["linear_oauth_config_repo"]
    if not config_repo:
        return AdminConfigResponse(configured=False)

    config = await config_repo.get()
    if not config:
        return AdminConfigResponse(configured=False)

    return AdminConfigResponse(
        client_id=config.get("client_id", ""),
        redirect_uri=config.get("redirect_uri", ""),
        webhook_secret_configured=bool(config.get("webhook_secret")),
        workspace_api_key_configured=bool(config.get("workspace_api_key")),
        configured=True,
    )


@linear_router.put("/admin/config", response_model=AdminConfigResponse)
async def save_admin_config(
    body: AdminConfigRequest,
    request: Request,
) -> AdminConfigResponse:
    """Save Linear OAuth admin config (admin only)."""
    _require_admin(request)
    repos = _get_repos(request)
    config_repo = repos["linear_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "Linear OAuth not available")

    from neura.linear.crypto import encrypt_token

    # Build update kwargs — preserve existing secrets when empty values are provided
    existing = await config_repo.get()
    upsert_kwargs: dict[str, str] = {
        "client_id": body.client_id,
        "redirect_uri": body.redirect_uri,
    }
    if body.client_secret:
        upsert_kwargs["client_secret"] = encrypt_token(body.client_secret)
    elif existing:
        upsert_kwargs["client_secret"] = existing.get("client_secret", "")
    else:
        raise HTTPException(400, "client_secret is required for initial setup")

    if body.webhook_secret:
        upsert_kwargs["webhook_secret"] = encrypt_token(body.webhook_secret)
    else:
        upsert_kwargs["webhook_secret"] = existing.get("webhook_secret", "") if existing else ""

    if body.workspace_api_key:
        upsert_kwargs["workspace_api_key"] = encrypt_token(body.workspace_api_key)
    else:
        upsert_kwargs["workspace_api_key"] = (
            existing.get("workspace_api_key", "") if existing else ""
        )

    await config_repo.upsert(**upsert_kwargs)

    # Refresh MCP overrides so the new workspace key is used immediately
    if body.workspace_api_key:
        import contextlib

        from neura.linear.crypto import decrypt_token as decrypt_linear
        from neura.mcp.server_config import set_mcp_env_overrides

        with contextlib.suppress(Exception):
            key = decrypt_linear(upsert_kwargs["workspace_api_key"])
            set_mcp_env_overrides({"LINEAR_API_KEY": key})

    logger.info("linear.admin_config_saved")
    return AdminConfigResponse(
        client_id=body.client_id,
        redirect_uri=body.redirect_uri,
        webhook_secret_configured=bool(upsert_kwargs["webhook_secret"]),
        workspace_api_key_configured=bool(upsert_kwargs["workspace_api_key"]),
        configured=True,
    )


# ---------------------------------------------------------------------------
# Linear data endpoints
# ---------------------------------------------------------------------------


async def _get_linear_client(request: Request) -> Any:
    """Get a LinearGraphQLClient for the current user."""
    from neura.db.repositories.linear_oauth_config_repo import LinearOAuthConfigRepository
    from neura.db.repositories.user_linear_tokens_repo import UserLinearTokensRepository
    from neura.linear.client import LinearGraphQLClient
    from neura.linear.token_manager import TokenManager

    repos = _get_repos(request)
    db_pool = repos["db_pool"]
    if not db_pool:
        raise HTTPException(503, "Database not available")

    config_repo = repos["linear_oauth_config_repo"]
    token_repo = repos["user_linear_tokens_repo"]
    if not config_repo or not token_repo:
        config_repo = LinearOAuthConfigRepository(db_pool)
        token_repo = UserLinearTokensRepository(db_pool)

    token_mgr = TokenManager(token_repo=token_repo, config_repo=config_repo)
    user_id = _get_user_id(request)

    try:
        access_token = await token_mgr.get_valid_token(user_id)
    except Exception as exc:
        logger.warning("linear.token_unavailable", user_id=user_id, exc_info=True)
        raise HTTPException(401, "Linear not connected") from exc

    return LinearGraphQLClient(access_token)


@linear_router.get("/teams", response_model=list[LinearTeamResponse])
async def list_teams(request: Request) -> list[LinearTeamResponse]:
    """List Linear teams. Reads from cache first, falls back to API."""
    repos = _get_repos(request)
    team_repo = repos["linear_team_repo"]

    # Try cache first
    if team_repo:
        cached = await team_repo.list_all()
        if cached:
            return [
                LinearTeamResponse(id=t["id"], name=t["name"], key=t.get("key", "")) for t in cached
            ]

    # Fall back to Linear API
    client = await _get_linear_client(request)
    try:
        teams = await client.get_teams()
    finally:
        await client.close()

    # Cache results
    if team_repo:
        for t in teams:
            await team_repo.upsert(team_id=t["id"], name=t["name"], key=t.get("key", ""))

    return [LinearTeamResponse(id=t["id"], name=t["name"], key=t.get("key", "")) for t in teams]


@linear_router.get("/projects", response_model=list[LinearProjectResponse])
async def list_projects(
    request: Request,
    team_id: str | None = Query(default=None),
) -> list[LinearProjectResponse]:
    """List accessible Linear projects, optionally filtered by team."""
    client = await _get_linear_client(request)
    try:
        projects = await client.get_projects()
    finally:
        await client.close()

    if team_id:
        filtered: list[dict[str, Any]] = []
        for project in projects:
            project_team_ids = {
                team.get("id", "")
                for team in ((project.get("teams") or {}).get("nodes") or [])
                if team.get("id")
            }
            if team_id in project_team_ids:
                filtered.append(project)
        projects = filtered

    return [_project_data_to_response(project) for project in projects]


@linear_router.get("/projects/{linear_project_id}", response_model=LinearProjectResponse)
async def get_project_detail(linear_project_id: str, request: Request) -> LinearProjectResponse:
    """Get a single Linear project by ID."""
    client = await _get_linear_client(request)
    try:
        project = await client.get_project(linear_project_id)
    finally:
        await client.close()

    if not project:
        raise HTTPException(404, "Linear project not found")

    return _project_data_to_response(project)


@linear_router.get("/users", response_model=list[LinearUserResponse])
async def list_users(
    request: Request,
    team_id: str | None = Query(default=None),
) -> list[LinearUserResponse]:
    """List accessible Linear users, optionally filtered by team."""
    client = await _get_linear_client(request)
    try:
        users = await client.get_users()
    finally:
        await client.close()

    filtered_users: list[dict[str, Any]] = []
    for user in users:
        if user.get("active") is False:
            continue
        if team_id:
            team_ids = {
                team.get("id", "")
                for team in ((user.get("teams") or {}).get("nodes") or [])
                if team.get("id")
            }
            if team_id not in team_ids:
                continue
        filtered_users.append(user)

    return [_user_data_to_response(user) for user in filtered_users]


@linear_router.get("/labels/{team_id}", response_model=list[LinearLabelResponse])
async def list_labels(team_id: str, request: Request) -> list[LinearLabelResponse]:
    """List issue labels for a Linear team."""
    client = await _get_linear_client(request)
    try:
        labels = await client.get_labels(team_id)
    finally:
        await client.close()

    return [
        LinearLabelResponse(
            id=label.get("id", ""),
            name=label.get("name", ""),
            color=label.get("color", ""),
        )
        for label in labels
    ]


@linear_router.get(
    "/workflow-states/{team_id}",
    response_model=list[LinearWorkflowStateResponse],
)
async def list_workflow_states(team_id: str, request: Request) -> list:
    """List workflow states for a team. Cache-first."""
    repos = _get_repos(request)
    state_repo = repos["linear_workflow_state_repo"]

    # Try cache first
    if state_repo:
        cached = await state_repo.list_by_team(team_id)
        if cached:
            return [
                LinearWorkflowStateResponse(
                    id=s["id"],
                    name=s["name"],
                    type=s.get("type", ""),
                    position=s.get("position", 0),
                    color=s.get("color", ""),
                )
                for s in cached
            ]

    # Fall back to Linear API
    client = await _get_linear_client(request)
    try:
        states = await client.get_workflow_states(team_id)
    finally:
        await client.close()

    # Cache results
    if state_repo:
        await state_repo.bulk_upsert(
            [
                {
                    "id": s["id"],
                    "team_id": team_id,
                    "name": s["name"],
                    "type": s.get("type", "unstarted"),
                    "position": s.get("position", 0),
                    "color": s.get("color", ""),
                }
                for s in states
            ]
        )

    return [
        LinearWorkflowStateResponse(
            id=s["id"],
            name=s["name"],
            type=s.get("type", ""),
            position=s.get("position", 0),
            color=s.get("color", ""),
        )
        for s in states
    ]


def _issue_row_to_response(row: dict) -> LinearIssueResponse:
    """Convert a DB row to an issue response."""
    created = row.get("created_at")
    updated = row.get("updated_at")
    return LinearIssueResponse(
        id=row["id"],
        identifier=row.get("identifier", ""),
        title=row.get("title", ""),
        description=row.get("description"),
        state_id=row.get("state_id", ""),
        state_name=row.get("state_name", ""),
        state_type=row.get("state_type", ""),
        assignee_id=row.get("assignee_id", ""),
        assignee_name=row.get("assignee_name", ""),
        priority=row.get("priority", 0),
        project_id=row.get("project_id", ""),
        team_id=row.get("team_id", ""),
        labels_json=row.get("labels_json", ""),
        url=row.get("url", ""),
        sort_order=row.get("sort_order", 0),
        created_at=str(created) if created else None,
        updated_at=str(updated) if updated else None,
    )


@linear_router.get("/projects/{project_id}/board", response_model=BoardResponse)
async def get_board(project_id: str, request: Request) -> BoardResponse:
    """Get kanban board data for a project (issues grouped by workflow state)."""
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    state_repo = repos["linear_workflow_state_repo"]
    project_repo = repos["project_repo"]

    if not issue_repo or not state_repo or not project_repo:
        raise HTTPException(503, "Database not available")

    # Get the project to find its team_id
    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    team_id = project.get("linear_team_id", "")
    if not team_id:
        return BoardResponse(columns=[], syncing=False)

    # Get workflow states
    states = await state_repo.list_by_team(team_id)
    if not states:
        # Trigger a sync
        return BoardResponse(columns=[], syncing=True)

    # Get issues for this project
    linear_project_id = project.get("linear_project_id", "")
    if linear_project_id:
        issues = await issue_repo.list_by_project(linear_project_id)
    else:
        issues = await issue_repo.list_by_team(team_id)

    # Group issues by state
    state_issues: dict[str, list[dict]] = {}
    for issue in issues:
        sid = issue.get("state_id", "")
        if sid not in state_issues:
            state_issues[sid] = []
        state_issues[sid].append(issue)

    columns = []
    for s in states:
        col_issues = state_issues.get(s["id"], [])
        columns.append(
            BoardColumnResponse(
                state=LinearWorkflowStateResponse(
                    id=s["id"],
                    name=s["name"],
                    type=s.get("type", ""),
                    position=s.get("position", 0),
                    color=s.get("color", ""),
                ),
                issues=[_issue_row_to_response(i) for i in col_issues],
            )
        )

    return BoardResponse(columns=columns, syncing=False)


@linear_router.get("/projects/{project_id}/issues", response_model=list[LinearIssueResponse])
async def list_issues(
    project_id: str,
    request: Request,
    state_id: str | None = Query(default=None),
) -> list[LinearIssueResponse]:
    """List issues for a project, optionally filtered by state."""
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    project_repo = repos["project_repo"]

    if not issue_repo or not project_repo:
        raise HTTPException(503, "Database not available")

    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    linear_project_id = project.get("linear_project_id", "")

    if state_id:
        issues = await issue_repo.list_by_state(state_id)
        # Filter to this project or team to prevent cross-project leaks
        if linear_project_id:
            issues = [i for i in issues if i.get("project_id") == linear_project_id]
        else:
            team_id = project.get("linear_team_id", "")
            if team_id:
                issues = [i for i in issues if i.get("team_id") == team_id]
    elif linear_project_id:
        issues = await issue_repo.list_by_project(linear_project_id)
    else:
        team_id = project.get("linear_team_id", "")
        issues = await issue_repo.list_by_team(team_id) if team_id else []

    return [_issue_row_to_response(i) for i in issues]


@linear_router.get("/issues/{issue_id}", response_model=LinearIssueResponse)
async def get_issue(issue_id: str, request: Request) -> LinearIssueResponse:
    """Get a single issue by ID."""
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]

    # Try cache first
    if issue_repo:
        cached = await issue_repo.get(issue_id)
        if cached:
            return _issue_row_to_response(cached)

    # Fall back to API
    client = await _get_linear_client(request)
    try:
        issue_data = await client.get_issue(issue_id)
    finally:
        await client.close()

    if not issue_data:
        raise HTTPException(404, "Issue not found")

    state = issue_data.get("state", {}) or {}
    assignee = issue_data.get("assignee", {}) or {}
    team = issue_data.get("team", {}) or {}
    project = issue_data.get("project", {}) or {}
    labels_nodes = (issue_data.get("labels") or {}).get("nodes") or []
    labels_json = json.dumps(
        [
            {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels_nodes
        ]
    )

    # Populate cache so subsequent reads are fast
    if issue_repo:
        await issue_repo.upsert(
            issue_id=issue_data["id"],
            identifier=issue_data.get("identifier", ""),
            title=issue_data.get("title", ""),
            description=issue_data.get("description"),
            state_id=state.get("id", ""),
            state_name=state.get("name", ""),
            state_type=state.get("type", ""),
            assignee_id=assignee.get("id", ""),
            assignee_name=assignee.get("name", ""),
            priority=issue_data.get("priority", 0),
            team_id=team.get("id", ""),
            project_id=project.get("id", ""),
            url=issue_data.get("url", ""),
            sort_order=issue_data.get("sortOrder", 0),
            labels_json=labels_json,
        )

    return LinearIssueResponse(
        id=issue_data["id"],
        identifier=issue_data.get("identifier", ""),
        title=issue_data.get("title", ""),
        description=issue_data.get("description"),
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        assignee_id=assignee.get("id", ""),
        assignee_name=assignee.get("name", ""),
        priority=issue_data.get("priority", 0),
        project_id=project.get("id", ""),
        team_id=team.get("id", ""),
        labels_json=labels_json,
        url=issue_data.get("url", ""),
        sort_order=issue_data.get("sortOrder", 0),
    )


@linear_router.post("/issues", response_model=LinearIssueResponse, status_code=201)
async def create_issue(body: IssueCreateRequest, request: Request) -> LinearIssueResponse:
    """Create a new Linear issue (write-through: API then cache)."""
    client = await _get_linear_client(request)

    try:
        input_data: dict[str, Any] = {
            "title": body.title,
            "teamId": body.team_id,
        }
        if body.description:
            input_data["description"] = body.description
        if body.state_id:
            input_data["stateId"] = body.state_id
        if body.assignee_id:
            input_data["assigneeId"] = body.assignee_id
        if body.priority is not None:
            input_data["priority"] = body.priority
        if body.project_id:
            input_data["projectId"] = body.project_id
        if body.label_ids:
            input_data["labelIds"] = body.label_ids

        result = await client.create_issue(input_data)
    finally:
        await client.close()

    issue = result.get("issue", {})
    state = issue.get("state", {}) or {}
    assignee = issue.get("assignee", {}) or {}
    labels_nodes = (issue.get("labels") or {}).get("nodes") or []
    labels_json = json.dumps(
        [
            {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
            for lb in labels_nodes
        ]
    )

    # Cache the new issue
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    if issue_repo and issue.get("id"):
        await issue_repo.upsert(
            issue_id=issue["id"],
            identifier=issue.get("identifier", ""),
            title=body.title,
            description=body.description,
            state_id=state.get("id", ""),
            state_name=state.get("name", ""),
            state_type=state.get("type", ""),
            assignee_id=assignee.get("id", body.assignee_id),
            assignee_name=assignee.get("name", ""),
            priority=body.priority,
            project_id=body.project_id,
            team_id=body.team_id,
            url=issue.get("url", ""),
            labels_json=labels_json,
            sort_order=issue.get("sortOrder", 0),
        )

    return LinearIssueResponse(
        id=issue.get("id", ""),
        identifier=issue.get("identifier", ""),
        title=body.title,
        description=body.description,
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        assignee_id=assignee.get("id", body.assignee_id or ""),
        assignee_name=assignee.get("name", ""),
        priority=body.priority or 0,
        project_id=body.project_id or "",
        team_id=body.team_id,
        labels_json=labels_json,
        url=issue.get("url", ""),
        sort_order=issue.get("sortOrder", 0),
    )


@linear_router.patch("/issues/{issue_id}", response_model=LinearIssueResponse)
async def update_issue(
    issue_id: str,
    body: IssueUpdateRequest,
    request: Request,
) -> LinearIssueResponse:
    """Update a Linear issue (write-through: API then cache)."""
    client = await _get_linear_client(request)

    try:
        input_data: dict[str, Any] = {}
        if body.title is not None:
            input_data["title"] = body.title
        if body.description is not None:
            input_data["description"] = body.description
        if body.state_id is not None and body.state_id != "":
            input_data["stateId"] = body.state_id
        if body.assignee_id is not None:
            input_data["assigneeId"] = body.assignee_id or None
        if body.priority is not None:
            input_data["priority"] = body.priority
        if body.label_ids is not None:
            input_data["labelIds"] = body.label_ids

        result = await client.update_issue(issue_id, input_data)
    finally:
        await client.close()

    issue = result.get("issue", {})
    state = issue.get("state", {}) or {}
    assignee = issue.get("assignee", {}) or {}

    # Update cache
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    cache_fields: dict[str, Any] = {}
    if body.title is not None:
        cache_fields["title"] = body.title
    if body.description is not None:
        cache_fields["description"] = body.description
    if body.state_id is not None and body.state_id != "":
        cache_fields["state_id"] = body.state_id
        cache_fields["state_name"] = state.get("name", "")
        cache_fields["state_type"] = state.get("type", "")
    if body.assignee_id is not None:
        cache_fields["assignee_id"] = body.assignee_id
        cache_fields["assignee_name"] = assignee.get("name", "")
    if body.priority is not None:
        cache_fields["priority"] = body.priority
    if body.label_ids is not None:
        labels_nodes = (issue.get("labels") or {}).get("nodes") or []
        cache_fields["labels_json"] = json.dumps(
            [
                {"id": lb.get("id", ""), "name": lb.get("name", ""), "color": lb.get("color", "")}
                for lb in labels_nodes
            ]
        )

    if issue_repo and cache_fields:
        updated_cache = await issue_repo.update(issue_id, **cache_fields)
        if updated_cache is None:
            logger.warning("linear.issue_cache_missing_on_update", issue_id=issue_id)

    # Return the full issue from cache to avoid dropping fields
    if issue_repo:
        full_row = await issue_repo.get(issue_id)
        if full_row and isinstance(full_row, dict):
            return _issue_row_to_response(full_row)

    # Fallback: sparse response from mutation result
    return LinearIssueResponse(
        id=issue.get("id", issue_id),
        identifier=issue.get("identifier", ""),
        title=issue.get("title", ""),
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        assignee_id=assignee.get("id", ""),
        assignee_name=assignee.get("name", ""),
        url=issue.get("url", ""),
    )


@linear_router.patch("/issues/{issue_id}/state", response_model=LinearIssueResponse)
async def move_issue(
    issue_id: str,
    body: IssueMoveRequest,
    request: Request,
) -> LinearIssueResponse:
    """Move an issue to a different state (kanban drag)."""
    client = await _get_linear_client(request)

    try:
        input_data: dict[str, Any] = {"stateId": body.state_id}
        if body.sort_order is not None:
            input_data["sortOrder"] = body.sort_order

        result = await client.update_issue(issue_id, input_data)
    finally:
        await client.close()

    issue = result.get("issue", {})
    state = issue.get("state", {}) or {}

    # Update cache
    repos = _get_repos(request)
    issue_repo = repos["linear_issue_repo"]
    if issue_repo:
        cache_update: dict[str, Any] = {
            "state_id": body.state_id,
            "state_name": state.get("name", ""),
            "state_type": state.get("type", ""),
        }
        if body.sort_order is not None:
            cache_update["sort_order"] = body.sort_order
        updated_cache = await issue_repo.update(issue_id, **cache_update)
        if updated_cache is None:
            logger.warning("linear.issue_cache_missing_on_move", issue_id=issue_id)

    # Return the full issue from cache to avoid dropping fields
    if issue_repo:
        full_row = await issue_repo.get(issue_id)
        if full_row and isinstance(full_row, dict):
            return _issue_row_to_response(full_row)

    # Fallback: sparse response from mutation result
    return LinearIssueResponse(
        id=issue.get("id", issue_id),
        identifier=issue.get("identifier", ""),
        title=issue.get("title", ""),
        state_id=state.get("id", ""),
        state_name=state.get("name", ""),
        state_type=state.get("type", ""),
        url=issue.get("url", ""),
    )


@linear_router.post("/sync/{project_id}")
async def trigger_sync(project_id: str, request: Request) -> dict[str, str]:
    """Trigger a full re-sync from Linear API for a project."""
    from neura.linear.sync import LinearSyncService

    repos = _get_repos(request)
    project_repo = repos["project_repo"]
    issue_repo = repos["linear_issue_repo"]
    state_repo = repos["linear_workflow_state_repo"]
    team_repo = repos["linear_team_repo"]

    if not project_repo or not issue_repo or not state_repo:
        raise HTTPException(503, "Database not available")

    project = await project_repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    client = await _get_linear_client(request)

    sync = LinearSyncService(
        issue_repo=issue_repo,
        state_repo=state_repo,
        team_repo=team_repo,
    )

    try:
        await sync.sync_project(
            project=project,
            client=client,
        )
    finally:
        await client.close()

    return {"status": "synced", "project_id": project_id}
