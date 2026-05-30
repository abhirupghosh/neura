"""Unit tests for :mod:`neura.codex.auth_store` (Project 015 P2 / NEURA-639).

No DB / network: a small in-memory ``FakeUserCodexAuthRepo`` stands in for
:class:`UserCodexAuthRepository`, and real Fernet crypto is exercised by
monkeypatching the encryption key into ``neura.codex.crypto.get_settings``.

Coverage:

* ``parse_auth_json`` accepts a valid ChatGPT-account blob and rejects
  bad JSON / non-chatgpt mode / missing tokens — without echoing secrets.
* ``store_auth`` validates, encrypts (ciphertext != plaintext), and
  upserts; the returned status is secrets-free.
* ``resolve_auth_json`` round-trips the exact stored blob back to
  plaintext, returns ``None`` for absent/revoked rows, and swallows a
  decryption failure as ``None``.
* ``get_status`` / ``revoke_auth`` surface connection state without
  tokens; ``last_refresh`` + ``account_id`` are parsed/extracted.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest
from cryptography.fernet import Fernet

from neura.codex import auth_store, crypto
from neura.config import Settings
from neura.errors import CodexAuthError


@pytest.fixture(autouse=True)
def _fernet_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wire a real, valid Fernet key into the crypto module for round-trips."""
    key = Fernet.generate_key().decode()
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test-secret",
        CODEX_TOKEN_ENCRYPTION_KEY=key,
    )
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)


class FakeUserCodexAuthRepo:
    """In-memory stand-in mirroring the UserCodexAuthRepository surface used."""

    def __init__(self) -> None:
        self.row: dict[str, Any] | None = None

    async def upsert(
        self,
        *,
        user_id: str,
        auth_json_encrypted: str,
        account_id: str | None,
        last_refresh: datetime | None,
    ) -> dict[str, Any]:
        self.row = {
            "user_id": user_id,
            "auth_json_encrypted": auth_json_encrypted,
            "account_id": account_id,
            "last_refresh": last_refresh,
            "updated_at": datetime(2026, 5, 29),
            "revoked_at": None,
        }
        return dict(self.row)

    async def get(self, user_id: str) -> dict[str, Any] | None:
        return dict(self.row) if self.row else None

    async def get_active(self, user_id: str) -> dict[str, Any] | None:
        if self.row and self.row.get("revoked_at") is None:
            return dict(self.row)
        return None

    async def revoke(self, user_id: str) -> dict[str, Any] | None:
        if self.row:
            self.row["revoked_at"] = datetime(2026, 5, 30)
        return dict(self.row) if self.row else None


def _valid_auth(**overrides: Any) -> dict[str, Any]:
    auth: dict[str, Any] = {
        "auth_mode": "chatgpt",
        "OPENAI_API_KEY": None,
        "tokens": {
            "id_token": "jwt.id.token",
            "access_token": "jwt.access.token",
            "refresh_token": "opaque-refresh-token-value",
            "account_id": "acct-uuid-123",
        },
        "last_refresh": "2026-05-20T10:00:00Z",
    }
    auth.update(overrides)
    return auth


class TestParseAuthJson:
    def test_accepts_valid_dict(self) -> None:
        parsed = auth_store.parse_auth_json(_valid_auth())
        assert parsed["auth_mode"] == "chatgpt"

    def test_accepts_raw_string(self) -> None:
        parsed = auth_store.parse_auth_json(json.dumps(_valid_auth()))
        assert parsed["tokens"]["account_id"] == "acct-uuid-123"

    def test_rejects_bad_json(self) -> None:
        with pytest.raises(CodexAuthError):
            auth_store.parse_auth_json("{not json")

    def test_rejects_non_chatgpt_mode(self) -> None:
        with pytest.raises(CodexAuthError, match="ChatGPT-account"):
            auth_store.parse_auth_json(_valid_auth(auth_mode="apikey"))

    def test_rejects_missing_tokens(self) -> None:
        bad = _valid_auth()
        del bad["tokens"]
        with pytest.raises(CodexAuthError, match="tokens"):
            auth_store.parse_auth_json(bad)

    def test_rejects_incomplete_tokens(self) -> None:
        bad = _valid_auth()
        del bad["tokens"]["refresh_token"]
        with pytest.raises(CodexAuthError, match="refresh_token"):
            auth_store.parse_auth_json(bad)

    def test_error_never_echoes_token(self) -> None:
        bad = _valid_auth(auth_mode="apikey")
        with pytest.raises(CodexAuthError) as exc:
            auth_store.parse_auth_json(bad)
        assert "opaque-refresh-token-value" not in str(exc.value)


class TestStoreAndResolve:
    async def test_store_encrypts_and_returns_secretless_status(self) -> None:
        repo = FakeUserCodexAuthRepo()
        status = await auth_store.store_auth(repo, "user-1", _valid_auth())
        assert status["connected"] is True
        assert status["account_id"] == "acct-uuid-123"
        # Ciphertext is stored, never plaintext tokens.
        assert repo.row is not None
        assert "opaque-refresh-token-value" not in repo.row["auth_json_encrypted"]
        # Status dict carries no token material.
        assert "auth_json_encrypted" not in status
        assert "tokens" not in status

    async def test_resolve_round_trips_exact_blob(self) -> None:
        repo = FakeUserCodexAuthRepo()
        original = _valid_auth()
        await auth_store.store_auth(repo, "user-1", original)
        resolved = await auth_store.resolve_auth_json(repo, "user-1")
        assert resolved is not None
        assert json.loads(resolved) == original

    async def test_resolve_absent_returns_none(self) -> None:
        repo = FakeUserCodexAuthRepo()
        assert await auth_store.resolve_auth_json(repo, "nobody") is None

    async def test_resolve_revoked_returns_none(self) -> None:
        repo = FakeUserCodexAuthRepo()
        await auth_store.store_auth(repo, "user-1", _valid_auth())
        await auth_store.revoke_auth(repo, "user-1")
        assert await auth_store.resolve_auth_json(repo, "user-1") is None

    async def test_resolve_decrypt_failure_returns_none(self) -> None:
        repo = FakeUserCodexAuthRepo()
        await auth_store.store_auth(repo, "user-1", _valid_auth())
        # Corrupt the ciphertext so decryption raises -> resolved as None.
        assert repo.row is not None
        repo.row["auth_json_encrypted"] = "not-a-valid-fernet-token"
        assert await auth_store.resolve_auth_json(repo, "user-1") is None

    async def test_last_refresh_parsed(self) -> None:
        repo = FakeUserCodexAuthRepo()
        await auth_store.store_auth(repo, "user-1", _valid_auth())
        assert repo.row is not None
        assert isinstance(repo.row["last_refresh"], datetime)

    async def test_bad_last_refresh_is_tolerated(self) -> None:
        repo = FakeUserCodexAuthRepo()
        await auth_store.store_auth(repo, "user-1", _valid_auth(last_refresh="garbage"))
        assert repo.row is not None
        assert repo.row["last_refresh"] is None


class TestStatusAndRevoke:
    async def test_status_not_connected_when_absent(self) -> None:
        repo = FakeUserCodexAuthRepo()
        status = await auth_store.get_status(repo, "user-1")
        assert status["connected"] is False

    async def test_revoke_marks_disconnected(self) -> None:
        repo = FakeUserCodexAuthRepo()
        await auth_store.store_auth(repo, "user-1", _valid_auth())
        status = await auth_store.revoke_auth(repo, "user-1")
        assert status["connected"] is False
        assert status["revoked"] is True
