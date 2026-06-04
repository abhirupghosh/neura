"""Tests for browser test DB repositories."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.browser_test_credentials import BrowserTestCredentialRepository
from neura.db.repositories.browser_test_runs import BrowserTestRunRepository
from neura.db.repositories.browser_tests import BrowserTestRepository


class FakeDatabasePool:
    """Minimal mock of DatabasePool for repository tests."""

    def __init__(self, *, dialect: str = "mysql") -> None:
        self.dialect = dialect
        self._rows: list[dict] = []
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.pool = AsyncMock()  # For _execute_insert

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        return self._rows

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = rows


@pytest.fixture
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


class TestBrowserTestRepository:
    @pytest.fixture
    def repo(self, db: FakeDatabasePool) -> BrowserTestRepository:
        return BrowserTestRepository(db)

    async def test_create(self, repo: BrowserTestRepository, db: FakeDatabasePool) -> None:
        result = await repo.create(
            "test-1", name="Login Test", target_url="https://example.com", instructions="go"
        )
        assert result["id"] == "test-1"
        assert result["name"] == "Login Test"
        assert "INSERT INTO browser_tests" in db.last_query

    async def test_get_found(self, repo: BrowserTestRepository, db: FakeDatabasePool) -> None:
        db.set_rows([{"id": "test-1", "name": "Login Test"}])
        result = await repo.get("test-1")
        assert result is not None
        assert result["id"] == "test-1"

    async def test_get_not_found(self, repo: BrowserTestRepository, db: FakeDatabasePool) -> None:
        db.set_rows([])
        result = await repo.get("nonexistent")
        assert result is None

    async def test_update(self, repo: BrowserTestRepository, db: FakeDatabasePool) -> None:
        await repo.update("test-1", name="Updated Name")
        assert "UPDATE browser_tests SET name = %s" in db.last_query

    async def test_delete(self, repo: BrowserTestRepository, db: FakeDatabasePool) -> None:
        await repo.delete("test-1")
        assert "DELETE FROM browser_tests" in db.last_query

    async def test_list_all(self, repo: BrowserTestRepository, db: FakeDatabasePool) -> None:
        db.set_rows([{"id": "t1"}, {"id": "t2"}])
        result = await repo.list_all()
        assert len(result) == 2

    async def test_list_all_with_tag_uses_mysql_json_function(
        self, repo: BrowserTestRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "t1"}])
        await repo.list_all(tag="smoke")
        assert "JSON_CONTAINS" in db.last_query
        assert db.last_args == ('"smoke"',)

    async def test_list_all_with_tag_uses_postgres_jsonb_operator(self) -> None:
        db = FakeDatabasePool(dialect="postgres")
        repo = BrowserTestRepository(db)
        db.set_rows([{"id": "t1"}])

        await repo.list_all(tag="smoke")

        assert "tags_json::jsonb ? %s" in db.last_query
        assert "JSON_CONTAINS" not in db.last_query
        assert db.last_args == ("smoke",)


class TestBrowserTestRunRepository:
    @pytest.fixture
    def repo(self, db: FakeDatabasePool) -> BrowserTestRunRepository:
        return BrowserTestRunRepository(db)

    async def test_create(self, repo: BrowserTestRunRepository, db: FakeDatabasePool) -> None:
        result = await repo.create("run-1", test_id="test-1", status="pending")
        assert result["id"] == "run-1"
        assert "INSERT INTO browser_test_runs" in db.last_query

    async def test_create_accepts_project_id(
        self, repo: BrowserTestRunRepository, db: FakeDatabasePool
    ) -> None:
        result = await repo.create(
            "run-1", test_id="test-1", project_id="project-1", status="pending"
        )
        assert result["project_id"] == "project-1"
        assert "project_id" in db.last_query

    async def test_get(self, repo: BrowserTestRunRepository, db: FakeDatabasePool) -> None:
        db.set_rows([{"id": "run-1", "status": "pending"}])
        result = await repo.get("run-1")
        assert result is not None
        assert result["status"] == "pending"

    async def test_update_status(
        self, repo: BrowserTestRunRepository, db: FakeDatabasePool
    ) -> None:
        await repo.update_status("run-1", "running")
        assert "UPDATE browser_test_runs SET status = %s" in db.last_query
        assert db.last_args[0] == "running"

    async def test_update_status_with_extra_fields(
        self, repo: BrowserTestRunRepository, db: FakeDatabasePool
    ) -> None:
        await repo.update_status("run-1", "passed", duration_ms=1234)
        assert "duration_ms" in db.last_query

    async def test_list_by_test(self, repo: BrowserTestRunRepository, db: FakeDatabasePool) -> None:
        db.set_rows([{"id": "r1"}, {"id": "r2"}])
        result = await repo.list_by_test("test-1")
        assert len(result) == 2
        assert "test_id = %s" in db.last_query

    async def test_list_recent(self, repo: BrowserTestRunRepository, db: FakeDatabasePool) -> None:
        db.set_rows([{"id": "r1"}])
        result = await repo.list_recent(limit=10)
        assert len(result) == 1
        assert "LIMIT" in db.last_query


class TestBrowserTestCredentialRepository:
    @pytest.fixture
    def repo(self, db: FakeDatabasePool) -> BrowserTestCredentialRepository:
        return BrowserTestCredentialRepository(db)

    async def test_create(
        self, repo: BrowserTestCredentialRepository, db: FakeDatabasePool
    ) -> None:
        result = await repo.create(
            "cred-1",
            name="Test Cred",
            domain="example.com",
            username_encrypted="enc1",
            password_encrypted="enc2",
        )
        assert result["id"] == "cred-1"
        assert "INSERT INTO browser_test_credentials" in db.last_query

    async def test_get(self, repo: BrowserTestCredentialRepository, db: FakeDatabasePool) -> None:
        db.set_rows([{"id": "cred-1", "name": "Test Cred"}])
        result = await repo.get("cred-1")
        assert result is not None

    async def test_update(
        self, repo: BrowserTestCredentialRepository, db: FakeDatabasePool
    ) -> None:
        await repo.update("cred-1", name="Updated")
        assert "UPDATE browser_test_credentials SET name = %s" in db.last_query

    async def test_delete(
        self, repo: BrowserTestCredentialRepository, db: FakeDatabasePool
    ) -> None:
        await repo.delete("cred-1")
        assert "DELETE FROM browser_test_credentials" in db.last_query

    async def test_list_all(
        self, repo: BrowserTestCredentialRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "c1"}, {"id": "c2"}])
        result = await repo.list_all()
        assert len(result) == 2

    async def test_list_by_domain(
        self, repo: BrowserTestCredentialRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([{"id": "c1"}])
        result = await repo.list_by_domain("example.com")
        assert len(result) == 1
        assert "domain = %s" in db.last_query
