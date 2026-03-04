"""Tests for Linear OAuth flow."""

from __future__ import annotations

import httpx
import pytest
import respx

from neura.linear.errors import LinearAPIError, LinearAuthError
from neura.linear.oauth import LinearOAuth


@pytest.fixture
def oauth() -> LinearOAuth:
    return LinearOAuth(
        client_id="test-client-id",
        client_secret="test-client-secret",
        redirect_uri="https://app.test/callback",
    )


class TestGetAuthorizeUrl:
    def test_builds_url(self, oauth: LinearOAuth) -> None:
        url = oauth.get_authorize_url("random-state")
        assert "linear.app/oauth/authorize" in url
        assert "client_id=test-client-id" in url
        assert "redirect_uri=" in url
        assert "state=random-state" in url
        assert "response_type=code" in url
        assert "scope=read%2Cwrite" in url

    def test_includes_prompt(self, oauth: LinearOAuth) -> None:
        url = oauth.get_authorize_url("s1")
        assert "prompt=consent" in url


class TestExchangeCode:
    @respx.mock
    async def test_successful_exchange(self, oauth: LinearOAuth) -> None:
        respx.post("https://api.linear.app/oauth/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "lin_token_abc",
                    "refresh_token": "lin_refresh_abc",
                    "expires_in": 3600,
                    "scope": "read,write",
                    "token_type": "Bearer",
                },
            )
        )
        result = await oauth.exchange_code("auth-code-123")
        assert result["access_token"] == "lin_token_abc"
        assert result["refresh_token"] == "lin_refresh_abc"

    @respx.mock
    async def test_invalid_code(self, oauth: LinearOAuth) -> None:
        respx.post("https://api.linear.app/oauth/token").mock(
            return_value=httpx.Response(401, text="Invalid code")
        )
        with pytest.raises(LinearAuthError):
            await oauth.exchange_code("bad-code")

    @respx.mock
    async def test_server_error(self, oauth: LinearOAuth) -> None:
        respx.post("https://api.linear.app/oauth/token").mock(
            return_value=httpx.Response(500, text="Internal error")
        )
        with pytest.raises(LinearAPIError, match="Token exchange failed"):
            await oauth.exchange_code("code")


class TestRefreshToken:
    @respx.mock
    async def test_successful_refresh(self, oauth: LinearOAuth) -> None:
        respx.post("https://api.linear.app/oauth/token").mock(
            return_value=httpx.Response(
                200,
                json={
                    "access_token": "new_token",
                    "refresh_token": "new_refresh",
                    "expires_in": 3600,
                },
            )
        )
        result = await oauth.refresh_token("old_refresh")
        assert result["access_token"] == "new_token"

    @respx.mock
    async def test_invalid_refresh(self, oauth: LinearOAuth) -> None:
        respx.post("https://api.linear.app/oauth/token").mock(
            return_value=httpx.Response(401, text="Invalid refresh token")
        )
        with pytest.raises(LinearAuthError, match="Invalid refresh token"):
            await oauth.refresh_token("bad_refresh")
