"""Live-Postgres tests for ``user_github_tokens`` / ``github_user_action_audit`` (migration 097).

Opt-in like :mod:`tests.test_review_repo_integration`: set ``REVIEW_TEST_DATABASE_URL``
to a Postgres DSN at Alembic head. Unset (the CI default) and the module skips.
Covers what a mock cannot: the real SQL, the unique GitHub-account constraint, and
the ``SELECT ... FOR UPDATE`` refresh serialization under concurrency.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote, urlparse

import httpx
import pytest
import pytest_asyncio
import respx

from neura.db.connection import DatabasePool
from neura.db.repositories.github_user_action_audit_repo import GitHubUserActionAuditRepository
from neura.db.repositories.user_github_token_repo import UserGitHubTokenRepository
from neura.github import user_auth
from neura.github.user_tokens import GitHubAccountInUse, GitHubUserTokenService
from tests.github_user.conftest import CLIENT_ID

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None

pytestmark = [
    pytest.mark.skipif(
        _DSN is None,
        reason="needs a Postgres DSN at Alembic head (set REVIEW_TEST_DATABASE_URL)",
    ),
    pytest.mark.asyncio,
]


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    parsed = urlparse((_DSN or "").replace("postgresql+asyncpg://", "postgresql://"))
    pool = DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
        minsize=1,
        maxsize=6,
    )
    await pool.connect()
    try:
        yield pool
    finally:
        await pool.disconnect()


@pytest_asyncio.fixture
async def users(db: DatabasePool) -> AsyncIterator[list[str]]:
    ids = [str(uuid.uuid4()) for _ in range(2)]
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        for uid in ids:
            await conn.execute(
                "INSERT INTO users (id, email, name, password_hash) VALUES ($1, $2, $3, $4)",
                uid,
                f"gh-user-{uid[:8]}@abhirupghosh.com",
                "GitHub user test",
                "x",
            )
    yield ids
    async with db.pool.acquire() as conn:
        await conn.execute("DELETE FROM github_user_action_audit WHERE user_id = ANY($1)", ids)
        await conn.execute("DELETE FROM user_github_tokens WHERE user_id = ANY($1)", ids)
        await conn.execute("DELETE FROM users WHERE id = ANY($1)", ids)


def _tokens(expired: bool = False, access: str = "ghu_live_first") -> user_auth.UserTokenSet:
    now = datetime.now(UTC)
    return user_auth.UserTokenSet(
        access_token=access,
        access_token_expires_at=now + (timedelta(minutes=-1) if expired else timedelta(hours=8)),
        refresh_token="ghr_live_first",
        refresh_token_expires_at=now + timedelta(days=180),
    )


def _identity(seed: str) -> user_auth.GitHubUserIdentity:
    return user_auth.GitHubUserIdentity(id=int(uuid.UUID(seed).int % 2_000_000_000), login="octo")


async def test_round_trip_and_unique_github_account(db, users) -> None:
    repo = UserGitHubTokenRepository(db)
    service = GitHubUserTokenService(repo)
    identity = _identity(users[0])
    status = await service.store(
        user_id=users[0], client_id=CLIENT_ID, identity=identity, tokens=_tokens()
    )
    assert status.state == "active"
    row = await repo.get(users[0])
    assert row is not None
    assert row["access_token_encrypted"] != "ghu_live_first"
    assert (await service.credential(users[0])).access_token == "ghu_live_first"

    with pytest.raises(GitHubAccountInUse):
        await service.store(
            user_id=users[1], client_id=CLIENT_ID, identity=identity, tokens=_tokens()
        )

    await repo.mark_reconnect_required(users[0], "refresh_rejected")
    assert (await service.status(users[0])).state == "reconnect_required"
    assert await repo.delete(users[0]) is True
    assert await repo.get(users[0]) is None


async def test_reconnect_mark_only_hits_the_rejected_ciphertext(db, users) -> None:
    repo = UserGitHubTokenRepository(db)
    service = GitHubUserTokenService(repo)
    identity = _identity(users[0])
    await service.store(user_id=users[0], client_id=CLIENT_ID, identity=identity, tokens=_tokens())
    old = await service.credential(users[0])
    await service.store(
        user_id=users[0],
        client_id=CLIENT_ID,
        identity=identity,
        tokens=_tokens(access="ghu_live_second"),
    )
    assert (
        await repo.mark_reconnect_required(users[0], "token_rejected", ciphertext=old.ciphertext)
        is False
    )
    assert (await service.status(users[0])).state == "active"
    current = await service.credential(users[0])
    assert (
        await repo.mark_reconnect_required(
            users[0], "token_rejected", ciphertext=current.ciphertext
        )
        is True
    )
    assert (await service.status(users[0])).state == "reconnect_required"


async def test_connect_restarts_created_at_but_a_refresh_keeps_it(db, users) -> None:
    from neura.github.crypto import encrypt_token

    repo = UserGitHubTokenRepository(db)
    service = GitHubUserTokenService(repo)
    identity = _identity(users[0])
    await service.store(user_id=users[0], client_id=CLIENT_ID, identity=identity, tokens=_tokens())
    first = await repo.get(users[0])
    await repo.update_tokens(
        user_id=users[0],
        access_token_encrypted=encrypt_token("ghu_live_rotated"),
        access_token_expires_at=None,
        refresh_token_encrypted=None,
        refresh_token_expires_at=None,
        refreshed_at=first["created_at"],
    )
    rotated = await repo.get(users[0])
    assert rotated["created_at"] == first["created_at"]
    await service.store(user_id=users[0], client_id=CLIENT_ID, identity=identity, tokens=_tokens())
    reconnected = await repo.get(users[0])
    assert reconnected["created_at"] > first["created_at"]


async def test_guarded_upsert_keeps_a_newer_connection(db, users) -> None:
    from datetime import timedelta

    repo = UserGitHubTokenRepository(db)
    service = GitHubUserTokenService(repo)
    identity = _identity(users[0])
    await service.store(user_id=users[0], client_id=CLIENT_ID, identity=identity, tokens=_tokens())
    stored = await repo.get(users[0])
    row = await repo.upsert(
        user_id=users[0],
        github_user_id=identity.id,
        github_login=identity.login,
        client_id=CLIENT_ID,
        access_token_encrypted="older-flow",
        access_token_expires_at=None,
        refresh_token_encrypted=None,
        refresh_token_expires_at=None,
        replace_if_created_before=stored["created_at"] - timedelta(seconds=1),
    )
    assert row == {}
    assert (await repo.get(users[0]))["access_token_encrypted"] == stored["access_token_encrypted"]


async def test_delete_only_hits_the_read_ciphertext(db, users) -> None:
    repo = UserGitHubTokenRepository(db)
    service = GitHubUserTokenService(repo)
    identity = _identity(users[0])
    await service.store(user_id=users[0], client_id=CLIENT_ID, identity=identity, tokens=_tokens())
    old = await repo.get(users[0])
    await service.store(
        user_id=users[0],
        client_id=CLIENT_ID,
        identity=identity,
        tokens=_tokens(access="ghu_live_second"),
    )
    assert await repo.delete(users[0], ciphertext=old["access_token_encrypted"]) is False
    assert await repo.get(users[0]) is not None
    current = await repo.get(users[0])
    assert await repo.delete(users[0], ciphertext=current["access_token_encrypted"]) is True
    assert await repo.get(users[0]) is None


async def test_concurrent_refresh_is_serialized_by_row_lock(db, users) -> None:
    repo = UserGitHubTokenRepository(db)
    service = GitHubUserTokenService(repo)
    await service.store(
        user_id=users[0], client_id=CLIENT_ID, identity=_identity(users[0]), tokens=_tokens(True)
    )

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)
        return httpx.Response(
            200,
            json={"access_token": "ghu_live_second", "expires_in": 28800, "refresh_token": "ghr_2"},
        )

    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(user_auth.GITHUB_TOKEN_URL).mock(side_effect=slow)
        results = await asyncio.gather(*(service.credential(users[0]) for _ in range(3)))
    assert {r.access_token for r in results} == {"ghu_live_second"}
    assert route.call_count == 1


async def test_audit_insert(db, users) -> None:
    audit = GitHubUserActionAuditRepository(db)
    await audit.record(
        user_id=users[0],
        github_login="octo",
        action="merge",
        repo="o/r",
        pr_number=7,
        target=None,
        outcome="ok",
        status_code=200,
        detail={"merge_sha": "c" * 40},
    )
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT action, outcome, detail->>'merge_sha' AS sha FROM github_user_action_audit "
            "WHERE user_id = $1",
            users[0],
        )
    assert dict(row) == {"action": "merge", "outcome": "ok", "sha": "c" * 40}
