"""Tests for browser test credential encryption."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from neura.errors import CredentialDecryptionError


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    """Ensure fresh settings for each test."""
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides):
    from neura.config import Settings

    defaults = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "BROWSER_TEST_ENCRYPTION_KEY": "",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


class TestEncryptDecryptRoundtrip:
    def test_roundtrip(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)

        with patch("neura.browser.crypto.get_settings", return_value=settings):
            from neura.browser.crypto import decrypt, encrypt

            ciphertext = encrypt("my-secret-password")
            assert ciphertext != "my-secret-password"
            assert decrypt(ciphertext) == "my-secret-password"

    def test_roundtrip_unicode(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)

        with patch("neura.browser.crypto.get_settings", return_value=settings):
            from neura.browser.crypto import decrypt, encrypt

            plaintext = "p\u00e4ssw\u00f6rd-\u2603"
            assert decrypt(encrypt(plaintext)) == plaintext

    def test_different_plaintexts_produce_different_ciphertexts(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)

        with patch("neura.browser.crypto.get_settings", return_value=settings):
            from neura.browser.crypto import encrypt

            c1 = encrypt("password1")
            c2 = encrypt("password2")
            assert c1 != c2


class TestMissingKey:
    def test_encrypt_raises_without_key(self) -> None:
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY="")

        with (
            patch("neura.browser.crypto.get_settings", return_value=settings),
            pytest.raises(CredentialDecryptionError, match="not configured"),
        ):
            from neura.browser.crypto import encrypt

            encrypt("test")

    def test_decrypt_raises_without_key(self) -> None:
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY="")

        with (
            patch("neura.browser.crypto.get_settings", return_value=settings),
            pytest.raises(CredentialDecryptionError, match="not configured"),
        ):
            from neura.browser.crypto import decrypt

            decrypt("fake-ciphertext")


class TestInvalidCiphertext:
    def test_decrypt_invalid_raises(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)

        with (
            patch("neura.browser.crypto.get_settings", return_value=settings),
            pytest.raises(CredentialDecryptionError, match="Failed to decrypt"),
        ):
            from neura.browser.crypto import decrypt

            decrypt("not-a-valid-fernet-token")

    def test_decrypt_wrong_key_raises(self) -> None:
        from cryptography.fernet import Fernet

        key1 = Fernet.generate_key().decode()
        key2 = Fernet.generate_key().decode()
        settings1 = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key1)
        settings2 = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key2)

        with patch("neura.browser.crypto.get_settings", return_value=settings1):
            from neura.browser.crypto import encrypt

            ciphertext = encrypt("secret")

        with (
            patch("neura.browser.crypto.get_settings", return_value=settings2),
            pytest.raises(CredentialDecryptionError),
        ):
            from neura.browser.crypto import decrypt

            decrypt(ciphertext)
