"""Tests for self-service /api/me/api-token endpoints (api_me.py)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import Settings
from neura.db.models.user import User

# ---------------------------------------------------------------------------
# Settings / fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "API_AUTH_TOKEN": "shared-token",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


@dataclass
class MockCtx:
    db_pool: Any
    user_repo: Any
    user_api_token_repo: Any = None


def _make_user(
    *,
    user_id: str = "user-1",
    api_token: str | None = None,
    issued_at: datetime | None = None,
    is_active: bool = True,
) -> User:
    return User(
        id=user_id,
        email="user@example.com",
        name="User One",
        password_hash="hash",
        api_token=api_token,
        role="viewer",
        agent_slot=None,
        is_active=is_active,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        api_token_issued_at=issued_at,
    )


def _token_row(
    *,
    token_id: str = "tok-1",
    name: str = "Untitled token",
    raw: str = "f" * 64,
    issued_at: datetime | None = None,
    last_used_at: datetime | None = None,
    revoked_at: datetime | None = None,
) -> Any:
    from neura.db.models.user_api_token import UserApiToken, fingerprint_api_token, hash_api_token

    issued = issued_at or datetime(2026, 5, 14, 7, 0, 0, tzinfo=UTC)
    return UserApiToken(
        id=token_id,
        user_id="user-1",
        name=name,
        token_hash=hash_api_token(raw),
        fingerprint=fingerprint_api_token(raw),
        issued_at=issued,
        last_used_at=last_used_at,
        revoked_at=revoked_at,
        created_at=issued,
    )


def _make_app(
    *,
    inject_user: User | dict[str, Any] | None,
    user_repo: AsyncMock | None = None,
    token_repo: AsyncMock | None = None,
    override_auth: bool = True,
) -> tuple[FastAPI, AsyncMock, AsyncMock]:
    """Build an isolated FastAPI app with the /api/me router and mock repos.

    When ``inject_user`` is None, ``request.state.user`` is not set on the
    request — simulating a shared-token caller without per-user identity.
    """
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_me import register_api_me

    _make_settings()
    app = FastAPI()
    register_api_me(app)

    if override_auth:
        app.dependency_overrides[api_auth_dependency] = lambda: "shared-token"

    repo = user_repo or AsyncMock()
    tokens = token_repo or AsyncMock()
    ctx = MockCtx(db_pool=MagicMock(), user_repo=repo, user_api_token_repo=tokens)
    app.state.ctx = ctx

    class InjectUserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if inject_user is not None:
                request.state.user = inject_user
            return await call_next(request)

    app.add_middleware(InjectUserMiddleware)
    return app, repo, tokens


def _client(app: FastAPI) -> TestClient:
    return TestClient(app)


# ---------------------------------------------------------------------------
# GET /api/me/api-token
# ---------------------------------------------------------------------------


class TestGetApiTokenState:
    def test_returns_exists_false_when_user_has_no_token(self) -> None:
        user = _make_user(api_token=None)
        tokens = AsyncMock()
        tokens.get_newest_active = AsyncMock(return_value=None)
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=user)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).get("/api/me/api-token")

        assert response.status_code == 200
        body = response.json()
        assert body == {"exists": False, "fingerprint": None, "issued_at": None}

    def test_returns_fingerprint_and_issued_at_when_token_present(self) -> None:
        raw = "f" * 64
        expected_fp = hashlib.sha256(raw.encode()).hexdigest()[:12]
        issued = datetime(2026, 5, 14, 7, 0, 0, tzinfo=UTC)
        user = _make_user(api_token=None)
        tokens = AsyncMock()
        tokens.get_newest_active = AsyncMock(return_value=_token_row(raw=raw, issued_at=issued))
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).get("/api/me/api-token")

        assert response.status_code == 200
        body = response.json()
        assert body["exists"] is True
        assert body["fingerprint"] == expected_fp
        # Raw token must never appear in GET response
        assert raw not in response.text
        assert body["issued_at"] is not None

    def test_legacy_column_fallback_when_table_empty(self) -> None:
        raw = "a" * 64
        user = _make_user(api_token=raw, issued_at=None)
        tokens = AsyncMock()
        tokens.get_newest_active = AsyncMock(return_value=None)
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=user)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).get("/api/me/api-token")

        body = response.json()
        assert body["exists"] is True
        assert body["issued_at"] is None
        assert body["fingerprint"] == hashlib.sha256(raw.encode()).hexdigest()[:12]

    def test_shared_token_without_per_user_identity_returns_403(self) -> None:
        """No ``request.state.user`` → shared-token caller has no 'me'."""
        tokens = AsyncMock()
        app, _, _ = _make_app(inject_user=None, token_repo=tokens)

        response = _client(app).get("/api/me/api-token")

        assert response.status_code == 403
        assert "per-user session" in response.json()["detail"]
        tokens.get_newest_active.assert_not_called()

    def test_inactive_user_returns_403(self) -> None:
        user = _make_user(is_active=False)
        app, _, _ = _make_app(inject_user=user)

        response = _client(app).get("/api/me/api-token")

        assert response.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/me/api-token
# ---------------------------------------------------------------------------


class TestMintApiToken:
    def test_post_mints_new_token_and_persists_it(self) -> None:
        user = _make_user(api_token=None)
        tokens = AsyncMock()

        async def _create(**kwargs: Any) -> Any:
            return _token_row(raw=kwargs["raw_token"], name="Untitled token")

        tokens.create = AsyncMock(side_effect=_create)
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).post("/api/me/api-token")

        assert response.status_code == 200
        body = response.json()
        assert "token" in body
        token = body["token"]
        # 64-char hex (secrets.token_hex(32))
        assert len(token) == 64
        int(token, 16)  # raises if not hex
        # Fingerprint matches sha256[:12]
        assert body["fingerprint"] == hashlib.sha256(token.encode()).hexdigest()[:12]
        assert body["issued_at"] is not None
        tokens.create.assert_awaited_once()
        kwargs = tokens.create.await_args.kwargs
        assert kwargs["user_id"] == user.id
        assert kwargs["raw_token"] == token

    def test_post_mints_additional_token_without_replacing(self) -> None:
        old_token = "9" * 64
        user = _make_user(api_token=old_token, issued_at=datetime(2026, 1, 1, tzinfo=UTC))
        tokens = AsyncMock()

        async def _create(**kwargs: Any) -> Any:
            return _token_row(raw=kwargs["raw_token"], token_id="tok-2")

        tokens.create = AsyncMock(side_effect=_create)
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).post("/api/me/api-token")

        assert response.status_code == 200
        new_token = response.json()["token"]
        assert new_token != old_token
        tokens.create.assert_awaited_once()

    def test_post_rejected_when_no_per_user_session(self) -> None:
        tokens = AsyncMock()
        app, _, _ = _make_app(inject_user=None, token_repo=tokens)

        response = _client(app).post("/api/me/api-token")

        assert response.status_code == 403
        tokens.create.assert_not_called()


# ---------------------------------------------------------------------------
# DELETE /api/me/api-token
# ---------------------------------------------------------------------------


class TestRevokeApiToken:
    def test_delete_clears_token_and_returns_revoked_true(self) -> None:
        user = _make_user(api_token="x" * 64)
        repo = AsyncMock()
        repo.clear_api_token = AsyncMock(return_value=None)
        tokens = AsyncMock()
        tokens.revoke_all = AsyncMock(return_value=1)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-token")

        assert response.status_code == 200
        assert response.json() == {"revoked": True}
        tokens.revoke_all.assert_awaited_once_with(user.id)
        repo.clear_api_token.assert_awaited_once_with(user.id)

    def test_delete_is_idempotent_when_no_token(self) -> None:
        user = _make_user(api_token=None)
        repo = AsyncMock()
        repo.clear_api_token = AsyncMock(return_value=None)
        tokens = AsyncMock()
        tokens.revoke_all = AsyncMock(return_value=0)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-token")

        assert response.status_code == 200
        assert response.json() == {"revoked": True}
        tokens.revoke_all.assert_awaited_once_with(user.id)
        repo.clear_api_token.assert_awaited_once_with(user.id)

    def test_delete_rejected_when_no_per_user_session(self) -> None:
        tokens = AsyncMock()
        repo = AsyncMock()
        app, _, _ = _make_app(inject_user=None, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-token")

        assert response.status_code == 403
        tokens.revoke_all.assert_not_called()
        repo.clear_api_token.assert_not_called()


# ---------------------------------------------------------------------------
# Rate limiting (one canary test — limiter is shared module-level state)
# ---------------------------------------------------------------------------


class TestRateLimit:
    def test_rate_limit_applies_to_me_routes(self) -> None:
        """The /api/me router is wired through rate_limit_dependency."""
        from neura.server.api_auth import get_rate_limiter

        user = _make_user(api_token=None)
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=user)
        tokens = AsyncMock()
        tokens.get_newest_active = AsyncMock(return_value=None)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        limiter = get_rate_limiter()
        # Reset and exhaust the bucket for this proxied user key
        limiter.reset()
        for _ in range(limiter.max_requests):
            assert limiter.is_allowed("user:user-1") is True

        try:
            response = _client(app).get("/api/me/api-token")
            assert response.status_code == 429
        finally:
            limiter.reset()


# ---------------------------------------------------------------------------
# UserRepository helpers (smoke-level — they are thin SQL wrappers)
# ---------------------------------------------------------------------------


class TestUserRepoTokenMethods:
    @pytest.mark.asyncio
    async def test_update_api_token_issues_update_with_now(self) -> None:
        from neura.db.repositories.user_repo import UserRepository

        db = MagicMock()
        db.execute = AsyncMock(return_value=[])
        db.dialect = "postgres"
        repo = UserRepository(db=db)

        await repo.update_api_token("user-1", "tok")

        db.execute.assert_awaited_once()
        sql, args = db.execute.await_args.args
        assert "UPDATE users" in sql
        assert "api_token = %s" in sql
        assert "api_token_issued_at = NOW()" in sql
        assert args == ("tok", "user-1")

    @pytest.mark.asyncio
    async def test_clear_api_token_nulls_both_columns(self) -> None:
        from neura.db.repositories.user_repo import UserRepository

        db = MagicMock()
        db.execute = AsyncMock(return_value=[])
        db.dialect = "postgres"
        repo = UserRepository(db=db)

        await repo.clear_api_token("user-1")

        db.execute.assert_awaited_once()
        sql, args = db.execute.await_args.args
        assert "api_token = NULL" in sql
        assert "api_token_issued_at = NULL" in sql
        assert args == ("user-1",)


# ---------------------------------------------------------------------------
# Helper: _require_per_user_session raises plainly
# ---------------------------------------------------------------------------


class TestRequirePerUserSessionHelper:
    def test_raises_403_when_user_state_missing(self) -> None:
        from neura.server.api_me import _require_per_user_session

        request = MagicMock()
        request.state = MagicMock(spec=[])  # no ``user`` attr

        with pytest.raises(HTTPException) as exc:
            _require_per_user_session(request)
        assert exc.value.status_code == 403


# ---------------------------------------------------------------------------
# Plural /api/me/api-tokens
# ---------------------------------------------------------------------------


class TestListApiTokens:
    def test_empty_list(self) -> None:
        user = _make_user()
        tokens = AsyncMock()
        tokens.list_active = AsyncMock(return_value=[])
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).get("/api/me/api-tokens")

        assert response.status_code == 200
        body = response.json()
        assert body["tokens"] == []
        assert body["max_tokens"] == 10

    def test_returns_items_without_raw_values(self) -> None:
        raw = "f" * 64
        user = _make_user()
        tokens = AsyncMock()
        tokens.list_active = AsyncMock(
            return_value=[_token_row(raw=raw, name="Laptop", last_used_at=None)]
        )
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).get("/api/me/api-tokens")

        assert response.status_code == 200
        body = response.json()
        assert len(body["tokens"]) == 1
        item = body["tokens"][0]
        assert item["name"] == "Laptop"
        assert item["fingerprint"] == hashlib.sha256(raw.encode()).hexdigest()[:12]
        assert raw not in response.text
        assert "token_hash" not in item

    def test_shared_token_without_identity_returns_403(self) -> None:
        tokens = AsyncMock()
        app, _, _ = _make_app(inject_user=None, token_repo=tokens)
        response = _client(app).get("/api/me/api-tokens")
        assert response.status_code == 403
        tokens.list_active.assert_not_called()


class TestMintApiTokens:
    def test_mints_named_token(self) -> None:
        user = _make_user()
        tokens = AsyncMock()

        async def _create(**kwargs: Any) -> Any:
            return _token_row(raw=kwargs["raw_token"], name=kwargs["name"] or "Untitled token")

        tokens.create = AsyncMock(side_effect=_create)
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).post("/api/me/api-tokens", json={"name": "Claude Code"})

        assert response.status_code == 200
        body = response.json()
        assert len(body["token"]) == 64
        assert body["name"] == "Claude Code"
        assert body["id"] == "tok-1"
        tokens.create.assert_awaited_once()
        assert tokens.create.await_args.kwargs["name"] == "Claude Code"

    def test_cap_returns_409(self) -> None:
        from neura.db.models.user_api_token import ApiTokenCapExceededError

        user = _make_user()
        tokens = AsyncMock()
        tokens.create = AsyncMock(side_effect=ApiTokenCapExceededError(10))
        app, _, _ = _make_app(inject_user=user, token_repo=tokens)

        response = _client(app).post("/api/me/api-tokens")

        assert response.status_code == 409
        assert "10" in response.json()["detail"]


class TestRevokeOneApiToken:
    def test_revokes_owned_token(self) -> None:
        user = _make_user(api_token=None)
        tokens = AsyncMock()
        tokens.get_for_user = AsyncMock(return_value=_token_row())
        tokens.revoke = AsyncMock(return_value=True)
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=user)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-tokens/tok-1")

        assert response.status_code == 200
        assert response.json() == {"revoked": True}
        tokens.revoke.assert_awaited_once_with("tok-1", user.id)
        repo.clear_api_token.assert_not_called()

    def test_missing_or_foreign_token_returns_404(self) -> None:
        user = _make_user()
        tokens = AsyncMock()
        tokens.get_for_user = AsyncMock(return_value=None)
        tokens.revoke = AsyncMock(return_value=None)
        repo = AsyncMock()
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-tokens/someone-elses")

        assert response.status_code == 404
        repo.clear_api_token.assert_not_called()

    def test_revokes_matching_leftover_legacy_column(self) -> None:
        raw = "f" * 64
        user = _make_user(api_token=raw)
        tokens = AsyncMock()
        tokens.get_for_user = AsyncMock(return_value=_token_row(raw=raw))
        tokens.revoke = AsyncMock(return_value=True)
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=user)
        repo.clear_api_token = AsyncMock(return_value=None)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-tokens/tok-1")

        assert response.status_code == 200
        repo.clear_api_token.assert_awaited_once_with(user.id)

    def test_leaves_unrelated_legacy_column(self) -> None:
        user = _make_user(api_token="other-secret")
        tokens = AsyncMock()
        tokens.get_for_user = AsyncMock(return_value=_token_row(raw="f" * 64))
        tokens.revoke = AsyncMock(return_value=True)
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=user)
        repo.clear_api_token = AsyncMock(return_value=None)
        app, _, _ = _make_app(inject_user=user, user_repo=repo, token_repo=tokens)

        response = _client(app).delete("/api/me/api-tokens/tok-1")

        assert response.status_code == 200
        repo.clear_api_token.assert_not_called()
