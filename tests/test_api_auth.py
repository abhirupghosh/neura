"""Tests for API authentication and rate limiting (NEURA-310)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from neura.db.models.user import User
from neura.server.api_auth import (
    RateLimiter,
    _populate_user_from_proxy,
    _rate_limit_key,
    _verify_user_id_signature,
    api_auth_dependency,
    get_rate_limiter,
    get_read_rate_limiter,
    rate_limit_dependency,
    read_rate_limit_dependency,
    verify_api_token,
)


class TestVerifyApiToken:
    def test_returns_false_when_auth_token_unconfigured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When API_AUTH_TOKEN is empty, shared-token auth fails closed."""
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test")
        monkeypatch.setenv("API_AUTH_TOKEN", "")
        from neura.config import Settings

        settings = Settings()
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value=settings.API_AUTH_TOKEN,
        ):
            assert verify_api_token("any-token") is False
            assert verify_api_token("") is False

    def test_returns_true_for_matching_token(self) -> None:
        """Correct token returns True."""
        with patch("neura.server.api_auth._get_api_auth_token", return_value="secret-token"):
            assert verify_api_token("secret-token") is True

    def test_returns_false_for_wrong_token(self) -> None:
        """Wrong token returns False."""
        with patch("neura.server.api_auth._get_api_auth_token", return_value="secret-token"):
            assert verify_api_token("wrong-token") is False

    def test_returns_false_for_empty_token_when_configured(self) -> None:
        """Empty token is rejected when a secret is configured."""
        with patch("neura.server.api_auth._get_api_auth_token", return_value="secret-token"):
            assert verify_api_token("") is False

    def test_proxy_signature_rejects_fallback_key_when_auth_token_unconfigured(self) -> None:
        """Proxy identity headers are ignored if the signing key is missing."""
        import hmac

        user_id = "admin-1"
        fallback_signature = hmac.new(b"no-auth-token", user_id.encode(), "sha256").hexdigest()
        request = SimpleNamespace(
            headers={
                "x-user-id": user_id,
                "x-user-id-signature": fallback_signature,
                "x-user-role": "admin",
            }
        )

        with patch("neura.server.api_auth._get_api_auth_token", return_value=""):
            assert _verify_user_id_signature(request) is None


class TestRateLimiter:
    def test_allows_under_limit(self) -> None:
        """Requests under the limit are allowed."""
        limiter = RateLimiter(max_requests=5, window_seconds=60)
        for _ in range(5):
            assert limiter.is_allowed("key1") is True

    def test_rejects_over_limit(self) -> None:
        """Requests exceeding the limit are rejected."""
        limiter = RateLimiter(max_requests=3, window_seconds=60)
        for _ in range(3):
            assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False

    def test_different_keys_are_independent(self) -> None:
        """Each key has its own counter."""
        limiter = RateLimiter(max_requests=2, window_seconds=60)
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False
        # key2 should still be allowed
        assert limiter.is_allowed("key2") is True
        assert limiter.is_allowed("key2") is True

    def test_window_expiry_resets_counter(self) -> None:
        """Timestamps older than the window are pruned."""
        limiter = RateLimiter(max_requests=2, window_seconds=1)
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False

        # Manually age all timestamps past the window
        aged = time.monotonic() - 2.0
        limiter._hits["key1"] = [aged, aged]

        assert limiter.is_allowed("key1") is True

    def test_reset_single_key(self) -> None:
        """Resetting a single key clears only that key."""
        limiter = RateLimiter(max_requests=1, window_seconds=60)
        assert limiter.is_allowed("key1") is True
        assert limiter.is_allowed("key1") is False
        limiter.reset("key1")
        assert limiter.is_allowed("key1") is True

    def test_reset_all_keys(self) -> None:
        """Resetting without a key clears everything."""
        limiter = RateLimiter(max_requests=1, window_seconds=60)
        assert limiter.is_allowed("a") is True
        assert limiter.is_allowed("b") is True
        assert limiter.is_allowed("a") is False
        assert limiter.is_allowed("b") is False
        limiter.reset()
        assert limiter.is_allowed("a") is True
        assert limiter.is_allowed("b") is True


class TestRateLimitKey:
    def test_uses_verified_proxy_user_when_present(self) -> None:
        request = SimpleNamespace(
            state=SimpleNamespace(user={"id": "better-auth-user-id"}),
            client=SimpleNamespace(host="203.0.113.10"),
        )

        assert _rate_limit_key(request, "shared-token") == "user:better-auth-user-id"

    def test_falls_back_to_token_without_proxy_user(self) -> None:
        request = SimpleNamespace(
            state=SimpleNamespace(),
            client=SimpleNamespace(host="203.0.113.10"),
        )

        assert _rate_limit_key(request, "shared-token") == "shared-token"

    def test_falls_back_to_client_without_token(self) -> None:
        request = SimpleNamespace(
            state=SimpleNamespace(),
            client=SimpleNamespace(host="203.0.113.10"),
        )

        assert _rate_limit_key(request, "") == "203.0.113.10"


class TestPopulateUserFromProxy:
    @staticmethod
    def _request(headers: dict[str, str], db_pool: object | None = object()) -> SimpleNamespace:
        return SimpleNamespace(
            headers=headers,
            app=SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(db_pool=db_pool))),
            state=SimpleNamespace(),
        )

    @staticmethod
    def _user(user_id: str, email: str, name: str = "Abhirup Ghosh") -> User:
        return User(
            id=user_id,
            email=email,
            name=name,
            password_hash=User.hash_password("placeholder-secret"),
            api_token=None,
            role="admin",
            agent_slot=None,
            is_active=True,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )

    @pytest.mark.asyncio
    async def test_reuses_existing_user_by_id(self) -> None:
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        repo = AsyncMock()
        repo.get_by_id.return_value = user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "legacy-id")

        assert request.state.user == user
        repo.get_by_email_any_status.assert_not_awaited()
        repo.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_proxy_role_header_cannot_escalate_stored_viewer_by_id(self) -> None:
        """``X-User-Role: admin`` must not make a stored viewer an admin.

        The header is unsigned. Anyone holding ``API_AUTH_TOKEN`` can send it
        alongside a validly signed ``X-User-Id``, so if it landed on
        ``request.state.user.role`` every ``_require_admin`` gate in the app
        would read the spoof back as authority.
        """
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        user.role = "viewer"
        repo = AsyncMock()
        repo.get_by_id.return_value = user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "legacy-id")

        assert request.state.user is user
        assert request.state.user.role == "viewer"
        repo.get_by_email_any_status.assert_not_awaited()
        repo.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_proxy_role_header_cannot_demote_stored_admin_by_id(self) -> None:
        """The header is not authority in *either* direction.

        A stored admin sending ``X-User-Role: viewer`` keeps admin. This is
        intended: the ``users`` row is the single source of truth, and letting
        the header demote would leave the gate's answer depending on an
        untrusted input even where it happens to fail closed.
        """
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "viewer",
            }
        )
        user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        user.role = "admin"
        repo = AsyncMock()
        repo.get_by_id.return_value = user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "legacy-id")

        assert request.state.user.role == "admin"

    @pytest.mark.asyncio
    async def test_proxy_inactive_flag_overrides_existing_user_by_id(self) -> None:
        """``X-User-Is-Active: false`` still deactivates — it only *reduces*."""
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
                "x-user-is-active": "false",
            }
        )
        user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        user.role = "viewer"
        repo = AsyncMock()
        repo.get_by_id.return_value = user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "legacy-id")

        assert request.state.user is user
        assert request.state.user.role == "viewer"
        assert request.state.user.is_active is False
        repo.reactivate.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_reuses_existing_user_by_email_when_proxy_id_differs(self) -> None:
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        legacy_user = self._user(
            "a0000000-0000-0000-0000-000000000001", "abhirup.ghosh@abhirupghosh.com"
        )
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = legacy_user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user == legacy_user
        repo.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_proxy_role_header_cannot_escalate_stored_viewer_by_email(self) -> None:
        """Same rule on the email-match path as on the id-match path."""
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        legacy_user = self._user(
            "a0000000-0000-0000-0000-000000000001", "abhirup.ghosh@abhirupghosh.com"
        )
        legacy_user.role = "viewer"
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = legacy_user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user is legacy_user
        assert request.state.user.role == "viewer"
        repo.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_reactivates_soft_deleted_user_by_email(self) -> None:
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        inactive_user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        inactive_user.is_active = False
        active_user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = inactive_user
        repo.reactivate.return_value = active_user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user == active_user
        repo.reactivate.assert_awaited_once_with("legacy-id", name="Abhirup Ghosh", role="admin")
        repo.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_reactivation_never_persists_a_role_from_the_header(self) -> None:
        """Reactivation carries the stored role over, not ``X-User-Role``.

        The sibling of ``test_first_login_never_persists_an_admin_role_from_
        the_header``: ``reactivate`` is the *other* write path that reaches
        ``users.role``. If it took the header value, anyone who can sign a
        user id and name a soft-deleted account's email would promote that
        row to admin, and ``api_telemetry._is_org_admin`` would read the
        promotion straight back as authority on the next request.
        """
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        inactive_user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        inactive_user.is_active = False
        inactive_user.role = "viewer"
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = inactive_user
        repo.reactivate.return_value = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        repo.reactivate.assert_awaited_once_with("legacy-id", name="Abhirup Ghosh", role="viewer")

    @pytest.mark.asyncio
    async def test_proxy_inactive_flag_prevents_reactivation_by_email(self) -> None:
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
                "x-user-is-active": "false",
            }
        )
        inactive_user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        inactive_user.is_active = False
        inactive_user.role = "viewer"
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = inactive_user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user == inactive_user
        assert request.state.user.role == "viewer"
        assert request.state.user.is_active is False
        repo.reactivate.assert_not_awaited()
        repo.create.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_creates_user_when_reactivation_row_disappears(self) -> None:
        request = self._request(
            {
                "x-user-email": "abhirup.ghosh@abhirupghosh.com",
                "x-user-name": "Abhirup Ghosh",
                "x-user-role": "admin",
            }
        )
        inactive_user = self._user("legacy-id", "abhirup.ghosh@abhirupghosh.com")
        inactive_user.is_active = False
        created_user = self._user("better-auth-user-id", "abhirup.ghosh@abhirupghosh.com")
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = inactive_user
        repo.reactivate.return_value = None
        repo.create.return_value = created_user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user == created_user
        repo.reactivate.assert_awaited_once_with("legacy-id", name="Abhirup Ghosh", role="admin")
        repo.create.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_creates_local_user_for_new_better_auth_identity(self) -> None:
        request = self._request(
            {
                "x-user-email": "new.person@abhirupghosh.com",
                "x-user-name": "New Person",
                "x-user-role": "viewer",
            }
        )
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = None

        created_user = self._user("better-auth-user-id", "new.person@abhirupghosh.com", "New Person")
        repo.create.return_value = created_user

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user == created_user
        repo.create.assert_awaited_once()
        inserted = repo.create.await_args.args[0]
        assert inserted.id == "better-auth-user-id"
        assert inserted.email == "new.person@abhirupghosh.com"
        assert inserted.name == "New Person"
        assert inserted.role == "viewer"
        assert inserted.is_active is True

    @pytest.mark.asyncio
    async def test_first_login_never_persists_an_admin_role_from_the_header(self) -> None:
        """``X-User-Role`` is unsigned — it must not mint an admin row.

        Only ``X-User-Id`` carries an HMAC. Server-side role checks that
        avoid trusting the header by re-reading ``users.role``
        (``api_telemetry._is_org_admin``, which gates cross-user
        telemetry reads) are only sound if the header never *writes*
        that column. Otherwise anyone able to sign an unseen user id
        provisions themselves an admin row on request one and reads it
        back as authority on request two.
        """
        request = self._request(
            {
                "x-user-email": "never.seen@abhirupghosh.com",
                "x-user-name": "Never Seen",
                "x-user-role": "admin",
            }
        )
        repo = AsyncMock()
        repo.get_by_id.return_value = None
        repo.get_by_email_any_status.return_value = None
        repo.create.return_value = self._user("unseen-id", "never.seen@abhirupghosh.com")

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "unseen-id")

        inserted = repo.create.await_args.args[0]
        assert inserted.role == "viewer"

    @pytest.mark.asyncio
    async def test_recovers_when_concurrent_create_wins_race(self) -> None:
        class PostgresDuplicateKeyError(Exception):
            sqlstate = "23505"

        request = self._request(
            {
                "x-user-email": "new.person@abhirupghosh.com",
                "x-user-name": "New Person",
                "x-user-role": "viewer",
            }
        )
        repo = AsyncMock()
        repo.get_by_id.side_effect = [
            None,
            self._user("better-auth-user-id", "new.person@abhirupghosh.com", "New Person"),
        ]
        repo.get_by_email_any_status.return_value = None
        repo.create.side_effect = PostgresDuplicateKeyError("duplicate key value")

        with patch("neura.db.repositories.user_repo.UserRepository", return_value=repo):
            await _populate_user_from_proxy(request, "better-auth-user-id")

        assert request.state.user.id == "better-auth-user-id"
        repo.create.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_sets_dict_user_when_no_db_pool(self) -> None:
        request = self._request(
            {
                "x-user-email": "proxy@abhirupghosh.com",
                "x-user-name": "Proxy User",
                "x-user-role": "viewer",
            },
            db_pool=None,
        )

        await _populate_user_from_proxy(request, "proxy-uid")

        assert request.state.user == {
            "id": "proxy-uid",
            "email": "proxy@abhirupghosh.com",
            "name": "Proxy User",
            "role": "viewer",
            "is_active": True,
        }

    @pytest.mark.asyncio
    async def test_no_db_fallback_user_is_always_viewer(self) -> None:
        """No stored row → no authority to read → fail closed at ``viewer``.

        Without a ``db_pool`` the only role candidate is the unsigned header,
        so the fallback dict hard-codes ``viewer`` rather than let a
        shared-token caller hand themselves ``admin`` on a DB-less deploy.
        """
        request = self._request(
            {
                "x-user-email": "proxy@abhirupghosh.com",
                "x-user-name": "Proxy User",
                "x-user-role": "admin",
            },
            db_pool=None,
        )

        await _populate_user_from_proxy(request, "proxy-uid")

        assert request.state.user["role"] == "viewer"

    @pytest.mark.asyncio
    async def test_sets_inactive_dict_user_from_proxy_header_without_db_pool(self) -> None:
        request = self._request(
            {
                "x-user-email": "proxy@abhirupghosh.com",
                "x-user-name": "Proxy User",
                "x-user-role": "admin",
                "x-user-is-active": "false",
            },
            db_pool=None,
        )

        await _populate_user_from_proxy(request, "proxy-uid")

        assert request.state.user["is_active"] is False

    @pytest.mark.asyncio
    async def test_shared_token_rejects_inactive_proxy_user_without_db_pool(self) -> None:
        import hmac

        user_id = "inactive-better-auth-user"
        secret = "secret-token"
        signature = hmac.new(secret.encode(), user_id.encode(), "sha256").hexdigest()
        request = self._request(
            {
                "x-user-id": user_id,
                "x-user-id-signature": signature,
                "x-user-email": "inactive@abhirupghosh.com",
                "x-user-role": "viewer",
                "x-user-is-active": "false",
            },
            db_pool=None,
        )
        credentials = SimpleNamespace(credentials=secret)

        with (
            patch("neura.server.api_auth._get_api_auth_token", return_value=secret),
            pytest.raises(HTTPException) as exc_info,
        ):
            await api_auth_dependency(request, credentials)

        assert exc_info.value.status_code == 403
        assert request.state.user["is_active"] is False


# ---------------------------------------------------------------------------
# Split rate-limit dependencies (NEURA-654)
# ---------------------------------------------------------------------------
#
# Two FastAPI dependencies share auth + bucketing logic but consume
# different RateLimiter singletons: the strict 100/60s window for write
# endpoints (`rate_limit_dependency`) and the relaxed 500/60s window for
# read endpoints (`read_rate_limit_dependency`). The tests below
# exercise the two singletons independently to lock in the split.


class TestReadRateLimitDependency:
    """NEURA-654 — relaxed limiter for /api/telemetry/* GETs."""

    def setup_method(self) -> None:
        # Each test starts with empty buckets so the assertions don't
        # depend on order or on residue from other module-level state.
        get_rate_limiter().reset()
        get_read_rate_limiter().reset()

    def test_relaxed_limiter_is_500_per_60s(self) -> None:
        """The dedicated read limiter allows 500 reqs in the window."""
        limiter = get_read_rate_limiter()
        assert limiter.max_requests == 500
        assert limiter.window_seconds == 60

    def test_strict_limiter_unchanged_at_100_per_60s(self) -> None:
        """The legacy strict limiter still caps at 100 — write paths must
        not regress when the read split lands."""
        limiter = get_rate_limiter()
        assert limiter.max_requests == 100
        assert limiter.window_seconds == 60

    @pytest.mark.asyncio
    async def test_relaxed_dep_allows_first_500_calls_then_429s(self) -> None:
        request = SimpleNamespace(
            state=SimpleNamespace(user={"id": "user-1"}),
            client=SimpleNamespace(host="203.0.113.10"),
        )
        # 500 calls succeed
        for _ in range(500):
            token = await read_rate_limit_dependency(request, token="t")
            assert token == "t"
        # 501st must 429
        with pytest.raises(HTTPException) as exc_info:
            await read_rate_limit_dependency(request, token="t")
        assert exc_info.value.status_code == 429

    @pytest.mark.asyncio
    async def test_strict_dep_still_429s_at_100(self) -> None:
        request = SimpleNamespace(
            state=SimpleNamespace(user={"id": "user-1"}),
            client=SimpleNamespace(host="203.0.113.10"),
        )
        for _ in range(100):
            token = await rate_limit_dependency(request, token="t")
            assert token == "t"
        with pytest.raises(HTTPException) as exc_info:
            await rate_limit_dependency(request, token="t")
        assert exc_info.value.status_code == 429

    @pytest.mark.asyncio
    async def test_strict_and_relaxed_buckets_are_independent(self) -> None:
        """Exhausting the strict bucket for a user must not affect their
        relaxed bucket (and vice versa). This is the core invariant the
        whole NEURA-654 split rests on."""
        request = SimpleNamespace(
            state=SimpleNamespace(user={"id": "user-1"}),
            client=SimpleNamespace(host="203.0.113.10"),
        )
        # Burn the strict limit for user-1.
        for _ in range(100):
            await rate_limit_dependency(request, token="t")
        with pytest.raises(HTTPException) as exc_info:
            await rate_limit_dependency(request, token="t")
        assert exc_info.value.status_code == 429

        # The relaxed bucket for the same user must still be wide open.
        for _ in range(50):
            token = await read_rate_limit_dependency(request, token="t")
            assert token == "t"

    @pytest.mark.asyncio
    async def test_different_users_have_independent_relaxed_buckets(self) -> None:
        request_a = SimpleNamespace(
            state=SimpleNamespace(user={"id": "user-a"}),
            client=SimpleNamespace(host="203.0.113.10"),
        )
        request_b = SimpleNamespace(
            state=SimpleNamespace(user={"id": "user-b"}),
            client=SimpleNamespace(host="203.0.113.11"),
        )
        # Burn user-a's relaxed bucket.
        for _ in range(500):
            await read_rate_limit_dependency(request_a, token="t")
        with pytest.raises(HTTPException):
            await read_rate_limit_dependency(request_a, token="t")
        # user-b is untouched.
        token = await read_rate_limit_dependency(request_b, token="t")
        assert token == "t"

    def teardown_method(self) -> None:
        get_rate_limiter().reset()
        get_read_rate_limiter().reset()
