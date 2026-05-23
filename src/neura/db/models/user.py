"""User model for agent identity and authentication."""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import bcrypt


@dataclass
class User:
    """Represents a row in the users table."""

    id: str
    email: str
    name: str
    password_hash: str
    api_token: str | None
    role: str  # 'admin', 'agent', 'viewer'
    agent_slot: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
    model_reasoning_prefs: dict[str, Any] | str | None = None
    api_token_issued_at: datetime | None = None

    @staticmethod
    def hash_password(password: str) -> str:
        """Hash a plaintext password with bcrypt."""
        return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

    def verify_password(self, password: str) -> bool:
        """Verify a plaintext password against this user's stored hash."""
        return bcrypt.checkpw(password.encode(), self.password_hash.encode())

    @staticmethod
    def generate_api_token() -> str:
        """Generate a 64-character hex API token (256 bits of entropy)."""
        return secrets.token_hex(32)

    @staticmethod
    def generate_id() -> str:
        """Generate a UUID v4 string."""
        return str(uuid.uuid4())
