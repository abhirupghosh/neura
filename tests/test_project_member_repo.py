"""Tests for ProjectMemberRepository."""

from __future__ import annotations

from typing import Any

import pytest

from neura.db.repositories.project_member_repo import ProjectMemberRepository


class FakeDatabasePool:
    def __init__(self) -> None:
        self._rows: list[dict[str, Any]] = []
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.last_query = ""
        self.last_args: tuple[Any, ...] = ()
        self.pool = None

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.queries.append((query, args))
        return self._rows


@pytest.fixture
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


@pytest.fixture
def repo(db: FakeDatabasePool) -> ProjectMemberRepository:
    return ProjectMemberRepository(db)


async def test_add_member_upserts_role(repo: ProjectMemberRepository, db: FakeDatabasePool) -> None:
    db._rows = [
        {
            "project_id": "p1",
            "user_id": "u1",
            "role": "editor",
            "added_by": "owner",
        }
    ]

    row = await repo.add_member(project_id="p1", user_id="u1", role="editor", added_by="owner")

    assert row["role"] == "editor"
    assert "ON DUPLICATE KEY UPDATE" in db.queries[0][0]
    assert db.last_args == ("p1", "u1")


async def test_has_role_uses_role_order(
    repo: ProjectMemberRepository,
    db: FakeDatabasePool,
) -> None:
    db._rows = [{"role": "editor"}]

    assert await repo.has_role("p1", "u1", "viewer") is True
    assert await repo.has_role("p1", "u1", "editor") is True
    assert await repo.has_role("p1", "u1", "owner") is False


async def test_count_owners(repo: ProjectMemberRepository, db: FakeDatabasePool) -> None:
    db._rows = [{"count": 1}]

    assert await repo.count_owners("p1") == 1
    assert "role = 'owner'" in db.last_query


async def test_remove_member(repo: ProjectMemberRepository, db: FakeDatabasePool) -> None:
    await repo.remove_member("p1", "u1")

    assert "DELETE FROM project_members" in db.last_query
    assert db.last_args == ("p1", "u1")
