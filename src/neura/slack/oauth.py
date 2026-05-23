"""Slack OAuth 2.0 V2 flow helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from neura.slack.errors import SlackAPIError, SlackAuthError

logger = structlog.get_logger(__name__)

_SLACK_AUTH_URL = "https://slack.com/oauth/v2/authorize"
_SLACK_TOKEN_URL = "https://slack.com/api/oauth.v2.access"
_DEFAULT_BOT_SCOPES = (
    "channels:read,chat:write,groups:read,im:history,im:read,im:write,"
    "mpim:read,reactions:read,reactions:write,users:read,users:read.email"
)
_DEFAULT_USER_SCOPES = ""


class SlackOAuth:
    """Handle Slack OAuth 2.0 V2 authorization code flow."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        bot_scopes: str = "",
        user_scopes: str = "",
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._bot_scopes = bot_scopes or _DEFAULT_BOT_SCOPES
        self._user_scopes = user_scopes if user_scopes is not None else _DEFAULT_USER_SCOPES

    def get_authorize_url(self, state: str) -> str:
        """Build the Slack OAuth V2 authorize URL."""
        params: dict[str, str] = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "scope": self._bot_scopes,
            "state": state,
        }
        if self._user_scopes:
            params["user_scope"] = self._user_scopes
        return f"{_SLACK_AUTH_URL}?{urlencode(params)}"

    async def exchange_code(self, code: str) -> dict[str, Any]:
        """Exchange an authorization code for access tokens.

        Returns dict with Slack's V2 OAuth response including:
        - access_token (bot token, xoxb-...)
        - authed_user.access_token (user token, xoxp-..., if user_scopes requested)
        - team.id, team.name
        - scope, authed_user.scope
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                _SLACK_TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
            )

            if response.status_code == 401:
                raise SlackAuthError("Invalid client credentials or authorization code")

            if response.status_code >= 400:
                raise SlackAPIError(
                    f"Token exchange failed: {response.text}",
                    status_code=response.status_code,
                )

            data = response.json()

            # Slack returns {"ok": false, "error": "..."} on failure even with 200
            if not data.get("ok"):
                error_code = data.get("error", "unknown_error")
                raise SlackAPIError(
                    f"Slack OAuth error: {error_code}",
                    status_code=response.status_code,
                    code=error_code,
                )

            return data
