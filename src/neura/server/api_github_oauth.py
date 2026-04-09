"""GitHub OAuth integration API router.

Provides OAuth flow, admin config, and repository data endpoints for GitHub.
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

github_oauth_router = APIRouter(
    prefix="/api/github",
    tags=["github"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Public router for endpoints that must NOT require Bearer auth
# (e.g. OAuth callback — browser redirect from GitHub has no token).
github_oauth_public_router = APIRouter(
    prefix="/api/github",
    tags=["github"],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class GitHubOAuthStatusResponse(BaseModel):
    """OAuth connection status for the current user."""

    connected: bool
    github_user_id: str = ""
    github_login: str = ""


class GitHubOAuthAuthorizeResponse(BaseModel):
    """OAuth authorize URL."""

    authorize_url: str


class GitHubAdminConfigRequest(BaseModel):
    """Admin GitHub OAuth config request."""

    client_id: str
    client_secret: str = ""
    redirect_uri: str = ""
    scopes: str = ""


class GitHubAdminConfigResponse(BaseModel):
    """Admin GitHub OAuth config response (no secrets)."""

    client_id: str = ""
    redirect_uri: str = ""
    scopes: str = ""
    configured: bool = False


class GitHubRepoResponse(BaseModel):
    """A GitHub repository."""

    id: int
    full_name: str
    name: str = ""
    owner: str = ""
    private: bool = False
    default_branch: str = "main"
    description: str = ""
    url: str = ""


class GitHubContentResponse(BaseModel):
    """A file or directory entry from a GitHub repository."""

    name: str
    path: str
    type: str  # "file" or "dir"
    size: int = 0
    content: str = ""
    download_url: str = ""


# ---------------------------------------------------------------------------
# Helper: get repos from app context
# ---------------------------------------------------------------------------


def _get_github_repos(request: Request) -> dict[str, Any]:
    """Extract GitHub-related repos from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    return {
        "github_oauth_config_repo": getattr(ctx, "github_oauth_config_repo", None),
        "user_github_tokens_repo": getattr(ctx, "user_github_tokens_repo", None),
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


def _get_github_oauth_callback_uri(request: Request, config: dict[str, Any]) -> str:
    """Build the OAuth callback URI that GitHub redirects the browser to.

    Points to the **frontend** callback page at /settings/github/callback.

    Priority:
    1. Explicit redirect_uri from DB config (admin-set override)
    2. GITHUB_OAUTH_REDIRECT_URI env var
    3. Derived from the frontend origin
    """
    stored = config.get("redirect_uri", "")
    if stored:
        return stored

    from neura.config import get_settings

    env_uri = get_settings().GITHUB_OAUTH_REDIRECT_URI
    if env_uri:
        return env_uri

    frontend = _get_frontend_origin(request)
    if frontend:
        return f"{frontend}/settings/github/callback"

    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "localhost:7891")
    scheme = request.headers.get("x-forwarded-proto", "http")
    return f"{scheme}://{host}/settings/github/callback"


def _get_frontend_origin(request: Request) -> str:
    """Determine the frontend origin for OAuth redirects.

    Priority:
    1. Explicit return_to query param
    2. FRONTEND_URL from settings
    3. Origin/Referer header with allowlist validation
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


# ---------------------------------------------------------------------------
# OAuth endpoints
# ---------------------------------------------------------------------------


@github_oauth_router.get("/oauth/status", response_model=GitHubOAuthStatusResponse)
async def github_oauth_status(request: Request) -> GitHubOAuthStatusResponse:
    """Get the current user's GitHub OAuth connection status."""
    repos = _get_github_repos(request)
    token_repo = repos["user_github_tokens_repo"]
    if not token_repo:
        return GitHubOAuthStatusResponse(connected=False)

    user_id = _get_user_id(request)
    token_row = await token_repo.get_by_user(user_id)
    if not token_row:
        return GitHubOAuthStatusResponse(connected=False)

    return GitHubOAuthStatusResponse(
        connected=True,
        github_user_id=token_row.get("github_user_id", ""),
        github_login=token_row.get("github_login", ""),
    )


@github_oauth_router.get("/oauth/authorize", response_model=GitHubOAuthAuthorizeResponse)
async def github_oauth_authorize(request: Request) -> GitHubOAuthAuthorizeResponse:
    """Generate a GitHub OAuth authorize URL with CSRF state token."""
    repos = _get_github_repos(request)
    config_repo = repos["github_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "GitHub OAuth not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "GitHub OAuth is not configured. Ask an admin to set it up.")

    from neura.github.crypto import decrypt_token
    from neura.github.oauth import GitHubOAuth

    redirect_uri = _get_github_oauth_callback_uri(request, config)

    oauth = GitHubOAuth(
        client_id=config["client_id"],
        client_secret=decrypt_token(config["client_secret"]),
        redirect_uri=redirect_uri,
    )

    state = secrets.token_urlsafe(32)

    try:
        from redis.asyncio import Redis

        from neura.config import get_settings
        from neura.redis_keys import github_oauth_state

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
            await redis.setex(github_oauth_state(state), 600, state_payload)
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("github.oauth_state_redis_failed", exc_info=True)
        raise HTTPException(
            503, "Cannot initiate OAuth — Redis unavailable for state storage"
        ) from exc

    scopes = config.get("scopes", "")
    authorize_url = oauth.get_authorize_url(state, scopes=scopes)
    return GitHubOAuthAuthorizeResponse(authorize_url=authorize_url)


@github_oauth_public_router.get("/oauth/callback")
async def github_oauth_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
) -> Any:
    """Handle the OAuth callback from GitHub.

    GitHub redirects the browser here (the frontend callback page proxies to
    this endpoint). We validate the state, exchange the code for a token, then
    store the encrypted token under a short-lived confirmation code in Redis.
    The browser is redirected back to the frontend settings page.
    """
    from urllib.parse import urlencode

    from starlette.responses import RedirectResponse

    # --- 1. Validate CSRF state from Redis ---
    state_redirect_uri = ""
    state_user_id = ""
    return_to = ""
    try:
        from redis.asyncio import Redis

        from neura.config import get_settings
        from neura.redis_keys import github_oauth_state

        settings = get_settings()
        redis = Redis.from_url(settings.REDIS_URL)
        try:
            stored_data = await redis.getdel(github_oauth_state(state))
            if not stored_data:
                raise HTTPException(400, "Invalid or expired OAuth state")
            raw = stored_data.decode()
            try:
                payload = json.loads(raw)
                state_redirect_uri = payload.get("redirect_uri", "")
                state_user_id = payload.get("user_id", "")
                return_to = payload.get("return_to", "")
            except (json.JSONDecodeError, KeyError):
                pass  # Legacy: plain string state token without JSON metadata
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("github.oauth_state_redis_check_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate OAuth state — Redis unavailable") from exc

    repos = _get_github_repos(request)
    config_repo = repos["github_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "GitHub OAuth not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "GitHub OAuth is not configured")

    from neura.github.crypto import decrypt_token, encrypt_token
    from neura.github.oauth import GitHubOAuth

    redirect_uri = state_redirect_uri or _get_github_oauth_callback_uri(request, config)

    oauth = GitHubOAuth(
        client_id=config["client_id"],
        client_secret=decrypt_token(config["client_secret"]),
        redirect_uri=redirect_uri,
    )

    # --- 2. Exchange code for token ---
    try:
        token_data = await oauth.exchange_code(code)
    except Exception as exc:
        logger.error("github.token_exchange_failed", exc_info=True)
        if return_to:
            params = urlencode({"github": "error", "message": "Token exchange failed"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(400, "Token exchange failed") from exc

    access_token = token_data["access_token"]
    scopes = token_data.get("scope", "")

    # --- 3. Query /user for github_user_id and login ---
    github_user_id = ""
    github_login = ""
    try:
        import httpx

        async with httpx.AsyncClient() as client:
            resp = await client.get(
                "https://api.github.com/user",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                },
            )
            if resp.status_code == 200:
                user_data = resp.json()
                github_user_id = str(user_data.get("id", ""))
                github_login = user_data.get("login", "")
    except Exception:
        logger.warning("github.user_query_failed", exc_info=True)

    # --- 4. Store encrypted token under a one-time confirmation code ---
    from neura.redis_keys import github_oauth_confirm

    confirm_code = secrets.token_urlsafe(32)
    confirm_payload = json.dumps(
        {
            "state_user_id": state_user_id,
            "github_user_id": github_user_id,
            "github_login": github_login,
            "access_token": encrypt_token(access_token),
            "scopes": scopes,
        }
    )

    try:
        from redis.asyncio import Redis

        from neura.config import get_settings

        redis = Redis.from_url(get_settings().REDIS_URL)
        try:
            await redis.setex(github_oauth_confirm(confirm_code), 300, confirm_payload)
        finally:
            await redis.aclose()
    except Exception as exc:
        logger.error("github.oauth_confirm_redis_store_failed", exc_info=True)
        if return_to:
            params = urlencode({"github": "error", "message": "Failed to store confirmation"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(503, "Cannot store confirmation code") from exc

    # --- 5. Redirect browser back to frontend ---
    if return_to:
        params = urlencode({"github": "confirm", "oauth_code": confirm_code})
        return RedirectResponse(f"{return_to}/settings?{params}")

    return {"status": "pending_confirmation", "oauth_code": confirm_code}


@github_oauth_router.post("/oauth/confirm")
async def github_oauth_confirm(
    request: Request,
    body: dict[str, str],
) -> dict[str, str]:
    """Finalize OAuth by persisting tokens under the authenticated user."""
    oauth_code = body.get("oauth_code", "")
    if not oauth_code:
        raise HTTPException(400, "Missing oauth_code")

    from redis.asyncio import Redis

    from neura.config import get_settings
    from neura.redis_keys import github_oauth_confirm as github_confirm_key

    try:
        redis = Redis.from_url(get_settings().REDIS_URL)
        try:
            # Atomic get-and-delete to prevent TOCTOU race on confirmation code
            raw = await redis.getdel(github_confirm_key(oauth_code))
            if not raw:
                raise HTTPException(400, "Invalid or expired confirmation code")
        finally:
            await redis.aclose()
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("github.oauth_confirm_redis_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate confirmation code") from exc

    try:
        payload = json.loads(raw.decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error("github.oauth_confirm_payload_malformed", exc_info=True)
        raise HTTPException(400, "Corrupted confirmation data") from exc

    repos = _get_github_repos(request)
    token_repo = repos["user_github_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "GitHub OAuth not available")

    user_id = _get_user_id(request)

    # Validate that the confirming user is the same user who initiated the flow
    state_user_id = payload.get("state_user_id", "")
    if state_user_id and state_user_id != user_id:
        logger.warning(
            "github.oauth_confirm_user_mismatch",
            state_user_id=state_user_id,
            confirm_user_id=user_id,
        )
        raise HTTPException(403, "OAuth session was initiated by a different user")

    await token_repo.upsert(
        user_id=user_id,
        github_user_id=payload["github_user_id"],
        github_login=payload["github_login"],
        access_token=payload["access_token"],
        scopes=payload.get("scopes", ""),
    )

    logger.info(
        "github.oauth_connected",
        user_id=user_id,
        github_login=payload["github_login"],
    )

    return {
        "status": "connected",
        "github_login": payload["github_login"],
    }


@github_oauth_router.delete("/oauth/disconnect")
async def github_oauth_disconnect(request: Request) -> dict[str, str]:
    """Disconnect the current user's GitHub account."""
    repos = _get_github_repos(request)
    token_repo = repos["user_github_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "GitHub OAuth not available")

    user_id = _get_user_id(request)
    await token_repo.delete(user_id)

    logger.info("github.oauth_disconnected", user_id=user_id)
    return {"status": "disconnected"}


# ---------------------------------------------------------------------------
# Admin config endpoints
# ---------------------------------------------------------------------------


@github_oauth_router.get("/admin/config", response_model=GitHubAdminConfigResponse)
async def get_github_admin_config(request: Request) -> GitHubAdminConfigResponse:
    """Get the current GitHub OAuth admin config (no secrets)."""
    _require_admin(request)
    repos = _get_github_repos(request)
    config_repo = repos["github_oauth_config_repo"]
    if not config_repo:
        return GitHubAdminConfigResponse(configured=False)

    config = await config_repo.get()
    if not config:
        return GitHubAdminConfigResponse(configured=False)

    return GitHubAdminConfigResponse(
        client_id=config.get("client_id", ""),
        redirect_uri=config.get("redirect_uri", ""),
        scopes=config.get("scopes", ""),
        configured=True,
    )


@github_oauth_router.put("/admin/config", response_model=GitHubAdminConfigResponse)
async def save_github_admin_config(
    body: GitHubAdminConfigRequest,
    request: Request,
) -> GitHubAdminConfigResponse:
    """Save GitHub OAuth admin config (admin only)."""
    _require_admin(request)
    repos = _get_github_repos(request)
    config_repo = repos["github_oauth_config_repo"]
    if not config_repo:
        raise HTTPException(503, "GitHub OAuth not available")

    from neura.github.crypto import encrypt_token

    existing = await config_repo.get()
    upsert_kwargs: dict[str, str] = {
        "client_id": body.client_id,
        "redirect_uri": body.redirect_uri,
        "scopes": body.scopes or "repo,read:user,user:email",
    }
    if body.client_secret:
        upsert_kwargs["client_secret"] = encrypt_token(body.client_secret)
    elif existing:
        upsert_kwargs["client_secret"] = existing.get("client_secret", "")
    else:
        raise HTTPException(400, "client_secret is required for initial setup")

    await config_repo.upsert(**upsert_kwargs)

    logger.info("github.admin_config_saved")
    return GitHubAdminConfigResponse(
        client_id=body.client_id,
        redirect_uri=body.redirect_uri,
        scopes=upsert_kwargs["scopes"],
        configured=True,
    )


# ---------------------------------------------------------------------------
# Data endpoints (using user's OAuth token)
# ---------------------------------------------------------------------------


async def _get_user_github_token(request: Request) -> str:
    """Get the decrypted GitHub access token for the current user."""
    repos = _get_github_repos(request)
    token_repo = repos["user_github_tokens_repo"]
    if not token_repo:
        raise HTTPException(503, "GitHub OAuth not available")

    user_id = _get_user_id(request)
    token_row = await token_repo.get_by_user(user_id)
    if not token_row:
        raise HTTPException(401, "GitHub account not connected")

    from neura.github.crypto import decrypt_token

    return decrypt_token(token_row["access_token"])


_VALID_SORT_VALUES = {"created", "updated", "pushed", "full_name"}


@github_oauth_router.get("/repos")
async def list_repos(
    request: Request,
    per_page: int = Query(default=100, le=100),
    page: int = Query(default=1, ge=1),
    sort: str = Query(default="updated"),
) -> list[GitHubRepoResponse]:
    """List the authenticated user's accessible repositories."""
    if sort not in _VALID_SORT_VALUES:
        valid = ", ".join(_VALID_SORT_VALUES)
        raise HTTPException(400, f"Invalid sort value. Must be one of: {valid}")

    access_token = await _get_user_github_token(request)

    from neura.github.client import GitHubClient

    async with GitHubClient(token=access_token) as client:
        repos_data = await client.list_user_repos(per_page=per_page, page=page, sort=sort)

    return [
        GitHubRepoResponse(
            id=repo["id"],
            full_name=repo["full_name"],
            name=repo.get("name", ""),
            owner=repo.get("owner", {}).get("login", ""),
            private=repo.get("private", False),
            default_branch=repo.get("default_branch", "main"),
            description=repo.get("description") or "",
            url=repo.get("html_url", ""),
        )
        for repo in repos_data
    ]


@github_oauth_router.get("/repos/{owner}/{repo}/contents")
async def get_repo_root_contents(
    request: Request,
    owner: str,
    repo: str,
    ref: str = Query(default="", description="Branch, tag, or SHA"),
) -> list[GitHubContentResponse]:
    """Get the root directory listing of a repository."""
    return await _get_contents(request, owner, repo, "", ref)


@github_oauth_router.get("/repos/{owner}/{repo}/contents/{path:path}")
async def get_repo_contents(
    request: Request,
    owner: str,
    repo: str,
    path: str,
    ref: str = Query(default="", description="Branch, tag, or SHA"),
) -> list[GitHubContentResponse] | GitHubContentResponse:
    """Get file or directory contents from a repository."""
    return await _get_contents(request, owner, repo, path, ref)


async def _get_contents(
    request: Request,
    owner: str,
    repo: str,
    path: str,
    ref: str,
) -> list[GitHubContentResponse] | GitHubContentResponse:
    """Shared implementation for contents endpoints."""
    import base64

    access_token = await _get_user_github_token(request)

    from neura.github.client import GitHubClient

    async with GitHubClient(token=access_token) as client:
        data = await client.get_repo_contents(owner, repo, path=path, ref=ref)

    # Directory listing
    if isinstance(data, list):
        return [
            GitHubContentResponse(
                name=entry.get("name", ""),
                path=entry.get("path", ""),
                type=entry.get("type", ""),
                size=entry.get("size", 0),
                download_url=entry.get("download_url") or "",
            )
            for entry in data
        ]

    # Single file
    content = ""
    if data.get("content") and data.get("encoding") == "base64":
        try:
            content = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        except Exception:
            content = data["content"]

    return GitHubContentResponse(
        name=data.get("name", ""),
        path=data.get("path", ""),
        type=data.get("type", ""),
        size=data.get("size", 0),
        content=content,
        download_url=data.get("download_url") or "",
    )
