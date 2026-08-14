"""Per-user API token rows (multiple hashed bearers per user)."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

DEFAULT_API_TOKEN_NAME = "Untitled token"
MAX_API_TOKEN_NAME_LEN = 64
MAX_ACTIVE_API_TOKENS = 10
LAST_USED_THROTTLE_SECONDS = 300


def hash_api_token(token: str) -> str:
    """SHA-256 hex of the raw bearer. Used as the unique lookup key."""
    return hashlib.sha256(token.encode()).hexdigest()


def fingerprint_api_token(token: str) -> str:
    """Stable 12-char display identifier. Safe to show after mint."""
    return hash_api_token(token)[:12]


def normalize_token_name(name: str | None) -> str:
    """Trim, default, and cap the operator-facing token label."""
    stripped = (name or "").strip()
    if not stripped:
        return DEFAULT_API_TOKEN_NAME
    return stripped[:MAX_API_TOKEN_NAME_LEN]


@dataclass
class UserApiToken:
    """Represents one row in the ``user_api_tokens`` table."""

    id: str
    user_id: str
    name: str
    token_hash: str
    fingerprint: str
    issued_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime

    @staticmethod
    def generate_id() -> str:
        """Generate a UUID v4 string."""
        return str(uuid.uuid4())


class ApiTokenCapExceededError(Exception):
    """Raised when a user already holds ``MAX_ACTIVE_API_TOKENS`` live tokens."""

    def __init__(self, limit: int = MAX_ACTIVE_API_TOKENS) -> None:
        self.limit = limit
        super().__init__(f"at most {limit} active API tokens are allowed")
