"""Tests for GitHub App authentication: JWT minting and installation token caching."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from neura.errors import CredentialDecryptionError
from neura.github.app_auth import (
    get_installation_token,
    list_app_installations,
    load_app_credentials,
    mint_app_jwt,
    set_config_repo_getter,
)
from neura.github.client import GitHubAPIError

_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE_KEY_PEM = _RSA_KEY.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("utf-8")
_PUBLIC_KEY_PEM = (
    _RSA_KEY.public_key()
    .public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    .decode("utf-8")
)


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    set_config_repo_getter(None)
    yield
    get_settings.cache_clear()
    set_config_repo_getter(None)


def _set_app_credentials(monkeypatch: pytest.MonkeyPatch, *, app_id: str = "12345") -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
    monkeypatch.setenv("GITHUB_APP_ID", app_id)
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", _PRIVATE_KEY_PEM)


def _make_redis_mock(
    *,
    cached_value: bytes | None = None,
    ttl: int = 0,
) -> AsyncMock:
    redis = AsyncMock()
    redis.get = AsyncMock(return_value=cached_value)
    redis.ttl = AsyncMock(return_value=ttl)
    redis.setex = AsyncMock(return_value=True)
    redis.aclose = AsyncMock(return_value=None)
    return redis


def test_mint_app_jwt_payload() -> None:
    before = int(time.time())
    token = mint_app_jwt(app_id="12345", private_key=_PRIVATE_KEY_PEM)
    after = int(time.time())

    decoded: dict[str, Any] = jwt.decode(
        token,
        _PUBLIC_KEY_PEM,
        algorithms=["RS256"],
        options={"verify_iat": False},
    )

    assert decoded["iss"] == "12345"
    assert decoded["exp"] - decoded["iat"] == 600
    assert before - 60 <= decoded["iat"] <= after - 60


async def test_load_app_credentials_missing_app_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("GITHUB_APP_ID", "")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", _PRIVATE_KEY_PEM)

    with pytest.raises(CredentialDecryptionError, match="GITHUB_APP_ID"):
        await load_app_credentials()


async def test_load_app_credentials_missing_private_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "")

    with pytest.raises(CredentialDecryptionError, match="GITHUB_APP_PRIVATE_KEY"):
        await load_app_credentials()


async def test_load_app_credentials_db_takes_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("GITHUB_APP_ID", "env-id")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "env-key-not-used")

    repo = AsyncMock()
    repo.get = AsyncMock(
        return_value={"app_id": "db-id", "private_key": "encrypted-blob"},
    )
    set_config_repo_getter(lambda: repo)

    with patch(
        "neura.github.crypto.decrypt_token",
        return_value=_PRIVATE_KEY_PEM,
    ):
        app_id, private_key = await load_app_credentials()

    assert app_id == "db-id"
    assert private_key == _PRIVATE_KEY_PEM


async def test_load_app_credentials_falls_back_when_db_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_app_credentials(monkeypatch, app_id="env-id")
    repo = AsyncMock()
    repo.get = AsyncMock(return_value=None)
    set_config_repo_getter(lambda: repo)

    app_id, private_key = await load_app_credentials()
    assert app_id == "env-id"
    assert private_key == _PRIVATE_KEY_PEM


@respx.mock
async def test_get_installation_token_cache_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_app_credentials(monkeypatch)
    redis_mock = _make_redis_mock(cached_value=b"cached-token-xyz", ttl=2400)

    route = respx.post("https://api.github.com/app/installations/42/access_tokens").mock(
        return_value=httpx.Response(200, json={"token": "should-not-be-used"})
    )

    with patch("redis.asyncio.Redis.from_url", return_value=redis_mock):
        token = await get_installation_token(42)

    assert token == "cached-token-xyz"
    assert not route.called
    redis_mock.setex.assert_not_called()
    redis_mock.aclose.assert_awaited_once()


@respx.mock
async def test_get_installation_token_cache_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_app_credentials(monkeypatch)
    redis_mock = _make_redis_mock(cached_value=None)

    route = respx.post("https://api.github.com/app/installations/42/access_tokens").mock(
        return_value=httpx.Response(
            200,
            json={"token": "ghs_xxx", "expires_at": "2026-04-26T01:00:00Z"},
        )
    )

    with patch("redis.asyncio.Redis.from_url", return_value=redis_mock):
        token = await get_installation_token(42)

    assert token == "ghs_xxx"
    assert route.called
    redis_mock.setex.assert_awaited_once()
    cache_key, ttl, value = redis_mock.setex.await_args.args
    assert cache_key == "github:app:install_token:42"
    assert ttl == 2700
    assert value == "ghs_xxx"


@respx.mock
async def test_get_installation_token_cache_hit_skips_ttl_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cache TTL is short enough that presence implies freshness — no TTL round-trip."""
    _set_app_credentials(monkeypatch)
    redis_mock = _make_redis_mock(cached_value=b"cached-token")

    with patch("redis.asyncio.Redis.from_url", return_value=redis_mock):
        await get_installation_token(42)

    redis_mock.ttl.assert_not_called()


@respx.mock
async def test_get_installation_token_github_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_app_credentials(monkeypatch)
    redis_mock = _make_redis_mock(cached_value=None)

    respx.post("https://api.github.com/app/installations/42/access_tokens").mock(
        return_value=httpx.Response(404, text="Not Found")
    )

    with (
        patch("redis.asyncio.Redis.from_url", return_value=redis_mock),
        pytest.raises(GitHubAPIError) as exc_info,
    ):
        await get_installation_token(42)

    assert exc_info.value.status_code == 404
    redis_mock.setex.assert_not_called()
    redis_mock.aclose.assert_awaited_once()


@respx.mock
async def test_list_app_installations_success(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_app_credentials(monkeypatch)
    payload = [
        {"id": 1, "account": {"login": "octocat"}},
        {"id": 2, "account": {"login": "hubot"}},
    ]
    route = respx.get("https://api.github.com/app/installations").mock(
        return_value=httpx.Response(200, json=payload)
    )

    result = await list_app_installations()

    assert result == payload
    assert route.called
    request = route.calls.last.request
    assert request.headers["Authorization"].startswith("Bearer ")


@respx.mock
async def test_list_app_installations_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_app_credentials(monkeypatch)
    respx.get("https://api.github.com/app/installations").mock(
        return_value=httpx.Response(401, text="Bad credentials")
    )

    with pytest.raises(GitHubAPIError) as exc_info:
        await list_app_installations()

    assert exc_info.value.status_code == 401
