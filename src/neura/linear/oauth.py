"""Linear OAuth 2.0 flow helpers."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from neura.linear.errors import LinearAPIError, LinearAuthError

logger = structlog.get_logger(__name__)

_LINEAR_AUTH_URL = "https://linear.app/oauth/authorize"
_LINEAR_TOKEN_URL = "https://api.linear.app/oauth/token"
_DEFAULT_SCOPES = "read,write"


class LinearOAuth:
    """Handle Linear OAuth 2.0 authorization code flow."""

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

    def get_authorize_url(self, state: str) -> str:
        """Build the Linear OAuth authorize URL.

        Args:
            state: Random state string for CSRF protection.

        Returns:
            Full authorize URL to redirect the user to.
        """
        params = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": _DEFAULT_SCOPES,
            "state": state,
            "prompt": "consent",
        }
        return f"{_LINEAR_AUTH_URL}?{urlencode(params)}"

    async def exchange_code(self, code: str) -> dict[str, Any]:
        """Exchange an authorization code for access/refresh tokens.

        Args:
            code: The authorization code from the callback.

        Returns:
            Dict with access_token, refresh_token, expires_in, scope, token_type.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                _LINEAR_TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "redirect_uri": self._redirect_uri,
                    "code": code,
                },
            )

            if response.status_code == 401:
                raise LinearAuthError("Invalid client credentials or authorization code")

            if response.status_code >= 400:
                raise LinearAPIError(
                    f"Token exchange failed: {response.text}",
                    status_code=response.status_code,
                )

            return response.json()

    async def refresh_token(self, refresh_token_str: str) -> dict[str, Any]:
        """Refresh an expired access token.

        Args:
            refresh_token_str: The refresh token to use.

        Returns:
            Dict with new access_token, refresh_token, expires_in, scope, token_type.
        """
        async with httpx.AsyncClient() as client:
            response = await client.post(
                _LINEAR_TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": refresh_token_str,
                },
            )

            if response.status_code == 401:
                raise LinearAuthError("Invalid refresh token")

            if response.status_code >= 400:
                raise LinearAPIError(
                    f"Token refresh failed: {response.text}",
                    status_code=response.status_code,
                )

            return response.json()
