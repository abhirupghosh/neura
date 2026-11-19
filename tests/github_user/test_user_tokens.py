"""Tests for :class:`GitHubUserTokenService`: encryption at rest, refresh, revocation."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx

from neura.github import user_auth
from neura.github.crypto import decrypt_token
from neura.github.user_tokens import (
    GitHubAccountInUse,
    GitHubUserNotConnected,
    GitHubUserReconnectRequired,
    GitHubUserTokenService,
    GitHubUserTokenUnavailable,
)
from tests.github_user.conftest import CLIENT_ID
from tests.github_user.fakes import FakeTokenRepo

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
GRANT_URL = f"https://api.github.com/applications/{CLIENT_ID}/grant"
IDENTITY = user_auth.GitHubUserIdentity(id=42, login="octocat")


def _service(repo: FakeTokenRepo, now: datetime = NOW) -> GitHubUserTokenService:
    return GitHubUserTokenService(repo, now=lambda: now)


def _tokens(
    access: str = "ghu_first",
    refresh: str | None = "ghr_first",
    *,
    access_in: timedelta | None = timedelta(hours=8),
    refresh_in: timedelta | None = timedelta(days=180),
) -> user_auth.UserTokenSet:
    return user_auth.UserTokenSet(
        access_token=access,
        access_token_expires_at=NOW + access_in if access_in is not None else None,
        refresh_token=refresh,
        refresh_token_expires_at=NOW + refresh_in if refresh_in is not None else None,
    )


async def _connected(repo: FakeTokenRepo, **kwargs) -> GitHubUserTokenService:
    service = _service(repo)
    await service.store(
        user_id="u1", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens(**kwargs)
    )
    return service


def _refresh_ok(access: str = "ghu_second", refresh: str = "ghr_second") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "access_token": access,
            "expires_in": 28800,
            "refresh_token": refresh,
            "refresh_token_expires_in": 15897600,
        },
    )


async def test_store_encrypts_tokens_at_rest() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    row = repo.rows["u1"]
    assert row["access_token_encrypted"] != "ghu_first"
    assert "ghu_first" not in str(row)
    assert "ghr_first" not in str(row)
    assert decrypt_token(row["access_token_encrypted"]) == "ghu_first"
    assert decrypt_token(row["refresh_token_encrypted"]) == "ghr_first"
    status = await service.status("u1")
    assert status.state == "active"
    assert status.github_login == "octocat"
    assert "ghu_first" not in repr(status)


async def test_status_not_connected() -> None:
    status = await _service(FakeTokenRepo()).status("nobody")
    assert status.state == "not_connected"


async def test_credential_returns_decrypted_token_without_refresh() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    cred = await service.credential("u1")
    assert cred.access_token == "ghu_first"
    assert cred.github_login == "octocat"
    assert "ghu_first" not in repr(cred)
    assert "update_tokens" not in repo.calls


async def test_credential_not_connected() -> None:
    with pytest.raises(GitHubUserNotConnected):
        await _service(FakeTokenRepo()).credential("u1")


@respx.mock
async def test_expired_token_is_refreshed_and_rotated() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    route = respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
    cred = await _service(repo).credential("u1")
    assert cred.access_token == "ghu_second"
    assert route.call_count == 1
    assert b"ghr_first" in route.calls.last.request.content
    row = repo.rows["u1"]
    assert decrypt_token(row["access_token_encrypted"]) == "ghu_second"
    assert decrypt_token(row["refresh_token_encrypted"]) == "ghr_second"
    assert row["last_refreshed_at"] == NOW
    assert row["access_token_expires_at"] == NOW + timedelta(hours=8)


@respx.mock
async def test_token_inside_skew_window_is_refreshed() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=3))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
    assert (await _service(repo).credential("u1")).access_token == "ghu_second"


@respx.mock
async def test_concurrent_refreshes_hit_github_once() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))

    async def slow_refresh(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.05)
        return _refresh_ok()

    route = respx.post(user_auth.GITHUB_TOKEN_URL).mock(side_effect=slow_refresh)
    service = _service(repo)
    first, second = await asyncio.gather(service.credential("u1"), service.credential("u1"))
    assert first.access_token == second.access_token == "ghu_second"
    assert route.call_count == 1


@respx.mock
async def test_rejected_refresh_marks_reconnect_required() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"error": "bad_refresh_token"})
    )
    service = _service(repo)
    with pytest.raises(GitHubUserReconnectRequired) as info:
        await service.credential("u1")
    assert info.value.reason == "refresh_rejected"
    assert repo.rows["u1"]["status"] == "reconnect_required"
    status = await service.status("u1")
    assert status.state == "reconnect_required"
    assert status.reason == "refresh_rejected"
    with pytest.raises(GitHubUserReconnectRequired):
        await service.credential("u1")


async def test_expired_refresh_token_marks_reconnect_without_calling_github() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1), refresh_in=timedelta(seconds=-1))
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(user_auth.GITHUB_TOKEN_URL)
        with pytest.raises(GitHubUserReconnectRequired) as info:
            await _service(repo).credential("u1")
        assert route.call_count == 0
    assert info.value.reason == "refresh_expired"


@respx.mock
async def test_transient_refresh_failure_keeps_connection_active() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=httpx.Response(502))
    with pytest.raises(GitHubUserTokenUnavailable):
        await _service(repo).credential("u1")
    assert repo.rows["u1"]["status"] == "active"


@respx.mock
async def test_transient_refresh_failure_uses_still_valid_token() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=2))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=httpx.Response(502))
    cred = await _service(repo).credential("u1")
    assert cred.access_token == "ghu_first"
    assert repo.rows["u1"]["status"] == "active"


async def test_token_from_another_app_requires_reconnect() -> None:
    repo = FakeTokenRepo()
    service = _service(repo)
    await service.store(
        user_id="u1",
        client_id="Iv1.oldapp",
        identity=IDENTITY,
        tokens=_tokens(access_in=timedelta(minutes=-1)),
    )
    with pytest.raises(GitHubUserReconnectRequired) as info:
        await service.credential("u1")
    assert info.value.reason == "app_changed"


async def test_force_refresh_on_non_expiring_token_marks_dead() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo, refresh=None, access_in=None, refresh_in=None)
    assert (await service.credential("u1")).access_token == "ghu_first"
    with pytest.raises(GitHubUserReconnectRequired) as info:
        await service.credential("u1", force_refresh=True)
    assert info.value.reason == "token_rejected"


async def test_undecryptable_token_requires_reconnect() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    repo.rows["u1"]["access_token_encrypted"] = "garbage"
    with pytest.raises(GitHubUserReconnectRequired) as info:
        await service.credential("u1")
    assert info.value.reason == "decrypt_failed"


async def test_github_account_bound_to_another_user_is_refused() -> None:
    repo = FakeTokenRepo()
    await _connected(repo)
    with pytest.raises(GitHubAccountInUse):
        await _service(repo).store(
            user_id="u2", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens()
        )
    assert "u2" not in repo.rows


@respx.mock
async def test_switching_github_account_revokes_previous_grant() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    route = respx.delete(GRANT_URL).mock(return_value=httpx.Response(204))
    await service.store(
        user_id="u1",
        client_id=CLIENT_ID,
        identity=user_auth.GitHubUserIdentity(id=7, login="other"),
        tokens=_tokens("ghu_other", "ghr_other"),
    )
    assert route.call_count == 1
    assert b"ghu_first" in route.calls.last.request.content
    assert repo.rows["u1"]["github_login"] == "other"


async def test_failed_account_switch_keeps_the_previous_grant() -> None:
    """A switch whose save fails must not have revoked the connection it was replacing."""
    repo = FakeTokenRepo()
    service = await _connected(repo)

    async def broken_upsert(**kwargs):
        raise ConnectionError("db down")

    repo.upsert = broken_upsert  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        route = mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        with pytest.raises(ConnectionError):
            await service.store(
                user_id="u1",
                client_id=CLIENT_ID,
                identity=user_auth.GitHubUserIdentity(id=7, login="other"),
                tokens=_tokens("ghu_other", "ghr_other"),
            )
    assert route.call_count == 0
    assert repo.rows["u1"]["github_login"] == "octocat"
    assert (await service.credential("u1")).access_token == "ghu_first"


async def test_switch_lost_to_a_uniqueness_race_keeps_the_previous_grant() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)

    async def raced_upsert(**kwargs):
        raise RuntimeError('duplicate key violates "uq_user_github_tokens_github_user"')

    repo.upsert = raced_upsert  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        route = mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        with pytest.raises(GitHubAccountInUse):
            await service.store(
                user_id="u1",
                client_id=CLIENT_ID,
                identity=user_auth.GitHubUserIdentity(id=7, login="other"),
                tokens=_tokens("ghu_other", "ghr_other"),
            )
    assert route.call_count == 0
    assert repo.rows["u1"]["status"] == "active"


async def test_late_rejection_of_a_replaced_token_keeps_the_new_connection() -> None:
    """A 401 for the old token, arriving after a reconnect, must not kill the new one."""
    repo = FakeTokenRepo()
    service = await _connected(repo)
    old = await service.credential("u1")
    await service.store(
        user_id="u1", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens("ghu_new", "ghr_new")
    )
    await service.mark_reconnect_required("u1", "token_rejected", ciphertext=old.ciphertext)
    assert repo.rows["u1"]["status"] == "active"
    assert (await service.credential("u1")).access_token == "ghu_new"
    # The credential actually in use is still marked.
    current = await service.credential("u1")
    await service.mark_reconnect_required("u1", "token_rejected", ciphertext=current.ciphertext)
    assert repo.rows["u1"]["status"] == "reconnect_required"


async def test_forced_refresh_uses_a_replacement_saved_since_the_rejection() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    old = await service.credential("u1")
    await service.store(
        user_id="u1", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens("ghu_new", "ghr_new")
    )
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
        cred = await service.credential("u1", force_refresh=True, rejected=old.ciphertext)
    assert cred.access_token == "ghu_new"
    assert route.call_count == 0


@respx.mock
async def test_refreshed_credential_carries_its_stored_ciphertext() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
    cred = await _service(repo).credential("u1")
    assert cred.ciphertext == repo.rows["u1"]["access_token_encrypted"]


async def test_disconnect_keeps_a_different_account_connected_meanwhile() -> None:
    """A reconnect to another GitHub account, saved while the revoke was in flight."""
    repo = FakeTokenRepo()
    service = await _connected(repo)

    async def revoke_then_reconnect(request):
        await _service(repo).store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=user_auth.GitHubUserIdentity(id=7, login="other"),
            tokens=_tokens("ghu_other", "ghr_other"),
        )
        return httpx.Response(204)

    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(side_effect=revoke_then_reconnect)
        result = await service.disconnect("u1")
    assert result.had_connection is True
    assert repo.rows["u1"]["github_login"] == "other"
    assert (await service.credential("u1")).access_token == "ghu_other"


async def test_disconnect_still_deletes_a_row_a_refresh_rotated_meanwhile() -> None:
    """A refresh of the same connection during the revoke is covered by that revoke."""
    from neura.github.crypto import encrypt_token

    repo = FakeTokenRepo()
    service = await _connected(repo)

    async def revoke_then_rotate(request):
        await repo.update_tokens(
            user_id="u1",
            access_token_encrypted=encrypt_token("ghu_rot"),
            access_token_expires_at=NOW + timedelta(hours=8),
            refresh_token_encrypted=encrypt_token("ghr_rot"),
            refresh_token_expires_at=NOW + timedelta(days=180),
            refreshed_at=NOW,
        )
        return httpx.Response(204)

    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(side_effect=revoke_then_rotate)
        await service.disconnect("u1")
    assert repo.rows == {}


async def test_disconnect_keeps_the_same_account_reconnected_during_the_revoke() -> None:
    """A fresh authorization of the same account after the revoke started is a new grant."""
    repo = FakeTokenRepo()
    service = await _connected(repo)

    async def revoke_then_reconnect(request):
        await _service(repo).store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=IDENTITY,
            tokens=_tokens("ghu_new", "ghr_new"),
        )
        return httpx.Response(204)

    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(side_effect=revoke_then_reconnect)
        await service.disconnect("u1")
    assert (await service.credential("u1")).access_token == "ghu_new"


@pytest.mark.parametrize("other_account", [True, False])
async def test_disconnect_leaves_a_connection_made_during_its_refresh(other_account) -> None:
    """The refresh before the revoke can race a connect; the new row is not this call's."""
    repo = FakeTokenRepo()
    service = await _connected(repo, access_in=timedelta(minutes=-1))
    identity = user_auth.GitHubUserIdentity(id=7, login="other") if other_account else IDENTITY

    real_credential = service.credential

    async def refresh_then_reconnect(user_id: str, **kwargs):
        # The refresh commits under its row lock; the completion's upsert lands right
        # after, before disconnect re-reads the row.
        cred = await real_credential(user_id, **kwargs)
        await _service(repo).store(
            user_id="u1", client_id=CLIENT_ID, identity=identity, tokens=_tokens("ghu_b", "ghr_b")
        )
        return cred

    service.credential = refresh_then_reconnect  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        mock.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
        grant = mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        result = await service.disconnect("u1")
    assert repo.rows["u1"]["github_user_id"] == identity.id
    assert decrypt_token(repo.rows["u1"]["access_token_encrypted"]) == "ghu_b"
    # Another account: the original grant is still revoked (the switch in store()
    # revokes it too). Same account: never, since that would kill the new grant.
    if other_account:
        assert grant.call_count >= 1
    else:
        assert grant.call_count == 0
    assert b"ghu_b" not in b"".join(c.request.content for c in grant.calls)
    assert result.had_connection is True


async def test_switch_skips_revoking_an_account_the_row_moved_back_to() -> None:
    """A to B switch whose deferred revoke of A runs after a switch back to A."""
    repo = FakeTokenRepo()
    service = await _connected(repo)
    real_upsert = repo.upsert

    async def upsert_then_switch_back(**kwargs):
        row = await real_upsert(**kwargs)
        await real_upsert(**{**kwargs, "github_user_id": IDENTITY.id, "github_login": "octocat"})
        return row

    repo.upsert = upsert_then_switch_back  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        await service.store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=user_auth.GitHubUserIdentity(id=7, login="other"),
            tokens=_tokens("ghu_other", "ghr_other"),
        )
    assert grant.call_count == 0


async def test_decrypt_failure_marks_only_the_ciphertext_that_failed() -> None:
    """A reconnect saved while an action read the old, undecryptable token stays usable."""
    repo = FakeTokenRepo()
    service = await _connected(repo)
    stale = {**repo.rows["u1"], "access_token_encrypted": "not-a-fernet-token"}
    real_get = repo.get
    reads = 0

    async def get(user_id: str):
        nonlocal reads
        reads += 1
        return dict(stale) if reads == 1 else await real_get(user_id)

    repo.get = get  # type: ignore[method-assign]
    with pytest.raises(GitHubUserReconnectRequired):
        await service.credential("u1")
    assert repo.rows["u1"]["status"] == "active"
    assert (await service.credential("u1")).access_token == "ghu_first"


async def test_malformed_encryption_key_does_not_kill_stored_connections(monkeypatch) -> None:
    from neura.config import get_settings

    repo = FakeTokenRepo()
    service = await _connected(repo)
    monkeypatch.setenv("GITHUB_TOKEN_ENCRYPTION_KEY", "not-a-fernet-key")
    get_settings.cache_clear()
    with pytest.raises(GitHubUserTokenUnavailable):
        await service.credential("u1")
    assert repo.rows["u1"]["status"] == "active"


@respx.mock
async def test_disconnect_revokes_grant_and_deletes_row() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    route = respx.delete(GRANT_URL).mock(return_value=httpx.Response(204))
    result = await service.disconnect("u1")
    assert result.had_connection is True
    assert result.revoked_on_github is True
    assert result.github_login == "octocat"
    assert b"ghu_first" in route.calls.last.request.content
    assert "u1" not in repo.rows
    assert (await service.status("u1")).state == "not_connected"


@respx.mock
async def test_disconnect_deletes_locally_even_when_github_fails() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    respx.delete(GRANT_URL).mock(side_effect=httpx.ConnectError("down"))
    result = await service.disconnect("u1")
    assert result.revoked_on_github is False
    assert "u1" not in repo.rows


@respx.mock
async def test_disconnect_with_expired_token_refreshes_then_revokes_new_token() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
    route = respx.delete(GRANT_URL).mock(return_value=httpx.Response(204))
    result = await _service(repo).disconnect("u1")
    assert result.revoked_on_github is True
    assert b"ghu_second" in route.calls.last.request.content
    assert "u1" not in repo.rows


async def test_disconnect_when_not_connected() -> None:
    result = await _service(FakeTokenRepo()).disconnect("u1")
    assert result.had_connection is False
    assert result.revoked_on_github is False


@respx.mock
async def test_wrong_app_secret_is_transient_not_a_dead_grant() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"error": "incorrect_client_credentials"})
    )
    with pytest.raises(GitHubUserTokenUnavailable):
        await _service(repo).credential("u1")
    assert repo.rows["u1"]["status"] == "active"


@respx.mock
async def test_forced_refresh_does_not_fall_back_to_the_rejected_token() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(hours=2))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=httpx.Response(502))
    with pytest.raises(GitHubUserTokenUnavailable):
        await _service(repo).credential("u1", force_refresh=True)
    assert repo.rows["u1"]["status"] == "active"


@respx.mock
async def test_refresh_without_rotated_refresh_token_keeps_the_old_one() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    old_cipher = repo.rows["u1"]["refresh_token_encrypted"]
    old_expiry = repo.rows["u1"]["refresh_token_expires_at"]
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "ghu_only", "expires_in": 28800})
    )
    assert (await _service(repo).credential("u1")).access_token == "ghu_only"
    assert repo.rows["u1"]["refresh_token_encrypted"] == old_cipher
    assert repo.rows["u1"]["refresh_token_expires_at"] == old_expiry


async def test_expiring_token_without_refresh_token_requires_reconnect() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, refresh=None, access_in=timedelta(minutes=-1), refresh_in=None)
    with pytest.raises(GitHubUserReconnectRequired) as info:
        await _service(repo).credential("u1")
    assert info.value.reason == "no_refresh_token"


@respx.mock
async def test_row_deleted_during_refresh_is_not_connected() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())

    async def gone(**kwargs):
        return None

    repo.update_tokens = gone  # type: ignore[method-assign]
    with pytest.raises(GitHubUserNotConnected):
        await _service(repo).credential("u1")


async def test_status_reports_refresh_expired() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1), refresh_in=timedelta(seconds=-1))
    status = await _service(repo).status("u1")
    assert status.state == "reconnect_required"
    assert status.reason == "refresh_expired"


async def test_unique_violation_race_maps_to_account_in_use() -> None:
    repo = FakeTokenRepo()

    async def racing_upsert(**kwargs):
        raise RuntimeError(
            'duplicate key value violates unique constraint "uq_user_github_tokens_github_user"'
        )

    repo.upsert = racing_upsert  # type: ignore[method-assign]
    with pytest.raises(GitHubAccountInUse):
        await _service(repo).store(
            user_id="u1", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens()
        )


async def test_unrelated_store_errors_propagate() -> None:
    repo = FakeTokenRepo()

    async def broken_upsert(**kwargs):
        raise ConnectionError("db down")

    repo.upsert = broken_upsert  # type: ignore[method-assign]
    with pytest.raises(ConnectionError):
        await _service(repo).store(
            user_id="u1", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens()
        )


async def test_dry_run_disconnect_and_account_switch_never_call_github(monkeypatch) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("OUTBOUND_DRY_RUN", "true")
    get_settings.cache_clear()
    repo = FakeTokenRepo()
    service = await _connected(repo, access_in=timedelta(minutes=-1))
    with respx.mock(assert_all_mocked=True) as mock:
        await service.store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=user_auth.GitHubUserIdentity(id=7, login="other"),
            tokens=_tokens("ghu_other", "ghr_other"),
        )
        result = await service.disconnect("u1")
        assert mock.calls.call_count == 0
    assert result.had_connection is True
    assert result.revoked_on_github is False
    assert "u1" not in repo.rows
