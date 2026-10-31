"""Review-bot credential (LIVE-CONTRACT 3.2).

A ``review_bot`` token is ``srb_<env>_<32 random bytes, base64url>``. Neura
stores only its SHA-256 in ``user_api_tokens`` with ``kind='review_bot'``, no
user and ``scopes=['reviews:ingest', 'reviews:jobs']`` (migration 089). It can
never authenticate as a user: the user lookup inner-joins ``users`` and a bot
row has no ``user_id``.

:func:`require_review_ingest` gates ``POST /api/reviews/runs``: a review-bot
token with ``reviews:ingest``, or (kept for local tooling) the usual bearer
auth plus the admin role. It returns the actor whose ``ingested_by`` the
ingest records (``review_bot:<token id>`` or the admin's user id).
"""

from __future__ import annotations

import re
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from fastapi import HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials

from neura.db.models.review import REVIEW_BOT_SCOPES
from neura.db.models.user_api_token import fingerprint_api_token, hash_api_token

log = structlog.get_logger(__name__)

TOKEN_PREFIX = "srb_"
INGEST_SCOPE = "reviews:ingest"
# Host review launcher (LIVE-CONTRACT A1): its token carries only this scope.
LAUNCHER_SCOPE = "reviews:launcher"
LAUNCHER_SCOPES: tuple[str, ...] = (LAUNCHER_SCOPE,)
_ENV = re.compile(r"^[a-z0-9-]{1,32}$")
_TOKEN = re.compile(r"^srb_[a-z0-9-]{1,32}_[A-Za-z0-9_-]{43}$")


def mint_token(env: str) -> str:
    if not _ENV.match(env):
        raise ValueError("env must be 1-32 chars of a-z, 0-9 and '-'")
    return f"{TOKEN_PREFIX}{env}_{secrets.token_urlsafe(32)}"


def looks_like_review_bot_token(token: str) -> bool:
    return bool(_TOKEN.match(token or ""))


@dataclass(frozen=True)
class ReviewActor:
    kind: str  # "review_bot" | "user"
    id: str
    scopes: tuple[str, ...] = ()

    @property
    def ingested_by(self) -> str:
        return f"review_bot:{self.id}" if self.kind == "review_bot" else self.id


class ReviewBotTokenRepository:
    """``user_api_tokens`` rows of kind ``review_bot`` (asyncpg pool)."""

    def __init__(self, db: Any) -> None:
        self._db = db

    def _pool(self) -> Any:
        if getattr(self._db, "pool", None) is None:
            raise RuntimeError("database pool is not connected")
        return self._db.pool

    async def create(
        self, token: str, *, name: str, scopes: Sequence[str] = REVIEW_BOT_SCOPES
    ) -> dict[str, Any]:
        token_id = str(uuid.uuid4())
        async with self._pool().acquire() as conn:
            row = await conn.fetchrow(
                "INSERT INTO user_api_tokens (id, user_id, name, token_hash, fingerprint, "
                "issued_at, kind, scopes) VALUES ($1, NULL, $2, $3, $4, now(), 'review_bot', $5) "
                "RETURNING id, name, fingerprint, scopes, issued_at",
                token_id,
                name[:64],
                hash_api_token(token),
                fingerprint_api_token(token),
                list(scopes),
            )
        return dict(row)

    async def lookup(self, token: str) -> dict[str, Any] | None:
        async with self._pool().acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, name, fingerprint, scopes, revoked_at FROM user_api_tokens "
                "WHERE token_hash = $1 AND kind = 'review_bot'",
                hash_api_token(token),
            )
            if row is None or row["revoked_at"] is not None:
                return None
            await conn.execute(
                "UPDATE user_api_tokens SET last_used_at = now() WHERE id = $1 "
                "AND (last_used_at IS NULL OR last_used_at < now() - interval '5 minutes')",
                row["id"],
            )
        return dict(row)

    async def revoke(self, ident: str) -> int:
        """Revoke by token id or 12-char fingerprint; returns rows revoked."""
        async with self._pool().acquire() as conn:
            rows = await conn.fetch(
                "UPDATE user_api_tokens SET revoked_at = now() WHERE kind = 'review_bot' "
                "AND revoked_at IS NULL AND (id = $1 OR fingerprint = $1) RETURNING id",
                ident,
            )
        return len(rows)

    async def list(self) -> list[dict[str, Any]]:
        async with self._pool().acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, name, fingerprint, scopes, issued_at, last_used_at, revoked_at "
                "FROM user_api_tokens WHERE kind = 'review_bot' ORDER BY issued_at"
            )
        return [dict(r) for r in rows]


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def _token_repo(request: Request) -> ReviewBotTokenRepository | None:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "review_bot_token_repo", None) if ctx else None
    if repo is not None:
        return repo
    pool = getattr(ctx, "db_pool", None) if ctx else None
    return ReviewBotTokenRepository(pool) if pool is not None else None


async def require_review_ingest(request: Request) -> ReviewActor:
    """FastAPI dependency for the ingest route (rate limited either way)."""
    from neura.server.api_auth import (
        _enforce,
        api_auth_dependency,
        get_rate_limiter,
        rate_limit_dependency,
    )
    from neura.server.authz import require_admin, user_value

    token = _bearer(request)
    if token and token.startswith(TOKEN_PREFIX):
        repo = _token_repo(request)
        row = await repo.lookup(token) if repo and looks_like_review_bot_token(token) else None
        if row is None:
            log.warning("reviews.bot_auth_failed")
            raise HTTPException(status_code=401, detail="Invalid or missing API token")
        scopes = tuple(row.get("scopes") or ())
        if INGEST_SCOPE not in scopes:
            raise HTTPException(status_code=403, detail="Token lacks the reviews:ingest scope")
        _enforce(get_rate_limiter(), f"review_bot:{row['id']}", "api.rate_limited")
        return ReviewActor(kind="review_bot", id=str(row["id"]), scopes=scopes)

    credentials = (
        HTTPAuthorizationCredentials(scheme="Bearer", credentials=token) if token else None
    )
    validated = await api_auth_dependency(request, credentials)
    await rate_limit_dependency(request, validated)
    user = require_admin(request)
    actor = user_value(user, "id")
    return ReviewActor(kind="user", id=str(actor) if actor else "admin")


async def require_review_launcher(request: Request) -> ReviewActor:
    """FastAPI dependency for ``/api/reviews/launcher/*``: a review-bot token with the
    ``reviews:launcher`` scope and nothing else. User and admin bearers are refused."""
    from neura.server.api_auth import _enforce, get_rate_limiter

    token = _bearer(request)
    if not token or not looks_like_review_bot_token(token):
        raise HTTPException(status_code=401, detail="Invalid or missing API token")
    repo = _token_repo(request)
    row = await repo.lookup(token) if repo else None
    if row is None:
        log.warning("reviews.launcher_auth_failed")
        raise HTTPException(status_code=401, detail="Invalid or missing API token")
    scopes = tuple(row.get("scopes") or ())
    if LAUNCHER_SCOPE not in scopes:
        raise HTTPException(status_code=403, detail="Token lacks the reviews:launcher scope")
    _enforce(get_rate_limiter(), f"review_launcher:{row['id']}", "api.rate_limited")
    return ReviewActor(kind="review_bot", id=str(row["id"]), scopes=scopes)
