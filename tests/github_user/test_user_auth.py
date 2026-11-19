"""Tests for :mod:`neura.github.user_auth` (GitHub App user access tokens). No network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from neura.github import user_auth
from neura.github.crypto import encrypt_token
from tests.github_user.conftest import CLIENT_ID, CLIENT_SECRET

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
CREDS = user_auth.AppOAuthCredentials(client_id=CLIENT_ID, client_secret=CLIENT_SECRET)


def test_pkce_challenge_matches_rfc7636_appendix_b() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert user_auth.pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_new_pkce_pair_is_random_and_valid_length() -> None:
    v1, c1 = user_auth.new_pkce_pair()
    v2, _ = user_auth.new_pkce_pair()
    assert v1 != v2
    assert 43 <= len(v1) <= 128
    assert c1 == user_auth.pkce_challenge(v1)


def test_authorize_url_uses_fixed_callback_and_s256() -> None:
    url = user_auth.authorize_url(client_id=CLIENT_ID, state="st", code_challenge="ch")
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == user_auth.GITHUB_AUTHORIZE_URL
    query = parse_qs(parsed.query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == ["https://api.neura.test/api/github-user/connect/callback"]
    assert query["state"] == ["st"]
    assert query["code_challenge"] == ["ch"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["allow_signup"] == ["false"]
    assert "scope" not in query  # GitHub Apps ignore scope; permissions come from the App


def test_token_set_repr_hides_tokens() -> None:
    tokens = user_auth.UserTokenSet(
        access_token="ghu_secret_access",
        access_token_expires_at=NOW,
        refresh_token="ghr_secret_refresh",
        refresh_token_expires_at=NOW,
    )
    assert "ghu_secret_access" not in repr(tokens)
    assert "ghr_secret_refresh" not in repr(tokens)
    assert CLIENT_SECRET not in repr(CREDS)


@respx.mock
async def test_exchange_code_sends_verifier_and_parses_expiry() -> None:
    route = respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": "ghu_new",
                "expires_in": 28800,
                "refresh_token": "ghr_new",
                "refresh_token_expires_in": 15897600,
                "token_type": "bearer",
                "scope": "",
            },
        )
    )
    tokens = await user_auth.exchange_code(creds=CREDS, code="c0de", code_verifier="ver", now=NOW)
    sent = parse_qs(route.calls.last.request.content.decode())
    assert sent["code_verifier"] == ["ver"]
    assert sent["code"] == ["c0de"]
    assert sent["client_id"] == [CLIENT_ID]
    assert sent["redirect_uri"] == ["https://api.neura.test/api/github-user/connect/callback"]
    assert tokens.access_token == "ghu_new"
    assert tokens.refresh_token == "ghr_new"
    assert tokens.access_token_expires_at == NOW + timedelta(hours=8)
    assert tokens.refresh_token_expires_at == NOW + timedelta(seconds=15897600)


@respx.mock
async def test_non_expiring_token_has_no_expiry_or_refresh() -> None:
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "ghu_forever"})
    )
    tokens = await user_auth.exchange_code(creds=CREDS, code="c", code_verifier="v", now=NOW)
    assert tokens.access_token_expires_at is None
    assert tokens.refresh_token is None


@respx.mock
async def test_oauth_error_body_raises_code_without_description() -> None:
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"error": "bad_verification_code", "error_description": "code ghu_leaky expired"},
        )
    )
    with pytest.raises(user_auth.GitHubUserAuthError) as info:
        await user_auth.exchange_code(creds=CREDS, code="c", code_verifier="v")
    assert info.value.code == "bad_verification_code"
    assert "ghu_leaky" not in str(info.value)


@respx.mock
async def test_refresh_sends_refresh_grant() -> None:
    route = respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200, json={"access_token": "ghu_2", "expires_in": 28800, "refresh_token": "ghr_2"}
        )
    )
    tokens = await user_auth.refresh_tokens(creds=CREDS, refresh_token="ghr_1", now=NOW)
    sent = parse_qs(route.calls.last.request.content.decode())
    assert sent["grant_type"] == ["refresh_token"]
    assert sent["refresh_token"] == ["ghr_1"]
    assert sent["client_secret"] == [CLIENT_SECRET]
    assert tokens.access_token == "ghu_2"


@respx.mock
async def test_token_endpoint_http_error_and_network_error() -> None:
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=httpx.Response(500, text="boom"))
    with pytest.raises(user_auth.GitHubUserAuthError) as info:
        await user_auth.refresh_tokens(creds=CREDS, refresh_token="ghr_1")
    assert info.value.code == "token_endpoint_failed"
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(user_auth.GitHubUserAuthError) as info:
        await user_auth.refresh_tokens(creds=CREDS, refresh_token="ghr_1")
    assert info.value.code == "github_unreachable"


@respx.mock
async def test_fetch_identity() -> None:
    route = respx.get("https://api.github.com/user").mock(
        return_value=httpx.Response(200, json={"login": "octocat", "id": 583231})
    )
    identity = await user_auth.fetch_identity("ghu_tok")
    assert identity == user_auth.GitHubUserIdentity(id=583231, login="octocat")
    assert route.calls.last.request.headers["Authorization"] == "Bearer ghu_tok"


@respx.mock
async def test_fetch_identity_rejects_failures() -> None:
    respx.get("https://api.github.com/user").mock(return_value=httpx.Response(401, json={}))
    with pytest.raises(user_auth.GitHubUserAuthError):
        await user_auth.fetch_identity("ghu_tok")


@respx.mock
async def test_revoke_grant_uses_basic_auth_and_returns_status() -> None:
    route = respx.delete(f"https://api.github.com/applications/{CLIENT_ID}/grant").mock(
        return_value=httpx.Response(204)
    )
    assert await user_auth.revoke_grant(creds=CREDS, access_token="ghu_tok") is True
    request = route.calls.last.request
    assert request.headers["Authorization"].startswith("Basic ")
    assert b"ghu_tok" in request.content
    route.mock(return_value=httpx.Response(422, json={"message": "bad"}))
    assert await user_auth.revoke_grant(creds=CREDS, access_token="ghu_tok") is False
    route.mock(side_effect=httpx.ConnectError("down"))
    assert await user_auth.revoke_grant(creds=CREDS, access_token="ghu_tok") is False


@respx.mock
async def test_revoke_token_targets_the_token_endpoint_not_the_grant() -> None:
    token = respx.delete(f"https://api.github.com/applications/{CLIENT_ID}/token").mock(
        return_value=httpx.Response(204)
    )
    grant = respx.delete(f"https://api.github.com/applications/{CLIENT_ID}/grant").mock(
        return_value=httpx.Response(204)
    )
    assert await user_auth.revoke_token(creds=CREDS, access_token="ghu_one") is True
    assert grant.call_count == 0
    request = token.calls.last.request
    assert request.headers["Authorization"].startswith("Basic ")
    assert b"ghu_one" in request.content
    token.mock(return_value=httpx.Response(404))
    assert await user_auth.revoke_token(creds=CREDS, access_token="ghu_one") is False
    token.mock(side_effect=httpx.ConnectError("down"))
    assert await user_auth.revoke_token(creds=CREDS, access_token="ghu_one") is False


async def test_credentials_prefer_db_config_then_env() -> None:
    repo = SimpleNamespace(
        get=AsyncMock(
            return_value={"client_id": "Iv1.fromdb", "client_secret": encrypt_token("db-secret")}
        )
    )
    user_auth.set_config_repo_getter(lambda: repo)
    creds = await user_auth.load_app_oauth_credentials()
    assert creds == user_auth.AppOAuthCredentials(client_id="Iv1.fromdb", client_secret="db-secret")

    repo.get = AsyncMock(return_value=None)
    creds = await user_auth.load_app_oauth_credentials()
    assert creds.client_id == CLIENT_ID


async def test_credentials_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_APP_CLIENT_SECRET", "")
    get_settings.cache_clear()
    with pytest.raises(user_auth.GitHubUserAuthNotConfigured):
        await user_auth.load_app_oauth_credentials()


async def test_credentials_undecryptable_db_secret_is_not_configured() -> None:
    repo = SimpleNamespace(
        get=AsyncMock(return_value={"client_id": "Iv1.fromdb", "client_secret": "not-fernet"})
    )
    user_auth.set_config_repo_getter(lambda: repo)
    with pytest.raises(user_auth.GitHubUserAuthNotConfigured):
        await user_auth.load_app_oauth_credentials()
