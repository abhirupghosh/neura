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


def callback_url(request_base: str, provider: str) -> str:
    return f"{request_base.rstrip('/')}/api/identities/{provider}/callback"


def authorize_url(*, provider: str, state: str, redirect_uri: str) -> str:
    settings = get_settings()
    if provider == "github":
        client_id = settings.GITHUB_OAUTH_CLIENT_ID.strip()
        if not client_id:
            raise HTTPException(503, "GitHub identity OAuth is not configured")
        return (
            f"{_GITHUB_AUTHORIZE}?"
            + urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "scope": "read:user user:email",
                    "state": state,
                    "allow_signup": "false",
                }
            )
        )
    if provider == "slack":
        client_id = settings.SLACK_OAUTH_CLIENT_ID.strip()
        if not client_id:
            raise HTTPException(503, "Slack identity OAuth is not configured")
        return (
            f"{_SLACK_AUTHORIZE}?"
            + urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "openid email profile",
                    "state": state,
                }
            )
        )
    raise HTTPException(404, f"Unknown identity provider {provider}")


async def store_state(state: str, payload: dict[str, Any]) -> None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        from neura.redis_keys import identity_oauth_state

        await redis.setex(identity_oauth_state(state), _STATE_TTL_SECONDS, json.dumps(payload))
    finally:
        await redis.aclose()


async def consume_state(state: str) -> dict[str, Any] | None:
    from redis.asyncio import Redis

    redis = Redis.from_url(get_settings().REDIS_URL)
    try:
        from neura.redis_keys import identity_oauth_state

        raw = await redis.getdel(identity_oauth_state(state))
    finally:
        await redis.aclose()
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
    ident = (
        claims.get("https://slack.com/user_id")
        or body.get("id")
        or (body.get("user") or {}).get("id")
    )
    email = claims.get("email") or body.get("email") or (body.get("user") or {}).get("email")
    slack_user_id = str(ident or "").strip()
    if not slack_user_id:
        raise HTTPException(400, "Slack did not return a user id")
    return slack_user_id, str(email).strip().lower() if email else None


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


def popup_html(*, provider: str, ok: bool, message: str) -> str:
    origin = html.escape(_frontend_origin() or "*", quote=True)
    payload = json.dumps(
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
