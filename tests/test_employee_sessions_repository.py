"""Raw-SQL shape and real BaseRepository transaction flow with disposable mocks."""

from __future__ import annotations

import importlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from neura.sessions.models import SnapshotMetadata
from neura.sessions.repository import EmployeeSessionAccessDeniedError, EmployeeSessionRepository

ACTOR = "11111111-1111-4111-8111-111111111111"
OWNER = "22222222-2222-4222-8222-222222222222"
ROW_ID = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 10, 7, tzinfo=UTC)


def metadata():
    return SnapshotMetadata(
        provider="devin",
        external_session_id="a" * 32,
        provider_version="synthetic-v1",
        captured_at=NOW,
        complete=True,
        source_hostname="synthetic-host",
        source_active=False,
    )


def row(*, owner=OWNER):
    return {
        "id": ROW_ID,
        "owner_user_id": owner,
        "snapshot_id": "a" * 64,
        "metadata": metadata().model_dump_json(),
        "created_at": NOW,
        "encrypted_snapshot": b"disposable-encrypted-fixture",
    }


@pytest.fixture
def repository():
    conn = MagicMock()
    conn.fetch = AsyncMock()
    conn.execute = AsyncMock(return_value="INSERT 0 1")
    tx = MagicMock(start=AsyncMock(), commit=AsyncMock(), rollback=AsyncMock())
    conn.transaction.return_value = tx
    db = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=False)
    db.execute = AsyncMock()
    return EmployeeSessionRepository(db), conn, tx


async def test_employee_check_current_company_user_not_universal_auth_link(repository):
    repo, conn, tx = repository
    conn.fetch.return_value = [{"id": ACTOR}]
    assert await repo.is_verified_employee(ACTOR, "abhirupghosh.com")
    sql, *args = conn.fetch.call_args.args
    assert args == [ACTOR, "abhirupghosh.com"]
    assert "u.is_active = TRUE" in sql and "u.role <> 'agent'" in sql
    assert "u.agent_slot IS NULL" in sql and "split_part(u.email" in sql
    assert "FOR SHARE OF u" in sql
    assert "auth_user_id" not in sql and "user_identity_links" not in sql
    tx.commit.assert_awaited_once()


async def test_unverified_inactive_missing_or_outside_company_denies_no_write(repository):
    repo, conn, tx = repository
    conn.fetch.return_value = []
    assert not await repo.is_verified_employee(ACTOR, "abhirupghosh.com")
    tx.rollback.assert_awaited_once()
    conn.execute.assert_not_called()


async def test_store_owner_bound_no_overwrite_and_atomic_identity_only_upload_audit(repository):
    repo, conn, tx = repository
    conn.fetch.side_effect = [[{"id": ACTOR}], [row(owner=ACTOR)]]
    result = await repo.store(
        ACTOR,
        snapshot_id="a" * 64,
        metadata=metadata(),
        repository_identity=None,
        ciphertext=b"disposable-encrypted-fixture",
        domain="abhirupghosh.com",
    )
    assert str(result.owner_user_id) == ACTOR
    insert, audit = conn.execute.call_args_list
    assert "ON CONFLICT (owner_user_id, snapshot_id) DO NOTHING" in insert.args[0]
    assert "UPDATE" not in insert.args[0] and "encrypted_snapshot" in insert.args[0]
    assert insert.args[1] == ACTOR and insert.args[-1] == b"disposable-encrypted-fixture"
    assert "employee_session_audit" in audit.args[0]
    assert audit.args[1:] == ("upload", ACTOR, ACTOR, ROW_ID, "a" * 64)
    assert "metadata" not in audit.args[0] and "encrypted" not in audit.args[0]
    tx.start.assert_awaited_once()
    tx.commit.assert_awaited_once()
    tx.rollback.assert_not_called()


async def test_store_audit_failure_rolls_back_snapshot(repository):
    repo, conn, tx = repository
    conn.fetch.side_effect = [[{"id": ACTOR}], [row(owner=ACTOR)]]
    conn.execute.side_effect = ["INSERT 0 1", RuntimeError("disposable database failure")]
    with pytest.raises(RuntimeError):
        await repo.store(
            ACTOR,
            snapshot_id="a" * 64,
            metadata=metadata(),
            repository_identity=None,
            ciphertext=b"disposable-encrypted-fixture",
            domain="abhirupghosh.com",
        )
    tx.rollback.assert_awaited_once()
    tx.commit.assert_not_called()


@pytest.mark.parametrize("action", ["pull", "prepare"])
async def test_access_team_readable_and_identity_audit_in_same_transaction(repository, action):
    repo, conn, tx = repository
    conn.fetch.side_effect = [[{"id": ACTOR}], [row()]]
    record, ciphertext = await repo.access_snapshot(
        ACTOR, ROW_ID, action=action, domain="abhirupghosh.com"
    )
    assert str(record.owner_user_id) == OWNER and ciphertext == b"disposable-encrypted-fixture"
    query = conn.fetch.call_args_list[-1]
    assert "WHERE id = $1" in query.args[0] and "owner_user_id =" not in query.args[0]
    assert conn.execute.call_args.args[1:] == (action, ACTOR, OWNER, ROW_ID, "a" * 64)
    tx.commit.assert_awaited_once()


async def test_audit_failure_never_returns_ciphertext(repository):
    repo, conn, tx = repository
    conn.fetch.side_effect = [[{"id": ACTOR}], [row()]]
    conn.execute.side_effect = RuntimeError("audit unavailable")
    with pytest.raises(RuntimeError):
        await repo.access_snapshot(ACTOR, ROW_ID, action="pull", domain="abhirupghosh.com")
    tx.rollback.assert_awaited_once()
    tx.commit.assert_not_called()


async def test_active_actor_rechecked_inside_access_transaction(repository):
    repo, conn, tx = repository
    conn.fetch.return_value = []
    with pytest.raises(EmployeeSessionAccessDeniedError):
        await repo.access_snapshot(ACTOR, ROW_ID, action="pull", domain="abhirupghosh.com")
    assert conn.fetch.await_count == 1
    conn.execute.assert_not_called()
    tx.rollback.assert_awaited_once()


async def test_discovery_metadata_only_parameterized_filters_and_bounded_keyset(repository):
    repo, _, _ = repository
    repo._db.execute.return_value = [row()]
    records = await repo.list_records(
        repository_identity="github.com/example/sample",
        provider="devin",
        owner_user_id=OWNER,
        text="' OR true --",
        limit=5,
        before=(NOW, ROW_ID),
    )
    sql, args = repo._db.execute.call_args.args
    assert args == ("github.com/example/sample", "devin", OWNER, "' OR true --", NOW, ROW_ID, 5)
    assert "' OR true --" not in sql and "encrypted_snapshot" not in sql
    assert "(created_at, id) < (%s, %s)" in sql and "ORDER BY created_at DESC, id DESC" in sql
    assert "artifacts" not in records[0].model_dump_json()
    for invalid in (0, 101, True):
        with pytest.raises(ValueError):
            await repo.list_records(limit=invalid)


def test_migration_main_db_immutable_constraints_and_reversible_drop(monkeypatch):
    migration = importlib.import_module("neura.db.migrations.versions.080_native_sessions")
    statements = []
    monkeypatch.setattr(
        migration,
        "op",
        SimpleNamespace(
            execute=statements.append,
            get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        ),
    )
    migration.upgrade()
    ddl = "\n".join(statements)
    assert migration.down_revision == "079_comment_objective_v2"
    assert "UNIQUE (owner_user_id, snapshot_id)" in ddl
    assert "encrypted_snapshot BYTEA NOT NULL" in ddl and "9437184" in ddl
    assert "BEFORE UPDATE OR DELETE" in ddl and "RAISE EXCEPTION" in ddl
    assert "REFERENCES users(id)" in ddl and "telemetry" not in ddl
    audit = ddl.split("CREATE TABLE employee_session_audit", 1)[1].split("CREATE INDEX", 1)[0]
    assert "encrypted_snapshot" not in audit and "metadata JSONB" not in audit
    statements.clear()
    migration.downgrade()
    assert statements[-3:] == [
        "DROP TABLE employee_session_audit",
        "DROP TABLE employee_session_snapshots",
        "DROP FUNCTION employee_sessions_reject_mutation()",
    ]
