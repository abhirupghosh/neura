"""Fernet encryption helpers for Linear OAuth tokens."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from neura.config import get_settings
from neura.errors import CredentialDecryptionError


def _get_fernet() -> Fernet:
    key = get_settings().LINEAR_TOKEN_ENCRYPTION_KEY
    if not key:
        raise CredentialDecryptionError("LINEAR_TOKEN_ENCRYPTION_KEY is not configured")
    return Fernet(key.encode())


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
        raise CredentialDecryptionError("Failed to decrypt Linear token") from exc
