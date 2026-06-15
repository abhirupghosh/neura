"""Encrypted credential helpers for Neura memory MCP access."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.errors import CredentialDecryptionError, NeuraError

DEFAULT_MEMORY_CREDENTIAL_KEY = "neura-memory"
DEFAULT_MEMORY_CREDENTIAL_SCOPE = "read"
_SAFE_SCOPE_RE = re.compile(r"^[A-Za-z0-9:._/-]+(?: [A-Za-z0-9:._/-]+)*$")


class MemoryCredentialError(NeuraError):
    """Raised when a memory credential cannot be stored or resolved."""


def validate_encryption_key(key: str | None) -> bool:
    """Return whether a value is a valid Fernet key."""
    if not key:
        return False
    try:
        Fernet(key.encode())
    except (ValueError, Exception):
        return False
    return True


def encrypt_client_secret(plaintext: str) -> str:
    """Encrypt a memory MCP OAuth client secret."""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_client_secret(ciphertext: str) -> str:
    """Decrypt a memory MCP OAuth client secret."""
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise CredentialDecryptionError("Failed to decrypt Neura memory credential") from exc


async def store_memory_credential(
    repo: Any,
    *,
    token_url: str,
    client_id: str,
    client_secret: str,
    scope: str,
    updated_by_user_id: str,
    credential_key: str = DEFAULT_MEMORY_CREDENTIAL_KEY,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    """Validate, encrypt, and store a memory MCP OAuth client credential."""
    normalized = _normalize_inputs(
        token_url=token_url,
        client_id=client_id,
        client_secret=client_secret,
        scope=scope,
    )
    row = await repo.upsert(
        credential_key=credential_key,
        tenant_id=tenant_id,
        token_url=normalized["token_url"],
        client_id=normalized["client_id"],
        client_secret_encrypted=encrypt_client_secret(normalized["client_secret"]),
        scope=normalized["scope"],
        updated_by_user_id=updated_by_user_id,
    )
    return credential_status(row)


async def get_memory_credential_status(
    repo: Any,
    *,
    credential_key: str = DEFAULT_MEMORY_CREDENTIAL_KEY,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    """Return a secrets-free memory credential status."""
    row = await repo.get(credential_key=credential_key, tenant_id=tenant_id)
    return credential_status(row)


async def revoke_memory_credential(
    repo: Any,
    *,
    updated_by_user_id: str,
    credential_key: str = DEFAULT_MEMORY_CREDENTIAL_KEY,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    """Soft-revoke a memory credential and return secrets-free status."""
    row = await repo.revoke(
        credential_key=credential_key,
        tenant_id=tenant_id,
        updated_by_user_id=updated_by_user_id,
    )
    return credential_status(row)


async def resolve_active_memory_credential(
    repo: Any,
    *,
    credential_key: str = DEFAULT_MEMORY_CREDENTIAL_KEY,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict[str, str] | None:
    """Return decrypted OAuth config for future runtime injection."""
    row = await repo.get_active(credential_key=credential_key, tenant_id=tenant_id)
    if not row:
        return None
    return {
        "token_url": str(row.get("token_url") or ""),
        "client_id": str(row.get("client_id") or ""),
        "client_secret": decrypt_client_secret(str(row.get("client_secret_encrypted") or "")),
        "scope": str(row.get("scope") or DEFAULT_MEMORY_CREDENTIAL_SCOPE),
    }


def credential_status(row: dict[str, Any] | None) -> dict[str, Any]:
    """Map a credential row to a secrets-free status payload."""
    if not row:
        return {
            "configured": False,
            "revoked": False,
            "token_url_configured": False,
            "scope_configured": False,
            "client_id_suffix": None,
            "updated_at": None,
            "revoked_at": None,
        }
    revoked_at = row.get("revoked_at")
    client_id = str(row.get("client_id") or "")
    return {
        "configured": revoked_at is None,
        "revoked": revoked_at is not None,
        "token_url_configured": bool(row.get("token_url")),
        "scope_configured": bool(row.get("scope")),
        "client_id_suffix": _suffix(client_id),
        "updated_at": row.get("updated_at"),
        "revoked_at": revoked_at,
    }


def _get_fernet() -> Fernet:
    key = get_settings().NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY
    if not key:
        raise CredentialDecryptionError("NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise CredentialDecryptionError(
            "NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY is invalid"
        ) from exc


def _normalize_inputs(
    *,
    token_url: str,
    client_id: str,
    client_secret: str,
    scope: str,
) -> dict[str, str]:
    normalized_token_url = token_url.strip()
    normalized_client_id = client_id.strip()
    normalized_client_secret = client_secret.strip()
    normalized_scope = scope.strip() or DEFAULT_MEMORY_CREDENTIAL_SCOPE
    if not _is_safe_http_url(normalized_token_url):
        raise MemoryCredentialError(
            "Memory credential token URL must be an HTTP(S) URL without embedded "
            "credentials, query parameters, or fragments"
        )
    if not normalized_client_id:
        raise MemoryCredentialError("Memory credential client ID is required")
    if not normalized_client_secret:
        raise MemoryCredentialError("Memory credential client secret is required")
    if not _SAFE_SCOPE_RE.fullmatch(normalized_scope):
        raise MemoryCredentialError("Memory credential scope contains unsupported characters")
    return {
        "token_url": normalized_token_url,
        "client_id": normalized_client_id,
        "client_secret": normalized_client_secret,
        "scope": normalized_scope,
    }


def _is_safe_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return (
        parsed.scheme in {"http", "https"}
        and bool(parsed.netloc)
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
    )


def _suffix(value: str) -> str | None:
    if len(value) < 4:
        return None
    return value[-4:]
