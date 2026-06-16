"""Tests for arq worker settings and the process_webhook_event job."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from neura.config import Settings
from neura.events.normalized import NormalizedEvent
from neura.queue.worker import (
    MAX_RETRIES,
    WorkerSettings,
    _on_startup,
    process_ingest_events,
    process_source_refresh_requests,
    process_webhook_event,
)


def _make_event_dict(**overrides: object) -> dict:
    event = NormalizedEvent(
        source="github",
        event_type="pull_request",
        action="opened",
        repo_owner="owner",
        repo_name="repo",
        pr_number=7,
        sender="author",
    )
    d = event.model_dump(mode="json")
    d.update(overrides)
    return d


# ------------------------------------------------------------------
# WorkerSettings
# ------------------------------------------------------------------


class TestWorkerSettings:
    def test_functions_registered(self) -> None:
        assert process_webhook_event in WorkerSettings.functions
        assert process_ingest_events in WorkerSettings.functions
        assert process_source_refresh_requests in WorkerSettings.functions

    def test_max_tries(self) -> None:
        assert WorkerSettings.max_tries == MAX_RETRIES

    def test_max_jobs(self) -> None:
        assert WorkerSettings.max_jobs == 10

    def test_job_timeout(self) -> None:
        assert WorkerSettings.job_timeout == 900


# ------------------------------------------------------------------
# startup DB wiring
# ------------------------------------------------------------------


class TestWorkerStartup:
    async def test_skips_db_when_unconfigured(self) -> None:
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            settings = Settings(_env_file=None)
            ctx: dict[str, object] = {}

            with patch("neura.queue.worker.get_settings", return_value=settings):
                await _on_startup(ctx)

        assert "db_pool" not in ctx

    async def test_initialises_postgres_pool(self) -> None:
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            settings = Settings(
                _env_file=None,
                DATABASE_DIALECT="postgres",
                POSTGRES_HOST="postgres.local",
                POSTGRES_PORT=5433,
                POSTGRES_USER="neura_pg",
                POSTGRES_PASSWORD="postgres-pass",
                POSTGRES_DATABASE="neura_pg",
                POSTGRES_SSL="require",
            )
        pool = AsyncMock()

        with (
            patch("neura.queue.worker.get_settings", return_value=settings),
            patch("neura.db.connection.DatabasePool", return_value=pool) as database_pool,
            patch("neura.github.app_auth.set_config_repo_getter") as set_config_repo_getter,
            patch(
                "neura.github.app_auth.set_installations_repo_getter"
            ) as set_installations_repo_getter,
        ):
            ctx: dict[str, object] = {}
            await _on_startup(ctx)

        database_pool.assert_called_once_with(
            host="postgres.local",
            port=5433,
            user="neura_pg",
            password="postgres-pass",
            db="neura_pg",
            dialect="postgres",
            ssl="require",
        )
        pool.connect.assert_awaited_once()
        assert ctx["db_pool"] is pool
        assert "ingest_event_repo" in ctx
        assert "github_app_config_repo" in ctx
        assert "github_app_installations_repo" in ctx
        set_config_repo_getter.assert_called_once()
        set_installations_repo_getter.assert_called_once()
        assert set_config_repo_getter.call_args.args[0]() is ctx["github_app_config_repo"]
        assert (
            set_installations_repo_getter.call_args.args[0]()
            is ctx["github_app_installations_repo"]
        )

    async def test_initialises_passwordless_postgres_pool(self) -> None:
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            settings = Settings(
                _env_file=None,
                DATABASE_DIALECT="postgres",
                POSTGRES_HOST="postgres.local",
                POSTGRES_PORT=5433,
                POSTGRES_USER="neura_pg",
                POSTGRES_PASSWORD="",
                POSTGRES_DATABASE="neura_pg",
            )
        pool = AsyncMock()

        with (
            patch("neura.queue.worker.get_settings", return_value=settings),
            patch("neura.db.connection.DatabasePool", return_value=pool) as database_pool,
            patch("neura.github.app_auth.set_config_repo_getter"),
            patch("neura.github.app_auth.set_installations_repo_getter"),
        ):
            ctx: dict[str, object] = {}
            await _on_startup(ctx)

        database_pool.assert_called_once_with(
            host="postgres.local",
            port=5433,
            user="neura_pg",
            password="",
            db="neura_pg",
            dialect="postgres",
            ssl="require",
        )
        pool.connect.assert_awaited_once()
        assert ctx["db_pool"] is pool


# ------------------------------------------------------------------
# process_ingest_events
# ------------------------------------------------------------------


class FakeProcessorResult:
    leased = 2
    processed = 1
    failed = 1


class FakeEventProcessor:
    def __init__(self, repo: object, *, tenant_id: str, batch_size: int) -> None:
        self.repo = repo
        self.tenant_id = tenant_id
        self.batch_size = batch_size

    async def process_once(self) -> FakeProcessorResult:
        return FakeProcessorResult()


class TestProcessIngestEvents:
    async def test_returns_unavailable_without_repo_or_pool(self) -> None:
        result = await process_ingest_events({})

        assert result == {"status": "unavailable", "reason": "ingest_event_repo_missing"}

    async def test_processes_with_context_repo(self) -> None:
        repo = object()
        with patch("neura.queue.worker.EventProcessor", FakeEventProcessor):
            result = await process_ingest_events(
                {"ingest_event_repo": repo},
                tenant_id="tenant-1",
                batch_size=2,
            )

        assert result == {"status": "processed", "leased": 2, "processed": 1, "failed": 1}


# ------------------------------------------------------------------
# process_source_refresh_requests
# ------------------------------------------------------------------


class FakeSourceRefreshProcessorResult:
    leased = 1
    processed = 1
    failed = 0
    synced_repos = 1
    synced_prs = 2
    synced_comments = 3
    synced_issues = 4
    synced_pages = 5
    synced_conversations = 6
    synced_calendar_events = 7
    synced_meetings = 8


class FakeSourceRefreshProcessor:
    instances: list[FakeSourceRefreshProcessor] = []

    def __init__(
        self,
        repo: object,
        *,
        tenant_id: str,
        batch_size: int,
        max_retries: int,
        github_pr_repo: object,
        github_comment_repo: object,
        project_integration_repo: object,
        linear_issue_repo: object | None = None,
        linear_state_repo: object | None = None,
        linear_team_repo: object | None = None,
        slack_client: object | None = None,
    ) -> None:
        self.repo = repo
        self.tenant_id = tenant_id
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.github_pr_repo = github_pr_repo
        self.github_comment_repo = github_comment_repo
        self.project_integration_repo = project_integration_repo
        self.linear_issue_repo = linear_issue_repo
        self.linear_state_repo = linear_state_repo
        self.linear_team_repo = linear_team_repo
        self.slack_client = slack_client
        self.instances.append(self)

    async def process_once(self) -> FakeSourceRefreshProcessorResult:
        return FakeSourceRefreshProcessorResult()


class TestProcessSourceRefreshRequests:
    async def test_returns_disabled_when_feature_flags_are_off(self) -> None:
        with patch.dict("os.environ", {"GITHUB_WEBHOOK_SECRET": "test-secret"}, clear=True):
            settings = Settings(_env_file=None)

        with patch("neura.queue.worker.get_settings", return_value=settings):
            result = await process_source_refresh_requests({"ingest_event_repo": object()})

        assert result == {"status": "disabled", "reason": "source_refresh_disabled"}

    async def test_returns_unavailable_without_ingest_repo_or_pool(self) -> None:
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test-secret",
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )

        with patch("neura.queue.worker.get_settings", return_value=settings):
            result = await process_source_refresh_requests({})

        assert result == {"status": "unavailable", "reason": "ingest_event_repo_missing"}

    async def test_processes_with_context_repos(self) -> None:
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test-secret",
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
        )
        repo = object()
        ctx = {
            "ingest_event_repo": repo,
            "github_pr_repo": object(),
            "github_pr_comment_repo": object(),
            "project_integration_repo": object(),
            "slack_client": object(),
        }
        FakeSourceRefreshProcessor.instances = []
        with (
            patch("neura.queue.worker.get_settings", return_value=settings),
            patch(
                "neura.queue.worker.SourceRefreshRequestProcessor",
                FakeSourceRefreshProcessor,
            ),
        ):
            result = await process_source_refresh_requests(
                ctx,
                tenant_id="tenant-1",
                batch_size=2,
                max_retries=4,
            )

        assert FakeSourceRefreshProcessor.instances[0].slack_client is ctx["slack_client"]
        assert result == {
            "status": "processed",
            "leased": 1,
            "processed": 1,
            "failed": 0,
            "synced_repos": 1,
            "synced_prs": 2,
            "synced_comments": 3,
            "synced_issues": 4,
            "synced_pages": 5,
            "synced_conversations": 6,
            "synced_calendar_events": 7,
            "synced_meetings": 8,
        }

    async def test_processes_with_slack_bot_token_client(self) -> None:
        settings = Settings(
            _env_file=None,
            GITHUB_WEBHOOK_SECRET="test-secret",
            AUTOMATIONS_ENABLED=True,
            NEURA_SLACK_SOURCE_REFRESH_ENABLED=True,
            SLACK_BOT_TOKEN="xoxb-test-token",
        )
        repo = object()
        ctx = {
            "ingest_event_repo": repo,
            "github_pr_repo": object(),
            "github_pr_comment_repo": object(),
            "project_integration_repo": object(),
        }
        slack_client = object()
        FakeSourceRefreshProcessor.instances = []
        with (
            patch("neura.queue.worker.get_settings", return_value=settings),
            patch("neura.slack.client.SlackClient", return_value=slack_client) as slack_cls,
            patch(
                "neura.queue.worker.SourceRefreshRequestProcessor",
                FakeSourceRefreshProcessor,
            ),
        ):
            result = await process_source_refresh_requests(ctx)

        slack_cls.assert_called_once_with(token="xoxb-test-token")
        assert ctx["slack_client"] is slack_client
        assert FakeSourceRefreshProcessor.instances[0].slack_client is slack_client
        assert result["synced_conversations"] == 6


# ------------------------------------------------------------------
# process_webhook_event
# ------------------------------------------------------------------


class TestProcessWebhookEvent:
    async def test_returns_processed_status(self) -> None:
        ctx = {"job_id": "abc-123", "job_try": 1}
        event_dict = _make_event_dict()
        result = await process_webhook_event(ctx, _event=event_dict)

        assert result["status"] == "processed"
        assert result["event_type"] == "pull_request"
        assert result["pr"] == 7

    async def test_handles_missing_pr(self) -> None:
        ctx = {"job_id": "def-456", "job_try": 1}
        event_dict = _make_event_dict(pr_number=None)
        result = await process_webhook_event(ctx, _event=event_dict)

        assert result["status"] == "processed"
        assert result["pr"] is None

    async def test_retry_count_logged(self) -> None:
        ctx = {"job_id": "retry-job", "job_try": 3}
        event_dict = _make_event_dict()
        # Should not raise; retry_count will be 2
        result = await process_webhook_event(ctx, _event=event_dict)
        assert result["status"] == "processed"

    async def test_unknown_job_id_defaults(self) -> None:
        ctx = {}  # missing job_id and job_try
        event_dict = _make_event_dict()
        result = await process_webhook_event(ctx, _event=event_dict)
        assert result["status"] == "processed"
