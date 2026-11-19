"""Shared fakes for the GitHub user-action tests: an in-memory token repo and audit log.

``FakeTokenRepo`` mirrors :class:`UserGitHubTokenRepository`. ``transaction()`` +
``get_for_update()`` take a per-user ``asyncio.Lock`` so the refresh row lock is
exercised the way Postgres would serialize it.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.fernet import Fernet

# A throwaway key generated per test session; never a real secret.
TEST_FERNET_KEY = Fernet.generate_key().decode()

_held: ContextVar[asyncio.Lock | None] = ContextVar("fake_repo_held_lock", default=None)


class FakeTokenRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self.calls: list[str] = []

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        token = _held.set(None)
        try:
            yield
        finally:
            lock = _held.get()
            if lock is not None and lock.locked():
                lock.release()
            _held.reset(token)

    async def get(self, user_id: str) -> dict | None:
        self.calls.append("get")
        row = self.rows.get(user_id)
        return dict(row) if row else None

    async def get_for_update(self, user_id: str) -> dict | None:
        self.calls.append("get_for_update")
        lock = self._locks.setdefault(user_id, asyncio.Lock())
        await lock.acquire()
        _held.set(lock)
        row = self.rows.get(user_id)
        return dict(row) if row else None

    async def get_by_github_user_id(self, github_user_id: int) -> dict | None:
        for row in self.rows.values():
            if row["github_user_id"] == github_user_id:
                return dict(row)
        return None

    async def upsert(self, **kwargs: Any) -> dict:
        self.calls.append("upsert")
        now = datetime.now(UTC)
        guard = kwargs.pop("replace_if_created_before", None)
        existing = self.rows.get(kwargs["user_id"])
        if existing and guard is not None and existing["created_at"] > guard:
            return {}
        if existing and existing["created_at"] >= now:
            now = existing["created_at"] + timedelta(microseconds=1)
        row = {
            **kwargs,
            "status": "active",
            "status_reason": None,
            "last_refreshed_at": None,
            # Every connect restarts created_at (the connection marker), as in Postgres.
            "created_at": now,
            "updated_at": now,
        }
        self.rows[kwargs["user_id"]] = row
        return dict(row)

    async def update_tokens(self, *, user_id: str, refreshed_at: datetime, **kwargs: Any):
        self.calls.append("update_tokens")
        row = self.rows.get(user_id)
        if row is None:
            return None
        row.update(kwargs)
        row.update(
            status="active",
            status_reason=None,
            last_refreshed_at=refreshed_at,
            updated_at=refreshed_at,
        )
        return dict(row)

    async def mark_reconnect_required(
        self, user_id: str, reason: str, *, ciphertext: str | None = None
    ) -> bool:
        self.calls.append("mark_reconnect_required")
        row = self.rows.get(user_id)
        if row is None:
            return False
        if ciphertext is not None and row["access_token_encrypted"] != ciphertext:
            return False
        row.update(status="reconnect_required", status_reason=reason)
        return True

    async def delete(self, user_id: str, *, ciphertext: str | None = None) -> bool:
        self.calls.append("delete")
        row = self.rows.get(user_id)
        if row is None or (ciphertext is not None and row["access_token_encrypted"] != ciphertext):
            return False
        del self.rows[user_id]
        return True


class FakeAuditRepo:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def record(self, **kwargs: Any) -> None:
        self.rows.append(kwargs)


class FakeRedis:
    """Stands in for the route module's Redis helpers (``_redis_setex``/``_redis_read``)."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int] = {}
        self.now = 1000.0  # Redis TIME, settable by tests

    async def time(self) -> float:
        return self.now

    async def mark_disconnect(self, key: str, ttl: int) -> float:
        """Mirrors the Lua script: cutoff = max(Redis TIME, stored cutoff)."""
        import json

        at = self.now
        raw = self.store.get(key)
        if raw:
            with contextlib.suppress(KeyError, TypeError, ValueError):
                at = max(at, float(json.loads(raw)["at"]))
        self.store[key] = json.dumps({"at": f"{at:.6f}"})
        self.ttls[key] = ttl
        return at

    async def setex(self, key: str, payload: dict[str, Any], *, ttl: int | None = None) -> None:
        import json

        self.store[key] = json.dumps(payload)
        self.ttls[key] = ttl or 600

    async def claim(self, key: str) -> tuple[dict[str, Any] | None, int | None]:
        import json

        raw = self.store.pop(key, None)
        ttl = self.ttls.pop(key, 600)
        return (json.loads(raw), ttl) if raw else (None, None)

    async def read(self, key: str, *, delete: bool) -> dict[str, Any] | None:
        import json

        raw = self.store.pop(key, None) if delete else self.store.get(key)
        return json.loads(raw) if raw else None
