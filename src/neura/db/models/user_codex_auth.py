"""Per-user Codex credential model (project 015 — P2 / NEURA-639).

Mirrors the row shape of the ``user_codex_auth`` table added by migration
``051_user_codex_auth``. See
``docs/projects/015-background-coding-harness/spec.md`` §Per-user Codex
credentials and ADR-0022 §8 for the source of truth.

Dataclass conventions follow ``src/neura/db/models/automation.py``:

* ``user_id`` is a stringified UUID (``VARCHAR(36)`` to match
  ``users.id``).
* ``auth_json_encrypted`` is Fernet ciphertext — never decrypted into
  this dataclass; decryption is scoped to the dispatch path via
  :mod:`neura.codex.auth_store`.
* ``account_id`` is the plaintext ChatGPT ``tokens.account_id`` (a UUID),
  carried for status display / audit only — it is not a secret.
* ``revoked_at`` non-``None`` marks the credential as disconnected; the
  dispatch path treats a revoked row as absent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class UserCodexAuth:
    """Represents one row in the ``user_codex_auth`` table."""

    user_id: str
    auth_json_encrypted: str
    account_id: str | None
    last_refresh: datetime | None
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None
