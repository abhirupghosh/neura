"""Tests for :mod:`neura.github.repos_enumerator` (NEURA-620).

Exercises the installation-walk + per-installation repo pagination, the
dedupe across installations, the Redis cache fast-path / write-through,
the in-process fallback when Redis is absent, and the
"App not configured -> empty list" behavior.

GitHub HTTP is mocked with ``respx``; the GitHub App private key is a
freshly-generated RSA key so JWT minting in ``app_auth`` succeeds.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from neura.github import repos_enumerator
from neura.github.repos_enumerator import (
    AppAccessibleRepo,
    enumerate_app_accessible_repos,
)

_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE_KEY_PEM = _RSA_KEY.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("utf-8")

_GH = "https://api.github.com"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear settings cache, the in-proc cache, and wire App credentials."""
    from neura.config import get_settings
    from neura.github.app_auth import set_config_repo_getter

    get_settings.cache_clear()
    set_config_repo_getter(None)
    repos_enumerator._inproc_clear()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", _PRIVATE_KEY_PEM)
    yield
    get_settings.cache_clear()
    set_config_repo_getter(None)
    repos_enumerator._inproc_clear()


def _redis_mock(*, cached_value: Any = None) -> AsyncMock:
    redis = AsyncMock()
    redis.get = AsyncMock(return_value=cached_value)
    redis.setex = AsyncMock(return_value=True)
    return redis


def _repo(full_name: str, **over: Any) -> dict[str, Any]:
    base = {
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": f"desc for {full_name}",
    }
    base.update(over)
    return base


def _mock_installation_token(install_id: int) -> None:
    """Stub the installation-token mint so list_installation_repositories
    can authenticate without hitting the real token endpoint."""
    respx.post(f"{_GH}/app/installations/{install_id}/access_tokens").mock(
        return_value=httpx.Response(
            201,
            json={"token": f"ghs_token_{install_id}", "expires_at": "2099-01-01T00:00:00Z"},
        )
    )


@pytest.fixture
def _no_redis_token_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force get_installation_token to mint fresh (skip Redis cache).

    The Redis client used by ``get_installation_token`` is not the same
    object as the one passed to ``enumerate_app_accessible_repos``; we
    patch it so the token mint path is deterministic and offline.
    """

    async def _fake_get_token(installation_id: int) -> str:
        return f"ghs_token_{installation_id}"

    monkeypatch.setattr(
        "neura.github.app_auth.get_installation_token",
        _fake_get_token,
    )


# ----------------------------------------------------------------------
# Enumeration + pagination + dedupe
# ----------------------------------------------------------------------


@respx.mock
async def test_enumerates_repos_across_installations(_no_redis_token_cache: None) -> None:
    respx.get(f"{_GH}/app/installations").mock(
        return_value=httpx.Response(200, json=[{"id": 1}, {"id": 2}])
    )
    respx.get(f"{_GH}/installation/repositories").mock(
        side_effect=[
            httpx.Response(200, json={"repositories": [_repo("abhirupghosh/neura")]}),
            httpx.Response(200, json={"repositories": [_repo("abhirupghosh/pepper")]}),
        ]
    )

    repos = await enumerate_app_accessible_repos(redis=None)

    names = sorted(r.repo_full_name for r in repos)
    assert names == ["abhirupghosh/neura", "abhirupghosh/pepper"]
    by_name = {r.repo_full_name: r for r in repos}
    assert by_name["abhirupghosh/neura"].html_url == "https://github.com/abhirupghosh/neura"
    assert by_name["abhirupghosh/neura"].description == "desc for abhirupghosh/neura"
    assert by_name["abhirupghosh/neura"].installation_id == 1


@respx.mock
async def test_dedupes_repo_across_two_installations(_no_redis_token_cache: None) -> None:
    respx.get(f"{_GH}/app/installations").mock(
        return_value=httpx.Response(200, json=[{"id": 1}, {"id": 2}])
    )
    respx.get(f"{_GH}/installation/repositories").mock(
        side_effect=[
            httpx.Response(200, json={"repositories": [_repo("abhirupghosh/shared")]}),
            httpx.Response(200, json={"repositories": [_repo("abhirupghosh/shared")]}),
        ]
    )

    repos = await enumerate_app_accessible_repos(redis=None)

    assert [r.repo_full_name for r in repos] == ["abhirupghosh/shared"]
    # First installation wins the dedupe.
    assert repos[0].installation_id == 1


@respx.mock
async def test_paginates_installation_repositories(_no_redis_token_cache: None) -> None:
    respx.get(f"{_GH}/app/installations").mock(return_value=httpx.Response(200, json=[{"id": 7}]))
    next_url = f"{_GH}/installation/repositories?page=2"
    respx.get(f"{_GH}/installation/repositories").mock(
        side_effect=[
            httpx.Response(
                200,
                json={"repositories": [_repo("o/a")]},
                headers={"link": f'<{next_url}>; rel="next"'},
            ),
            httpx.Response(200, json={"repositories": [_repo("o/b")]}),
        ]
    )

    repos = await enumerate_app_accessible_repos(redis=None)

    assert sorted(r.repo_full_name for r in repos) == ["o/a", "o/b"]


@respx.mock
async def test_one_failed_installation_does_not_abort(_no_redis_token_cache: None) -> None:
    respx.get(f"{_GH}/app/installations").mock(
        return_value=httpx.Response(200, json=[{"id": 1}, {"id": 2}])
    )
    respx.get(f"{_GH}/installation/repositories").mock(
        side_effect=[
            httpx.Response(403, json={"message": "rate limited"}),
            httpx.Response(200, json={"repositories": [_repo("o/survivor")]}),
        ]
    )

    repos = await enumerate_app_accessible_repos(redis=None)

    # Installation 1 blew up; installation 2's repo still came through.
    assert [r.repo_full_name for r in repos] == ["o/survivor"]


# ----------------------------------------------------------------------
# Caching
# ----------------------------------------------------------------------


@respx.mock
async def test_redis_hit_skips_github(_no_redis_token_cache: None) -> None:
    cached = json.dumps(
        [
            {
                "repo_full_name": "cached/repo",
                "html_url": "https://github.com/cached/repo",
                "description": "from cache",
                "installation_id": 99,
            }
        ]
    )
    redis = _redis_mock(cached_value=cached)
    installs_route = respx.get(f"{_GH}/app/installations")

    repos = await enumerate_app_accessible_repos(redis=redis)

    assert [r.repo_full_name for r in repos] == ["cached/repo"]
    # The GitHub installations endpoint must NOT be touched on a cache hit.
    assert not installs_route.called


@respx.mock
async def test_redis_miss_writes_through(_no_redis_token_cache: None) -> None:
    respx.get(f"{_GH}/app/installations").mock(return_value=httpx.Response(200, json=[{"id": 1}]))
    respx.get(f"{_GH}/installation/repositories").mock(
        return_value=httpx.Response(200, json={"repositories": [_repo("o/fresh")]})
    )
    redis = _redis_mock(cached_value=None)

    repos = await enumerate_app_accessible_repos(redis=redis, ttl_seconds=300)

    assert [r.repo_full_name for r in repos] == ["o/fresh"]
    # Write-through with the configured TTL.
    redis.setex.assert_awaited_once()
    args = redis.setex.await_args.args
    assert args[1] == 300  # ttl_seconds
    payload = json.loads(args[2])
    assert payload[0]["repo_full_name"] == "o/fresh"


@respx.mock
async def test_inproc_cache_serves_second_call(_no_redis_token_cache: None) -> None:
    installs_route = respx.get(f"{_GH}/app/installations").mock(
        return_value=httpx.Response(200, json=[{"id": 1}])
    )
    respx.get(f"{_GH}/installation/repositories").mock(
        return_value=httpx.Response(200, json={"repositories": [_repo("o/once")]})
    )

    first = await enumerate_app_accessible_repos(redis=None)
    second = await enumerate_app_accessible_repos(redis=None)

    assert [r.repo_full_name for r in first] == ["o/once"]
    assert [r.repo_full_name for r in second] == ["o/once"]
    # GitHub hit exactly once — the second call came from the in-proc cache.
    assert installs_route.call_count == 1


@respx.mock
async def test_redis_get_error_falls_back_to_github(_no_redis_token_cache: None) -> None:
    respx.get(f"{_GH}/app/installations").mock(return_value=httpx.Response(200, json=[{"id": 1}]))
    respx.get(f"{_GH}/installation/repositories").mock(
        return_value=httpx.Response(200, json={"repositories": [_repo("o/r")]})
    )
    redis = AsyncMock()
    redis.get = AsyncMock(side_effect=RuntimeError("redis down"))
    redis.setex = AsyncMock(side_effect=RuntimeError("redis down"))

    repos = await enumerate_app_accessible_repos(redis=redis)

    # Redis errors are swallowed; GitHub is the source of truth.
    assert [r.repo_full_name for r in repos] == ["o/r"]


# ----------------------------------------------------------------------
# App not configured
# ----------------------------------------------------------------------


async def test_app_not_configured_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_APP_ID", "")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", "")
    get_settings.cache_clear()

    repos = await enumerate_app_accessible_repos(redis=None)

    assert repos == []


# ----------------------------------------------------------------------
# Dataclass round-trip
# ----------------------------------------------------------------------


def test_app_accessible_repo_round_trips() -> None:
    repo = AppAccessibleRepo(
        repo_full_name="o/r",
        html_url="https://github.com/o/r",
        description="hi",
        installation_id=3,
    )
    restored = AppAccessibleRepo.from_dict(repo.to_dict())
    assert restored == repo


def test_app_accessible_repo_from_dict_tolerates_missing_fields() -> None:
    restored = AppAccessibleRepo.from_dict({"repo_full_name": "o/r"})
    assert restored.repo_full_name == "o/r"
    assert restored.html_url is None
    assert restored.description is None
    assert restored.installation_id == 0
