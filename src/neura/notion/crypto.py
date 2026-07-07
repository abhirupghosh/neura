"""Fernet encryption helpers for project-scoped Notion tokens."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from neura.config import get_settings
from neura.errors import CredentialDecryptionError


def _get_fernet() -> Fernet:
    key = get_settings().NOTION_TOKEN_ENCRYPTION_KEY
    if not key:
        raise CredentialDecryptionError("NOTION_TOKEN_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode())
    except (ValueError, Exception) as exc:
        raise CredentialDecryptionError("NOTION_TOKEN_ENCRYPTION_KEY is invalid") from exc


def validate_encryption_key(key: str | None) -> bool:
    """Validate that the encryption key is a valid Fernet key."""
    if not key:
        return False
    try:
        Fernet(key.encode())
    except (ValueError, Exception):
        return False
    return True


def encrypt_token(plaintext: str) -> str:
    """Encrypt a plaintext Notion token and return Fernet ciphertext."""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    """Decrypt Fernet ciphertext and return the plaintext Notion token."""
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise CredentialDecryptionError("Failed to decrypt Notion token") from exc
