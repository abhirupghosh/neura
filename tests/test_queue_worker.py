"""Tests for arq worker settings and the process_webhook_event job."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from neura.config import Settings
from neura.events.normalized import NormalizedEvent
from neura.queue.jobs.evidence_transcode import process_evidence_transcode
from neura.queue.worker import (
    MAX_RETRIES,
    WorkerSettings,
    _on_startup,
    process_ingest_events,
    process_source_refresh_requests,
    process_webhook_event,
)
from neura.workbench.github_evidence_comment import (
    process_evidence_github_comment,
    sweep_failed_github_comments,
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
        assert process_evidence_transcode in WorkerSettings.functions
        assert process_evidence_github_comment in WorkerSettings.functions
        assert sweep_failed_github_comments in WorkerSettings.functions
        cron_fns = [job.coroutine for job in WorkerSettings.cron_jobs]
        assert sweep_failed_github_comments in cron_fns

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


class TestProcessSourceRefreshRequests:
    async def test_returns_removed_status(self) -> None:
        result = await process_source_refresh_requests({"ingest_event_repo": object()})
        assert result == {"status": "disabled", "reason": "source_refresh_removed"}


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
