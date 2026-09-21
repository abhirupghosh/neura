"""Shared role authorization for HTTP routes.

One place answers "is this request an admin?" so the answer cannot drift
between routers. Every admin gate in the app delegates here.

**Authority for role is the stored ``users.role`` column.** The proxy
forwards an ``X-User-Role`` header, but only ``X-User-Id`` is HMAC-signed
(key: ``API_AUTH_TOKEN``), so the role header is attacker-controlled for
anyone holding that shared token. ``neura.server.api_auth`` therefore never
copies it onto ``request.state.user``, and the helpers below read
``role`` off whatever that population put there — a ``User`` dataclass on
the DB-backed paths, a ``viewer``-pinned dict on the no-DB fallback.

Signing the header would not have helped: the signing key is the shared
token, so a caller who can sign a user id can sign any role.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

ADMIN_ROLE = "admin"


def user_value(user: Any, key: str, *, default: Any = None) -> Any:
    """Read *key* off a user that may be a dataclass row or a plain dict."""
    if isinstance(user, dict):
        return user.get(key, default)
    return getattr(user, key, default)


def is_admin(user: Any) -> bool:
    """Return True when *user* holds the stored admin role.

    Inactive users are not admins: deactivation revokes the privilege
    without needing a second check at every call site.
    """
    if user is None:
        return False
    if user_value(user, "is_active", default=True) is False:
        return False
    return user_value(user, "role") == ADMIN_ROLE


def require_admin(request: Request, *, inactive_detail: str = "Account is inactive") -> Any:
    """Return the authenticated admin user, or raise.

    Args:
        request: the incoming request, already through ``api_auth_dependency``.
        inactive_detail: 403 detail for a deactivated account. Overridable only
            so the routers that shipped a more specific string keep it; the
            behaviour is identical either way.

    Raises:
        HTTPException 401: no authenticated user on the request.
        HTTPException 403: user is inactive, or the stored role is not admin.
    """
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if user_value(user, "is_active", default=True) is False:
        raise HTTPException(status_code=403, detail=inactive_detail)
    if user_value(user, "role") != ADMIN_ROLE:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user
