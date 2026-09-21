"""Unit tests for the shared admin authorization helpers."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from neura.server.authz import is_admin, require_admin


@dataclass
class _User:
    """Stand-in for the ``User`` dataclass row on the DB-backed auth paths."""

    id: str = "user-1"
    role: str = "admin"
    is_active: bool = True


def _request(user: object) -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(user=user))


class TestIsAdmin:
    def test_dataclass_admin(self) -> None:
        assert is_admin(_User(role="admin")) is True

    def test_dict_admin(self) -> None:
        assert is_admin({"id": "u", "role": "admin", "is_active": True}) is True

    def test_dataclass_viewer(self) -> None:
        assert is_admin(_User(role="viewer")) is False

    def test_dict_viewer(self) -> None:
        assert is_admin({"id": "u", "role": "viewer"}) is False

    def test_missing_user(self) -> None:
        assert is_admin(None) is False

    def test_missing_role_key(self) -> None:
        """A user object without a role is not an admin — fail closed."""
        assert is_admin({"id": "u"}) is False

    def test_inactive_admin_is_not_admin(self) -> None:
        """Deactivation revokes the privilege without a second check."""
        assert is_admin(_User(role="admin", is_active=False)) is False
        assert is_admin({"role": "admin", "is_active": False}) is False

    def test_is_active_defaults_to_true_when_absent(self) -> None:
        """A dict user with no ``is_active`` key is treated as active."""
        assert is_admin({"role": "admin"}) is True


class TestRequireAdmin:
    def test_returns_dataclass_admin(self) -> None:
        user = _User(role="admin")
        assert require_admin(_request(user)) is user

    def test_returns_dict_admin(self) -> None:
        user = {"id": "u", "role": "admin", "is_active": True}
        assert require_admin(_request(user)) is user

    def test_missing_user_is_401(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            require_admin(_request(None))
        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "Not authenticated"

    def test_viewer_is_403(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            require_admin(_request(_User(role="viewer")))
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Admin access required"

    def test_dict_viewer_is_403(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            require_admin(_request({"id": "u", "role": "viewer"}))
        assert exc_info.value.status_code == 403

    def test_inactive_admin_is_403_before_the_role_check(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            require_admin(_request(_User(role="admin", is_active=False)))
        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "Account is inactive"

    def test_inactive_detail_is_overridable(self) -> None:
        """Routers that shipped a more specific string keep it verbatim."""
        with pytest.raises(HTTPException) as exc_info:
            require_admin(
                _request(_User(role="admin", is_active=False)),
                inactive_detail="Admin account is inactive",
            )
        assert exc_info.value.detail == "Admin account is inactive"

    def test_request_without_user_attribute_is_401(self) -> None:
        request = SimpleNamespace(state=SimpleNamespace())
        with pytest.raises(HTTPException) as exc_info:
            require_admin(request)
        assert exc_info.value.status_code == 401
