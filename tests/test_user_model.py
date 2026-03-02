"""Tests for User model (NEURA-387)."""

from __future__ import annotations

from datetime import datetime

from neura.db.models.user import User


class TestUserModel:
    """Tests for the User dataclass."""

    def _make_user(self, **overrides) -> User:
        defaults = {
            "id": "test-id",
            "email": "test@example.com",
            "name": "Test User",
            "password_hash": User.hash_password("test-password"),
            "api_token": "token-abc",
            "role": "agent",
            "agent_slot": "agent-1",
            "is_active": True,
            "created_at": datetime(2026, 1, 1),
            "updated_at": datetime(2026, 1, 1),
        }
        defaults.update(overrides)
        return User(**defaults)

    def test_hash_password_returns_bcrypt_hash(self) -> None:
        hashed = User.hash_password("my-secret")
        assert hashed.startswith("$2")
        assert len(hashed) == 60

    def test_verify_password_correct(self) -> None:
        user = self._make_user()
        assert user.verify_password("test-password") is True

    def test_verify_password_wrong(self) -> None:
        user = self._make_user()
        assert user.verify_password("wrong-password") is False

    def test_generate_api_token_length(self) -> None:
        token = User.generate_api_token()
        assert len(token) == 64
        assert all(c in "0123456789abcdef" for c in token)

    def test_generate_api_token_unique(self) -> None:
        t1 = User.generate_api_token()
        t2 = User.generate_api_token()
        assert t1 != t2

    def test_generate_id_is_uuid(self) -> None:
        uid = User.generate_id()
        # UUID v4 format: xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx
        parts = uid.split("-")
        assert len(parts) == 5
        assert len(uid) == 36

    def test_generate_id_unique(self) -> None:
        id1 = User.generate_id()
        id2 = User.generate_id()
        assert id1 != id2

    def test_dataclass_fields(self) -> None:
        user = self._make_user()
        assert user.email == "test@example.com"
        assert user.role == "agent"
        assert user.agent_slot == "agent-1"
        assert user.is_active is True

    def test_optional_fields_none(self) -> None:
        user = self._make_user(api_token=None, agent_slot=None)
        assert user.api_token is None
        assert user.agent_slot is None
