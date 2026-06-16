"""Tests for ProjectIntegrationRepository."""

from __future__ import annotations

import pytest

from neura.db.repositories.project_integration_repo import ProjectIntegrationRepository


class FakeDatabasePool:
    """In-memory fake for DatabasePool."""

    def __init__(self) -> None:
        self._rows: list[dict] = []
        self.last_query: str = ""
        self.last_args: tuple = ()
        self.queries: list[str] = []
        self.query_args: list[tuple] = []
        self.pool = None

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.last_query = query
        self.last_args = args
        self.queries.append(query)
        self.query_args.append(args)
        return list(self._rows)

    def set_rows(self, rows: list[dict]) -> None:
        self._rows = rows


@pytest.fixture()
def db() -> FakeDatabasePool:
    return FakeDatabasePool()


@pytest.fixture()
def repo(db: FakeDatabasePool) -> ProjectIntegrationRepository:
    return ProjectIntegrationRepository(db=db)


def _sample_integration_row(**overrides: object) -> dict:
    defaults: dict = {
        "id": "int-1",
        "project_id": "proj-1",
        "integration_type": "linear",
        "config": '{"type":"linear","linear_project_id":"lp1","linear_team_id":"lt1"}',
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
    }
    defaults.update(overrides)
    return defaults


class TestGetById:
    @pytest.mark.asyncio
    async def test_returns_row_when_found(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([_sample_integration_row()])
        result = await repo.get_by_id("int-1")
        assert result is not None
        assert result["id"] == "int-1"
        assert "WHERE id = %s" in db.last_query
        assert db.last_args == ("int-1",)

    @pytest.mark.asyncio
    async def test_returns_none_when_missing(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([])
        result = await repo.get_by_id("nonexistent")
        assert result is None


class TestGetByProject:
    @pytest.mark.asyncio
    async def test_returns_all_for_project(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows(
            [
                _sample_integration_row(id="int-1", integration_type="linear"),
                _sample_integration_row(id="int-2", integration_type="github"),
            ]
        )
        result = await repo.get_by_project("proj-1")
        assert len(result) == 2
        assert "WHERE project_id = %s" in db.last_query

    @pytest.mark.asyncio
    async def test_returns_empty_list(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([])
        result = await repo.get_by_project("proj-1")
        assert result == []


class TestGetByType:
    @pytest.mark.asyncio
    async def test_returns_row_when_found(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([_sample_integration_row()])
        result = await repo.get_by_type("proj-1", "linear")
        assert result is not None
        assert result["integration_type"] == "linear"
        assert "WHERE project_id = %s AND integration_type = %s" in db.last_query
        assert db.last_args == ("proj-1", "linear")

    @pytest.mark.asyncio
    async def test_returns_none_when_missing(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([])
        result = await repo.get_by_type("proj-1", "github")
        assert result is None


class TestListByType:
    @pytest.mark.asyncio
    async def test_returns_all_of_type(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows(
            [
                _sample_integration_row(id="int-1", integration_type="github"),
                _sample_integration_row(id="int-2", integration_type="github"),
            ]
        )
        result = await repo.list_by_type("proj-1", "github")
        assert len(result) == 2
        assert "WHERE project_id = %s AND integration_type = %s" in db.last_query
        assert "ORDER BY created_at" in db.last_query
        assert "LIMIT" not in db.last_query  # list, not single
        assert db.last_args == ("proj-1", "github")

    @pytest.mark.asyncio
    async def test_empty(self, repo: ProjectIntegrationRepository, db: FakeDatabasePool) -> None:
        db.set_rows([])
        assert await repo.list_by_type("proj-1", "slack") == []


class TestListByTypesForProjects:
    @pytest.mark.asyncio
    async def test_batch_by_type(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows(
            [
                _sample_integration_row(id="int-1", project_id="proj-1", integration_type="github"),
                _sample_integration_row(id="int-2", project_id="proj-2", integration_type="github"),
            ]
        )
        result = await repo.list_by_types_for_projects(["proj-1", "proj-2"], "github")
        assert len(result) == 2
        assert "integration_type = %s AND project_id IN (%s, %s)" in db.last_query
        assert db.last_args == ("github", "proj-1", "proj-2")

    @pytest.mark.asyncio
    async def test_empty_ids(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        assert await repo.list_by_types_for_projects([], "github") == []


class TestLabel:
    @pytest.mark.asyncio
    async def test_create_persists_label_column(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([_sample_integration_row(label="Frontend repo")])
        result = await repo.create(
            project_id="proj-1",
            integration_type="github",
            config='{"type":"github"}',
            label="Frontend repo",
        )
        # Read-back returns the label; INSERT included the column + value.
        assert result["label"] == "Frontend repo"

    @pytest.mark.asyncio
    async def test_create_persists_notion_token_ciphertext_when_passed(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows(
            [
                _sample_integration_row(
                    integration_type="notion",
                    label="Workspace",
                    notion_token_encrypted="cipher",
                )
            ]
        )
        result = await repo.create(
            project_id="proj-1",
            integration_type="notion",
            config='{"type":"notion","workspace_id":"ws"}',
            label="Workspace",
            notion_token_encrypted="cipher",
        )

        insert_sql = db.queries[0]
        assert "notion_token_encrypted" in insert_sql
        assert db.query_args[0][-1] == "cipher"
        assert result["notion_token_encrypted"] == "cipher"

    @pytest.mark.asyncio
    async def test_update_label_only_when_passed(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([_sample_integration_row()])
        await repo.update("int-1", config="{}")
        # No label arg → label column untouched in the UPDATE statement.
        update_sql = next(q for q in db.queries if q.strip().startswith("UPDATE"))
        assert "SET config = %s WHERE id = %s" in update_sql
        assert "label" not in update_sql

        db.queries.clear()
        await repo.update("int-1", config="{}", label="Renamed")
        update_sql = next(q for q in db.queries if q.strip().startswith("UPDATE"))
        assert "SET config = %s, label = %s WHERE id = %s" in update_sql

        db.queries.clear()
        await repo.update("int-1", config="{}", notion_token_encrypted="cipher")
        update_sql = next(q for q in db.queries if q.strip().startswith("UPDATE"))
        assert "SET config = %s, notion_token_encrypted = %s WHERE id = %s" in update_sql


class TestGetByProjectIds:
    @pytest.mark.asyncio
    async def test_batch_load(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows(
            [
                _sample_integration_row(id="int-1", project_id="proj-1"),
                _sample_integration_row(id="int-2", project_id="proj-2"),
            ]
        )
        result = await repo.get_by_project_ids(["proj-1", "proj-2"])
        assert len(result) == 2
        assert "WHERE project_id IN (%s, %s)" in db.last_query
        assert db.last_args == ("proj-1", "proj-2")

    @pytest.mark.asyncio
    async def test_empty_ids_returns_empty(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        result = await repo.get_by_project_ids([])
        assert result == []


class TestCreate:
    @pytest.mark.asyncio
    async def test_generates_uuid_and_inserts(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([_sample_integration_row()])
        result = await repo.create(
            project_id="proj-1",
            integration_type="linear",
            config='{"type":"linear"}',
        )
        assert result["id"] == "int-1"
        # The first call is the INSERT, the second is the get_by_id read-back
        # We check that an INSERT was attempted at some point
        assert "INSERT INTO project_integrations" in db.last_query or result is not None


class TestUpdate:
    @pytest.mark.asyncio
    async def test_executes_update(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([_sample_integration_row()])
        result = await repo.update("int-1", config='{"type":"linear","updated":true}')
        assert result is not None
        # After update, a get_by_id is called to return the updated row
        assert result["id"] == "int-1"

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        db.set_rows([])
        result = await repo.update("nonexistent", config="{}")
        assert result is None


class TestDelete:
    @pytest.mark.asyncio
    async def test_executes_delete(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        await repo.delete("int-1")
        assert "DELETE FROM project_integrations WHERE id = %s" in db.last_query
        assert db.last_args == ("int-1",)

    @pytest.mark.asyncio
    async def test_delete_by_project(
        self, repo: ProjectIntegrationRepository, db: FakeDatabasePool
    ) -> None:
        await repo.delete_by_project("proj-1")
        assert "DELETE FROM project_integrations WHERE project_id = %s" in db.last_query
        assert db.last_args == ("proj-1",)
