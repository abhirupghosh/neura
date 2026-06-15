"""Tests for encrypted Neura memory credential helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from cryptography.fernet import Fernet

from neura.config import get_settings
from neura.intelligence.memory_credentials import (
    MemoryCredentialError,
    get_memory_credential_status,
    resolve_active_memory_credential,
    revoke_memory_credential,
    store_memory_credential,
)


class FakeMemoryCredentialRepo:
    def __init__(self) -> None:
        self.row: dict[str, Any] | None = None

    async def upsert(self, **kwargs: Any) -> dict[str, Any]:
        now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
        self.row = {
            "tenant_id": kwargs["tenant_id"],
            "credential_key": kwargs["credential_key"],
            "token_url": kwargs["token_url"],
            "client_id": kwargs["client_id"],
            "client_secret_encrypted": kwargs["client_secret_encrypted"],
            "scope": kwargs["scope"],
            "updated_by_user_id": kwargs["updated_by_user_id"],
            "created_at": now,
            "updated_at": now,
            "revoked_at": None,
        }
        return dict(self.row)

    async def get(self, **_: Any) -> dict[str, Any] | None:
        return dict(self.row) if self.row else None

    async def get_active(self, **_: Any) -> dict[str, Any] | None:
        if not self.row or self.row.get("revoked_at") is not None:
            return None
        return dict(self.row)

    async def revoke(self, **kwargs: Any) -> dict[str, Any] | None:
        if self.row and self.row.get("revoked_at") is None:
            self.row["updated_by_user_id"] = kwargs["updated_by_user_id"]
            self.row["revoked_at"] = datetime(2026, 6, 15, 12, 5, tzinfo=UTC)
            self.row["updated_at"] = self.row["revoked_at"]
        return dict(self.row) if self.row else None


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv(
        "NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY",
        Fernet.generate_key().decode(),
    )
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_store_memory_credential_encrypts_secret_and_returns_safe_status() -> None:
    repo = FakeMemoryCredentialRepo()

    status = await store_memory_credential(
        repo,
        token_url=" http://127.0.0.1:8765/token ",
        client_id="memory-client-123456",
        client_secret="super-secret-client-value",
        scope=" read ",
        updated_by_user_id="admin-1",
    )

    assert status["configured"] is True
    assert status["revoked"] is False
    assert status["token_url_configured"] is True
    assert status["scope_configured"] is True
    assert status["client_id_suffix"] == "3456"
    assert "client_id" not in status
    assert "client_secret" not in status
    assert "token_url" not in status
    assert "scope" not in status
    assert repo.row is not None
    assert repo.row["client_secret_encrypted"] != "super-secret-client-value"

    resolved = await resolve_active_memory_credential(repo)
    assert resolved == {
        "token_url": "http://127.0.0.1:8765/token",
        "client_id": "memory-client-123456",
        "client_secret": "super-secret-client-value",
        "scope": "read",
    }


@pytest.mark.asyncio
async def test_memory_credential_status_and_revoke_are_secrets_free() -> None:
    repo = FakeMemoryCredentialRepo()
    await store_memory_credential(
        repo,
        token_url="https://memory.example.test/token",
        client_id="client-abcdef",
        client_secret="top-secret",
        scope="read",
        updated_by_user_id="admin-1",
    )

    active = await get_memory_credential_status(repo)
    revoked = await revoke_memory_credential(repo, updated_by_user_id="admin-2")

    assert active["configured"] is True
    assert revoked["configured"] is False
    assert revoked["revoked"] is True
    assert "client_secret_encrypted" not in revoked
    assert await resolve_active_memory_credential(repo) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token_url",
    [
        "file:///tmp/token",
        "https://client:secret@provider.example.test/token?client_secret=x",
        "https://provider.example.test/token?client_secret=x",
        "https://provider.example.test/token#secret",
    ],
)
async def test_store_memory_credential_rejects_unsafe_token_url(token_url: str) -> None:
    repo = FakeMemoryCredentialRepo()

    with pytest.raises(MemoryCredentialError, match="HTTP"):
        await store_memory_credential(
            repo,
            token_url=token_url,
            client_id="client-abcdef",
            client_secret="top-secret",
            scope="read",
            updated_by_user_id="admin-1",
        )
    assert repo.row is None


@pytest.mark.asyncio
async def test_store_memory_credential_rejects_unsafe_scope() -> None:
    repo = FakeMemoryCredentialRepo()

    with pytest.raises(MemoryCredentialError, match="scope"):
        await store_memory_credential(
            repo,
            token_url="https://provider.example.test/token",
            client_id="client-abcdef",
            client_secret="top-secret",
            scope="read client_secret=leak",
            updated_by_user_id="admin-1",
        )
    assert repo.row is None
