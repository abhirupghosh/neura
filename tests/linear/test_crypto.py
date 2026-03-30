"""Tests for Linear token encryption."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from neura.errors import CredentialDecryptionError


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides):
    from neura.config import Settings

    defaults = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "LINEAR_TOKEN_ENCRYPTION_KEY": "",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


class TestEncryptDecryptRoundtrip:
    def test_roundtrip(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY=key)

        with patch("neura.linear.crypto.get_settings", return_value=settings):
            from neura.linear.crypto import decrypt_token, encrypt_token

            ciphertext = encrypt_token("my-oauth-token")
            assert ciphertext != "my-oauth-token"
            assert decrypt_token(ciphertext) == "my-oauth-token"

    def test_roundtrip_unicode(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY=key)

        with patch("neura.linear.crypto.get_settings", return_value=settings):
            from neura.linear.crypto import decrypt_token, encrypt_token

            plaintext = "t\u00f6ken-\u2603"
            assert decrypt_token(encrypt_token(plaintext)) == plaintext


class TestMissingKey:
    def test_encrypt_raises_without_key(self) -> None:
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY="")

        with (
            patch("neura.linear.crypto.get_settings", return_value=settings),
            pytest.raises(CredentialDecryptionError, match="not configured"),
        ):
            from neura.linear.crypto import encrypt_token

            encrypt_token("test")

    def test_decrypt_raises_without_key(self) -> None:
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY="")

        with (
            patch("neura.linear.crypto.get_settings", return_value=settings),
            pytest.raises(CredentialDecryptionError, match="not configured"),
        ):
            from neura.linear.crypto import decrypt_token

            decrypt_token("fake")


class TestInvalidCiphertext:
    def test_decrypt_invalid_raises(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(LINEAR_TOKEN_ENCRYPTION_KEY=key)

        with (
            patch("neura.linear.crypto.get_settings", return_value=settings),
            pytest.raises(CredentialDecryptionError, match="Failed to decrypt"),
        ):
            from neura.linear.crypto import decrypt_token

            decrypt_token("not-valid-fernet")


class TestValidateKey:
    def test_valid_key(self) -> None:
        from cryptography.fernet import Fernet

        from neura.linear.crypto import validate_encryption_key

        key = Fernet.generate_key().decode()
        assert validate_encryption_key(key) is True

    def test_invalid_key(self) -> None:
        from neura.linear.crypto import validate_encryption_key

        assert validate_encryption_key("not-a-fernet-key") is False

    def test_empty_key(self) -> None:
        from neura.linear.crypto import validate_encryption_key

        assert validate_encryption_key("") is False
        assert validate_encryption_key(None) is False
