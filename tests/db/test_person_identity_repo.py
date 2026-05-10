"""Tests for table-backed person identity repository edge cases."""

from __future__ import annotations

from typing import Any

import pytest

from neura.db.repositories.person_identity_repo import PersonIdentityRepository


class FakePostgresDB:
    dialect = "postgres"


class RecordingPersonIdentityRepository(PersonIdentityRepository):
    def __init__(self) -> None:
        super().__init__(FakePostgresDB())  # type: ignore[arg-type]
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.source_owner_id = "person-1"

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        self.calls.append((query, args))
        if "SELECT person_id" in query:
            return [{"person_id": self.source_owner_id}]
        return []


@pytest.mark.asyncio
async def test_postgres_provider_value_conflict_preserves_existing_identifier_owner() -> None:
    repo = RecordingPersonIdentityRepository()

    await repo._upsert_identifier(
        tenant_id="platform",
        person_id="person-1",
        source="linear",
        source_id="linear:u-1:email:user@abhirupghosh.com",
        provider="email",
        value="user@abhirupghosh.com",
        identifier_type="email",
    )

    assert len(repo.calls) == 1
    query = repo.calls[0][0]
    assert "ON CONFLICT (tenant_id, provider, value)" in query
    assert "DO NOTHING" in query
    assert "person_id = EXCLUDED.person_id" not in query
    assert "identifier_type = EXCLUDED.identifier_type" not in query
    assert "source_id = EXCLUDED.source_id" not in query


@pytest.mark.asyncio
async def test_postgres_source_identifier_preserves_first_source_owner() -> None:
    repo = RecordingPersonIdentityRepository()

    owner_id = await repo._upsert_identifier(
        tenant_id="platform",
        person_id="person-1",
        source="linear",
        source_id="u-1",
        provider="source_user_id",
        value="u-1",
        identifier_type="source_user_id",
    )

    assert owner_id == "person-1"
    assert len(repo.calls) == 2
    assert "ON CONFLICT (tenant_id, source, source_id)" in repo.calls[0][0]
    assert "DO NOTHING" in repo.calls[0][0]
    assert "person_id = EXCLUDED.person_id" not in repo.calls[0][0]
    assert repo.calls[0][1][5] == "linear:u-1"
    assert "SELECT person_id" in repo.calls[1][0]


@pytest.mark.asyncio
async def test_postgres_source_identifier_value_is_scoped_by_source() -> None:
    repo = RecordingPersonIdentityRepository()

    await repo._upsert_identifier(
        tenant_id="platform",
        person_id="person-1",
        source="slack",
        source_id="u-1",
        provider="source_user_id",
        value="u-1",
        identifier_type="source_user_id",
    )
    await repo._upsert_identifier(
        tenant_id="platform",
        person_id="person-2",
        source="linear",
        source_id="u-1",
        provider="source_user_id",
        value="u-1",
        identifier_type="source_user_id",
    )

    assert repo.calls[0][1][5] == "slack:u-1"
    assert repo.calls[2][1][5] == "linear:u-1"
