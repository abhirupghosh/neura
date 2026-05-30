"""Tests for actor→Codex-auth resolution in the dispatch job (P2 / NEURA-639).

Covers :func:`neura.queue.jobs.coding_session._resolve_codex_auth` — the
seam that decrypts the triggering actor's stored Codex credential and
injects it into the sandbox. No DB/crypto: ``auth_store.resolve_auth_json``
is patched.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

from neura.queue.jobs import coding_session as job_module


async def _resolve(ctx: dict[str, Any], actor: str) -> str | None:
    return await job_module._resolve_codex_auth(ctx, actor)


class TestResolveCodexAuth:
    async def test_explicit_ctx_override_wins(self) -> None:
        # P1 contract: an explicit blob short-circuits store resolution.
        ctx = {"codex_auth_json": "explicit-blob", "user_codex_auth_repo": object()}
        with patch("neura.codex.auth_store.resolve_auth_json", new=AsyncMock()) as mock_resolve:
            assert await _resolve(ctx, "user-1") == "explicit-blob"
            mock_resolve.assert_not_called()

    async def test_no_actor_returns_none(self) -> None:
        assert await _resolve({"user_codex_auth_repo": object()}, "") is None

    async def test_no_repo_and_no_pool_returns_none(self) -> None:
        assert await _resolve({}, "user-1") is None

    async def test_resolves_from_store(self) -> None:
        repo = object()
        ctx = {"user_codex_auth_repo": repo}
        with patch(
            "neura.codex.auth_store.resolve_auth_json",
            new=AsyncMock(return_value='{"auth_mode":"chatgpt"}'),
        ) as mock_resolve:
            result = await _resolve(ctx, "user-1")
        assert result == '{"auth_mode":"chatgpt"}'
        mock_resolve.assert_awaited_once_with(repo, "user-1")

    async def test_store_miss_returns_none(self) -> None:
        ctx = {"user_codex_auth_repo": object()}
        with patch(
            "neura.codex.auth_store.resolve_auth_json",
            new=AsyncMock(return_value=None),
        ):
            assert await _resolve(ctx, "user-1") is None

    async def test_repo_built_from_db_pool(self) -> None:
        # When only a db_pool is present, the helper builds the repo and caches it.
        ctx: dict[str, Any] = {"db_pool": object()}
        with (
            patch(
                "neura.db.repositories.user_codex_auth_repo.UserCodexAuthRepository"
            ) as mock_repo_cls,
            patch(
                "neura.codex.auth_store.resolve_auth_json",
                new=AsyncMock(return_value="blob"),
            ),
        ):
            mock_repo_cls.return_value = object()
            result = await _resolve(ctx, "user-1")
        assert result == "blob"
        assert "user_codex_auth_repo" in ctx  # cached for reuse
