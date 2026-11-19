"""GitHub App user access tokens: authorize URL, PKCE, code exchange, refresh, revoke.

Neura acts on GitHub *as the signed-in user* through the existing GitHub App's
user-to-server tokens (``ghu_`` access tokens plus ``ghr_`` refresh tokens), not
through a classic OAuth App. Such a token can only do what both the App's
installation permissions and the user's own repository access allow, and only on
repositories where the App is installed. GitHub ignores ``scope`` for GitHub Apps.

Every function here is pure HTTP against GitHub with no storage. Tokens are
returned to the caller (:mod:`neura.github.user_tokens`) which encrypts them at rest.
Nothing in this module logs a token, an authorization code, or a PKCE verifier,
and error messages never include GitHub's raw response body.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from neura.config import get_settings

logger = structlog.get_logger(__name__)

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_BASE = "https://api.github.com"
CALLBACK_PATH = "/api/github-user/connect/callback"
_HTTP_TIMEOUT = 20.0

_config_repo_getter: Callable[[], Any] | None = None


class GitHubUserAuthError(Exception):
    """A GitHub user-authorization step failed.

    ``code`` is a stable machine-readable reason. ``str(exc)`` is safe to show a
    user: it never carries a token, a code, or a raw GitHub response body.
    """

    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        self.code = code
        self.status_code = status_code
        super().__init__(message)


class GitHubUserAuthNotConfigured(GitHubUserAuthError):  # noqa: N818 - mirrors sibling naming
    """The GitHub App has no client id / client secret Neura can use."""


@dataclass(frozen=True)
class AppOAuthCredentials:
    """The GitHub App's OAuth client credentials (client secret never logged)."""

    client_id: str
    client_secret: str = field(repr=False)


@dataclass(frozen=True)
class UserTokenSet:
    """A user access token (and refresh token when the App issues expiring tokens)."""

    access_token: str = field(repr=False)
    access_token_expires_at: datetime | None
    refresh_token: str | None = field(default=None, repr=False)
    refresh_token_expires_at: datetime | None = None


@dataclass(frozen=True)
class GitHubUserIdentity:
    """Who the token belongs to on GitHub."""

    id: int
    login: str


def set_config_repo_getter(getter: Callable[[], Any] | None) -> None:
    """Register the ``github_app_config_repo`` getter (wired from bootstrap).

    DB-stored App credentials (manifest flow) win over the env fallback, the same
    precedence :mod:`neura.github.app_auth` uses for the App JWT.
    """
    global _config_repo_getter
    _config_repo_getter = getter


async def load_app_oauth_credentials() -> AppOAuthCredentials:
    """Resolve the App's client id + client secret: DB config first, then env."""
    if _config_repo_getter is not None:
        repo = _config_repo_getter()
        if repo is not None:
            try:
                config = await repo.get()
            except Exception:  # noqa: BLE001
                logger.warning("github_user_auth.config_lookup_failed", exc_info=True)
                config = None
            if config and config.get("client_id") and config.get("client_secret"):
                from neura.github.crypto import decrypt_token

                try:
                    secret = decrypt_token(config["client_secret"])
                except Exception as exc:
                    raise GitHubUserAuthNotConfigured(
                        "app_not_configured",
                        "Stored GitHub App client secret could not be decrypted",
                    ) from exc
                if secret:
                    return AppOAuthCredentials(client_id=config["client_id"], client_secret=secret)
    settings = get_settings()
    client_id = settings.GITHUB_APP_CLIENT_ID.strip()
    client_secret = settings.GITHUB_APP_CLIENT_SECRET.strip()
    if not client_id or not client_secret:
        raise GitHubUserAuthNotConfigured(
            "app_not_configured",
            "GitHub App user authorization is not configured",
        )
    return AppOAuthCredentials(client_id=client_id, client_secret=client_secret)


def api_public_base() -> str:
    """Stable public API origin for the redirect URI (never derived from request headers)."""
    base = (get_settings().IDENTITY_OAUTH_PUBLIC_BASE or "").strip().rstrip("/")
    return base or "https://api.neura.abhirupghosh.com"


def callback_url() -> str:
    """The redirect URI registered on the GitHub App (one of its callback URLs)."""
    return f"{api_public_base()}{CALLBACK_PATH}"


def pkce_challenge(verifier: str) -> str:
    """S256 code challenge for ``verifier`` (RFC 7636 section 4.2)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def new_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, S256 code_challenge)`` per RFC 7636."""
    verifier = secrets.token_urlsafe(64)  # 86 unreserved chars (RFC 7636: 43 to 128)
    return verifier, pkce_challenge(verifier)


def authorize_url(*, client_id: str, state: str, code_challenge: str) -> str:
    """GitHub's user-authorization URL for the App (PKCE S256, no signup prompt)."""
    return f"{GITHUB_AUTHORIZE_URL}?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": callback_url(),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "allow_signup": "false",
        }
    )


def _expiry(seconds: Any, now: datetime) -> datetime | None:
    try:
        value = int(seconds)
    except (TypeError, ValueError):
        return None
    return now + timedelta(seconds=value) if value > 0 else None


def _token_set(body: dict[str, Any], now: datetime) -> UserTokenSet:
    token = body.get("access_token")
    if not isinstance(token, str) or not token:
        raise GitHubUserAuthError("no_token", "GitHub did not return an access token")
    refresh = body.get("refresh_token")
    return UserTokenSet(
        access_token=token,
        access_token_expires_at=_expiry(body.get("expires_in"), now),
        refresh_token=refresh if isinstance(refresh, str) and refresh else None,
        refresh_token_expires_at=_expiry(body.get("refresh_token_expires_in"), now),
    )


async def _post_token_endpoint(data: dict[str, str]) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.post(
                GITHUB_TOKEN_URL, headers={"Accept": "application/json"}, data=data
            )
    except httpx.HTTPError as exc:
        raise GitHubUserAuthError("github_unreachable", "Could not reach GitHub") from exc
    if response.status_code >= 400:
        raise GitHubUserAuthError(
            "token_endpoint_failed",
            f"GitHub token endpoint returned {response.status_code}",
            status_code=response.status_code,
        )
    try:
        body = response.json()
    except ValueError as exc:
        raise GitHubUserAuthError("token_endpoint_failed", "GitHub returned invalid JSON") from exc
    if not isinstance(body, dict):
        raise GitHubUserAuthError("token_endpoint_failed", "GitHub returned an unexpected body")
    error = body.get("error")
    if error:
        # The OAuth error code is a fixed GitHub vocabulary (bad_verification_code,
        # bad_refresh_token, ...). Log the code only, never the description.
        raise GitHubUserAuthError(str(error), "GitHub rejected the authorization")
    return body


async def exchange_code(
    *, creds: AppOAuthCredentials, code: str, code_verifier: str, now: datetime | None = None
) -> UserTokenSet:
    """Exchange an authorization code (+ PKCE verifier) for a user token set."""
    body = await _post_token_endpoint(
        {
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "code": code,
            "redirect_uri": callback_url(),
            "code_verifier": code_verifier,
        }
    )
    return _token_set(body, now or datetime.now(UTC))


async def refresh_tokens(
    *, creds: AppOAuthCredentials, refresh_token: str, now: datetime | None = None
) -> UserTokenSet:
    """Trade a refresh token for a new token set. GitHub rotates the refresh token."""
    body = await _post_token_endpoint(
        {
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    )
    return _token_set(body, now or datetime.now(UTC))


def _api_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


async def fetch_identity(access_token: str) -> GitHubUserIdentity:
    """``GET /user`` with the new token: the GitHub account it acts as."""
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.get(
                f"{GITHUB_API_BASE}/user", headers=_api_headers(access_token)
            )
    except httpx.HTTPError as exc:
        raise GitHubUserAuthError("github_unreachable", "Could not reach GitHub") from exc
    if response.status_code >= 400:
        raise GitHubUserAuthError(
            "identity_failed",
            f"GitHub /user returned {response.status_code}",
            status_code=response.status_code,
        )
    body = response.json() if response.content else {}
    login = str((body or {}).get("login") or "").strip()
    raw_id = (body or {}).get("id")
    if not login or not isinstance(raw_id, int):
        raise GitHubUserAuthError("identity_failed", "GitHub account has no login")
    return GitHubUserIdentity(id=raw_id, login=login)


async def revoke_token(*, creds: AppOAuthCredentials, access_token: str) -> bool:
    """Revoke one user access token, leaving the user's grant and other tokens alone.

    ``DELETE /applications/{client_id}/token``. For tokens Neura refuses to keep (a
    stale pending connection): revoking the whole grant would also kill a fresh
    connection of the same GitHub account, in this or another Neura user.
    Returns ``True`` on 204, ``False`` on any failure.
    """
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.request(
                "DELETE",
                f"{GITHUB_API_BASE}/applications/{creds.client_id}/token",
                auth=(creds.client_id, creds.client_secret),
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                json={"access_token": access_token},
            )
    except httpx.HTTPError:
        logger.warning("github_user_auth.token_revoke_unreachable")
        return False
    if response.status_code == 204:
        return True
    logger.warning("github_user_auth.token_revoke_failed", status=response.status_code)
    return False


async def revoke_grant(*, creds: AppOAuthCredentials, access_token: str) -> bool:
    """Delete the user's authorization of the App (revokes every token in the grant).

    ``DELETE /applications/{client_id}/grant`` with HTTP Basic client credentials.
    Returns ``True`` on 204, ``False`` on any failure (the caller still deletes the
    local copy, so a failed remote revoke never leaves a usable token in Neura).
    """
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            response = await client.request(
                "DELETE",
                f"{GITHUB_API_BASE}/applications/{creds.client_id}/grant",
                auth=(creds.client_id, creds.client_secret),
                headers={
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                json={"access_token": access_token},
            )
    except httpx.HTTPError:
        logger.warning("github_user_auth.revoke_unreachable")
        return False
    if response.status_code == 204:
        return True
    logger.warning("github_user_auth.revoke_failed", status=response.status_code)
    return False
