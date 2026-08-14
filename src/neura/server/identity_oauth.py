"""Identity-only Slack + GitHub OAuth for ``user_identity_links``.

One-click popups prove the signed-in Neura user owns a GitHub login or
Slack identity. Tokens are exchanged, identity is read, then discarded.
Writes go to ``user_identity_links`` so workbench fan-out can resolve
GitHub assignees to Slack DMs.
"""

from __future__ import annotations

import html
import json
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog
from fastapi import HTTPException

from neura.config import get_settings

logger = structlog.get_logger(__name__)

_STATE_TTL_SECONDS = 600
_HTTP_TIMEOUT = 20.0
_ALLOWED_PROVIDERS = frozenset({"github", "slack"})
_PENDING_PREFIX = "pending:"

_GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
_GITHUB_TOKEN = "https://github.com/login/oauth/access_token"
_GITHUB_USER = "https://api.github.com/user"
_GITHUB_EMAILS = "https://api.github.com/user/emails"

_SLACK_AUTHORIZE = "https://slack.com/openid/connect/authorize"
_SLACK_TOKEN = "https://slack.com/api/openid.connect.token"


def allowed_email_domain() -> str:
    return (get_settings().IDENTITY_EMAIL_DOMAIN or "abhirupghosh.com").strip().lower()


def require_company_email(email: str | None) -> str:
    """Reject anything that is not a verified ``@abhirupghosh.com`` (or configured) address."""
    domain = allowed_email_domain()
    value = (email or "").strip().lower()
    if not value.endswith(f"@{domain}"):
        raise HTTPException(
            status_code=403,
            detail=f"Only @{domain} accounts can connect Slack or GitHub.",
        )
    return value


def _frontend_origin() -> str:
    settings = get_settings()
    return (settings.FRONTEND_PUBLIC_URL or settings.APP_PUBLIC_BASE_URL or "").rstrip("/")


_OAUTH_COOKIE = "neura_id_oauth"


def identity_api_public_base() -> str:
    """Stable public API origin for OAuth redirect_uri (not X-Forwarded-Host)."""
    settings = get_settings()
    base = (settings.IDENTITY_OAUTH_PUBLIC_BASE or "").strip().rstrip("/")
    return base or "https://api.neura.abhirupghosh.com"


def callback_url(request_base: str, provider: str) -> str:
    del request_base
    return f"{identity_api_public_base()}/api/identities/{provider}/callback"


def launch_url(provider: str, state: str) -> str:
    return f"{identity_api_public_base()}/api/identities/{provider}/launch?state={state}"


def authorize_url(*, provider: str, state: str, redirect_uri: str) -> str:
    settings = get_settings()
    if provider == "github":
        client_id = settings.GITHUB_OAUTH_CLIENT_ID.strip()
        if not client_id:
            raise HTTPException(503, "GitHub identity OAuth is not configured")
        return f"{_GITHUB_AUTHORIZE}?" + urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": "read:user user:email",
                "state": state,
                "allow_signup": "false",
            }
        )
    if provider == "slack":
        client_id = settings.SLACK_OAUTH_CLIENT_ID.strip()
        if not client_id:
            raise HTTPException(503, "Slack identity OAuth is not configured")
        return f"{_SLACK_AUTHORIZE}?" + urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
            }
        )
    raise HTTPException(404, f"Unknown identity provider {provider}")


def is_csrf_handoff_state(state: str) -> bool:
    """Public launch/callback state must not alias a pending-confirm key."""
    return bool(state) and not state.startswith(_PENDING_PREFIX)


async def store_pending(token: str, payload: dict[str, Any]) -> None:
    await store_state(f"{_PENDING_PREFIX}{token}", payload)


async def peek_pending(token: str) -> dict[str, Any] | None:
    return await peek_state(f"{_PENDING_PREFIX}{token}")


async def consume_pending(token: str) -> dict[str, Any] | None:
    return await consume_state(f"{_PENDING_PREFIX}{token}")


def frontend_confirm_url(token: str) -> str:
    """Land on Settings with the token in the hash (not query/Referer/logs)."""
    origin = _frontend_origin() or "https://neura.abhirupghosh.com"
    return f"{origin}/settings#identity_pending={token}"


async def store_state(state: str, payload: dict[str, Any]) -> None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        from neura.redis_keys import identity_oauth_state

        await redis.setex(identity_oauth_state(state), _STATE_TTL_SECONDS, json.dumps(payload))
    finally:
        await redis.aclose()


async def peek_state(state: str) -> dict[str, Any] | None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        from neura.redis_keys import identity_oauth_state

        raw = await redis.get(identity_oauth_state(state))
    finally:
        await redis.aclose()
    return _decode_state(raw)


async def consume_state(state: str) -> dict[str, Any] | None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        from neura.redis_keys import identity_oauth_state

        raw = await redis.getdel(identity_oauth_state(state))
    finally:
        await redis.aclose()
    return _decode_state(raw)


def _decode_state(raw: Any) -> dict[str, Any] | None:
    if not raw:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def new_state() -> str:
    return secrets.token_urlsafe(24)


def oauth_cookie_name() -> str:
    return _OAUTH_COOKIE


def attach_oauth_cookie(response: Any, state: str) -> None:
    """Bind the completing browser to ``state`` (login-CSRF guard)."""
    secure = identity_api_public_base().startswith("https://")
    response.set_cookie(
        _OAUTH_COOKIE,
        state,
        max_age=_STATE_TTL_SECONDS,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/api/identities",
    )


async def exchange_github(code: str, redirect_uri: str) -> tuple[str, str | None]:
    """Return (github_login, verified company email). Discards the token."""
    settings = get_settings()
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        token_resp = await client.post(
            _GITHUB_TOKEN,
            headers={"Accept": "application/json"},
            data={
                "client_id": settings.GITHUB_OAUTH_CLIENT_ID,
                "client_secret": settings.GITHUB_OAUTH_CLIENT_SECRET,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        token_resp.raise_for_status()
        token = (token_resp.json() or {}).get("access_token")
        if not token:
            raise HTTPException(400, "GitHub did not return an access token")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        user_resp = await client.get(_GITHUB_USER, headers=headers)
        user_resp.raise_for_status()
        login = str((user_resp.json() or {}).get("login") or "").strip()
        if not login:
            raise HTTPException(400, "GitHub account has no login")
        email_resp = await client.get(_GITHUB_EMAILS, headers=headers)
        email_resp.raise_for_status()
        emails = email_resp.json() if isinstance(email_resp.json(), list) else []
    domain = allowed_email_domain()
    company: str | None = None
    for row in emails:
        if not isinstance(row, dict):
            continue
        addr = str(row.get("email") or "").strip().lower()
        if row.get("verified") and addr.endswith(f"@{domain}"):
            company = addr
            break
    if company is None:
        raise HTTPException(
            status_code=403,
            detail=f"GitHub account must have a verified @{domain} email.",
        )
    return login, company


async def exchange_slack(code: str, redirect_uri: str) -> tuple[str, str | None]:
    """Return (slack_user_id, email). Discards the token."""
    settings = get_settings()
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        token_resp = await client.post(
            _SLACK_TOKEN,
            data={
                "client_id": settings.SLACK_OAUTH_CLIENT_ID,
                "client_secret": settings.SLACK_OAUTH_CLIENT_SECRET,
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        token_resp.raise_for_status()
        body = token_resp.json() or {}
    if not body.get("ok"):
        raise HTTPException(400, f"Slack identity exchange failed: {body.get('error')}")
    claims = _jwt_claims(str(body.get("id_token") or ""))
    ident = claims.get("https://slack.com/user_id")
    email = claims.get("email")
    slack_user_id = str(ident or "").strip()
    if not slack_user_id:
        raise HTTPException(400, "Slack did not return a user id")
    if not email:
        raise HTTPException(400, "Slack did not return an email")
    if claims.get("email_verified") is not True:
        raise HTTPException(403, "Slack email is not verified")
    return slack_user_id, str(email).strip().lower()


def _jwt_claims(token: str) -> dict[str, Any]:
    """Decode a JWT payload without verifying. Token just arrived over Slack HTTPS."""
    import base64

    parts = token.split(".")
    if len(parts) < 2:
        return {}
    padded = parts[1] + ("=" * (-len(parts[1]) % 4))
    try:
        parsed = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _script_safe_json(value: Any) -> str:
    """JSON that cannot close a surrounding ``<script>`` tag.

    ``json.dumps`` leaves ``<`` / ``>`` / ``&`` intact, so a message of
    ``</script><script>...`` would become unauthenticated XSS.
    """
    return (
        json.dumps(value)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def oauth_error_message(error: str | None) -> str:
    """Map a provider ``?error=`` code to a fixed string. Never echo the query."""
    if (error or "").strip().lower() == "access_denied":
        return "Authorization was cancelled"
    if error:
        return "Authorization failed"
    return "Authorization was cancelled"


def popup_html(*, provider: str, ok: bool, message: str) -> str:
    origin = html.escape(_frontend_origin() or "*", quote=True)
    payload = _script_safe_json(
        {
            "source": "neura-identity",
            "provider": provider,
            "ok": ok,
            "message": message,
        }
    )
    safe_msg = html.escape(message)
    return f"""<!doctype html>
<title>{"Connected" if ok else "Could not connect"}</title>
<p>{safe_msg}</p>
<script>
const payload = {payload};
const origin = "{origin}";
if (window.opener) {{
  window.opener.postMessage(payload, origin);
}}
window.close();
</script>
"""


def assert_provider(provider: str) -> str:
    if provider not in _ALLOWED_PROVIDERS:
        raise HTTPException(404, f"Unknown identity provider {provider}")
    return provider
