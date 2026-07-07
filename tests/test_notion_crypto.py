"""Tests for project-scoped Notion token encryption."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from neura.errors import CredentialDecryptionError


def _make_settings(**overrides):
    from neura.config import Settings

    defaults = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "NOTION_TOKEN_ENCRYPTION_KEY": "",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_roundtrip() -> None:
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    settings = _make_settings(NOTION_TOKEN_ENCRYPTION_KEY=key)

    with patch("neura.notion.crypto.get_settings", return_value=settings):
        from neura.notion.crypto import decrypt_token, encrypt_token

        ciphertext = encrypt_token("notion-secret")
        assert ciphertext != "notion-secret"
        assert decrypt_token(ciphertext) == "notion-secret"


def test_encrypt_raises_without_key() -> None:
    settings = _make_settings(NOTION_TOKEN_ENCRYPTION_KEY="")

    with (
        patch("neura.notion.crypto.get_settings", return_value=settings),
        pytest.raises(CredentialDecryptionError, match="not configured"),
    ):
        from neura.notion.crypto import encrypt_token

        encrypt_token("notion-secret")


def test_invalid_ciphertext_raises() -> None:
    from cryptography.fernet import Fernet

    key = Fernet.generate_key().decode()
    settings = _make_settings(NOTION_TOKEN_ENCRYPTION_KEY=key)

    with (
        patch("neura.notion.crypto.get_settings", return_value=settings),
        pytest.raises(CredentialDecryptionError, match="Failed to decrypt"),
    ):
        from neura.notion.crypto import decrypt_token

        decrypt_token("not-valid-fernet")


def test_validate_key() -> None:
    from cryptography.fernet import Fernet

    from neura.notion.crypto import validate_encryption_key

    assert validate_encryption_key(Fernet.generate_key().decode()) is True
    assert validate_encryption_key("not-a-fernet-key") is False
    assert validate_encryption_key("") is False
    assert validate_encryption_key(None) is False
