"""Phase 0a Step 3 — verify repos emit dialect-correct upsert SQL.

These tests run each upsert-using repository against an in-memory fake pool
twice: once with ``dialect="mysql"`` (legacy behaviour) and once with
``dialect="postgres"`` (cutover target). They assert that the SQL string the
repo sends down to the pool matches the expected dialect's idiom — MySQL gets
``ON DUPLICATE KEY UPDATE`` with ``%s`` placeholders, Postgres gets
``ON CONFLICT … DO UPDATE`` with ``$N`` placeholders.

The fake pool captures ``(query, args)`` for each call and never connects to
a real database, so this is fast and deterministic.
"""

from __future__ import annotations

from typing import Any

import pytest

from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
from neura.db.repositories.github_app_installations_repo import GitHubAppInstallationsRepo
from neura.db.repositories.linear_issue_repo import LinearIssueRepository
from neura.db.repositories.linear_oauth_config_repo import LinearOAuthConfigRepository
from neura.db.repositories.linear_team_repo import LinearTeamRepository
from neura.db.repositories.linear_workflow_state_repo import LinearWorkflowStateRepository
from neura.db.repositories.project_member_repo import ProjectMemberRepository
from neura.db.repositories.slack_oauth_config_repo import SlackOAuthConfigRepository
from neura.db.repositories.user_chatgpt_tokens_repo import UserChatGPTTokensRepository
from neura.db.repositories.user_devin_tokens_repo import UserDevinTokensRepository
from neura.db.repositories.user_github_installations_repo import UserGithubInstallationsRepo
from neura.db.repositories.user_linear_tokens_repo import UserLinearTokensRepository
from neura.db.repositories.user_slack_tokens_repo import UserSlackTokensRepository


class CapturePool:
    """Minimal fake pool that captures the most recent (query, args)."""

    def __init__(self, dialect: str) -> None:
        self.dialect = dialect
        self.queries: list[tuple[str, tuple[Any, ...]]] = []
        self.pool = object()  # truthy so BaseRepository skips the connect check
        # Per-test result override; SELECTs return this when set.
        self._select_rows: list[dict] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        self.queries.append((query, args))
        if query.lstrip().upper().startswith("SELECT"):
            return list(self._select_rows)
        return []

    def set_select_rows(self, rows: list[dict]) -> None:
        self._select_rows = rows

    @property
    def last(self) -> tuple[str, tuple[Any, ...]]:
        return self.queries[-1]


@pytest.fixture(params=["mysql", "postgres"])
def dialect(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def pool(dialect: str) -> CapturePool:
    return CapturePool(dialect=dialect)


def _assert_dialect_idiom(query: str, dialect: str) -> None:
    """Both upsert call sites should produce the dialect-native phrasing."""
    if dialect == "mysql":
        assert "ON DUPLICATE KEY UPDATE" in query
        assert "%s" in query
        assert "ON CONFLICT" not in query
    else:
        assert "ON CONFLICT" in query
        assert "EXCLUDED" in query
        assert "$1" in query
        assert "ON DUPLICATE KEY UPDATE" not in query


class TestUpsertDialectMatrix:
    """One assertion per repo: the upsert SQL uses the dialect-native idiom."""

    async def test_linear_workflow_state_repo(self, pool: CapturePool, dialect: str) -> None:
        repo = LinearWorkflowStateRepository(pool)  # type: ignore[arg-type]
        await repo.bulk_upsert([{"id": "s1", "team_id": "t1", "name": "Todo", "type": "unstarted"}])
        _assert_dialect_idiom(pool.last[0], dialect)

    async def test_linear_team_repo_quotes_key(self, pool: CapturePool, dialect: str) -> None:
        repo = LinearTeamRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(team_id="t1", name="Eng", key="ENG")
        query = pool.last[0]
        _assert_dialect_idiom(query, dialect)
        # Quoting differs by dialect even though the column is the same.
        if dialect == "mysql":
            assert "`key`" in query
            assert '"key"' not in query
        else:
            assert '"key"' in query
            assert "`key`" not in query

    async def test_linear_issue_repo_dynamic_columns(self, pool: CapturePool, dialect: str) -> None:
        repo = LinearIssueRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(issue_id="i1", title="t", state_id="s1")
        _assert_dialect_idiom(pool.last[0], dialect)

    async def test_user_devin_tokens_repo(self, pool: CapturePool, dialect: str) -> None:
        repo = UserDevinTokensRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(user_id="u1", api_key="k")
        _assert_dialect_idiom(pool.last[0], dialect)

    async def test_user_chatgpt_tokens_repo(self, pool: CapturePool, dialect: str) -> None:
        repo = UserChatGPTTokensRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(user_id="u1", id_token="i", access_token="a")
        # upsert() runs the upsert then a get_by_user readback; assert both
        # forms by scanning all captured queries for the upsert.
        upsert_query = next(q for q, _ in pool.queries if "INSERT INTO" in q)
        _assert_dialect_idiom(upsert_query, dialect)

    async def test_user_linear_tokens_repo(self, pool: CapturePool, dialect: str) -> None:
        repo = UserLinearTokensRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(user_id="u1", access_token="a")
        _assert_dialect_idiom(pool.last[0], dialect)

    async def test_user_slack_tokens_repo(self, pool: CapturePool, dialect: str) -> None:
        repo = UserSlackTokensRepository(pool)  # type: ignore[arg-type]
        # No slack_user_id supplied so the duplicate-detection guard is skipped.
        await repo.upsert(user_id="u1", bot_access_token="bat")
        upsert_query = next(q for q, _ in pool.queries if "INSERT INTO" in q)
        _assert_dialect_idiom(upsert_query, dialect)

    async def test_slack_oauth_config_repo(self, pool: CapturePool, dialect: str) -> None:
        # Seed an existing row so the repo's ``get()`` short-circuits before
        # falling back to settings-based env config (which leaks process state
        # across tests).
        pool.set_select_rows([{"id": "slack-oauth-config", "client_id": "old"}])
        repo = SlackOAuthConfigRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(client_id="cid", client_secret="cs")
        upsert_query = next(q for q, _ in pool.queries if "INSERT INTO" in q)
        _assert_dialect_idiom(upsert_query, dialect)

    async def test_linear_oauth_config_repo(self, pool: CapturePool, dialect: str) -> None:
        # See note on slack_oauth_config_repo above.
        pool.set_select_rows([{"id": "linear-oauth-config", "client_id": "old"}])
        repo = LinearOAuthConfigRepository(pool)  # type: ignore[arg-type]
        await repo.upsert(client_id="cid", client_secret="cs")
        upsert_query = next(q for q, _ in pool.queries if "INSERT INTO" in q)
        _assert_dialect_idiom(upsert_query, dialect)

    async def test_github_app_config_repo(self, pool: CapturePool, dialect: str) -> None:
        pool.set_select_rows([{"id": "github-app-config", "app_id": "old"}])
        repo = GitHubAppConfigRepo(pool)  # type: ignore[arg-type]
        await repo.upsert(
            app_id="aid",
            app_name="n",
            app_slug="s",
            client_id="cid",
            client_secret_enc="cs",
            private_key_enc="pk",
            webhook_secret_enc="ws",
        )
        upsert_query = next(q for q, _ in pool.queries if "INSERT INTO" in q)
        _assert_dialect_idiom(upsert_query, dialect)

    async def test_github_app_installations_repo(self, pool: CapturePool, dialect: str) -> None:
        repo = GitHubAppInstallationsRepo(pool)  # type: ignore[arg-type]
        await repo.upsert(
            installation_id=1,
            account_login="acct",
            account_type="User",
            account_id=99,
            repository_selection="all",
            permissions={"contents": "write"},
        )
        _assert_dialect_idiom(pool.last[0], dialect)

    async def test_user_github_installations_repo_compound_conflict(
        self, pool: CapturePool, dialect: str
    ) -> None:
        repo = UserGithubInstallationsRepo(pool)  # type: ignore[arg-type]
        await repo.link(user_id="u1", installation_id=1)
        query = pool.last[0]
        _assert_dialect_idiom(query, dialect)
        # Postgres needs the compound conflict target spelled out.
        if dialect == "postgres":
            assert "ON CONFLICT (user_id, installation_id)" in query

    async def test_project_member_repo_add_member(self, pool: CapturePool, dialect: str) -> None:
        repo = ProjectMemberRepository(pool)  # type: ignore[arg-type]
        await repo.add_member(project_id="p1", user_id="u1", role="editor", added_by="owner")
        # add_member runs the upsert then a follow-up SELECT; the upsert is
        # the first captured query.
        upsert_query = pool.queries[0][0]
        _assert_dialect_idiom(upsert_query, dialect)
        # Both dialects should refresh added_at to the current timestamp.
        assert "added_at = CURRENT_TIMESTAMP" in upsert_query


class TestProjectMemberOrdering:
    """list_members emits dialect-portable role ordering (FIELD vs CASE)."""

    async def test_mysql_uses_field(self) -> None:
        pool = CapturePool(dialect="mysql")
        repo = ProjectMemberRepository(pool)  # type: ignore[arg-type]
        await repo.list_members("p1")
        assert "FIELD(pm.role" in pool.last[0]
        assert "CASE pm.role" not in pool.last[0]

    async def test_postgres_uses_case(self) -> None:
        pool = CapturePool(dialect="postgres")
        repo = ProjectMemberRepository(pool)  # type: ignore[arg-type]
        await repo.list_members("p1")
        assert "CASE pm.role" in pool.last[0]
        assert "FIELD(" not in pool.last[0]
