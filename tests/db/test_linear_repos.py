"""Tests for Linear database repositories with mock DB."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from neura.config import Settings
from neura.db.repositories.linear_issue_repo import LinearIssueRepository
from neura.db.repositories.linear_oauth_config_repo import LinearOAuthConfigRepository
from neura.db.repositories.linear_team_repo import LinearTeamRepository
from neura.db.repositories.linear_workflow_state_repo import LinearWorkflowStateRepository
from neura.db.repositories.project_repo import ProjectRepository
from neura.db.repositories.user_linear_tokens_repo import UserLinearTokensRepository


@pytest.fixture
def mock_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=[])
    db.pool = AsyncMock()
    db.dialect = "postgres"
    return db


class TestLinearOAuthConfigRepo:
    async def test_get_empty(self, mock_db: AsyncMock) -> None:
        repo = LinearOAuthConfigRepository(mock_db)
        mock_db.execute.return_value = []
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            empty_settings = Settings(_env_file=None)
            with patch("neura.config.get_settings", return_value=empty_settings):
                result = await repo.get()
        assert result is None

    async def test_get_existing(self, mock_db: AsyncMock) -> None:
        repo = LinearOAuthConfigRepository(mock_db)
        mock_db.execute.return_value = [{"id": "c1", "client_id": "cid"}]
        result = await repo.get()
        assert result is not None
        assert result["client_id"] == "cid"

    async def test_get_falls_back_to_env_settings(self, mock_db: AsyncMock) -> None:
        repo = LinearOAuthConfigRepository(mock_db)
        mock_db.execute.return_value = []
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            settings = Settings(
                _env_file=None,
                LINEAR_OAUTH_CLIENT_ID="cid",
                LINEAR_OAUTH_CLIENT_SECRET="secret",
                LINEAR_OAUTH_REDIRECT_URI="https://app/callback",
                LINEAR_WEBHOOK_SECRET="whsec",
            )
            with (
                patch("neura.config.get_settings", return_value=settings),
                patch("neura.linear.crypto.encrypt_token", return_value="encrypted-secret"),
            ):
                result = await repo.get()

        assert result is not None
        assert result["client_id"] == "cid"
        assert result["client_secret"] == "encrypted-secret"
        assert result["webhook_secret"] == "encrypted-secret"

    async def test_upsert_new(self, mock_db: AsyncMock) -> None:
        repo = LinearOAuthConfigRepository(mock_db)
        mock_db.execute.return_value = []  # No existing row
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            empty_settings = Settings(_env_file=None)
            with patch("neura.config.get_settings", return_value=empty_settings):
                result = await repo.upsert(
                    client_id="cid",
                    client_secret="secret",
                    redirect_uri="https://app/cb",
                )
        assert result["client_id"] == "cid"
        assert mock_db.execute.call_count >= 2  # SELECT + INSERT


class TestUserLinearTokensRepo:
    async def test_get_by_user_none(self, mock_db: AsyncMock) -> None:
        repo = UserLinearTokensRepository(mock_db)
        mock_db.execute.return_value = []
        result = await repo.get_by_user("user1")
        assert result is None

    async def test_delete(self, mock_db: AsyncMock) -> None:
        repo = UserLinearTokensRepository(mock_db)
        await repo.delete("user1")
        mock_db.execute.assert_called_once()

    async def test_upsert_new(self, mock_db: AsyncMock) -> None:
        repo = UserLinearTokensRepository(mock_db)
        mock_db.execute.return_value = []  # No existing
        result = await repo.upsert(
            user_id="user1",
            access_token="encrypted_at",
            linear_user_id="lu1",
        )
        assert result["user_id"] == "user1"


class TestLinearIssueRepo:
    async def test_get_none(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        mock_db.execute.return_value = []
        result = await repo.get("i1")
        assert result is None

    async def test_upsert_new(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        mock_db.execute.return_value = []  # No existing
        result = await repo.upsert(
            issue_id="i1",
            title="Test",
            identifier="ENG-1",
        )
        assert result["id"] == "i1"
        assert result["title"] == "Test"

    async def test_list_by_project(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        mock_db.execute.return_value = [{"id": "i1", "title": "Issue 1", "sort_order": 1}]
        result = await repo.list_by_project("p1")
        assert len(result) == 1

    async def test_update_state(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        mock_db.execute.return_value = [{"id": "i1", "state_id": "s1"}]
        result = await repo.update_state("i1", "s2")
        assert result is not None
        assert result["state_id"] == "s2"

    async def test_update(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        mock_db.execute.side_effect = [
            [{"id": "i1", "title": "Issue", "description": ""}],
            [],
        ]
        result = await repo.update("i1", description="Updated")
        assert result is not None
        assert result["description"] == "Updated"

    async def test_delete(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        # get() probes id then identifier — both empty here.
        mock_db.execute.side_effect = [[], [], []]
        await repo.delete("i1")
        # 3 calls: get-by-id, get-by-identifier, delete.
        assert mock_db.execute.call_count == 3

    async def test_get_falls_back_to_identifier(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        # id-lookup empty → identifier lookup returns the row.
        mock_db.execute.side_effect = [
            [],
            [{"id": "linear-uuid-abc", "identifier": "NEU-1", "title": "Epic"}],
        ]
        result = await repo.get("NEU-1")
        assert result is not None
        assert result["id"] == "linear-uuid-abc"
        # Second call must have been against the identifier column.
        second_call_sql = mock_db.execute.call_args_list[1].args[0]
        assert "identifier" in second_call_sql

    async def test_update_resolves_identifier_to_real_id(self, mock_db: AsyncMock) -> None:
        """When caller passes identifier, UPDATE must target the PK.

        Devin caught this on PR #190: without identifier → id resolution
        the UPDATE clause matches zero rows but the method returns
        ``{**existing, **fields}`` and looks successful.
        """
        repo = LinearIssueRepository(mock_db)
        existing = {"id": "linear-uuid-abc", "identifier": "NEU-1", "title": "Epic"}
        mock_db.execute.side_effect = [
            [],  # get(id="NEU-1") — empty
            [existing],  # get(identifier="NEU-1") — hit
            [],  # the UPDATE
        ]
        result = await repo.update("NEU-1", title="Patched")
        assert result is not None
        # UPDATE must have used the real Linear UUID, not the identifier.
        update_call = mock_db.execute.call_args_list[2]
        assert update_call.args[1][-1] == "linear-uuid-abc"

    async def test_update_state_resolves_identifier_to_real_id(self, mock_db: AsyncMock) -> None:
        repo = LinearIssueRepository(mock_db)
        mock_db.execute.side_effect = [
            [],
            [{"id": "linear-uuid-abc", "identifier": "NEU-1", "state_id": "s1"}],
            [],
        ]
        result = await repo.update_state("NEU-1", "s2")
        assert result is not None
        update_call = mock_db.execute.call_args_list[2]
        assert update_call.args[1] == ("s2", "linear-uuid-abc")


class TestLinearWorkflowStateRepo:
    async def test_list_by_team(self, mock_db: AsyncMock) -> None:
        repo = LinearWorkflowStateRepository(mock_db)
        mock_db.execute.return_value = [{"id": "s1", "name": "Todo", "team_id": "t1"}]
        result = await repo.list_by_team("t1")
        assert len(result) == 1

    async def test_bulk_upsert(self, mock_db: AsyncMock) -> None:
        repo = LinearWorkflowStateRepository(mock_db)
        mock_db.execute.return_value = []  # No existing states
        count = await repo.bulk_upsert(
            [
                {"id": "s1", "team_id": "t1", "name": "Todo", "type": "unstarted"},
                {"id": "s2", "team_id": "t1", "name": "Done", "type": "completed"},
            ]
        )
        assert count == 2


class TestLinearTeamRepo:
    async def test_list_all(self, mock_db: AsyncMock) -> None:
        repo = LinearTeamRepository(mock_db)
        mock_db.execute.return_value = [{"id": "t1", "name": "Eng", "key": "ENG"}]
        result = await repo.list_all()
        assert len(result) == 1

    async def test_upsert_new(self, mock_db: AsyncMock) -> None:
        repo = LinearTeamRepository(mock_db)
        mock_db.execute.return_value = []  # No existing
        result = await repo.upsert(team_id="t1", name="Engineering", key="ENG")
        assert result["name"] == "Engineering"


class TestProjectRepo:
    async def test_get_none(self, mock_db: AsyncMock) -> None:
        repo = ProjectRepository(mock_db)
        mock_db.execute.return_value = []
        result = await repo.get("p1")
        assert result is None

    async def test_get_by_slug(self, mock_db: AsyncMock) -> None:
        repo = ProjectRepository(mock_db)
        mock_db.execute.return_value = [{"project_id": "p1", "project_slug": "proj"}]
        result = await repo.get_by_slug("proj")
        assert result is not None
        assert result["project_id"] == "p1"

    async def test_list_all(self, mock_db: AsyncMock) -> None:
        repo = ProjectRepository(mock_db)
        mock_db.execute.return_value = [{"project_id": "p1", "project_slug": "proj"}]
        result = await repo.list_all()
        assert len(result) == 1

    async def test_create(self, mock_db: AsyncMock) -> None:
        repo = ProjectRepository(mock_db)
        mock_db.execute.side_effect = [
            [],
            [{"project_id": "p1", "project_slug": "my-project"}],
        ]
        result = await repo.create(project_slug="my-project")
        assert result["project_slug"] == "my-project"
        assert result["project_id"] == "p1"

    async def test_update_returns_latest_row(self, mock_db: AsyncMock) -> None:
        repo = ProjectRepository(mock_db)
        mock_db.execute.side_effect = [
            [{"project_id": "p1", "project_slug": "proj", "linear_project_id": ""}],
            [],
            [{"project_id": "p1", "project_slug": "proj", "linear_project_id": "lp1"}],
        ]
        result = await repo.update("p1", linear_project_id="lp1")
        assert result is not None
        assert result["linear_project_id"] == "lp1"

    async def test_delete(self, mock_db: AsyncMock) -> None:
        repo = ProjectRepository(mock_db)
        await repo.delete("p1")
        mock_db.execute.assert_called_once()
