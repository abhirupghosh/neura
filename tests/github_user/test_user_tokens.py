"""Tests for :class:`GitHubUserTokenService`: encryption at rest, refresh, revocation."""

from __future__ import annotations

import asyncio
import json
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


class FakeGrants:
    """GitHub's side of DELETE /applications/{client_id}/grant.

    Revoking a grant kills every token of that App and user that exists at that
    moment. Tokens are minted at the callback code exchange, before
    /connect/complete stores them, so a row saved during a revoke holds tokens that
    the revoke already killed.
    """

    def __init__(self) -> None:
        self.live: dict[str, int] = {}  # access token -> GitHub user id
        self.revoked_accounts: list[int] = []

    def mint(self, token: str, account: int) -> str:
        self.live[token] = account
        return token

    def revoke(self, request: httpx.Request) -> httpx.Response:
        token = json.loads(request.content)["access_token"]
        account = self.live.get(token)
        if account is None:
            return httpx.Response(404)
        self.revoked_accounts.append(account)
        self.live = {t: a for t, a in self.live.items() if a != account}
        return httpx.Response(204)


def _usable_tokens(repo: FakeTokenRepo, grants: FakeGrants) -> list[str]:
    tokens = [decrypt_token(r["access_token_encrypted"]) for r in repo.rows.values()]
    return [t for t in tokens if t in grants.live]


async def test_disconnect_wins_over_another_account_connected_meanwhile() -> None:
    """Disconnect reported means no usable token: the other account goes too."""
    repo = FakeTokenRepo()
    grants = FakeGrants()
    grants.mint("ghu_first", IDENTITY.id)
    service = await _connected(repo)
    other = user_auth.GitHubUserIdentity(id=7, login="other")
    reconnected = False

    async def revoke_then_reconnect(request):
        nonlocal reconnected
        response = grants.revoke(request)
        if reconnected:
            return response
        reconnected = True
        await _service(repo).store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=other,
            tokens=_tokens(grants.mint("ghu_other", other.id), "ghr_other"),
        )
        return response

    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(side_effect=revoke_then_reconnect)
        result = await service.disconnect("u1")
    assert repo.rows == {}
    assert result.had_connection is True
    assert result.revoked_on_github is True
    assert set(grants.revoked_accounts) == {IDENTITY.id, other.id}
    assert grants.live == {}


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


async def test_disconnect_deletes_the_same_account_reconnected_during_the_revoke() -> None:
    """Its tokens were minted before the revoke, so the revoke killed them: not kept."""
    repo = FakeTokenRepo()
    grants = FakeGrants()
    grants.mint("ghu_first", IDENTITY.id)
    service = await _connected(repo)
    # The second authorization was exchanged at the callback, before the revoke ran.
    minted = grants.mint("ghu_new", IDENTITY.id)

    async def revoke_then_store(request):
        response = grants.revoke(request)
        await _service(repo).store(
            user_id="u1", client_id=CLIENT_ID, identity=IDENTITY, tokens=_tokens(minted, "ghr_new")
        )
        return response

    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(side_effect=revoke_then_store)
        result = await service.disconnect("u1")
    assert "ghu_new" not in grants.live
    assert repo.rows == {}
    assert _usable_tokens(repo, grants) == []
    assert result.had_connection is True


@pytest.mark.parametrize("other_account", [True, False])
async def test_disconnect_wins_over_a_connection_made_during_its_refresh(other_account) -> None:
    """The refresh before the revoke can race a connect; disconnect still leaves nothing."""
    repo = FakeTokenRepo()
    grants = FakeGrants()
    service = await _connected(repo, access_in=timedelta(minutes=-1))
    identity = user_auth.GitHubUserIdentity(id=7, login="other") if other_account else IDENTITY
    grants.mint("ghu_second", IDENTITY.id)  # what the refresh returns
    real_credential = service.credential

    async def refresh_then_reconnect(user_id: str, **kwargs):
        # The refresh commits under its row lock; the completion's upsert lands right
        # after, before disconnect re-reads the row.
        cred = await real_credential(user_id, **kwargs)
        await _service(repo).store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=identity,
            tokens=_tokens(grants.mint("ghu_b", identity.id), "ghr_b"),
        )
        return cred

    service.credential = refresh_then_reconnect  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        mock.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=_refresh_ok())
        mock.delete(GRANT_URL).mock(side_effect=grants.revoke)
        result = await service.disconnect("u1")
    assert repo.rows == {}
    assert grants.live == {}
    # The original account's grant is revoked in both cases; another account's too.
    assert set(grants.revoked_accounts) == {IDENTITY.id, identity.id}
    if not other_account:
        assert result.revoked_on_github is True
    # With another account, the switch in store() already revoked the original
    # grant, so disconnect's own revoke of it finds nothing (404): reported False.


async def test_completed_switch_survives_a_failed_recheck() -> None:
    """After the upsert commits, a failing re-read must not make store() raise (replay)."""
    repo = FakeTokenRepo()
    service = await _connected(repo)
    real_get = repo.get
    reads = 0

    async def get(user_id: str):
        nonlocal reads
        reads += 1
        if reads >= 2:  # the post-save safety re-read
            raise ConnectionError("db blip")
        return await real_get(user_id)

    repo.get = get  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        status = await service.store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=user_auth.GitHubUserIdentity(id=7, login="other"),
            tokens=_tokens("ghu_other", "ghr_other"),
        )
    assert status.state == "active"
    assert status.github_login == "other"
    assert grant.call_count == 0  # revocation skipped when its safety check is unavailable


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


async def test_disconnect_never_reports_success_with_a_row_left() -> None:
    """A connect that keeps landing outlasts the conditional deletes: delete anyway."""
    repo = FakeTokenRepo()
    service = await _connected(repo)
    real_delete = repo.delete
    n = 0

    async def racing_delete(user_id, *, ciphertext=None):
        nonlocal n
        if ciphertext is not None:
            n += 1
            await _service(repo).store(
                user_id="u1",
                client_id=CLIENT_ID,
                identity=IDENTITY,
                tokens=_tokens(f"ghu_r{n}", "ghr"),
            )
        return await real_delete(user_id, ciphertext=ciphertext)

    repo.delete = racing_delete  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        result = await service.disconnect("u1")
    assert result.had_connection is True
    assert repo.rows == {}
    assert result.revoked_on_github is False  # the row that landed last was not revoked


async def test_disconnect_does_not_revoke_the_original_with_the_newer_rows_token() -> None:
    """A connect landing before disconnect's refresh: credential() returns the new row."""
    repo = FakeTokenRepo()
    grants = FakeGrants()
    grants.mint("ghu_first", IDENTITY.id)
    service = await _connected(repo, access_in=timedelta(minutes=-1))
    other = user_auth.GitHubUserIdentity(id=7, login="other")
    real_credential = service.credential

    async def connect_then_credential(user_id, **kwargs):
        await _service(repo).store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=other,
            tokens=_tokens(grants.mint("ghu_b", other.id), "ghr_b"),
        )
        return await real_credential(user_id, **kwargs)

    service.credential = connect_then_credential  # type: ignore[method-assign]
    bodies: list[str] = []

    def revoke(request):
        bodies.append(json.loads(request.content)["access_token"])
        if bodies[-1] == "ghu_first":
            return httpx.Response(422)  # an expired token cannot authorize the revoke
        return grants.revoke(request)

    with respx.mock(assert_all_called=False) as mock:
        mock.delete(GRANT_URL).mock(side_effect=revoke)
        await service.disconnect("u1")
    # bodies[0] is store()'s own switch revoke; bodies[1] is disconnect's revoke of
    # the original, which must not be sent with the newer row's token.
    assert bodies[1] == "ghu_first"
    assert "ghu_b" not in grants.live  # the newer row's grant is revoked by the loop
    assert repo.rows == {}


async def test_disconnect_survives_a_credentials_loader_outage() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))

    async def boom():
        raise RuntimeError("secret store down")

    service = GitHubUserTokenService(repo, now=lambda: NOW, load_credentials=boom)
    result = await service.disconnect("u1")
    assert result.had_connection is True
    assert result.revoked_on_github is False
    assert repo.rows == {}


async def test_discard_token_deletes_only_a_row_holding_that_token() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    assert await service.discard_token("u1", "ghu_someone_else") is False
    assert "u1" in repo.rows
    assert await service.discard_token("u1", "ghu_first") is True
    assert repo.rows == {}


async def test_discard_token_still_deletes_an_undecryptable_row() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    repo.rows["u1"]["access_token_encrypted"] = "not-a-fernet-token"
    assert await service.discard_token("u1", "ghu_first") is True
    assert repo.rows == {}


async def test_revoke_token_only_never_touches_the_grant(monkeypatch) -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(GRANT_URL).mock(return_value=httpx.Response(204))
        token = mock.delete(GRANT_URL.replace("/grant", "/token")).mock(
            return_value=httpx.Response(204)
        )
        assert await service.revoke_token_only("u1", "ghu_first") is True
    assert grant.call_count == 0 and token.call_count == 1


async def test_revoke_token_only_is_suppressed_under_dry_run(monkeypatch) -> None:
    from neura.config import get_settings

    repo = FakeTokenRepo()
    service = await _connected(repo)
    monkeypatch.setenv("OUTBOUND_DRY_RUN", "true")
    get_settings.cache_clear()
    with respx.mock(assert_all_mocked=True):
        assert await service.revoke_token_only("u1", "ghu_first") is False


async def test_store_with_an_older_flow_start_refuses_to_overwrite() -> None:
    from neura.github.user_tokens import GitHubConnectionSuperseded

    repo = FakeTokenRepo()
    service = await _connected(repo)
    started = repo.rows["u1"]["created_at"] - timedelta(seconds=5)
    with pytest.raises(GitHubConnectionSuperseded):
        await service.store(
            user_id="u1",
            client_id=CLIENT_ID,
            identity=IDENTITY,
            tokens=_tokens("ghu_old", "ghr_old"),
            flow_started_at=started,
        )
    assert decrypt_token(repo.rows["u1"]["access_token_encrypted"]) == "ghu_first"
    # A flow that started after the stored connection replaces it as usual.
    later = repo.rows["u1"]["created_at"] + timedelta(seconds=5)
    await service.store(
        user_id="u1",
        client_id=CLIENT_ID,
        identity=IDENTITY,
        tokens=_tokens("ghu_new", "ghr_new"),
        flow_started_at=later,
    )
    assert decrypt_token(repo.rows["u1"]["access_token_encrypted"]) == "ghu_new"


async def test_store_of_the_exact_stored_token_is_a_no_op_success() -> None:
    """A retry whose first attempt stored this token: not superseded, nothing rewritten."""
    repo = FakeTokenRepo()
    service = await _connected(repo)
    before = dict(repo.rows["u1"])
    status = await service.store(
        user_id="u1",
        client_id=CLIENT_ID,
        identity=IDENTITY,
        tokens=_tokens(),  # the same ghu_first
        flow_started_at=before["created_at"] - timedelta(days=1),
    )
    assert status.state == "active"
    assert repo.rows["u1"] == before


async def test_retire_token_deletes_then_retries_then_marks() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)
    assert await service.retire_token("u1", "ghu_other") == "absent"
    calls = 0
    real_delete = repo.delete

    async def flaky(user_id, *, ciphertext=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("blip")
        return await real_delete(user_id, ciphertext=ciphertext)

    repo.delete = flaky  # type: ignore[method-assign]
    assert await service.retire_token("u1", "ghu_first") == "deleted"
    assert repo.rows == {}


async def test_retire_token_marks_when_delete_keeps_failing_and_raises_if_mark_fails() -> None:
    repo = FakeTokenRepo()
    service = await _connected(repo)

    async def broken_delete(user_id, *, ciphertext=None):
        raise ConnectionError("db down")

    repo.delete = broken_delete  # type: ignore[method-assign]
    assert await service.retire_token("u1", "ghu_first") == "marked"
    assert repo.rows["u1"]["status"] == "reconnect_required"
    assert repo.rows["u1"]["status_reason"] == "superseded"

    async def broken_mark(*args, **kwargs):
        raise ConnectionError("db down")

    repo.rows["u1"]["status"] = "active"
    repo.mark_reconnect_required = broken_mark  # type: ignore[method-assign]
    with pytest.raises(ConnectionError):
        await service.retire_token("u1", "ghu_first")


async def test_a_retired_row_is_never_used_or_refreshed() -> None:
    repo = FakeTokenRepo()
    await _connected(repo, access_in=timedelta(minutes=-1))  # would need a refresh
    service = _service(repo)
    await repo.mark_reconnect_required("u1", "superseded")
    with respx.mock(assert_all_mocked=True):  # any refresh call would fail here
        with pytest.raises(GitHubUserReconnectRequired):
            await service.credential("u1")
        with pytest.raises(GitHubUserReconnectRequired):
            await service.credential("u1", force_refresh=True)
    assert "update_tokens" not in repo.calls
