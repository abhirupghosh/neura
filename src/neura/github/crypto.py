"""Fernet encryption helpers for GitHub OAuth tokens."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from neura.config import get_settings
from neura.errors import CredentialDecryptionError


class EncryptionKeyUnavailable(CredentialDecryptionError):  # noqa: N818
    """``GITHUB_TOKEN_ENCRYPTION_KEY`` is unset or not a valid Fernet key.

    A configuration problem, not a bad ciphertext: callers must not treat stored
    credentials as dead because of it.
    """


def _get_fernet() -> Fernet:
    key = get_settings().GITHUB_TOKEN_ENCRYPTION_KEY
    if not key:
        raise EncryptionKeyUnavailable("GITHUB_TOKEN_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise EncryptionKeyUnavailable(
            "GITHUB_TOKEN_ENCRYPTION_KEY is not a valid Fernet key"
        ) from exc


def validate_encryption_key(key: str | None) -> bool:
    """Validate that the encryption key is a valid Fernet key. Returns True if valid."""
    if not key:
        return False
    try:
        Fernet(key.encode())
    except (ValueError, Exception):
        return False
    return True


def encrypt_token(plaintext: str) -> str:
    """Encrypt a plaintext token string and return the Fernet ciphertext."""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    """Decrypt a Fernet ciphertext and return the plaintext token string."""
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise CredentialDecryptionError("Failed to decrypt GitHub token") from exc
