"""Per-user Codex credential store — validate, encrypt, persist, resolve.

The service layer between the HTTP/CLI surfaces (``neura codex connect`` /
``GET|DELETE /api/codex/credentials``) and the encrypted Postgres store
(:class:`neura.db.repositories.user_codex_auth_repo.UserCodexAuthRepository`).
It owns three responsibilities (spec §Per-user Codex credentials,
ADR-0022 §8):

1. **Validate** an uploaded ``~/.codex/auth.json`` is a ChatGPT-account
   login (``auth_mode == "chatgpt"`` + a ``tokens`` block carrying
   ``access_token`` / ``refresh_token`` / ``account_id``) — the exact
   shape documented in the P0 spike findings.
2. **Encrypt at rest** via the codebase-wide Fernet helper
   (:mod:`neura.codex.crypto`, keyed by ``CODEX_TOKEN_ENCRYPTION_KEY`` in
   Infisical) — the plaintext blob never touches the DB or logs.
3. **Resolve** an actor's stored credential back to a plaintext auth.json
   string on the dispatch path, so the sandbox provider can drop it into
   ``CODEX_HOME``.

Security non-negotiables honored here: tokens are never logged (only
non-secret metadata — ``account_id`` / ``last_refresh`` — is surfaced),
decryption is confined to :func:`resolve_auth_json`, and revocation is a
one-call soft delete that the dispatch path treats as "no credentials".
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import structlog

from neura.codex.crypto import decrypt_token, encrypt_token
from neura.errors import CodexAuthError, CredentialDecryptionError

logger = structlog.get_logger(__name__)

_REQUIRED_TOKEN_FIELDS = ("access_token", "refresh_token", "account_id")


def parse_auth_json(raw: str | dict[str, Any]) -> dict[str, Any]:
    """Parse + validate an uploaded auth.json into a ChatGPT-account dict.

    Accepts either the raw file text or an already-parsed dict. Raises
    :class:`CodexAuthError` (mapped to HTTP 400 by the route) when the blob
    is not a ChatGPT-account login or is missing required token fields.

    The error messages are intentionally shape-only — they never echo a
    token value.
    """
    if isinstance(raw, str):
        try:
            auth = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CodexAuthError("auth.json is not valid JSON") from exc
    else:
        auth = raw

    if not isinstance(auth, dict):
        raise CodexAuthError("auth.json must be a JSON object")

    if auth.get("auth_mode") != "chatgpt":
        raise CodexAuthError(
            "auth.json is not a ChatGPT-account login (auth_mode != 'chatgpt'). "
            "Run `codex login` and choose 'Sign in with ChatGPT' first."
        )

    tokens = auth.get("tokens")
    if not isinstance(tokens, dict):
        raise CodexAuthError("auth.json is missing the 'tokens' block")

    missing = [f for f in _REQUIRED_TOKEN_FIELDS if not tokens.get(f)]
    if missing:
        raise CodexAuthError(f"auth.json tokens block is missing fields: {', '.join(missing)}")

    return auth


def _parse_last_refresh(auth: dict[str, Any]) -> datetime | None:
    """Best-effort parse of the top-level ``last_refresh`` ISO-8601 stamp.

    Returns ``None`` when absent or unparseable — ``last_refresh`` is an
    observability convenience, not a correctness input, so a bad value
    must not block a connect.
    """
    raw = auth.get("last_refresh")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        # Normalize a trailing 'Z' (UTC) that fromisoformat rejected pre-3.11
        # quirks on; 3.11+ handles it, but be defensive.
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        logger.warning("codex.auth_store.bad_last_refresh")
        return None


def _account_id(auth: dict[str, Any]) -> str | None:
    tokens = auth.get("tokens")
    if isinstance(tokens, dict):
        acct = tokens.get("account_id")
        if isinstance(acct, str):
            return acct
    return None


def _status_from_row(row: dict[str, Any] | None) -> dict[str, Any]:
    """Build a secrets-free status dict from a credential row (or absence)."""
    if not row:
        return {"connected": False, "account_id": None, "last_refresh": None, "updated_at": None}
    revoked = row.get("revoked_at") is not None
    return {
        "connected": not revoked,
        "revoked": revoked,
        "account_id": row.get("account_id"),
        "last_refresh": row.get("last_refresh"),
        "updated_at": row.get("updated_at"),
    }


async def store_auth(
    repo: Any, user_id: str, raw_auth_json: str | dict[str, Any]
) -> dict[str, Any]:
    """Validate, encrypt, and persist a user's Codex auth. Returns status.

    The returned dict carries only non-secret metadata (``connected`` /
    ``account_id`` / ``last_refresh``) suitable for an API response.
    """
    auth = parse_auth_json(raw_auth_json)
    account_id = _account_id(auth)
    last_refresh = _parse_last_refresh(auth)
    ciphertext = encrypt_token(json.dumps(auth))
    row = await repo.upsert(
        user_id=user_id,
        auth_json_encrypted=ciphertext,
        account_id=account_id,
        last_refresh=last_refresh,
    )
    logger.info(
        "codex.auth_store.stored",
        user_id=user_id,
        account_id=account_id,
        has_last_refresh=last_refresh is not None,
    )
    return _status_from_row(row)


async def get_status(repo: Any, user_id: str) -> dict[str, Any]:
    """Return a user's credential status (no secrets)."""
    row = await repo.get(user_id)
    return _status_from_row(row)


async def revoke_auth(repo: Any, user_id: str) -> dict[str, Any]:
    """Soft-revoke a user's credential and return the resulting status."""
    row = await repo.revoke(user_id)
    logger.info("codex.auth_store.revoked", user_id=user_id, existed=row is not None)
    return _status_from_row(row)


async def resolve_auth_json(repo: Any, user_id: str) -> str | None:
    """Decrypt a user's active credential to a plaintext auth.json string.

    The ONLY decryption path — invoked on dispatch to inject the actor's
    auth into the sandbox ``CODEX_HOME``. Returns ``None`` when the user
    has no credential or it is revoked (caller falls back to the shared
    path / fails closed per its own policy). A decryption failure is logged
    (without the ciphertext) and surfaced as ``None`` rather than crashing
    the dispatch.
    """
    row = await repo.get_active(user_id)
    if not row:
        return None
    ciphertext = row.get("auth_json_encrypted")
    if not ciphertext:
        return None
    try:
        return decrypt_token(ciphertext)
    except CredentialDecryptionError:
        logger.warning("codex.auth_store.decrypt_failed", user_id=user_id)
        return None
