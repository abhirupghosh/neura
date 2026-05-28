"""GitHub App authentication: JWT minting and installation token caching."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
import structlog

from neura.config import get_settings
from neura.errors import CredentialDecryptionError
from neura.github.client import GitHubAPIError
from neura.redis_keys import github_app_install_token

logger = structlog.get_logger(__name__)

_GITHUB_API_BASE = "https://api.github.com"
_JWT_SKEW_SECONDS = 60
_JWT_TTL_SECONDS = 9 * 60
# GitHub installation tokens live 60 min; cache for 45 so presence implies
# at-least-15-min remaining freshness — drops the per-read TTL probe.
_INSTALL_TOKEN_CACHE_TTL_SECONDS = 45 * 60
_HTTP_TIMEOUT = 30.0


_config_repo_getter: Callable[[], Any] | None = None
_installations_repo_getter: Callable[[], Any] | None = None


def set_config_repo_getter(getter: Callable[[], Any] | None) -> None:
    """Register a callable that returns the github_app_config_repo (or None).

    Called from bootstrap so DB-stored credentials (set via the manifest flow)
    take precedence over the env-var fallback in ``settings``.
    """
    global _config_repo_getter
    _config_repo_getter = getter


def set_installations_repo_getter(getter: Callable[[], Any] | None) -> None:
    """Register a callable that returns the github_app_installations_repo.

    Used by ``resolve_github_client_for_repo`` to find an installation that
    has access to a given account/owner without plumbing the repo through
    every dispatch site.
    """
    global _installations_repo_getter
    _installations_repo_getter = getter


async def resolve_github_client_for_repo(account_login: str) -> Any | None:
    """Build a GitHubClient backed by an installation that owns ``account_login``.

    Returns ``None`` when no installation exists for the account, the App
    isn't configured, or the installations repo isn't wired (e.g. tests).
    Used by webhook-driven flows that only know the repo's owner login.
    """
    if not account_login or _installations_repo_getter is None:
        return None
    repo = _installations_repo_getter()
    if repo is None:
        return None
    try:
        row = await repo.find_by_account_login(account_login)
    except Exception:
        logger.warning(
            "github_app.installation_lookup_failed",
            account_login=account_login,
            exc_info=True,
        )
        return None
    if not row:
        return None
    from neura.github.client import GitHubClient

    return GitHubClient.from_installation(int(row["installation_id"]))


async def load_app_credentials() -> tuple[str, str]:
    """Resolve (app_id, private_key) from the DB-stored config, falling back to env."""
    if _config_repo_getter is not None:
        repo = _config_repo_getter()
        if repo is not None:
            try:
                config = await repo.get()
            except Exception:
                logger.warning("github_app.config_lookup_failed", exc_info=True)
                config = None
            if config and config.get("app_id") and config.get("private_key"):
                from neura.github.crypto import decrypt_token

                try:
                    private_key = decrypt_token(config["private_key"])
                except Exception as exc:
                    raise CredentialDecryptionError(
                        "Stored GitHub App private key could not be decrypted"
                    ) from exc
                return config["app_id"], private_key

    settings = get_settings()
    if not settings.GITHUB_APP_ID:
        raise CredentialDecryptionError("GITHUB_APP_ID is not configured")
    if not settings.GITHUB_APP_PRIVATE_KEY:
        raise CredentialDecryptionError("GITHUB_APP_PRIVATE_KEY is not configured")
    return settings.GITHUB_APP_ID, settings.GITHUB_APP_PRIVATE_KEY


def mint_app_jwt(*, app_id: str, private_key: str) -> str:
    """Mint a short-lived RS256 JWT for the given GitHub App credentials."""
    now = int(time.time())
    payload = {
        "iat": now - _JWT_SKEW_SECONDS,
        "exp": now + _JWT_TTL_SECONDS,
        "iss": app_id,
    }
    return jwt.encode(payload, private_key, algorithm="RS256")


async def _request_installation_token(installation_id: int) -> dict[str, Any]:
    app_id, private_key = await load_app_credentials()
    app_jwt = mint_app_jwt(app_id=app_id, private_key=private_key)
    url = f"{_GITHUB_API_BASE}/app/installations/{installation_id}/access_tokens"
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        response = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {app_jwt}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    if response.status_code >= 400:
        raise GitHubAPIError(
            response.status_code,
            f"installation token request failed: {response.text}",
        )
    return response.json()


async def get_installation_token(installation_id: int) -> str:
    """Return a cached or freshly-minted installation access token."""
    from redis.asyncio import Redis

    settings = get_settings()
    cache_key = github_app_install_token(installation_id)

    redis = Redis.from_url(settings.REDIS_URL)
    try:
        cached = await redis.get(cache_key)
        if cached:
            return cached.decode() if isinstance(cached, bytes) else cached

        data = await _request_installation_token(installation_id)
        token = data["token"]
        await redis.setex(cache_key, _INSTALL_TOKEN_CACHE_TTL_SECONDS, token)
        logger.info(
            "github_app.install_token_minted",
            installation_id=installation_id,
            expires_at=data.get("expires_at"),
        )
        return token
    finally:
        await redis.aclose()


async def list_app_installations() -> list[dict[str, Any]]:
    """List all installations for the configured GitHub App."""
    app_id, private_key = await load_app_credentials()
    app_jwt = mint_app_jwt(app_id=app_id, private_key=private_key)
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        response = await client.get(
            f"{_GITHUB_API_BASE}/app/installations",
            headers={
                "Authorization": f"Bearer {app_jwt}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    if response.status_code >= 400:
        raise GitHubAPIError(
            response.status_code,
            f"list installations failed: {response.text}",
        )
    return response.json()


async def list_installation_repositories(installation_id: int) -> list[dict[str, Any]]:
    """List every repository accessible to a single installation.

    Authenticates with the installation's short-lived access token (cached
    in Redis by :func:`get_installation_token`) and walks
    ``GET /installation/repositories`` via ``Link: rel="next"`` so the
    full per-installation repo set is returned even on installations
    with hundreds of repos.

    Returns the raw GitHub repo dicts (``full_name``, ``html_url``,
    ``description``, plus the rest of the GitHub repository schema) —
    callers project out the fields they need.
    """
    token = await get_installation_token(installation_id)
    repos: list[dict[str, Any]] = []
    url: str | None = f"{_GITHUB_API_BASE}/installation/repositories"
    params: dict[str, Any] | None = {"per_page": 100}
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        while url:
            response = await client.get(
                url,
                params=params,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            if response.status_code >= 400:
                raise GitHubAPIError(
                    response.status_code,
                    f"list installation repositories failed: {response.text}",
                )
            payload = response.json()
            page_repos = payload.get("repositories", []) if isinstance(payload, dict) else []
            if isinstance(page_repos, list):
                repos.extend(r for r in page_repos if isinstance(r, dict))
            # Follow Link: rel="next" verbatim; reset params so the
            # cursor on the next URL stays intact.
            link = response.headers.get("link")
            url = _parse_link_next(link)
            params = None
    return repos


def _parse_link_next(link_header: str | None) -> str | None:
    """Extract the ``rel="next"`` URL from a GitHub Link header."""
    if not link_header:
        return None
    import re

    match = re.search(r'<([^>]+)>;\s*rel="next"', link_header)
    return match.group(1) if match else None
