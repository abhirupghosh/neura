"""GitHub App integration API router.

Provides the manifest registration flow (admin), installation initiation
and management (user), and data-access endpoints (repos, contents) using
GitHub App installation tokens.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

github_app_router = APIRouter(
    prefix="/api/github-app",
    tags=["github-app"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Public router for endpoints that must NOT require Bearer auth
# (e.g. manifest/install callbacks — browser redirects from GitHub have no token).
github_app_public_router = APIRouter(
    prefix="/api/github-app",
    tags=["github-app"],
)


_GITHUB_API_BASE = "https://api.github.com"
_HTTP_TIMEOUT = 30.0
_STATE_TTL_SECONDS = 600  # 10 minutes


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


class GitHubAppManifestRequest(BaseModel):
    """Public-facing GitHub App identity for the manifest flow."""

    name: str
    url: str
    redirect_url: str
    hook_url: str = ""


class GitHubAppManifestResponse(BaseModel):
    """The manifest payload + CSRF state for the GitHub App registration form."""

    manifest: dict[str, Any]
    state: str


class GitHubAppConfigResponse(BaseModel):
    """Admin GitHub App config (no secrets ever)."""

    configured: bool = False
    app_id: str = ""
    app_name: str = ""
    app_slug: str = ""
    client_id: str = ""


class GitHubAppInstallURLResponse(BaseModel):
    """The URL the frontend redirects the user to in order to install the App."""

    install_url: str


class GitHubAppInstallationResponse(BaseModel):
    """A GitHub App installation linked to a user."""

    id: str
    user_id: str
    installation_id: int
    account_login: str
    account_type: str
    account_id: int
    repository_selection: str = ""
    is_primary: bool = False
    suspended_at: str | None = None
    created_at: str | None = None


class GitHubRepoResponse(BaseModel):
    """A GitHub repository accessible via an App installation."""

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
# Helpers
# ---------------------------------------------------------------------------


def _get_github_app_repos(request: Request) -> dict[str, Any]:
    """Extract GitHub App-related repos from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    if not ctx:
        raise HTTPException(503, "Application context not available")
    return {
        "github_app_config_repo": getattr(ctx, "github_app_config_repo", None),
        "github_app_installations_repo": getattr(ctx, "github_app_installations_repo", None),
        "user_github_installations_repo": getattr(ctx, "user_github_installations_repo", None),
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


def _get_frontend_origin(request: Request) -> str:
    """Determine the frontend origin for post-callback redirects.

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


def _derive_github_webhook_url(redirect_url: str, hook_url: str = "") -> str:
    """Return the public GitHub webhook URL for the manifest payload."""
    origin = _derive_github_app_callback_origin(redirect_url)
    explicit = hook_url.strip()
    if explicit:
        return explicit
    return f"{origin}/webhook/github" if origin else ""


def _derive_github_setup_url(redirect_url: str) -> str:
    """Return the public GitHub App setup URL for post-install redirects."""
    origin = _derive_github_app_callback_origin(redirect_url)
    return f"{origin}/api/github-app/install/callback" if origin else ""


def _derive_github_app_callback_origin(redirect_url: str) -> str:
    """Return the public origin used by GitHub App callbacks."""
    from urllib.parse import urlparse

    parsed = urlparse(redirect_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


async def _redis_setex(key: str, payload: str) -> None:
    """Store *payload* under *key* with the standard 10-minute state TTL."""
    from redis.asyncio import Redis

    from neura.config import get_settings

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        await redis.setex(key, _STATE_TTL_SECONDS, payload)
    finally:
        await redis.aclose()


async def _redis_getdel(key: str) -> str | None:
    """Atomically fetch and delete *key*. Returns decoded UTF-8 string or None."""
    from redis.asyncio import Redis

    from neura.config import get_settings

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        raw = await redis.getdel(key)
    finally:
        await redis.aclose()
    if raw is None:
        return None
    if isinstance(raw, bytes):
        return raw.decode()
    return str(raw)


# ---------------------------------------------------------------------------
# Admin endpoints — register the App via the manifest flow
# ---------------------------------------------------------------------------


@github_app_router.post("/admin/manifest", response_model=GitHubAppManifestResponse)
async def create_app_manifest(
    body: GitHubAppManifestRequest,
    request: Request,
) -> GitHubAppManifestResponse:
    """Build a GitHub App manifest payload + CSRF state for the registration UI.

    The frontend POSTs the returned manifest to
    ``https://github.com/settings/apps/new?state=<state>`` as a form. GitHub
    then redirects back to ``redirect_url`` (which must point to our
    ``/api/github-app/manifest/callback`` endpoint) with a one-time ``code``.
    """
    _require_admin(request)

    state = secrets.token_urlsafe(32)
    hook_url = _derive_github_webhook_url(body.redirect_url, body.hook_url)
    setup_url = _derive_github_setup_url(body.redirect_url)

    manifest: dict[str, Any] = {
        "name": body.name,
        "url": body.url,
        "redirect_url": body.redirect_url,
        "setup_url": setup_url,
        "setup_on_update": True,
        "hook_attributes": {
            "url": hook_url,
            "active": True,
        },
        "default_permissions": {
            "contents": "write",
            "pull_requests": "write",
            "issues": "write",
            "metadata": "read",
            "statuses": "read",
        },
        "default_events": [
            "pull_request",
            "pull_request_review",
            "pull_request_review_comment",
            "issue_comment",
            "issues",
            "sub_issues",
            "check_suite",
        ],
        "public": True,
    }

    state_payload = json.dumps(
        {
            "user_id": _get_user_id(request),
            "return_to": _get_frontend_origin(request),
        }
    )

    try:
        from neura.redis_keys import github_app_manifest_state

        await _redis_setex(github_app_manifest_state(state), state_payload)
    except Exception as exc:
        logger.warning("github_app.manifest_state_redis_failed", exc_info=True)
        raise HTTPException(
            503, "Cannot initiate manifest flow — Redis unavailable for state storage"
        ) from exc

    return GitHubAppManifestResponse(manifest=manifest, state=state)


@github_app_public_router.get("/manifest/callback")
async def github_app_manifest_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
) -> Any:
    """Exchange the manifest *code* for App credentials and persist them.

    GitHub redirects the browser here after the admin submits the manifest.
    Response from ``/app-manifests/{code}/conversions`` includes ``id``,
    ``slug``, ``name``, ``client_id``, ``client_secret``, ``pem``,
    ``webhook_secret``. Secrets are Fernet-encrypted before persistence.
    """
    from urllib.parse import urlencode

    from starlette.responses import RedirectResponse

    # --- 1. Validate CSRF state ---
    return_to = ""
    try:
        from neura.redis_keys import github_app_manifest_state

        raw = await _redis_getdel(github_app_manifest_state(state))
        if not raw:
            raise HTTPException(400, "Invalid or expired manifest state")
        try:
            payload = json.loads(raw)
            return_to = payload.get("return_to", "")
        except (json.JSONDecodeError, KeyError):
            pass  # Older payload format — proceed without return_to
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("github_app.manifest_state_check_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate manifest state — Redis unavailable") from exc

    # Confirm we can persist BEFORE consuming the one-time manifest code.
    # GitHub's manifest code is single-use; if we exchanged first and then
    # found config_repo unavailable, the freshly-issued credentials would be
    # lost and the admin would have to delete the half-created App on GitHub.
    repos = _get_github_app_repos(request)
    config_repo = repos["github_app_config_repo"]
    if not config_repo:
        if return_to:
            params = urlencode(
                {
                    "github_app": "error",
                    "message": "GitHub App config storage is unavailable",
                }
            )
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(503, "GitHub App not available")

    # --- 2. Exchange code for App credentials ---
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.post(
                f"{_GITHUB_API_BASE}/app-manifests/{code}/conversions",
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
    except Exception as exc:
        logger.error("github_app.manifest_conversion_request_failed", exc_info=True)
        if return_to:
            params = urlencode({"github_app": "error", "message": "Manifest exchange failed"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(502, "Manifest exchange failed") from exc

    if response.status_code >= 400:
        logger.error(
            "github_app.manifest_conversion_failed",
            status=response.status_code,
            body=response.text[:500],
        )
        if return_to:
            params = urlencode({"github_app": "error", "message": "Manifest exchange failed"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(502, f"Manifest exchange failed: {response.text}")

    data = response.json()

    from neura.github.crypto import encrypt_token

    try:
        await config_repo.upsert(
            app_id=str(data.get("id", "")),
            app_name=data.get("name", ""),
            app_slug=data.get("slug", ""),
            client_id=data.get("client_id", ""),
            client_secret_enc=encrypt_token(data.get("client_secret", "")),
            private_key_enc=encrypt_token(data.get("pem", "")),
            webhook_secret_enc=encrypt_token(data.get("webhook_secret", "")),
        )
    except Exception as exc:
        logger.error("github_app.config_upsert_failed", exc_info=True)
        if return_to:
            params = urlencode({"github_app": "error", "message": "Failed to store App config"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(503, "Failed to store App config") from exc

    logger.info(
        "github_app.registered",
        app_id=data.get("id"),
        app_slug=data.get("slug"),
    )

    if return_to:
        params = urlencode({"github_app": "registered"})
        return RedirectResponse(f"{return_to}/settings?{params}")

    return {"status": "registered", "app_id": data.get("id"), "app_slug": data.get("slug")}


@github_app_router.get("/admin/config", response_model=GitHubAppConfigResponse)
async def get_github_app_admin_config(request: Request) -> GitHubAppConfigResponse:
    """Return the registered GitHub App's public-facing identity (no secrets)."""
    _require_admin(request)
    repos = _get_github_app_repos(request)
    config_repo = repos["github_app_config_repo"]
    if not config_repo:
        return GitHubAppConfigResponse(configured=False)

    config = await config_repo.get()
    if not config:
        return GitHubAppConfigResponse(configured=False)

    return GitHubAppConfigResponse(
        configured=True,
        app_id=config.get("app_id", ""),
        app_name=config.get("app_name", ""),
        app_slug=config.get("app_slug", ""),
        client_id=config.get("client_id", ""),
    )


# ---------------------------------------------------------------------------
# User endpoints — install + manage installations
# ---------------------------------------------------------------------------


@github_app_router.get("/install", response_model=GitHubAppInstallURLResponse)
async def github_app_install(request: Request) -> GitHubAppInstallURLResponse:
    """Generate the GitHub App install URL with a CSRF state token."""
    repos = _get_github_app_repos(request)
    config_repo = repos["github_app_config_repo"]
    if not config_repo:
        raise HTTPException(503, "GitHub App not available")

    config = await config_repo.get()
    if not config:
        raise HTTPException(400, "GitHub App is not configured. Ask an admin to register it.")

    slug = config.get("app_slug", "")
    if not slug:
        raise HTTPException(503, "GitHub App config is missing the slug")

    state = secrets.token_urlsafe(32)
    state_payload = json.dumps(
        {
            "user_id": _get_user_id(request),
            "return_to": _get_frontend_origin(request),
        }
    )

    try:
        from neura.redis_keys import github_app_install_state

        await _redis_setex(github_app_install_state(state), state_payload)
    except Exception as exc:
        logger.warning("github_app.install_state_redis_failed", exc_info=True)
        raise HTTPException(
            503, "Cannot initiate install — Redis unavailable for state storage"
        ) from exc

    install_url = f"https://github.com/apps/{slug}/installations/new?state={state}"
    return GitHubAppInstallURLResponse(install_url=install_url)


@github_app_public_router.get("/install/callback")
async def github_app_install_callback(
    request: Request,
    installation_id: int = Query(...),
    state: str = Query(...),
    setup_action: str = Query(default=""),
) -> Any:
    """Persist a fresh installation and link it to the initiating user."""
    from urllib.parse import urlencode

    from starlette.responses import RedirectResponse

    # --- 1. Validate CSRF state, recover user_id ---
    user_id = ""
    return_to = ""
    try:
        from neura.redis_keys import github_app_install_state

        raw = await _redis_getdel(github_app_install_state(state))
        if not raw:
            raise HTTPException(400, "Invalid or expired install state")
        try:
            payload = json.loads(raw)
            user_id = payload.get("user_id", "")
            return_to = payload.get("return_to", "")
        except (json.JSONDecodeError, KeyError) as exc:
            logger.error("github_app.install_state_payload_malformed", exc_info=True)
            raise HTTPException(400, "Corrupted install state") from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("github_app.install_state_check_failed", exc_info=True)
        raise HTTPException(503, "Cannot validate install state — Redis unavailable") from exc

    if not user_id:
        raise HTTPException(400, "Install state is missing the user_id")

    repos = _get_github_app_repos(request)
    installations_repo = repos["github_app_installations_repo"]
    user_links_repo = repos["user_github_installations_repo"]
    if not installations_repo or not user_links_repo:
        raise HTTPException(503, "GitHub App not available")

    # --- 2. Fetch installation details from GitHub ---
    try:
        from neura.github.app_auth import load_app_credentials, mint_app_jwt

        app_id, private_key = await load_app_credentials()
        app_jwt = mint_app_jwt(app_id=app_id, private_key=private_key)
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.get(
                f"{_GITHUB_API_BASE}/app/installations/{installation_id}",
                headers={
                    "Authorization": f"Bearer {app_jwt}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
    except Exception as exc:
        logger.error("github_app.installation_fetch_failed", exc_info=True)
        if return_to:
            params = urlencode({"github_app": "error", "message": "Failed to fetch installation"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(502, "Failed to fetch installation from GitHub") from exc

    if response.status_code >= 400:
        logger.error(
            "github_app.installation_fetch_status",
            status=response.status_code,
            body=response.text[:500],
        )
        if return_to:
            params = urlencode({"github_app": "error", "message": "Failed to fetch installation"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(502, f"Failed to fetch installation: {response.text}")

    install_data = response.json()
    account = install_data.get("account") or {}

    # --- 2b. Defense against installation_id substitution attacks ---
    # The state binds user_id but not installation_id (we don't know it
    # until GitHub redirects here). A malicious user with a valid state
    # could call this callback with someone else's installation_id and
    # link the victim's installation to their own Neura account.
    # Mitigation: require the installation to have been created within
    # the install state's lifetime — a legitimate redirect from GitHub
    # always arrives within seconds of the user accepting the install.
    from datetime import UTC, datetime, timedelta

    created_at_str = install_data.get("created_at") or ""
    if created_at_str:
        try:
            created = datetime.fromisoformat(created_at_str.replace("Z", "+00:00"))
            age = datetime.now(UTC) - created
            if age > timedelta(minutes=15):
                logger.warning(
                    "github_app.install_callback_stale_installation",
                    installation_id=installation_id,
                    user_id=user_id,
                    age_seconds=int(age.total_seconds()),
                )
                if return_to:
                    params = urlencode(
                        {
                            "github_app": "error",
                            "message": "Installation predates this install request",
                        }
                    )
                    return RedirectResponse(f"{return_to}/settings?{params}")
                raise HTTPException(403, "Installation predates this install request")
        except (ValueError, TypeError):
            logger.warning(
                "github_app.install_callback_unparseable_created_at",
                created_at=created_at_str,
            )

    # --- 3. Upsert installation row ---
    try:
        await installations_repo.upsert(
            installation_id=installation_id,
            account_login=account.get("login", ""),
            account_type=account.get("type", ""),
            account_id=int(account.get("id") or 0),
            repository_selection=install_data.get("repository_selection", ""),
            permissions=install_data.get("permissions") or {},
            suspended_at=None,
        )
    except Exception as exc:
        logger.error("github_app.installation_upsert_failed", exc_info=True)
        if return_to:
            params = urlencode({"github_app": "error", "message": "Failed to store installation"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(503, "Failed to store installation") from exc

    # --- 4. Link installation to the user. Preserve primary on re-install:
    # if this installation_id is already linked, keep its existing is_primary.
    # Otherwise mark primary only when the user has no other links yet.
    try:
        existing_links = await user_links_repo.list_by_user(user_id)
    except Exception:
        logger.warning("github_app.list_existing_links_failed", exc_info=True)
        existing_links = []

    matching_link = next(
        (row for row in existing_links if int(row.get("installation_id") or 0) == installation_id),
        None,
    )
    if matching_link is not None:
        is_primary = bool(matching_link.get("is_primary"))
    else:
        is_primary = not existing_links

    try:
        await user_links_repo.link(
            user_id=user_id,
            installation_id=installation_id,
            is_primary=is_primary,
        )
    except Exception as exc:
        logger.error("github_app.user_link_failed", exc_info=True)
        if return_to:
            params = urlencode({"github_app": "error", "message": "Failed to link installation"})
            return RedirectResponse(f"{return_to}/settings?{params}")
        raise HTTPException(503, "Failed to link installation to user") from exc

    logger.info(
        "github_app.installed",
        user_id=user_id,
        installation_id=installation_id,
        account_login=account.get("login"),
        setup_action=setup_action,
        is_primary=is_primary,
    )

    if return_to:
        redirect_params: dict[str, str] = {"github_app": "installed"}
        login = account.get("login", "") or ""
        if login:
            redirect_params["account_login"] = login
        params = urlencode(redirect_params)
        return RedirectResponse(f"{return_to}/settings?{params}")

    return {"status": "installed", "installation_id": installation_id}


@github_app_router.get("/installations", response_model=list[GitHubAppInstallationResponse])
async def list_user_installations(request: Request) -> list[GitHubAppInstallationResponse]:
    """List the installations linked to the current user."""
    repos = _get_github_app_repos(request)
    user_links_repo = repos["user_github_installations_repo"]
    if not user_links_repo:
        raise HTTPException(503, "GitHub App not available")

    user_id = _get_user_id(request)
    rows = await user_links_repo.list_by_user(user_id)

    def _ts(value: Any) -> str | None:
        if value is None:
            return None
        return value.isoformat() if hasattr(value, "isoformat") else str(value)

    return [
        GitHubAppInstallationResponse(
            id=str(row.get("id") or ""),
            user_id=str(row.get("user_id") or ""),
            installation_id=int(row.get("installation_id") or 0),
            account_login=row.get("account_login", "") or "",
            account_type=row.get("account_type", "") or "",
            account_id=int(row.get("account_id") or 0),
            repository_selection=row.get("repository_selection", "") or "",
            is_primary=bool(row.get("is_primary")),
            suspended_at=_ts(row.get("suspended_at")),
            created_at=_ts(row.get("created_at")),
        )
        for row in rows
    ]


@github_app_router.post("/installations/{installation_id}/primary")
async def set_primary_installation(
    request: Request,
    installation_id: int,
) -> dict[str, str]:
    """Promote an installation to primary for the current user."""
    repos = _get_github_app_repos(request)
    user_links_repo = repos["user_github_installations_repo"]
    if not user_links_repo:
        raise HTTPException(503, "GitHub App not available")

    user_id = _get_user_id(request)
    promoted = await user_links_repo.set_primary(user_id=user_id, installation_id=installation_id)
    if not promoted:
        raise HTTPException(403, "Installation is not linked to the current user")
    logger.info(
        "github_app.primary_set",
        user_id=user_id,
        installation_id=installation_id,
    )
    return {"status": "ok"}


@github_app_router.delete("/installations/{installation_id}")
async def unlink_installation(
    request: Request,
    installation_id: int,
) -> dict[str, str]:
    """Remove the link between the current user and an installation.

    Note: this does NOT uninstall the App on GitHub. The user must do that
    through the GitHub installation settings page.
    """
    repos = _get_github_app_repos(request)
    user_links_repo = repos["user_github_installations_repo"]
    if not user_links_repo:
        raise HTTPException(503, "GitHub App not available")

    user_id = _get_user_id(request)
    await user_links_repo.unlink(user_id=user_id, installation_id=installation_id)
    logger.info(
        "github_app.unlinked",
        user_id=user_id,
        installation_id=installation_id,
    )
    return {"status": "unlinked"}


# ---------------------------------------------------------------------------
# Data endpoints — repos + contents using installation tokens
# ---------------------------------------------------------------------------


async def _resolve_installation_id(
    request: Request,
    user_links_repo: Any,
    user_id: str,
    installation_id: int | None,
) -> int:
    """Resolve the installation ID to use for a user-scoped data request.

    - If *installation_id* is provided, verify the user owns the link (403 otherwise).
    - Otherwise prefer the primary installation; if none is flagged primary,
      fall back to the user's first link (list_by_user is sorted is_primary
      DESC, created_at).
    - 400 only when the user has no linked installations at all.
    """
    existing_links = await user_links_repo.list_by_user(user_id)

    if installation_id is not None:
        for row in existing_links:
            if int(row.get("installation_id") or 0) == installation_id:
                return installation_id
        raise HTTPException(403, "Installation is not linked to the current user")

    if not existing_links:
        raise HTTPException(400, "No GitHub installation linked. Install the App first.")

    for row in existing_links:
        if row.get("is_primary"):
            return int(row.get("installation_id") or 0)

    return int(existing_links[0].get("installation_id") or 0)


@github_app_router.get("/repos", response_model=list[GitHubRepoResponse])
async def list_installation_repos(
    request: Request,
    installation_id: int | None = Query(default=None),
    per_page: int = Query(default=100, ge=1, le=100),
    page: int = Query(default=1, ge=1),
) -> list[GitHubRepoResponse]:
    """List repositories accessible via a user's GitHub App installation."""
    repos = _get_github_app_repos(request)
    user_links_repo = repos["user_github_installations_repo"]
    if not user_links_repo:
        raise HTTPException(503, "GitHub App not available")

    user_id = _get_user_id(request)
    resolved_id = await _resolve_installation_id(request, user_links_repo, user_id, installation_id)

    from neura.github.app_auth import get_installation_token

    token = await get_installation_token(resolved_id)

    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.get(
                f"{_GITHUB_API_BASE}/installation/repositories",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                params={"per_page": per_page, "page": page},
            )
    except Exception as exc:
        logger.error("github_app.list_repos_request_failed", exc_info=True)
        raise HTTPException(502, "Failed to query GitHub installation repos") from exc

    if response.status_code >= 400:
        logger.error(
            "github_app.list_repos_status",
            status=response.status_code,
            body=response.text[:500],
        )
        raise HTTPException(response.status_code, f"GitHub error: {response.text}")

    body = response.json()
    repos_data = body.get("repositories", []) if isinstance(body, dict) else []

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


@github_app_router.get("/repos/{owner}/{repo}/contents")
async def get_repo_root_contents(
    request: Request,
    owner: str,
    repo: str,
    ref: str = Query(default="", description="Branch, tag, or SHA"),
    installation_id: int | None = Query(default=None),
) -> list[GitHubContentResponse] | GitHubContentResponse:
    """Get the root directory listing of a repository via an App installation."""
    return await _get_contents_via_app(request, owner, repo, "", ref, installation_id)


@github_app_router.get("/repos/{owner}/{repo}/contents/{path:path}")
async def get_repo_contents(
    request: Request,
    owner: str,
    repo: str,
    path: str,
    ref: str = Query(default="", description="Branch, tag, or SHA"),
    installation_id: int | None = Query(default=None),
) -> list[GitHubContentResponse] | GitHubContentResponse:
    """Get file or directory contents from a repository via an App installation."""
    return await _get_contents_via_app(request, owner, repo, path, ref, installation_id)


async def _get_contents_via_app(
    request: Request,
    owner: str,
    repo: str,
    path: str,
    ref: str,
    installation_id: int | None,
) -> list[GitHubContentResponse] | GitHubContentResponse:
    """Shared implementation for repo content fetches using an installation token."""
    import base64

    repos = _get_github_app_repos(request)
    user_links_repo = repos["user_github_installations_repo"]
    if not user_links_repo:
        raise HTTPException(503, "GitHub App not available")

    user_id = _get_user_id(request)
    resolved_id = await _resolve_installation_id(request, user_links_repo, user_id, installation_id)

    from neura.github.client import GitHubClient

    async with GitHubClient.from_installation(resolved_id) as client:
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
