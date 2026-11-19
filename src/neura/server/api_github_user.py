"""Act on GitHub as the signed-in Neura user (``/api/github-user``).

Neura's PR review screens let a user approve, request changes, comment, reply to
and resolve review threads, request reviewers, toggle draft, close/reopen and
merge *as themselves*, through the Neura GitHub App's user access tokens
(see :mod:`neura.github.user_auth`). GitHub decides what the user may do:
Neura only requires a signed-in, verified Neura user using the web app.

Routes (bearer-auth + rate-limit unless noted):

* ``GET    /api/github-user/connection``: connection status (never a token).
* ``DELETE /api/github-user/connection``: revoke on GitHub, delete locally.
* ``POST   /api/github-user/connect``: start authorization, returns ``launch_url``.
* ``GET    /api/github-user/connect/launch``: public; sets the browser-binding
  cookie on the API host, redirects to GitHub.
* ``GET    /api/github-user/connect/callback``: public; GitHub redirects here.
  Exchanges the code (PKCE) and parks the encrypted tokens as a *pending*
  connection, then sends the browser to Settings.
* ``POST   /api/github-user/connect/complete``: binds the pending connection to
  the signed-in user (only the user who started it).
* ``POST   /api/github-user/prs/{owner}/{repo}/{number}/<action>``: the actions.

Threat model, briefly: the ``state`` value is unguessable, single use, 10 minute
TTL and bound to the starting browser by an HttpOnly cookie (login CSRF); PKCE
S256 protects the code; the redirect URI and the post-callback landing page are
fixed server-side (no open redirect); a callback never writes a credential, the
signed-in ``/complete`` call does, after checking it is the same Neura user, so
a forwarded launch link cannot bind the victim's GitHub account to an attacker.
Tokens are Fernet-encrypted at rest and in Redis, never returned, never logged.
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, NoReturn

import structlog
from fastapi import APIRouter, Body, Depends, HTTPException, Path, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, field_validator

from neura.config import get_settings
from neura.errors import CredentialDecryptionError
from neura.github import user_auth
from neura.github.crypto import EncryptionKeyUnavailable, decrypt_token, encrypt_token
from neura.github.user_client import GitHubUserAPIError, GitHubUserClient
from neura.github.user_tokens import (
    ConnectionStatus,
    GitHubConnectionSuperseded,
    GitHubUserTokenError,
    GitHubUserTokenService,
)
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    require_verified_identity,
    verify_api_token,
)
from neura.server.identity_oauth import require_company_email

logger = structlog.get_logger(__name__)

github_user_router = APIRouter(
    prefix="/api/github-user",
    tags=["github-user"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)

# Browser hops from GitHub carry no bearer token.
github_user_public_router = APIRouter(prefix="/api/github-user", tags=["github-user"])

_STATE_TTL_SECONDS = 600  # POST /connect -> callback
_PENDING_TTL_SECONDS = 600  # callback -> /connect/complete; restores keep the TTL left
# How often a pending connection is put back after a transient store failure.
_MAX_PENDING_RESTORES = 3
_CUTOFF_MARGIN_SECONDS = 60
# The disconnect cutoff must outlive every pending minted before it: a flow minted at
# the cutoff can reach its callback STATE later and stay completable PENDING after
# that (restores never extend it), so cover both, plus a margin for clock and latency.
_DISCONNECT_MARK_TTL_SECONDS = _STATE_TTL_SECONDS + _PENDING_TTL_SECONDS + _CUTOFF_MARGIN_SECONDS
_COOKIE = "neura_gh_user_oauth"
_COOKIE_PATH = "/api/github-user/connect"
_MAX_BODY = 65536  # GitHub's comment/review body limit

NOT_CONNECTED_MESSAGE = (
    "Your GitHub account isn't connected. Connect it to comment, reply, resolve "
    "and approve as yourself."
)
RECONNECT_MESSAGE = (
    "Your GitHub connection has expired or was revoked. Reconnect it to act as yourself."
)

_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_TEAM_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_NODE_ID_RE = re.compile(r"^[A-Za-z0-9_=-]{1,200}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")

_ERROR_LANDING = {
    "denied": "denied",
    "expired": "expired",
    "browser_mismatch": "browser_mismatch",
    "exchange_failed": "exchange_failed",
    "not_configured": "not_configured",
}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class ConnectionResponse(BaseModel):
    """Connection status. Deliberately has no field that could hold a token."""

    connected: bool
    state: Literal["not_connected", "active", "reconnect_required"]
    github_login: str | None = None
    github_user_id: int | None = None
    reason: str | None = None
    access_token_expires_at: str | None = None
    refresh_token_expires_at: str | None = None
    connected_at: str | None = None


class ConnectResponse(BaseModel):
    launch_url: str


class CompleteRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class DisconnectResponse(BaseModel):
    disconnected: bool
    revoked_on_github: bool


def _sha(value: str | None) -> str | None:
    if value is None:
        return None
    if not _SHA_RE.match(value):
        raise ValueError("must be a 40-character commit SHA")
    return value.lower()


class _HeadPinned(BaseModel):
    """Body mixin: ``expected_head_sha`` pins the action to the commit the user saw."""

    expected_head_sha: str | None = None

    @field_validator("expected_head_sha")
    @classmethod
    def _check_sha(cls, value: str | None) -> str | None:
        return _sha(value)


class MergeRequest(_HeadPinned):
    merge_method: Literal["merge", "squash", "rebase"]
    expected_head_sha: str  # required for merge
    commit_title: str | None = Field(default=None, max_length=256)
    commit_message: str | None = Field(default=None, max_length=_MAX_BODY)


class ApproveRequest(_HeadPinned):
    body: str | None = Field(default=None, max_length=_MAX_BODY)


class RequestChangesRequest(_HeadPinned):
    body: str = Field(min_length=1, max_length=_MAX_BODY)


class CommentRequest(BaseModel):
    body: str = Field(min_length=1, max_length=_MAX_BODY)


class ReviewersRequest(BaseModel):
    reviewers: list[str] = Field(default_factory=list, max_length=15)
    team_reviewers: list[str] = Field(default_factory=list, max_length=15)

    @field_validator("reviewers")
    @classmethod
    def _logins(cls, value: list[str]) -> list[str]:
        for login in value:
            if not _LOGIN_RE.match(login):
                raise ValueError(f"invalid GitHub login: {login!r}")
        return value

    @field_validator("team_reviewers")
    @classmethod
    def _teams(cls, value: list[str]) -> list[str]:
        for slug in value:
            if not _TEAM_RE.match(slug):
                raise ValueError(f"invalid team slug: {slug!r}")
        return value


class MergeResponse(BaseModel):
    merged: bool
    sha: str | None = None
    message: str | None = None
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


class ReviewResponse(BaseModel):
    review_id: int | None = None
    state: str | None = None
    commit_id: str | None = None
    html_url: str | None = None
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


class CommentResponse(BaseModel):
    comment_id: int | None = None
    node_id: str | None = None
    html_url: str | None = None
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


class ThreadResponse(BaseModel):
    thread_id: str
    is_resolved: bool
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


class ReviewersResponse(BaseModel):
    requested_reviewers: list[str]
    requested_teams: list[str]
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


class DraftResponse(BaseModel):
    is_draft: bool
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


class StateResponse(BaseModel):
    state: str
    dry_run: bool = False  # True: OUTBOUND_DRY_RUN, nothing was sent to GitHub


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _user_attr(user: Any, key: str) -> Any:
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _require_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Not authenticated")
    if _user_attr(user, "is_active") is False:
        raise HTTPException(403, "Account is inactive")
    uid = _user_attr(user, "id")
    if not isinstance(uid, str) or not uid:
        raise HTTPException(401, "Authenticated user has no id")
    return user


async def require_web_session(
    request: Request, auth: Annotated[str, Depends(api_auth_dependency)]
) -> Any:
    """Signed-in user arriving through the dashboard proxy, not a personal API token.

    Acting as someone on GitHub is limited to the web app: a per-user Neura API
    token (held by laptops, agents, CI) must not be able to merge or approve as
    its owner.
    """
    user = _require_user(request)
    if not verify_api_token(auth):
        raise _error(
            403,
            "web_session_required",
            "GitHub actions as yourself are only available from the Neura web app.",
        )
    _require_dedicated_identity_key()
    return user


def _require_dedicated_identity_key() -> None:
    settings = get_settings()
    signing_key = settings.PROXY_IDENTITY_SIGNING_KEY
    if not signing_key or signing_key == settings.API_AUTH_TOKEN:
        # Without a dedicated key, X-User-Id is signed with the shared bearer, so any
        # holder of API_AUTH_TOKEN (MCP clients included) could claim any user and act
        # as them on GitHub. Same rule as neura.deployment_plane.api.
        raise _error(
            403,
            "dedicated_identity_key_required",
            "Acting on GitHub as yourself needs PROXY_IDENTITY_SIGNING_KEY configured "
            "separately from API_AUTH_TOKEN. Ask an admin.",
        )


WebUser = Annotated[Any, Depends(require_web_session)]


def _service(request: Request) -> GitHubUserTokenService:
    repo = getattr(_ctx(request), "user_github_token_repo", None)
    if repo is None:
        raise _error(503, "unavailable", "GitHub connection storage is not available")
    return GitHubUserTokenService(repo)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _connection_response(status: ConnectionStatus) -> ConnectionResponse:
    return ConnectionResponse(
        connected=status.state == "active",
        state=status.state,
        github_login=status.github_login,
        github_user_id=status.github_user_id,
        reason=status.reason,
        access_token_expires_at=_iso(status.access_token_expires_at),
        refresh_token_expires_at=_iso(status.refresh_token_expires_at),
        connected_at=_iso(status.connected_at),
    )


async def _audit(
    request: Request,
    *,
    user_id: str,
    github_login: str | None,
    action: str,
    repo: str | None = None,
    pr_number: int | None = None,
    target: str | None = None,
    outcome: Literal["ok", "rejected", "error"],
    status_code: int | None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Append an audit row. Best effort: a failed audit write never fails the action."""
    repo_obj = getattr(_ctx(request), "github_user_action_audit_repo", None)
    if repo_obj is None:
        logger.warning("github_user_actions.audit_unavailable", action=action)
        return
    try:
        await repo_obj.record(
            user_id=user_id,
            github_login=github_login,
            action=action,
            repo=repo,
            pr_number=pr_number,
            target=target,
            outcome=outcome,
            status_code=status_code,
            detail=detail or {},
        )
    except Exception:  # noqa: BLE001
        logger.warning("github_user_actions.audit_failed", action=action, exc_info=True)


def _frontend_origin() -> str:
    settings = get_settings()
    origin = (settings.FRONTEND_PUBLIC_URL or settings.APP_PUBLIC_BASE_URL or "").rstrip("/")
    return origin or "https://neura.abhirupghosh.com"


def _settings_landing(fragment_key: str, value: str) -> str:
    """Fixed Settings URL; the value goes in the hash (not sent to servers or Referer)."""
    return f"{_frontend_origin()}/settings#{fragment_key}={value}"


def _error_landing(code: str) -> RedirectResponse:
    response = RedirectResponse(
        _settings_landing("github_user_error", _ERROR_LANDING.get(code, "exchange_failed")),
        status_code=302,
    )
    response.delete_cookie(_COOKIE, path=_COOKIE_PATH)
    return response


async def _redis_setex(key: str, payload: dict[str, Any], *, ttl: int | None = None) -> None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        await redis.setex(key, ttl or _STATE_TTL_SECONDS, json.dumps(payload))
    finally:
        await redis.aclose()


async def _redis_claim(key: str) -> tuple[dict[str, Any] | None, int | None]:
    """Atomically take ``key`` (GETDEL) and report the seconds it had left."""
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.ttl(key)
            pipe.getdel(key)
            ttl, raw = await pipe.execute()
    finally:
        await redis.aclose()
    if not raw:
        return None, None
    try:
        parsed = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(parsed, dict):
        return None, None
    return parsed, ttl if isinstance(ttl, int) and ttl > 0 else None


def _is_permanent_db_error(exc: BaseException) -> bool:
    """Integrity and data errors (SQLSTATE classes 22, 23) do not go away on retry."""
    sqlstate = getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)
    return isinstance(sqlstate, str) and sqlstate[:2] in {"22", "23"}


async def _redis_read(key: str, *, delete: bool) -> dict[str, Any] | None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        raw = await (redis.getdel(key) if delete else redis.get(key))
    finally:
        await redis.aclose()
    if not raw:
        return None
    try:
        parsed = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
    except (ValueError, AttributeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _state_key(state: str) -> str:
    from neura.redis_keys import github_user_oauth_state

    return github_user_oauth_state(state)


def _pending_key(token: str) -> str:
    from neura.redis_keys import github_user_oauth_pending

    return github_user_oauth_pending(token)


def _disconnected_key(user_id: str) -> str:
    from neura.redis_keys import github_user_oauth_disconnected

    return github_user_oauth_disconnected(user_id)


# Raise the per-user disconnect cutoff to Redis's own clock, never lower it, and
# answer the stored value. One clock (Redis TIME) for the cutoff and for minted_at,
# so app replicas with skewed clocks cannot misorder them.
_MARK_DISCONNECT_LUA = """
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local cur = redis.call('GET', KEYS[1])
if cur then
  local ok, decoded = pcall(cjson.decode, cur)
  if ok and type(decoded) == 'table' then
    local prev = tonumber(decoded['at'])
    if prev and prev > now then now = prev end
  end
end
local value = string.format('%.6f', now)
redis.call('SET', KEYS[1], cjson.encode({at = value}), 'EX', tonumber(ARGV[1]))
return value
"""


async def _redis_now() -> float:
    """Redis server time, the one clock for minted_at and the disconnect cutoff."""
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        seconds, micros = await redis.time()
    finally:
        await redis.aclose()
    return float(seconds) + float(micros) / 1_000_000


async def _redis_mark_disconnect(key: str, ttl: int) -> float:
    """Set the user's disconnect cutoff to now (Redis TIME), keeping a later one."""
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        value = await redis.eval(_MARK_DISCONNECT_LUA, 1, key, str(ttl))
    finally:
        await redis.aclose()
    return float(value.decode() if isinstance(value, bytes) else value)


def _cutoff(mark: Any) -> float | None:
    raw = mark.get("at") if isinstance(mark, dict) else None
    try:
        return float(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _minted_before(payload: dict[str, Any], cutoff: float | None) -> bool:
    """Whether a pending connection predates the cutoff (unstamped ones always do)."""
    if cutoff is None:
        return False
    minted = payload.get("minted_at")
    return not isinstance(minted, int | float) or minted <= cutoff


def _valid_handle(value: str | None) -> bool:
    return bool(value) and len(value or "") <= 200 and _NODE_ID_RE.match(value or "") is not None


# ---------------------------------------------------------------------------
# Connection routes
# ---------------------------------------------------------------------------


@github_user_router.get("/connection", response_model=ConnectionResponse)
async def get_connection(
    request: Request, auth: Annotated[str, Depends(api_auth_dependency)]
) -> ConnectionResponse:
    """Whether the signed-in user has a usable GitHub connection.

    Same shared-bearer rule as disconnect: without a dedicated signing key any
    holder of the bearer could name a user and read their GitHub login and id.
    """
    user = _require_user(request)
    if verify_api_token(auth):
        _require_dedicated_identity_key()
    status = await _service(request).status(_user_attr(user, "id"))
    return _connection_response(status)


@github_user_router.post("/connect", response_model=ConnectResponse)
async def start_connect(request: Request, user: WebUser) -> ConnectResponse:
    """Start GitHub App user authorization. The browser opens ``launch_url``."""
    require_verified_identity(request)
    require_company_email(_user_attr(user, "email"))
    _service(request)  # 503 before sending the user to GitHub if storage is missing
    try:
        creds = await user_auth.load_app_oauth_credentials()
    except user_auth.GitHubUserAuthNotConfigured as exc:
        raise _error(503, "app_not_configured", str(exc)) from None
    state = secrets.token_urlsafe(32)
    verifier, _challenge = user_auth.new_pkce_pair()
    try:
        await _redis_setex(
            _state_key(state),
            {
                "user_id": _user_attr(user, "id"),
                "client_id": creds.client_id,
                "verifier": verifier,
                # Stamped when the user starts connecting, on Redis's clock: a disconnect
                # after this point refuses the tokens this flow later yields.
                "minted_at": await _redis_now(),
            },
        )
    except Exception as exc:
        logger.warning("github_user_oauth.state_store_failed", exc_info=True)
        raise _error(503, "unavailable", "Cannot start GitHub authorization right now") from exc
    return ConnectResponse(
        launch_url=f"{user_auth.api_public_base()}/api/github-user/connect/launch?state={state}"
    )


@github_user_public_router.get("/connect/launch", response_model=None)
async def launch_connect(state: str = "") -> RedirectResponse:
    """Bind this browser to ``state`` with an API-host cookie, then go to GitHub."""
    if not _valid_handle(state):
        return _error_landing("expired")
    try:
        stored = await _redis_read(_state_key(state), delete=False)
    except Exception:  # noqa: BLE001
        logger.warning("github_user_oauth.state_read_failed", exc_info=True)
        return _error_landing("exchange_failed")
    if not stored or not stored.get("verifier") or not stored.get("client_id"):
        return _error_landing("expired")
    challenge = user_auth.pkce_challenge(str(stored["verifier"]))
    response = RedirectResponse(
        user_auth.authorize_url(
            client_id=str(stored["client_id"]), state=state, code_challenge=challenge
        ),
        status_code=302,
    )
    response.set_cookie(
        _COOKIE,
        state,
        max_age=_STATE_TTL_SECONDS,
        httponly=True,
        secure=user_auth.api_public_base().startswith("https://"),
        samesite="lax",
        path=_COOKIE_PATH,
    )
    return response


@github_user_public_router.get("/connect/callback", response_model=None)
async def connect_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """GitHub redirects here. Exchange the code and park an encrypted pending connection."""
    if error:
        return _error_landing("denied")
    if not code or len(code) > 200 or not _valid_handle(state):
        return _error_landing("expired")
    cookie = request.cookies.get(_COOKIE)
    if not cookie or not secrets.compare_digest(cookie, state or ""):
        return _error_landing("browser_mismatch")
    try:
        stored = await _redis_read(_state_key(state or ""), delete=True)
    except Exception:  # noqa: BLE001
        logger.warning("github_user_oauth.state_read_failed", exc_info=True)
        return _error_landing("exchange_failed")
    if not stored or not stored.get("user_id") or not stored.get("verifier"):
        return _error_landing("expired")
    try:
        creds = await user_auth.load_app_oauth_credentials()
    except user_auth.GitHubUserAuthNotConfigured:
        return _error_landing("not_configured")
    if creds.client_id != stored.get("client_id"):
        return _error_landing("expired")
    try:
        tokens = await user_auth.exchange_code(
            creds=creds, code=code, code_verifier=str(stored["verifier"])
        )
        identity = await user_auth.fetch_identity(tokens.access_token)
        pending = {
            "user_id": stored["user_id"],
            "client_id": creds.client_id,
            "github_user_id": identity.id,
            "github_login": identity.login,
            "access_token_enc": encrypt_token(tokens.access_token),
            "access_token_expires_at": _iso(tokens.access_token_expires_at),
            "refresh_token_enc": (
                encrypt_token(tokens.refresh_token) if tokens.refresh_token else None
            ),
            "refresh_token_expires_at": _iso(tokens.refresh_token_expires_at),
            # From the OAuth state (start of this flow); absent on old states, which a
            # cutoff then refuses.
            "minted_at": stored.get("minted_at"),
        }
    except user_auth.GitHubUserAuthError as exc:
        logger.warning("github_user_oauth.exchange_failed", code=exc.code)
        return _error_landing("exchange_failed")
    except CredentialDecryptionError:
        logger.warning("github_user_oauth.encryption_unavailable")
        return _error_landing("not_configured")
    handle = secrets.token_urlsafe(32)
    try:
        await _redis_setex(_pending_key(handle), pending, ttl=_PENDING_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        logger.warning("github_user_oauth.pending_store_failed", exc_info=True)
        return _error_landing("exchange_failed")
    response = RedirectResponse(_settings_landing("github_user_pending", handle), status_code=302)
    response.delete_cookie(_COOKIE, path=_COOKIE_PATH)
    return response


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _parse_pending(
    payload: dict[str, Any],
) -> tuple[user_auth.UserTokenSet, user_auth.GitHubUserIdentity]:
    """Decode a pending connection, or raise the error the route answers with."""
    try:
        refresh_enc = payload.get("refresh_token_enc")
        tokens = user_auth.UserTokenSet(
            access_token=decrypt_token(str(payload["access_token_enc"])),
            access_token_expires_at=_parse_dt(payload.get("access_token_expires_at")),
            refresh_token=decrypt_token(str(refresh_enc)) if refresh_enc else None,
            refresh_token_expires_at=_parse_dt(payload.get("refresh_token_expires_at")),
        )
        identity = user_auth.GitHubUserIdentity(
            id=int(payload["github_user_id"]), login=str(payload["github_login"])
        )
    except EncryptionKeyUnavailable:
        raise _error(
            503, "not_configured", "Acting on GitHub as yourself is not set up yet. Ask an admin."
        ) from None
    except (KeyError, TypeError, ValueError, CredentialDecryptionError):
        raise _error(400, "expired", "GitHub connection expired. Try connecting again.") from None
    return tokens, identity


async def _restore_pending(
    key: str,
    claimed: dict[str, Any],
    remaining: int | None,
    *,
    service: GitHubUserTokenService,
    user_id: str,
    access_token: str,
) -> None:
    """Put a claimed pending connection back for a retry: its remaining TTL, a few times.

    Never with a fresh window: a pending that outlived the disconnect cutoff could
    complete after it. When it cannot go back (TTL unknown, restore cap reached, or
    Redis refused), it is dropped and its token revoked, best effort.
    """
    restores = int(claimed.get("restores") or 0)
    if remaining and remaining > 0 and restores < _MAX_PENDING_RESTORES:
        try:
            await _redis_setex(key, {**claimed, "restores": restores + 1}, ttl=remaining)
            return
        except Exception:  # noqa: BLE001 - dropped below
            logger.warning("github_user_oauth.pending_restore_failed", exc_info=True)
    logger.info("github_user_oauth.pending_dropped", user_id=user_id)
    await service.revoke_token_only(user_id, access_token)


async def _retire_or_revoke(
    service: GitHubUserTokenService, user_id: str, access_token: str
) -> None:
    """Leave no active row holding ``access_token``: delete it, else mark it inactive.

    If even the mark fails (the database is down), revoke the token so the row that
    may remain cannot act on GitHub.
    """
    try:
        await service.retire_token(user_id, access_token)
    except Exception:  # noqa: BLE001 - last resort below
        logger.warning("github_user_oauth.retire_failed", exc_info=True)
        await service.revoke_token_only(user_id, access_token)


async def _refuse_superseded(
    request: Request,
    service: GitHubUserTokenService,
    user_id: str,
    identity: user_auth.GitHubUserIdentity,
    tokens: user_auth.UserTokenSet,
    *,
    code: str = "superseded_by_disconnect",
) -> NoReturn:
    # A row an earlier attempt of this flow stored (and could not undo) goes first.
    try:
        await service.discard_token(user_id, tokens.access_token)
    except Exception:  # noqa: BLE001 - the token revoke below still makes it dead
        logger.warning("github_user_oauth.refusal_discard_failed", exc_info=True)
    # Only this token: a grant revoke would also kill a fresh connection of the same
    # GitHub account (this user's, or another Neura user's).
    revoked = await service.revoke_token_only(user_id, tokens.access_token)
    await _audit(
        request,
        user_id=user_id,
        github_login=identity.login,
        action="connect",
        outcome="rejected",
        status_code=400,
        detail={"code": code, "revoked_on_github": revoked},
    )
    raise _error(400, "expired", "GitHub connection expired. Try connecting again.")


@github_user_router.post("/connect/complete", response_model=ConnectionResponse)
async def complete_connect(
    body: CompleteRequest, request: Request, user: WebUser
) -> ConnectionResponse:
    """Bind the pending GitHub connection to the signed-in user who started it."""
    require_verified_identity(request)
    user_id = _user_attr(user, "id")
    token = body.token.strip()
    if not _valid_handle(token):
        raise _error(400, "expired", "GitHub connection expired. Try connecting again.")
    try:
        pending = await _redis_read(_pending_key(token), delete=False)
    except Exception as exc:
        logger.warning("github_user_oauth.pending_read_failed", exc_info=True)
        raise _error(503, "unavailable", "Cannot finish connecting GitHub right now") from exc
    if pending is None:
        raise _error(400, "expired", "GitHub connection expired. Try connecting again.")
    if str(pending.get("user_id") or "") != user_id:
        raise _error(403, "wrong_user", "This connection was started by a different Neura account.")
    service = _service(request)
    key = _pending_key(token)
    _parse_pending(pending)  # refuse a broken or undecryptable payload before claiming it
    try:
        mark = await _redis_read(_disconnected_key(user_id), delete=False)
    except Exception as exc:
        # Without the disconnect cutoff the payload cannot be judged: leave it parked.
        logger.warning("github_user_oauth.disconnect_mark_read_failed", exc_info=True)
        raise _error(503, "unavailable", "Cannot finish connecting GitHub right now") from exc
    cutoff = _cutoff(mark)
    # Claim the handle before writing, so two concurrent completions cannot both store it
    # (a delayed duplicate would otherwise overwrite a newer connection or undo a
    # disconnect). A transient store failure puts it back for a retry. What is stored is
    # the payload claimed here, not the earlier peek: a concurrent failed attempt may
    # have restored it with a new restore count meanwhile.
    try:
        claimed, remaining = await _redis_claim(key)
    except Exception as exc:
        logger.warning("github_user_oauth.pending_read_failed", exc_info=True)
        raise _error(503, "unavailable", "Cannot finish connecting GitHub right now") from exc
    if claimed is None:
        raise _error(400, "expired", "GitHub connection expired. Try connecting again.")
    if str(claimed.get("user_id") or "") != user_id:
        # Not ours after all: put it back untouched rather than destroy it, with the
        # time it had left (never a fresh window; unknown -> it stays dropped).
        if remaining and remaining > 0:
            try:
                await _redis_setex(key, claimed, ttl=remaining)
            except Exception:  # noqa: BLE001
                logger.warning("github_user_oauth.pending_restore_failed", exc_info=True)
        raise _error(403, "wrong_user", "This connection was started by a different Neura account.")
    tokens, identity = _parse_pending(claimed)
    # A connection parked before the user's last disconnect (e.g. restored after a 5xx
    # and auto-finished on reload) must not come back: refuse it and revoke its grant,
    # unless a newer connection of the same account would die with that revoke.
    if _minted_before(claimed, cutoff):
        await _refuse_superseded(request, service, user_id, identity, tokens)
    minted = claimed.get("minted_at")
    flow_started_at = (
        datetime.fromtimestamp(minted, UTC) if isinstance(minted, int | float) else None
    )
    try:
        status = await service.store(
            user_id=user_id,
            client_id=str(claimed.get("client_id") or ""),
            identity=identity,
            tokens=tokens,
            flow_started_at=flow_started_at,
        )
    except GitHubConnectionSuperseded:
        # A connection made after this flow started is stored: never overwrite it.
        await _refuse_superseded(
            request, service, user_id, identity, tokens, code="superseded_by_newer_connection"
        )
    except GitHubUserTokenError as exc:
        await _audit(
            request,
            user_id=user_id,
            github_login=identity.login,
            action="connect",
            outcome="rejected",
            status_code=409,
            detail={"code": exc.code},
        )
        raise _error(409, exc.code, str(exc)) from None
    except Exception as exc:
        logger.warning("github_user_oauth.store_failed", exc_info=True)
        if _is_permanent_db_error(exc):
            await _audit(
                request,
                user_id=user_id,
                github_login=identity.login,
                action="connect",
                outcome="error",
                status_code=409,
                detail={"code": "connect_failed"},
            )
            raise _error(
                409, "connect_failed", "GitHub could not be connected. Try connecting again."
            ) from exc
        await _restore_pending(
            key,
            claimed,
            remaining,
            service=service,
            user_id=user_id,
            access_token=tokens.access_token,
        )
        raise _error(503, "unavailable", "Cannot finish connecting GitHub right now") from exc
    # A disconnect may have run in full between the cutoff read above and this store.
    # Disconnect writes its cutoff before deleting, so re-reading it here means one side
    # always sees the other: undo this store if the cutoff now covers it.
    try:
        late = _cutoff(await _redis_read(_disconnected_key(user_id), delete=False))
        reread_failed = False
    except Exception:  # noqa: BLE001 - fail closed below
        logger.warning("github_user_oauth.disconnect_mark_reread_failed", exc_info=True)
        late, reread_failed = None, True
    if reread_failed:
        # Unknown whether a disconnect covers this flow. Undo the store but keep the
        # token alive (only in the short-lived pending, put back for a retry); the
        # retry is judged against the cutoff again. Revoking here as well would make
        # the retry store a dead token. The row is never left active.
        await _retire_or_revoke(service, user_id, tokens.access_token)
        await _restore_pending(
            key,
            claimed,
            remaining,
            service=service,
            user_id=user_id,
            access_token=tokens.access_token,
        )
        raise _error(503, "unavailable", "Cannot finish connecting GitHub right now")
    if _minted_before(claimed, late):
        # A disconnect landed after this flow started: the store must not stand.
        try:
            await service.discard_token(user_id, tokens.access_token)
        except Exception as exc:
            # The row could not be removed: never leave it active (delete again, else
            # mark it), kill its token, and keep the handle so a retry deletes the row.
            logger.warning("github_user_oauth.discard_failed", exc_info=True)
            await _retire_or_revoke(service, user_id, tokens.access_token)
            await service.revoke_token_only(user_id, tokens.access_token)
            await _restore_pending(
                key,
                claimed,
                remaining,
                service=service,
                user_id=user_id,
                access_token=tokens.access_token,
            )
            raise _error(503, "unavailable", "Cannot finish connecting GitHub right now") from exc
        await _refuse_superseded(request, service, user_id, identity, tokens)
    await _audit(
        request,
        user_id=user_id,
        github_login=identity.login,
        action="connect",
        outcome="ok",
        status_code=200,
        detail={"github_user_id": identity.id},
    )
    return _connection_response(status)


@github_user_router.delete("/connection", response_model=DisconnectResponse)
async def disconnect(
    request: Request, auth: Annotated[str, Depends(api_auth_dependency)]
) -> DisconnectResponse:
    """Revoke the App authorization on GitHub and delete the stored tokens.

    A personal API token may disconnect its own owner. The shared bearer may only
    when ``X-User-Id`` is signed with a dedicated key; otherwise any holder of it
    could name another user and revoke their grant. An identity adopted by an
    unverified email match is refused too, as for connect and the PR actions.
    """
    user = _require_user(request)
    if verify_api_token(auth):
        _require_dedicated_identity_key()
    require_verified_identity(request)
    try:
        # First, and required: a pending connection minted before this moment is refused
        # later, and an in-flight completion sees it after its store. Without it the
        # disconnect could be undone, so it fails here, before any revoke or delete.
        await _redis_mark_disconnect(
            _disconnected_key(_user_attr(user, "id")), _DISCONNECT_MARK_TTL_SECONDS
        )
    except Exception as exc:
        logger.warning("github_user_oauth.disconnect_mark_failed", exc_info=True)
        raise _error(503, "unavailable", "Cannot disconnect GitHub right now. Try again.") from exc
    user_id = _user_attr(user, "id")
    result = await _service(request).disconnect(user_id)
    if result.had_connection:
        await _audit(
            request,
            user_id=user_id,
            github_login=result.github_login,
            action="disconnect",
            outcome="ok",
            status_code=200,
            detail={"revoked_on_github": result.revoked_on_github},
        )
    return DisconnectResponse(
        disconnected=result.had_connection, revoked_on_github=result.revoked_on_github
    )


# ---------------------------------------------------------------------------
# PR actions
# ---------------------------------------------------------------------------


class _Rejected(Exception):  # noqa: N818 - control flow, mapped to an HTTP error
    """A precondition Neura checks before writing (head moved, PR closed, ...)."""

    def __init__(self, status_code: int, code: str, message: str, **detail: Any) -> None:
        self.status_code = status_code
        self.code = code
        self.detail = detail
        super().__init__(message)


Owner = Annotated[str, Path(pattern=_NAME_RE.pattern)]
Repo = Annotated[str, Path(pattern=_NAME_RE.pattern)]
Number = Annotated[int, Path(ge=1, le=10_000_000)]
ThreadId = Annotated[str, Path(pattern=_NODE_ID_RE.pattern)]

ActionFn = Callable[[GitHubUserClient], Awaitable[tuple[BaseModel, dict[str, Any]]]]
SimulateFn = Callable[[], BaseModel]


def _check_names(owner: str, repo: str) -> None:
    if owner in {".", ".."} or repo in {".", ".."}:
        raise _error(422, "invalid_repo", "Invalid repository name")


def _github_http_error(exc: GitHubUserAPIError) -> HTTPException:
    if exc.code == "not_mergeable":
        return _error(409, "not_mergeable", str(exc))
    if exc.code == "github_conflict":
        return _error(409, "github_conflict", str(exc))
    if exc.code == "github_not_found":
        return _error(
            404,
            "github_not_found",
            "GitHub returned 404: the pull request or thread does not exist, or your "
            "GitHub account (through the Neura GitHub App) cannot see it.",
        )
    if exc.code == "github_forbidden":
        return _error(403, "github_forbidden", f"GitHub refused the action: {exc}")
    status = exc.status_code if 400 <= exc.status_code < 600 else 502
    return _error(status, exc.code, str(exc))


async def _run_action(
    request: Request,
    user: Any,
    *,
    action: str,
    owner: str,
    repo: str,
    number: int,
    target: str | None,
    base_detail: dict[str, Any],
    fn: ActionFn,
    simulate: SimulateFn,
) -> BaseModel:
    """Load the user's token, run ``fn`` as them, audit the outcome, map errors.

    Under ``OUTBOUND_DRY_RUN`` (preview environments) nothing reaches GitHub, not
    even a token refresh: the connection is checked from the database, the action
    is audited and logged (metadata only), and ``simulate()`` is returned with
    ``dry_run: true``.
    """
    require_verified_identity(request)
    _check_names(owner, repo)
    user_id = _user_attr(user, "id")
    full_repo = f"{owner}/{repo}"
    service = _service(request)
    login: str | None = None

    async def audit(outcome: Literal["ok", "rejected", "error"], status_code: int, **extra: Any):
        await _audit(
            request,
            user_id=user_id,
            github_login=login,
            action=action,
            repo=full_repo,
            pr_number=number,
            target=target,
            outcome=outcome,
            status_code=status_code,
            detail={**base_detail, **extra},
        )

    if get_settings().OUTBOUND_DRY_RUN:
        status = await service.status(user_id)
        if status.state != "active":
            code = (
                "github_not_connected"
                if status.state == "not_connected"
                else "github_reconnect_required"
            )
            message = NOT_CONNECTED_MESSAGE if code == "github_not_connected" else RECONNECT_MESSAGE
            await audit("rejected", 409, code=code, dry_run=True)
            raise _error(409, code, message)
        login = status.github_login
        response = simulate()
        await audit("ok", 200, dry_run=True)
        logger.info(
            "outbound.dry_run",
            suppressed="github_user_action",
            action=action,
            repo=full_repo,
            pr_number=number,
            user_id=user_id,
        )
        return response

    force_refresh = False
    rejected: str | None = None
    for attempt in range(2):
        try:
            cred = await service.credential(user_id, force_refresh=force_refresh, rejected=rejected)
        except GitHubUserTokenError as exc:
            status_code = 502 if exc.code == "github_unavailable" else 409
            message = {
                "github_not_connected": NOT_CONNECTED_MESSAGE,
                "github_reconnect_required": RECONNECT_MESSAGE,
            }.get(exc.code, str(exc))
            await audit("rejected", status_code, code=exc.code)
            raise _error(status_code, exc.code, message) from None
        login = cred.github_login
        try:
            async with GitHubUserClient(cred.access_token) as gh:
                response, extra = await fn(gh)
        except _Rejected as exc:
            await audit("rejected", exc.status_code, code=exc.code, **exc.detail)
            raise HTTPException(
                exc.status_code, detail={"code": exc.code, "message": str(exc), **exc.detail}
            ) from None
        except GitHubUserAPIError as exc:
            if exc.status_code == 401 and attempt == 0:
                force_refresh = True
                rejected = cred.ciphertext or None
                continue
            if exc.status_code == 401:
                try:
                    await service.mark_reconnect_required(
                        user_id, "token_rejected", ciphertext=cred.ciphertext or None
                    )
                except Exception:  # noqa: BLE001
                    logger.warning("github_user_actions.mark_failed", exc_info=True)
                await audit("rejected", 409, code="github_reconnect_required")
                raise _error(409, "github_reconnect_required", RECONNECT_MESSAGE) from None
            http = _github_http_error(exc)
            outcome: Literal["rejected", "error"] = (
                "error" if http.status_code >= 500 else "rejected"
            )
            await audit(outcome, http.status_code, code=exc.code)
            logger.info(
                "github_user_actions.github_error",
                action=action,
                repo=full_repo,
                pr_number=number,
                status=exc.status_code,
                code=exc.code,
            )
            raise http from None
        await audit("ok", 200, **extra)
        logger.info(
            "github_user_actions.ok",
            action=action,
            repo=full_repo,
            pr_number=number,
            user_id=user_id,
        )
        return response
    raise RuntimeError("unreachable")  # pragma: no cover - the loop always returns or raises


async def _assert_head(
    gh: GitHubUserClient, owner: str, repo: str, number: int, expected: str | None
) -> dict[str, Any]:
    pull = await gh.get_pull(owner, repo, number)
    actual = str(((pull.get("head") or {}).get("sha")) or "").lower()
    if expected and actual != expected:
        raise _Rejected(
            409,
            "head_sha_mismatch",
            "The pull request head moved since you loaded it. Reload and review the new commits.",
            expected_head_sha=expected,
            actual_head_sha=actual or None,
        )
    return pull


async def _assert_thread_in_pr(
    gh: GitHubUserClient, thread_id: str, owner: str, repo: str, number: int
) -> dict[str, Any]:
    thread = await gh.get_review_thread(thread_id)
    if (
        not thread
        or thread.get("pr_number") != number
        or str(thread.get("repo") or "").lower() != f"{owner}/{repo}".lower()
    ):
        raise _Rejected(404, "thread_not_found", "That review thread is not on this pull request.")
    return thread


@github_user_router.post("/prs/{owner}/{repo}/{number}/merge", response_model=MergeResponse)
async def merge_pr(
    owner: Owner,
    repo: Repo,
    number: Number,
    payload: Annotated[MergeRequest, Body()],
    request: Request,
    user: WebUser,
) -> BaseModel:
    """Merge as the user, only if the head is still ``expected_head_sha``."""

    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        pull = await _assert_head(gh, owner, repo, number, payload.expected_head_sha)
        if pull.get("merged"):
            raise _Rejected(409, "already_merged", "The pull request is already merged.")
        if pull.get("state") != "open":
            raise _Rejected(409, "pr_not_open", "The pull request is closed.")
        try:
            result = await gh.merge_pull(
                owner,
                repo,
                number,
                merge_method=payload.merge_method,
                sha=payload.expected_head_sha,
                commit_title=payload.commit_title,
                commit_message=payload.commit_message,
            )
        except GitHubUserAPIError as exc:
            if exc.status_code == 409:
                raise _Rejected(
                    409,
                    "head_sha_mismatch",
                    "The pull request head moved while merging. Reload and try again.",
                    expected_head_sha=payload.expected_head_sha,
                ) from None
            raise
        merged = bool(result.get("merged"))
        return (
            MergeResponse(merged=merged, sha=result.get("sha"), message=result.get("message")),
            {"merge_sha": result.get("sha"), "merged": merged},
        )

    return await _run_action(
        request,
        user,
        action="merge",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={
            "merge_method": payload.merge_method,
            "expected_head_sha": payload.expected_head_sha,
        },
        fn=fn,
        simulate=lambda: MergeResponse(
            merged=True, message="Dry run: not merged on GitHub", dry_run=True
        ),
    )


def _review_response(review: dict[str, Any]) -> tuple[BaseModel, dict[str, Any]]:
    return (
        ReviewResponse(
            review_id=review.get("id"),
            state=review.get("state"),
            commit_id=review.get("commit_id"),
            html_url=review.get("html_url"),
        ),
        {"review_id": review.get("id"), "commit_id": review.get("commit_id")},
    )


@github_user_router.post("/prs/{owner}/{repo}/{number}/approve", response_model=ReviewResponse)
async def approve_pr(
    owner: Owner,
    repo: Repo,
    number: Number,
    payload: Annotated[ApproveRequest, Body()],
    request: Request,
    user: WebUser,
) -> BaseModel:
    """Submit an approving review as the user (counts toward required approvals)."""

    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        await _assert_head(gh, owner, repo, number, payload.expected_head_sha)
        review = await gh.create_review(
            owner,
            repo,
            number,
            event="APPROVE",
            body=payload.body,
            commit_id=payload.expected_head_sha,
        )
        return _review_response(review)

    return await _run_action(
        request,
        user,
        action="approve",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={
            "expected_head_sha": payload.expected_head_sha,
            "body_chars": len(payload.body or ""),
        },
        fn=fn,
        simulate=lambda: ReviewResponse(
            state="APPROVED", commit_id=payload.expected_head_sha, dry_run=True
        ),
    )


@github_user_router.post(
    "/prs/{owner}/{repo}/{number}/request-changes", response_model=ReviewResponse
)
async def request_changes(
    owner: Owner,
    repo: Repo,
    number: Number,
    payload: Annotated[RequestChangesRequest, Body()],
    request: Request,
    user: WebUser,
) -> BaseModel:
    """Submit a "request changes" review with a body, as the user."""

    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        await _assert_head(gh, owner, repo, number, payload.expected_head_sha)
        review = await gh.create_review(
            owner,
            repo,
            number,
            event="REQUEST_CHANGES",
            body=payload.body,
            commit_id=payload.expected_head_sha,
        )
        return _review_response(review)

    return await _run_action(
        request,
        user,
        action="request_changes",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={
            "expected_head_sha": payload.expected_head_sha,
            "body_chars": len(payload.body),
        },
        fn=fn,
        simulate=lambda: ReviewResponse(
            state="CHANGES_REQUESTED", commit_id=payload.expected_head_sha, dry_run=True
        ),
    )


@github_user_router.post("/prs/{owner}/{repo}/{number}/comments", response_model=CommentResponse)
async def comment_on_pr(
    owner: Owner,
    repo: Repo,
    number: Number,
    payload: Annotated[CommentRequest, Body()],
    request: Request,
    user: WebUser,
) -> BaseModel:
    """Post a conversation comment as the user."""

    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        comment = await gh.create_issue_comment(owner, repo, number, payload.body)
        return (
            CommentResponse(
                comment_id=comment.get("id"),
                node_id=comment.get("node_id"),
                html_url=comment.get("html_url"),
            ),
            {"comment_id": comment.get("id")},
        )

    return await _run_action(
        request,
        user,
        action="comment",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={"body_chars": len(payload.body)},
        fn=fn,
        simulate=lambda: CommentResponse(dry_run=True),
    )


@github_user_router.post(
    "/prs/{owner}/{repo}/{number}/threads/{thread_id}/replies", response_model=CommentResponse
)
async def reply_to_thread(
    owner: Owner,
    repo: Repo,
    number: Number,
    thread_id: ThreadId,
    payload: Annotated[CommentRequest, Body()],
    request: Request,
    user: WebUser,
) -> BaseModel:
    """Reply to a review thread (GraphQL thread node id) as the user."""

    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        await _assert_thread_in_pr(gh, thread_id, owner, repo, number)
        reply = await gh.reply_to_thread(thread_id, payload.body)
        return (
            CommentResponse(
                comment_id=reply.get("comment_id"),
                node_id=reply.get("node_id"),
                html_url=reply.get("html_url"),
            ),
            {"comment_id": reply.get("comment_id")},
        )

    return await _run_action(
        request,
        user,
        action="reply",
        owner=owner,
        repo=repo,
        number=number,
        target=thread_id,
        base_detail={"body_chars": len(payload.body)},
        fn=fn,
        simulate=lambda: CommentResponse(dry_run=True),
    )


async def _set_thread(
    request: Request,
    user: Any,
    *,
    owner: str,
    repo: str,
    number: int,
    thread_id: str,
    resolved: bool,
) -> BaseModel:
    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        await _assert_thread_in_pr(gh, thread_id, owner, repo, number)
        is_resolved = await gh.set_thread_resolved(thread_id, resolved=resolved)
        return ThreadResponse(thread_id=thread_id, is_resolved=is_resolved), {
            "is_resolved": is_resolved
        }

    return await _run_action(
        request,
        user,
        action="resolve_thread" if resolved else "unresolve_thread",
        owner=owner,
        repo=repo,
        number=number,
        target=thread_id,
        base_detail={},
        fn=fn,
        simulate=lambda: ThreadResponse(thread_id=thread_id, is_resolved=resolved, dry_run=True),
    )


@github_user_router.post(
    "/prs/{owner}/{repo}/{number}/threads/{thread_id}/resolve", response_model=ThreadResponse
)
async def resolve_thread(
    owner: Owner, repo: Repo, number: Number, thread_id: ThreadId, request: Request, user: WebUser
) -> BaseModel:
    """Resolve a review thread as the user."""
    return await _set_thread(
        request, user, owner=owner, repo=repo, number=number, thread_id=thread_id, resolved=True
    )


@github_user_router.post(
    "/prs/{owner}/{repo}/{number}/threads/{thread_id}/unresolve", response_model=ThreadResponse
)
async def unresolve_thread(
    owner: Owner, repo: Repo, number: Number, thread_id: ThreadId, request: Request, user: WebUser
) -> BaseModel:
    """Unresolve a review thread as the user."""
    return await _set_thread(
        request, user, owner=owner, repo=repo, number=number, thread_id=thread_id, resolved=False
    )


@github_user_router.post("/prs/{owner}/{repo}/{number}/reviewers", response_model=ReviewersResponse)
async def request_reviewers(
    owner: Owner,
    repo: Repo,
    number: Number,
    payload: Annotated[ReviewersRequest, Body()],
    request: Request,
    user: WebUser,
) -> BaseModel:
    """Request reviews from users and/or teams, as the user."""
    if not payload.reviewers and not payload.team_reviewers:
        raise _error(422, "no_reviewers", "Name at least one reviewer or team.")

    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        pull = await gh.request_reviewers(
            owner,
            repo,
            number,
            reviewers=payload.reviewers,
            team_reviewers=payload.team_reviewers,
        )
        users = [
            str(r.get("login")) for r in pull.get("requested_reviewers") or [] if r.get("login")
        ]
        teams = [str(t.get("slug")) for t in pull.get("requested_teams") or [] if t.get("slug")]
        return ReviewersResponse(requested_reviewers=users, requested_teams=teams), {}

    return await _run_action(
        request,
        user,
        action="request_reviewers",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={"reviewers": payload.reviewers, "team_reviewers": payload.team_reviewers},
        fn=fn,
        simulate=lambda: ReviewersResponse(
            requested_reviewers=payload.reviewers,
            requested_teams=payload.team_reviewers,
            dry_run=True,
        ),
    )


async def _set_draft(
    request: Request, user: Any, *, owner: str, repo: str, number: int, draft: bool
) -> BaseModel:
    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        pull = await gh.get_pull(owner, repo, number)
        node_id = pull.get("node_id")
        if not node_id:
            raise _Rejected(404, "github_not_found", "GitHub did not return the pull request.")
        if pull.get("state") != "open":
            raise _Rejected(409, "pr_not_open", "The pull request is closed.")
        is_draft = await gh.set_draft(str(node_id), draft=draft)
        return DraftResponse(is_draft=is_draft), {"is_draft": is_draft}

    return await _run_action(
        request,
        user,
        action="convert_to_draft" if draft else "ready_for_review",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={},
        fn=fn,
        simulate=lambda: DraftResponse(is_draft=draft, dry_run=True),
    )


@github_user_router.post("/prs/{owner}/{repo}/{number}/draft", response_model=DraftResponse)
async def convert_to_draft(
    owner: Owner, repo: Repo, number: Number, request: Request, user: WebUser
) -> BaseModel:
    """Convert the pull request to a draft, as the user."""
    return await _set_draft(request, user, owner=owner, repo=repo, number=number, draft=True)


@github_user_router.post(
    "/prs/{owner}/{repo}/{number}/ready-for-review", response_model=DraftResponse
)
async def ready_for_review(
    owner: Owner, repo: Repo, number: Number, request: Request, user: WebUser
) -> BaseModel:
    """Mark a draft pull request ready for review, as the user."""
    return await _set_draft(request, user, owner=owner, repo=repo, number=number, draft=False)


async def _set_state(
    request: Request, user: Any, *, owner: str, repo: str, number: int, state: str
) -> BaseModel:
    async def fn(gh: GitHubUserClient) -> tuple[BaseModel, dict[str, Any]]:
        pull = await gh.set_state(owner, repo, number, state)
        new_state = str(pull.get("state") or state)
        return StateResponse(state=new_state), {"state": new_state}

    return await _run_action(
        request,
        user,
        action="close" if state == "closed" else "reopen",
        owner=owner,
        repo=repo,
        number=number,
        target=None,
        base_detail={},
        fn=fn,
        simulate=lambda: StateResponse(state=state, dry_run=True),
    )


@github_user_router.post("/prs/{owner}/{repo}/{number}/close", response_model=StateResponse)
async def close_pr(
    owner: Owner, repo: Repo, number: Number, request: Request, user: WebUser
) -> BaseModel:
    """Close the pull request without merging, as the user."""
    return await _set_state(request, user, owner=owner, repo=repo, number=number, state="closed")


@github_user_router.post("/prs/{owner}/{repo}/{number}/reopen", response_model=StateResponse)
async def reopen_pr(
    owner: Owner, repo: Repo, number: Number, request: Request, user: WebUser
) -> BaseModel:
    """Reopen a closed pull request, as the user."""
    return await _set_state(request, user, owner=owner, repo=repo, number=number, state="open")
