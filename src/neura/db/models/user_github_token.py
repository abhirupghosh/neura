"""Per-user GitHub App user access token row (migration ``097_user_github_tokens``).

Ciphertext only: ``access_token_encrypted`` / ``refresh_token_encrypted`` are
Fernet tokens and are decrypted solely inside :mod:`neura.github.user_tokens`
when an action is about to call GitHub. Conventions follow
:mod:`neura.db.models.user_codex_auth`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

UserGitHubTokenStatus = Literal["active", "reconnect_required"]


@dataclass
class UserGitHubToken:
    """Represents one row in the ``user_github_tokens`` table."""

    user_id: str
    github_user_id: int
    github_login: str
    client_id: str
    access_token_encrypted: str = field(repr=False)
    access_token_expires_at: datetime | None
    refresh_token_encrypted: str | None = field(repr=False)
    refresh_token_expires_at: datetime | None
    status: UserGitHubTokenStatus
    status_reason: str | None
    last_refreshed_at: datetime | None
    created_at: datetime
    updated_at: datetime
