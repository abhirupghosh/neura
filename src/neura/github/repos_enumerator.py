"""Enumerate every repo the Neura GitHub App can see, with a 5-min cache.

The org-wide ``GET /api/repos`` endpoint (NEURA-620) needs to reflect
*every* repo the App has access to, not just the ones that have been
explicitly linked to a Neura project via ``project_integrations``.
Walking ``GET /app/installations`` followed by ``GET
/installation/repositories`` per installation does that — but doing so
on every page-view would hammer the GitHub API and add ~1s of latency
to a hot route. We Redis-cache the result for 5 minutes (key
``repos:installation_list:v1``) so steady-state page-views are a single
Redis ``GET``.

The cache is best-effort: a Redis outage falls back to an in-process
LRU keyed by the same value so we still serve the page (just without
the cross-process sharing). The TTL stays short because the rate-limit
budget — 5000/hour against ``app/installations`` — is comfortably
absorbed even by aggressive cache misses.

This module deliberately does not import FastAPI types — it's a pure
helper consumed by :mod:`neura.server.api_repos`.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any

import structlog

from neura.errors import CredentialDecryptionError
from neura.github.app_auth import (
    list_app_installations,
    list_installation_repositories,
)
from neura.github.client import GitHubAPIError

logger = structlog.get_logger(__name__)


# Default cache TTL — 5 minutes. Short enough that newly-installed
# repos surface within a coffee break, long enough that steady-state
# page-views don't hit GitHub.
_DEFAULT_TTL_SECONDS = 5 * 60


@dataclass(frozen=True)
class AppAccessibleRepo:
    """A single repo the GitHub App can access.

    Only carries the fields the ``/api/repos`` response needs — the raw
    GitHub repo payload has dozens of irrelevant fields (license, topics,
    network_count, …) which we deliberately do not propagate to avoid a
    cache bloat for no caller benefit.
    """

    repo_full_name: str
    html_url: str | None
    description: str | None
    installation_id: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_full_name": self.repo_full_name,
            "html_url": self.html_url,
            "description": self.description,
            "installation_id": self.installation_id,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> AppAccessibleRepo:
        return cls(
            repo_full_name=str(raw.get("repo_full_name") or ""),
            html_url=raw.get("html_url"),
            description=raw.get("description"),
            installation_id=int(raw.get("installation_id") or 0),
        )


# ---------------------------------------------------------------------
# In-process fallback cache (used when Redis is unreachable). Single
# entry — the cached value is the full repo list, not keyed per
# installation.
# ---------------------------------------------------------------------


_INPROC_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_INPROC_LOCK = asyncio.Lock()


async def _inproc_get(key: str) -> list[AppAccessibleRepo] | None:
    async with _INPROC_LOCK:
        entry = _INPROC_CACHE.get(key)
        if entry is None:
            return None
        expires_at, raw = entry
        if time.monotonic() >= expires_at:
            del _INPROC_CACHE[key]
            return None
        return [AppAccessibleRepo.from_dict(r) for r in raw]


async def _inproc_set(key: str, repos: list[AppAccessibleRepo], ttl_seconds: int) -> None:
    async with _INPROC_LOCK:
        _INPROC_CACHE[key] = (
            time.monotonic() + ttl_seconds,
            [r.to_dict() for r in repos],
        )


def _inproc_clear() -> None:
    """Test hook — drop the in-process cache so each test starts fresh."""
    _INPROC_CACHE.clear()


# ---------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------


async def enumerate_app_accessible_repos(
    *,
    ttl_seconds: int = _DEFAULT_TTL_SECONDS,
    redis: Any | None = None,
    cache_key: str | None = None,
) -> list[AppAccessibleRepo]:
    """Return every repo the GitHub App can see, deduped by ``full_name``.

    Walks ``GET /app/installations`` → ``GET /installation/repositories``
    per installation. The union is deduped because the same repo can
    appear under multiple installations (e.g. user + org install).

    Caching layers, in order:

    1. **Redis** when ``redis`` is passed in — single key, JSON-encoded.
       A miss triggers a refresh; the refreshed value is written back
       with TTL ``ttl_seconds``.
    2. **In-process** fallback when Redis is absent or errors. Same TTL,
       process-local, single entry.
    3. **GitHub** as the final source of truth on every cache miss.

    Returns ``[]`` (logged, not raised) when the App isn't configured —
    every other failure surfaces so the caller can render a 503.
    """
    key = cache_key or "repos:installation_list:v1"

    # 1. Redis hit fast-path.
    if redis is not None:
        cached_redis = await _redis_get(redis, key)
        if cached_redis is not None:
            return cached_redis

    # 2. In-process fast-path (only consulted when Redis missed or is None).
    cached_inproc = await _inproc_get(key)
    if cached_inproc is not None:
        return cached_inproc

    # 3. Slow path — refresh from GitHub.
    try:
        repos = await _refresh(ttl_seconds=ttl_seconds)
    except CredentialDecryptionError:
        logger.warning("repos.enumerate.app_not_configured")
        return []

    # Write-through to both caches. Redis errors are logged but do not
    # block the response — the in-process cache is the safety net.
    if redis is not None:
        await _redis_set(redis, key, repos, ttl_seconds)
    await _inproc_set(key, repos, ttl_seconds)
    return repos


async def _refresh(*, ttl_seconds: int) -> list[AppAccessibleRepo]:
    """Walk installations + repositories from GitHub and dedupe."""
    del ttl_seconds  # accepted for future use (e.g. per-call override logging)
    installations = await list_app_installations()
    seen: dict[str, AppAccessibleRepo] = {}
    for installation in installations:
        if not isinstance(installation, dict):
            continue
        install_id = installation.get("id")
        if not isinstance(install_id, int):
            continue
        try:
            install_repos = await list_installation_repositories(install_id)
        except GitHubAPIError:
            # A single failed installation must not nuke the entire
            # response — log and move on. The rate-limit / 401 / 403
            # path is the most likely culprit (e.g. an installation
            # whose token credentials are stale).
            logger.warning(
                "repos.enumerate.installation_failed",
                installation_id=install_id,
                exc_info=True,
            )
            continue
        for repo in install_repos:
            if not isinstance(repo, dict):
                continue
            full_name = repo.get("full_name")
            if not isinstance(full_name, str) or not full_name:
                continue
            if full_name in seen:
                continue
            seen[full_name] = AppAccessibleRepo(
                repo_full_name=full_name,
                html_url=repo.get("html_url"),
                description=repo.get("description"),
                installation_id=install_id,
            )
    return list(seen.values())


# ---------------------------------------------------------------------
# Redis helpers — wrapped so callers don't need to know the encoding.
# ---------------------------------------------------------------------


async def _redis_get(redis: Any, key: str) -> list[AppAccessibleRepo] | None:
    try:
        raw = await redis.get(key)
    except Exception:  # noqa: BLE001 — fall back to in-proc cache on any Redis err
        logger.warning("repos.enumerate.redis_get_failed", exc_info=True)
        return None
    if not raw:
        return None
    try:
        payload = json.loads(raw if isinstance(raw, str) else raw.decode())
    except (ValueError, AttributeError):
        # Corrupt cache entry — treat as a miss and let the caller refresh.
        return None
    if not isinstance(payload, list):
        return None
    return [AppAccessibleRepo.from_dict(p) for p in payload if isinstance(p, dict)]


async def _redis_set(
    redis: Any,
    key: str,
    repos: list[AppAccessibleRepo],
    ttl_seconds: int,
) -> None:
    payload = json.dumps([r.to_dict() for r in repos])
    try:
        await redis.setex(key, ttl_seconds, payload)
    except Exception:  # noqa: BLE001 — degraded mode, log and continue
        logger.warning("repos.enumerate.redis_set_failed", exc_info=True)
