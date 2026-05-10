"""Tests for table-backed admin purge repository effects."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import bcrypt
import pytest

from neura.admin.purge import PurgeImpactSummary, PurgeTargetUser
from neura.db.repositories.admin_purge_repo import AdminPurgeRepository


class FakeDB:
    dialect = "mysql"


class RecordingCursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self._last_select_id = False

    async def execute(self, query: str, args: tuple = ()) -> None:
        self.calls.append((query, args))
        self._last_select_id = query == "SELECT LAST_INSERT_ID() as id"

    async def fetchone(self) -> dict[str, int] | None:
        if self._last_select_id:
            return {"id": 42}
        return None


class CountingAdminPurgeRepository(AdminPurgeRepository):
    async def _count_workspace_entities(
        self, *, tenant_id: str, user_id: str, target_email: str
    ) -> int:
        assert target_email == "user@abhirupghosh.com"
        return 10

    async def _count_personal_entities(self, *, tenant_id: str, user_id: str) -> int:
        return 20

    async def _count_workspace_edges(
        self, *, tenant_id: str, user_id: str, target_email: str
    ) -> int:
        assert target_email == "user@abhirupghosh.com"
        return 30

    async def _count_personal_edges(self, *, tenant_id: str, user_id: str) -> int:
        return 40

    async def _count_tombstone_audit_rows(
        self, *, tenant_id: str, user_id: str, target_email: str
    ) -> int:
        assert target_email == "user@abhirupghosh.com"
        return 50

    async def _count_tombstone_user_state_rows(
        self,
        *,
        tenant_id: str,
        user_id: str,
        target_email: str,
    ) -> int:
        assert target_email == "user@abhirupghosh.com"
        return 75

    async def _count_better_auth_rows(self, *, user_id: str, target_email: str) -> int:
        assert user_id == "user-1"
        assert target_email == "user@abhirupghosh.com"
        return 25

    async def _count_projection_rows(
        self, *, tenant_id: str, user_id: str, target_email: str
    ) -> int:
        assert target_email == "user@abhirupghosh.com"
        return 60

    async def _count_user_tokens(self, *, user_id: str) -> int:
        return 70

    async def _count_browser_test_credentials(self, *, user_id: str) -> int:
        return 95

    async def _count_embedding_rows(
        self, *, tenant_id: str, user_id: str, target_email: str
    ) -> int:
        assert target_email == "user@abhirupghosh.com"
        return 80

    async def _count_redactions(self, *, tenant_id: str, user_id: str) -> int:
        return 90


@pytest.mark.asyncio
async def test_resolve_user_falls_back_to_better_auth_user_table() -> None:
    class BetterAuthOnlyRepository(AdminPurgeRepository):
        def __init__(self) -> None:
            super().__init__(FakeDB())  # type: ignore[arg-type]
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
            self.calls.append((query, args))
            if "FROM users" in query:
                return []
            return [
                {
                    "id": "better-auth-user-1",
                    "email": "person@abhirupghosh.com",
                    "name": "Better Auth User",
                    "role": "viewer",
                    "is_active": True,
                }
            ]

    repo = BetterAuthOnlyRepository()

    target = await repo.resolve_user("person@abhirupghosh.com")

    assert target == PurgeTargetUser(
        id="better-auth-user-1",
        email="person@abhirupghosh.com",
        name="Better Auth User",
        role="viewer",
        is_active=True,
    )
    assert len(repo.calls) == 2
    better_auth_query, better_auth_args = repo.calls[1]
    assert "FROM `user`" in better_auth_query
    assert "`isActive` AS is_active" in better_auth_query
    assert "NULL AS legacy_user_id" in better_auth_query
    assert better_auth_args == ("person@abhirupghosh.com", "person@abhirupghosh.com")


@pytest.mark.asyncio
async def test_resolve_user_marks_legacy_user_for_fk_backed_redaction() -> None:
    class LegacyUserRepository(AdminPurgeRepository):
        async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
            assert "id AS legacy_user_id" in query
            assert args == ("legacy-user-1", "legacy-user-1")
            return [
                {
                    "id": "legacy-user-1",
                    "email": "legacy@abhirupghosh.com",
                    "name": "Legacy User",
                    "role": "viewer",
                    "is_active": True,
                    "legacy_user_id": "legacy-user-1",
                }
            ]

    repo = LegacyUserRepository(FakeDB())  # type: ignore[arg-type]

    target = await repo.resolve_user("legacy-user-1")

    assert target == PurgeTargetUser(
        id="legacy-user-1",
        email="legacy@abhirupghosh.com",
        name="Legacy User",
        role="viewer",
        is_active=True,
        legacy_user_id="legacy-user-1",
    )


@pytest.mark.asyncio
async def test_preview_impact_counts_only_mode_relevant_tables() -> None:
    repo = CountingAdminPurgeRepository(FakeDB())  # type: ignore[arg-type]

    crypto = await repo.preview_impact(
        tenant_id="platform",
        user_id="user-1",
        target_email="user@abhirupghosh.com",
        mode="crypto_shred",
    )
    tombstone = await repo.preview_impact(
        tenant_id="platform",
        user_id="user-1",
        target_email="user@abhirupghosh.com",
        mode="tombstone",
    )
    both = await repo.preview_impact(
        tenant_id="platform",
        user_id="user-1",
        target_email="user@abhirupghosh.com",
        mode="both",
    )

    assert crypto.entity_count == 20
    assert crypto.edge_count == 40
    assert crypto.audit_count == 165
    assert crypto.projection_count == 0
    assert tombstone.entity_count == 10
    assert tombstone.edge_count == 30
    assert tombstone.audit_count == 150
    assert tombstone.projection_count == 60
    assert both.entity_count == 30
    assert both.edge_count == 70
    assert both.audit_count == 315
    assert both.projection_count == 60
    assert both.embedding_count == 80
    assert both.redaction_count == 90


@pytest.mark.asyncio
async def test_record_redaction_applies_all_effects_in_one_transaction() -> None:
    cursor = RecordingCursor()
    committed = False

    class RecordingAdminPurgeRepository(AdminPurgeRepository):
        @asynccontextmanager
        async def _transaction(self):  # type: ignore[override]
            nonlocal committed
            yield object(), cursor
            committed = True

    repo = RecordingAdminPurgeRepository(FakeDB())  # type: ignore[arg-type]

    redaction_id = await repo.record_redaction(
        tenant_id="platform",
        target_user=PurgeTargetUser(
            id="user-1",
            email="user@abhirupghosh.com",
            name="User One",
            role="viewer",
            legacy_user_id="user-1",
        ),
        mode="both",
        redacted_by_user_id="admin-1",
        legal_basis="internal_test",
        legal_basis_text="test purge",
        impact=PurgeImpactSummary(
            entity_count=1,
            edge_count=1,
            audit_count=1,
            projection_count=1,
            embedding_count=0,
            redaction_count=0,
        ),
    )

    assert redaction_id == "42"
    assert committed is True
    sql = "\n".join(query for query, _args in cursor.calls)
    serialized_args = "\n".join(str(args) for _query, args in cursor.calls)
    redaction_insert_args = next(
        args for query, args in cursor.calls if "INSERT INTO redactions" in query
    )
    assert redaction_insert_args[3:5] == ("user-1", "user-1")
    person_identifier_args = next(
        args for query, args in cursor.calls if "UPDATE person_identifier" in query
    )
    assert "user@abhirupghosh.com" not in str(redaction_insert_args)
    assert person_identifier_args[:2] == ("redacted:42:", "redacted-source:42:")
    assert "user@abhirupghosh.com" not in str(person_identifier_args[:2])
    assert "INSERT INTO redactions" in sql
    assert "UPDATE redactions" in sql
    assert "DELETE FROM edges_personal" in sql
    assert "DELETE FROM entities_personal" in sql
    assert "DELETE FROM browser_test_credentials" in sql
    assert "OR created_by = %s" in sql
    assert "FROM browser_tests" in sql
    assert "credential_id IS NOT NULL" in sql
    browser_credential_delete_args = next(
        args for query, args in cursor.calls if "DELETE FROM browser_test_credentials" in query
    )
    assert browser_credential_delete_args == ("user-1", "user-1", "user-1")
    assert "DELETE FROM `session`" in sql
    assert "DELETE FROM `account`" in sql
    assert "DELETE FROM `verification`" in sql
    assert "UPDATE `user`" in sql
    assert "SET `email` = CONCAT(%s, `id`, %s)" in sql
    assert "`isActive` = FALSE" in sql
    assert "source_id = %s" in sql
    assert "UPDATE users" in sql
    assert "UPDATE conversations" in sql
    assert "UPDATE conversation_messages" in sql
    assert "UPDATE artifacts" in sql
    assert "UPDATE llm_usage_events" in sql
    assert "UPDATE project_members" in sql
    assert "DELETE FROM project_members" in sql
    assert "UPDATE entities" in sql
    assert "UPDATE edges" in sql
    assert "UPDATE entity_audit_log" in sql
    assert "UPDATE typed_facts" in sql
    assert "UPDATE retrieval_audit_log" in sql
    assert "UPDATE ingest_events" in sql
    assert "UPDATE ambiguous_reference" in sql
    assert "UPDATE person_identifier" in sql
    assert "SET value = CONCAT(%s, id)" in sql
    assert "source_id = CONCAT(%s, id)" in sql
    assert "matched_email_people" in sql
    assert "LOWER(value) = LOWER(%s)" in sql
    assert "UPDATE enrich_queue" in sql
    assert "UPDATE projection_dependency" in sql
    assert "redacted:42:" in serialized_args
    assert "redacted-source:42:" in serialized_args
    assert "redacted-" in serialized_args
    assert "@redacted.invalid" in serialized_args

    token_tables = {
        query.split()[2] for query, _args in cursor.calls if query.startswith("DELETE FROM user_")
    }
    assert token_tables == {
        "user_slack_tokens",
        "user_linear_tokens",
        "user_devin_tokens",
        "user_chatgpt_tokens",
        "user_github_installations",
    }


@pytest.mark.asyncio
async def test_record_redaction_omits_fk_affected_user_for_better_auth_only_target() -> None:
    cursor = RecordingCursor()

    class RecordingAdminPurgeRepository(AdminPurgeRepository):
        @asynccontextmanager
        async def _transaction(self):  # type: ignore[override]
            yield object(), cursor

        async def _apply_purge_effects_in_transaction(self, *args, **kwargs) -> None:
            return None

    repo = RecordingAdminPurgeRepository(FakeDB())  # type: ignore[arg-type]

    await repo.record_redaction(
        tenant_id="platform",
        target_user=PurgeTargetUser(
            id="better-auth-user-1",
            email="person@abhirupghosh.com",
            name="Better Auth User",
            role="viewer",
            legacy_user_id=None,
        ),
        mode="tombstone",
        redacted_by_user_id="admin-1",
        legal_basis="internal_test",
        legal_basis_text="test purge",
        impact=PurgeImpactSummary(
            entity_count=1,
            edge_count=1,
            audit_count=1,
            projection_count=1,
            embedding_count=0,
            redaction_count=0,
        ),
    )

    redaction_insert_args = next(
        args for query, args in cursor.calls if "INSERT INTO redactions" in query
    )
    assert redaction_insert_args[3:5] == ("better-auth-user-1", None)


@pytest.mark.asyncio
async def test_tombstone_preview_counts_sibling_email_person_identifiers() -> None:
    class RecordingCountRepository(AdminPurgeRepository):
        def __init__(self) -> None:
            super().__init__(FakeDB())  # type: ignore[arg-type]
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
            self.calls.append((query, args))
            return [{"count": 0}]

    repo = RecordingCountRepository()

    await repo._count_tombstone_user_state_rows(
        tenant_id="platform",
        user_id="user-1",
        target_email="user@abhirupghosh.com",
    )

    query, args = repo.calls[0]
    assert "OR person_id IN" in query
    assert "FROM person_identifier" in query
    assert args[-3:] == ("platform", "email", "user@abhirupghosh.com")


@pytest.mark.asyncio
async def test_embedding_preview_counts_discovered_pgvector_columns() -> None:
    class RecordingEmbeddingRepository(AdminPurgeRepository):
        def __init__(self) -> None:
            super().__init__(FakeDB())  # type: ignore[arg-type]
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        @property
        def _dialect(self) -> str:
            return "postgres"

        async def _execute_scoped(
            self,
            query: str,
            args: tuple = (),
            *,
            tenant_id: str,
            owner_user_id: str | None = None,
        ) -> list[dict[str, Any]]:
            del tenant_id, owner_user_id
            self.calls.append((query, args))
            if "information_schema.columns" in query:
                return [
                    {"table_name": "entities", "column_name": "embedding"},
                    {"table_name": "typed_facts", "column_name": "fact_embedding"},
                ]
            if "FROM entities" in query and "FROM typed_facts" not in query:
                return [{"count": 2}]
            return [{"count": 3}]

    repo = RecordingEmbeddingRepository()

    count = await repo._count_embedding_rows(
        tenant_id="platform",
        user_id="user-1",
        target_email="user@abhirupghosh.com",
    )

    assert count == 5
    sql = "\n".join(query for query, _args in repo.calls)
    assert "information_schema.columns" in sql
    assert '"embedding" IS NOT NULL' in sql
    assert '"fact_embedding" IS NOT NULL' in sql
    assert "LOWER(value) = LOWER(%s)" in sql
    assert repo.calls[1][1][-1] == "user@abhirupghosh.com"
    assert repo.calls[2][1][-1] == "user@abhirupghosh.com"


@pytest.mark.asyncio
async def test_verify_admin_password_accepts_better_auth_credential_hash() -> None:
    class BetterAuthPasswordRepository(AdminPurgeRepository):
        def __init__(self) -> None:
            super().__init__(FakeDB())  # type: ignore[arg-type]
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        async def get_user_for_password_check(self, user_id: str) -> object | None:
            return SimpleNamespace(
                id=user_id,
                email="admin@abhirupghosh.com",
                verify_password=lambda _password: False,
            )

        async def _execute(self, query: str, args: tuple = ()) -> list[dict]:
            self.calls.append((query, args))
            return [
                {
                    "password_hash": bcrypt.hashpw(
                        b"better-auth-password",
                        bcrypt.gensalt(rounds=10),
                    ).decode()
                }
            ]

    repo = BetterAuthPasswordRepository()

    assert await repo.verify_admin_password("better-auth-user-1", "better-auth-password") is True
    query, args = repo.calls[0]
    assert "FROM `account`" in query
    assert "`providerId` = %s" in query
    assert args == (
        "credential",
        "better-auth-user-1",
        "admin@abhirupghosh.com",
        "admin@abhirupghosh.com",
    )
