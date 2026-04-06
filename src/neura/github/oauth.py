"""GitHub OAuth 2.0 flow helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from neura.github.client import GitHubAPIError

logger = structlog.get_logger(__name__)

_GITHUB_AUTH_URL = "https://github.com/login/oauth/authorize"
_GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
_DEFAULT_SCOPES = "repo,read:user,user:email"


class GitHubOAuth:
    """Handle GitHub OAuth 2.0 authorization code flow."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri

    def get_authorize_url(self, state: str, scopes: str = "") -> str:
        """Build the GitHub OAuth authorize URL.

        Args:
            state: Random state string for CSRF protection.
            scopes: Comma-separated scope string. Falls back to default scopes.

        Returns:
            Full authorize URL to redirect the user to.
        """
        params = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "scope": scopes or _DEFAULT_SCOPES,
            "state": state,
        }
        return f"{_GITHUB_AUTH_URL}?{urlencode(params)}"

    async def exchange_code(self, code: str) -> dict[str, Any]:
        """Exchange an authorization code for an access token.

        Args:
            code: The authorization code from the callback.

        Returns:
            Dict with access_token, token_type, scope.
            GitHub tokens do not expire — no refresh_token or expires_in.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                _GITHUB_TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Accept": "application/json"},
            )

            if response.status_code >= 400:
                raise GitHubAPIError(
                    response.status_code,
                    f"Token exchange failed: {response.text}",
                )

            data = response.json()

            # GitHub returns 200 with an error field on invalid codes
            if "error" in data:
                raise GitHubAPIError(
                    401,
                    data.get("error_description", data["error"]),
                )

            return data
