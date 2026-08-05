"""Application bootstrap — wires agents, flows, routing, and services."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from neura.brainstorm import DeterministicGraphGroundingService
from neura.config import Settings
from neura.flows.coding_session import CodingSessionFlow
from neura.flows.merge_cleanup import MergeCleanupFlow
from neura.flows.slack_control import SlackControlFlow
from neura.flows.slack_mention import SlackMentionFlow
from neura.flows.slack_thread_reply import SlackThreadReplyFlow
from neura.github.pr_tracker import PRTracker
from neura.meetings import MeetingIntelligenceService
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter
from neura.slack.client import SlackClient

logger = structlog.get_logger(__name__)

# Resolve the project root for locating mcp_servers/ definitions.
# When installed as editable, __file__ is under src/neura/ so 3 parents up = project root.
# When installed as a wheel (Docker), __file__ is under site-packages/ — fall back to cwd.
_SRC_ROOT = Path(__file__).resolve().parent.parent.parent
_MCP_SERVERS_DIR = (
    _SRC_ROOT / "mcp_servers"
    if (_SRC_ROOT / "mcp_servers").is_dir()
    else Path.cwd() / "mcp_servers"
)
_CHAT_MCP_SERVER_NAMES = {
    "linear",
    "github",
    "notion",
    "greptile",
    "sentry",
    "design-system",
    "agent-memory",
    "pr-evidence",
}


@dataclass
class AppContext:
    """Container for all wired application services."""

    flow_registry: FlowRegistry
    event_router: EventRouter
    slack_client: SlackClient | None

    # Database — populated when Postgres is configured
    db_pool: Any | None = None
    session_repo: Any | None = None
    action_repo: Any | None = None
    task_repo: Any | None = None
    repo_config_repo: Any | None = None
    user_repo: Any | None = None

    # MCP — populated when MCP servers are configured (NEURA-276)
    mcp_manager: Any | None = None
    mcp_configs: list[Any] | None = None

    # PR Workflow (NEURA-287-291)
    pr_tracker: PRTracker | None = None
    github_client: Any | None = None

    # Tool Orchestration (NEURA-292-295)
    tool_orchestrator: Any | None = None
    tool_executor: Any | None = None

    # Skills (NEURA-296-300)
    skill_registry: Any | None = None

    # Memory (NEURA-301-303)
    memory_store: Any | None = None
    memory_runtime_status: Any | None = None
    memory_query_service: Any | None = None
    memory_mcp_credentials_repo: Any | None = None

    # Queue
    queue_manager: Any | None = None

    # Browser Testing
    browser_test_repo: Any | None = None
    browser_test_run_repo: Any | None = None
    browser_test_credential_repo: Any | None = None

    # Linear Integration
    linear_issue_repo: Any | None = None
    linear_workflow_state_repo: Any | None = None
    linear_team_repo: Any | None = None
    project_repo: Any | None = None
    project_integration_repo: Any | None = None
    project_member_repo: Any | None = None
    conversation_repo: Any | None = None
    artifact_repo: Any | None = None
    file_repo: Any | None = None
    document_repo: Any | None = None
    llm_usage_repo: Any | None = None
    ingest_event_repo: Any | None = None
    graph_grounding_service: Any | None = None
    meeting_intelligence_service: Any | None = None
    meeting_preferences_repo: Any | None = None
    meeting_proxy_service: Any | None = None
    cron_orchestration_service: Any | None = None
    e2e_seed_service: Any | None = None

    # GitHub App Integration (NEURA-485)
    github_app_config_repo: Any | None = None
    github_app_installations_repo: Any | None = None
    user_github_installations_repo: Any | None = None

    # Automations primitive (project 014)
    automation_repo: Any | None = None
    automation_run_repo: Any | None = None

    # Background coding harness (project 015 / NEURA-636, P1)
    code_session_repo: Any | None = None
    # Per-user Codex credential store (project 015 / NEURA-639, P2)
    user_codex_auth_repo: Any | None = None

    # To-do layer (project 016) — Slack @mention capture + brief
    todo_repo: Any | None = None
    slack_control_event_repo: Any | None = None

    # Laptop-telemetry ingestion (NEURA-644) + continuous aggregates (NEURA-649)
    # + parallelism / transitions (NEURA-651)
    telemetry_device_repo: Any | None = None
    telemetry_session_repo: Any | None = None
    telemetry_event_repo: Any | None = None
    telemetry_agg_repo: Any | None = None
    telemetry_parallelism_repo: Any | None = None

    # User identity links (project 014, Phase 4a — NEURA-615)
    user_identity_link_repo: Any | None = None

    # GitHub PR cache (github-repo-view)
    github_pr_repo: Any | None = None
    github_pr_comment_repo: Any | None = None

    # GitHub Issues cache (Linear replacement Phase A)
    github_issue_repo: Any | None = None
    github_issue_comment_repo: Any | None = None

    # Neura database views (project 019)
    database_view_repo: Any | None = None

    # File storage (S3 / MinIO)
    s3_storage: Any | None = None


def create_app_context(settings: Settings) -> AppContext:
    """Build and wire all application components.

    1. Create SlackClient (if configured)
    2. Register flows
    3. Create EventRouter
    4. Optionally create DB pool and repositories
    """
    # 1. Slack client
    slack_client: SlackClient | None = None
    if settings.SLACK_BOT_TOKEN:
        slack_client = SlackClient(token=settings.SLACK_BOT_TOKEN)
        logger.info("bootstrap.slack_client_created")

    # 3b. Configure Slack user map
    if settings.SLACK_USER_MAP:
        import json

        from neura.slack.thread_store import configure_user_map

        try:
            user_map = json.loads(settings.SLACK_USER_MAP)
            configure_user_map(user_map)
            logger.info("bootstrap.slack_user_map_configured", count=len(user_map))
        except json.JSONDecodeError:
            logger.error("bootstrap.slack_user_map_invalid", raw=settings.SLACK_USER_MAP[:100])

    # 4. GitHub client
    # Under the GitHub App architecture (NEURA-485), every API call must be made
    # against a specific installation token. There is no app-wide token, so we
    # do not construct a singleton here. Webhook fanout / per-request callers
    # build a client via `GitHubClient.from_installation(installation_id)` once
    # the relevant installation has been resolved.
    github_client: Any | None = None

    # 5. PR tracker
    pr_tracker = PRTracker(slack_client=slack_client)

    # 6. Flow registry
    flow_registry = FlowRegistry()
    # Internal Slack command-control surface. Gated at match time by
    # NEURA_SLACK_CONTROL_ENABLED and intentionally registered before the
    # free-form Slack chat flows so explicit commands can intercept cleanly.
    flow_registry.register(SlackControlFlow(settings=settings))
    flow_registry.register(SlackMentionFlow())
    flow_registry.register(SlackThreadReplyFlow())
    flow_registry.register(
        MergeCleanupFlow(
            github_client=github_client,
            slack_client=slack_client,
        ),
    )
    # Background coding harness dispatch (project 015 / NEURA-636, P1).
    # Gated at match time by ``settings.CODING_HARNESS_ENABLED`` (default OFF),
    # so registering it unconditionally is safe — a bare deploy never matches.
    flow_registry.register(CodingSessionFlow(settings=settings))
    logger.info(
        "bootstrap.flows_registered",
        count=len(flow_registry.list_flows()),
    )

    # 7. Event router
    event_router = EventRouter(registry=flow_registry)

    # 8. Queue manager
    from neura.queue.manager import QueueManager

    queue_manager = QueueManager()

    # 9b. MCP source tools for the persisted chat harness.
    mcp_manager, mcp_configs, memory_query_service = build_mcp_runtime(settings)
    memory_runtime_status = _build_memory_runtime_status(
        settings=settings,
        memory_query_service=memory_query_service,
        mcp_manager=mcp_manager,
    )

    # 10. Validate browser test encryption key at startup
    if settings.BROWSER_TEST_ENCRYPTION_KEY:
        from neura.browser.crypto import validate_encryption_key

        if not validate_encryption_key(settings.BROWSER_TEST_ENCRYPTION_KEY):
            raise ValueError(
                "BROWSER_TEST_ENCRYPTION_KEY is configured but invalid. "
                "Generate a valid Fernet key with: python -c "
                "'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )
        logger.info("bootstrap.browser_test_encryption_key_valid")

    # 10b. Validate Codex token encryption key at startup
    if settings.CODEX_TOKEN_ENCRYPTION_KEY:
        from neura.codex.crypto import validate_encryption_key as validate_codex_key

        if not validate_codex_key(settings.CODEX_TOKEN_ENCRYPTION_KEY):
            raise ValueError(
                "CODEX_TOKEN_ENCRYPTION_KEY is configured but invalid. "
                "Generate a valid Fernet key with: python -c "
                "'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )
        logger.info("bootstrap.codex_encryption_key_valid")

    # 10c. Validate Neura memory credential encryption key at startup
    if settings.NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY:
        from neura.intelligence.memory_credentials import (
            validate_encryption_key as validate_memory_credential_key,
        )

        if not validate_memory_credential_key(settings.NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY):
            raise ValueError(
                "NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY is configured but invalid. "
                "Generate a valid Fernet key with: python -c "
                "'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )
        logger.info("bootstrap.memory_credential_encryption_key_valid")

    # 11. Browser test DB repositories (when Postgres is configured)
    browser_test_repo = None
    browser_test_run_repo = None
    browser_test_credential_repo = None
    user_repo = None
    db_pool = None
    linear_issue_repo = None
    linear_workflow_state_repo = None
    linear_team_repo = None
    project_repo = None
    task_repo = None
    project_integration_repo = None
    project_member_repo = None
    conversation_repo = None
    artifact_repo = None
    file_repo = None
    document_repo = None
    llm_usage_repo = None
    ingest_event_repo = None
    meeting_preferences_repo = None
    github_app_config_repo = None
    github_app_installations_repo = None
    user_github_installations_repo = None
    automation_repo = None
    automation_run_repo = None
    code_session_repo = None
    telemetry_device_repo = None
    telemetry_event_repo = None
    telemetry_session_repo = None
    telemetry_agg_repo = None
    telemetry_parallelism_repo = None
    todo_repo = None
    slack_control_event_repo = None
    user_codex_auth_repo = None
    memory_mcp_credentials_repo = None
    user_identity_link_repo = None
    github_pr_repo = None
    github_pr_comment_repo = None
    github_issue_repo = None
    github_issue_comment_repo = None
    database_view_repo = None
    s3_storage = None

    # Boot the Postgres DB pool when connection settings are configured.
    _db_configured = _is_database_configured(settings)
    if _db_configured:
        try:
            from neura.db.connection import DatabasePool
            from neura.db.repositories.artifact_repo import ArtifactRepository
            from neura.db.repositories.browser_test_credentials import (
                BrowserTestCredentialRepository,
            )
            from neura.db.repositories.browser_test_runs import BrowserTestRunRepository
            from neura.db.repositories.browser_tests import BrowserTestRepository
            from neura.db.repositories.conversation_repo import ConversationRepository
            from neura.db.repositories.database_views import DatabaseViewRepository
            from neura.db.repositories.file_repo import FileRepository
            from neura.db.repositories.github_app_config_repo import (
                GitHubAppConfigRepo,
            )
            from neura.db.repositories.github_app_installations_repo import (
                GitHubAppInstallationsRepo,
            )
            from neura.db.repositories.linear_issue_repo import LinearIssueRepository
            from neura.db.repositories.linear_team_repo import LinearTeamRepository
            from neura.db.repositories.linear_workflow_state_repo import (
                LinearWorkflowStateRepository,
            )
            from neura.db.repositories.llm_usage_repo import LLMUsageRepository
            from neura.db.repositories.project_integration_repo import (
                ProjectIntegrationRepository,
            )
            from neura.db.repositories.project_member_repo import ProjectMemberRepository
            from neura.db.repositories.project_repo import ProjectRepository
            from neura.db.repositories.tasks import TaskRepository
            from neura.db.repositories.user_github_installations_repo import (
                UserGithubInstallationsRepo,
            )
            from neura.db.repositories.user_repo import UserRepository
            from neura.ingest.repository import IngestEventRepository
            from neura.meetings import MeetingPreferenceRepository

            db_pool = DatabasePool(
                host=settings.POSTGRES_HOST,
                port=settings.POSTGRES_PORT,
                user=settings.POSTGRES_USER,
                password=settings.POSTGRES_PASSWORD,
                db=settings.POSTGRES_DATABASE,
                dialect="postgres",
                ssl=settings.postgres_ssl_mode,
                # Ride out the Railway preview boot race (per-PR Postgres DNS
                # not up yet → socket.gaierror); bounded so real outages fail.
                connect_max_attempts=settings.DB_CONNECT_MAX_ATTEMPTS,
                connect_retry_delay=settings.DB_CONNECT_RETRY_DELAY_SECONDS,
            )
            browser_test_repo = BrowserTestRepository(db_pool)
            browser_test_run_repo = BrowserTestRunRepository(db_pool)
            browser_test_credential_repo = BrowserTestCredentialRepository(db_pool)
            user_repo = UserRepository(db_pool)

            # Linear integration repos
            linear_issue_repo = LinearIssueRepository(db_pool)
            linear_workflow_state_repo = LinearWorkflowStateRepository(db_pool)
            linear_team_repo = LinearTeamRepository(db_pool)
            project_repo = ProjectRepository(db_pool)
            task_repo = TaskRepository(db_pool)
            project_integration_repo = ProjectIntegrationRepository(db_pool)
            project_member_repo = ProjectMemberRepository(db_pool)
            conversation_repo = ConversationRepository(db_pool)
            artifact_repo = ArtifactRepository(db_pool)
            file_repo = FileRepository(db_pool)
            from neura.db.repositories.document_repo import DocumentRepository

            document_repo = DocumentRepository(db_pool)
            llm_usage_repo = LLMUsageRepository(db_pool)
            ingest_event_repo = IngestEventRepository(db_pool)
            meeting_preferences_repo = MeetingPreferenceRepository(db_pool)

            # GitHub App repos (NEURA-485)
            github_app_config_repo = GitHubAppConfigRepo(db_pool)
            github_app_installations_repo = GitHubAppInstallationsRepo(db_pool)
            user_github_installations_repo = UserGithubInstallationsRepo(db_pool)

            # Automations primitive (project 014) — repos wired
            # unconditionally so the route layer can present a 503 when
            # automations are disabled instead of crashing on missing ctx.
            from neura.db.repositories.automation_repo import AutomationRepository
            from neura.db.repositories.automation_run_repo import AutomationRunRepository

            automation_repo = AutomationRepository(db_pool)
            automation_run_repo = AutomationRunRepository(db_pool)

            # Background coding harness (project 015 / NEURA-636, P1) —
            # wired unconditionally so the Linear dispatch path can reach
            # it; the CodingSessionFlow gate (CODING_HARNESS_ENABLED)
            # decides whether anything is ever created.
            from neura.db.repositories.code_session_repo import CodeSessionRepository

            code_session_repo = CodeSessionRepository(db_pool)

            # Per-user Codex credential store (project 015 / NEURA-639, P2).
            # Backs `neura codex connect` + actor→token resolution on the
            # coding-session dispatch path.
            from neura.db.repositories.user_codex_auth_repo import (
                UserCodexAuthRepository,
            )

            user_codex_auth_repo = UserCodexAuthRepository(db_pool)

            # Encrypted internal memory MCP credential store. Runtime MCP
            # config injection remains a separate startup-order slice.
            from neura.db.repositories.memory_mcp_credentials_repo import (
                MemoryMCPCredentialsRepository,
            )

            memory_mcp_credentials_repo = MemoryMCPCredentialsRepository(db_pool)

            # Laptop-telemetry ingestion (NEURA-644 ingestion, NEURA-646 cutover).
            # The telemetry tables live in a separate Timescale instance
            # so we wire these repos against a dedicated pool, not the
            # main ``db_pool``. When ``TELEMETRY_DATABASE_URL`` is unset,
            # ``build_telemetry_pool`` returns ``None`` and the repo
            # handles stay ``None`` — the routes 503 cleanly via the
            # existing ``_*_repo`` getters in
            # :mod:`neura.server.api_telemetry`.
            from neura.db.repositories.telemetry_repo import (
                TelemetryDeviceRepository,
                TelemetryEventRepository,
                TelemetrySessionRepository,
            )
            from neura.db.telemetry_pool import build_telemetry_pool

            telemetry_db_pool = build_telemetry_pool()
            if telemetry_db_pool is not None:
                from neura.db.repositories.telemetry_agg_repo import (
                    TelemetryAggregateRepository,
                )
                from neura.db.repositories.telemetry_parallelism_repo import (
                    TelemetryParallelismRepository,
                )

                telemetry_device_repo = TelemetryDeviceRepository(telemetry_db_pool)
                telemetry_session_repo = TelemetrySessionRepository(telemetry_db_pool)
                telemetry_event_repo = TelemetryEventRepository(telemetry_db_pool)
                telemetry_agg_repo = TelemetryAggregateRepository(telemetry_db_pool)
                telemetry_parallelism_repo = TelemetryParallelismRepository(telemetry_db_pool)
                logger.info("bootstrap.telemetry_repos_wired")
            else:
                logger.info(
                    "bootstrap.telemetry_repos_skipped",
                    reason="TELEMETRY_DATABASE_URL unset",
                )

            # User identity links (project 014, Phase 4a — NEURA-615).
            # Backs the Notion identity link flow used by the Phase 4b
            # fan-out resolver.
            from neura.db.repositories.user_identity_link_repo import (
                UserIdentityLinkRepository,
            )

            user_identity_link_repo = UserIdentityLinkRepository(db_pool)

            # To-do layer (project 016) — backs the Slack @mention capture
            # branch (suggested to-dos) and the future daily-brief automation.
            from neura.db.repositories.todo_repo import TodoRepository

            todo_repo = TodoRepository(db_pool)

            # Metadata-only audit trail for explicit Neura Slack control commands.
            from neura.db.repositories.slack_control_event_repo import (
                SlackControlEventRepository,
            )

            slack_control_event_repo = SlackControlEventRepository(db_pool)

            # GitHub PR cache (github-repo-view)
            from neura.db.repositories.github_pr_comment_repo import (
                GitHubPRCommentRepository,
            )
            from neura.db.repositories.github_pr_repo import GitHubPRRepository

            github_pr_repo = GitHubPRRepository(db_pool)
            github_pr_comment_repo = GitHubPRCommentRepository(db_pool)

            # GitHub Issues cache (Linear replacement Phase A)
            from neura.db.repositories.github_issue_comment_repo import (
                GitHubIssueCommentRepository,
            )
            from neura.db.repositories.github_issue_repo import GitHubIssueRepository

            github_issue_repo = GitHubIssueRepository(db_pool)
            github_issue_comment_repo = GitHubIssueCommentRepository(db_pool)

            # Neura database views (project 019) — saved-view persistence,
            # personal overrides, project link materialization, and annotation
            # sidecars over telemetry/harness execution records.
            database_view_repo = DatabaseViewRepository(db_pool)
            logger.info("bootstrap.repos_created")
        except Exception:
            logger.warning("bootstrap.repos_failed", exc_info=True)

    # S3 / MinIO blob storage (optional)
    if settings.s3_enabled:
        from neura.storage.s3 import S3Storage

        s3_storage = S3Storage(
            endpoint_url=settings.S3_ENDPOINT_URL,
            access_key=settings.S3_ACCESS_KEY,
            secret_key=settings.S3_SECRET_KEY,
            bucket=settings.S3_BUCKET,
            region=settings.S3_REGION,
            public_base_url=settings.s3_public_base,
            force_path_style=settings.S3_FORCE_PATH_STYLE,
            supports_object_acl=settings.S3_SUPPORTS_OBJECT_ACL,
        )
        logger.info("bootstrap.s3_storage_created", bucket=settings.S3_BUCKET)

    # Wire DB-backed GitHub App credentials so manifest-stored app_id/private_key
    # take precedence over env-var fallback in app_auth.load_app_credentials.
    if github_app_config_repo is not None:
        from neura.github.app_auth import set_config_repo_getter

        _resolved_app_config_repo = github_app_config_repo
        set_config_repo_getter(lambda: _resolved_app_config_repo)

    # Wire DB-backed installations repo so webhook flows can resolve a
    # GitHubClient lazily from the event's repo owner login.
    if github_app_installations_repo is not None:
        from neura.github.app_auth import set_installations_repo_getter

        _resolved_installations_repo = github_app_installations_repo
        set_installations_repo_getter(lambda: _resolved_installations_repo)

    meeting_intelligence_service = MeetingIntelligenceService(
        slack_client=slack_client,
        db_pool=db_pool,
        meeting_preferences_repository=meeting_preferences_repo,
        default_linear_team_id=settings.LINEAR_TEAM_ID,
    )

    logger.info("bootstrap.complete")
    return AppContext(
        flow_registry=flow_registry,
        event_router=event_router,
        slack_client=slack_client,
        pr_tracker=pr_tracker,
        github_client=github_client,
        mcp_manager=mcp_manager,
        mcp_configs=mcp_configs,
        memory_query_service=memory_query_service,
        queue_manager=queue_manager,
        db_pool=db_pool,
        browser_test_repo=browser_test_repo,
        browser_test_run_repo=browser_test_run_repo,
        browser_test_credential_repo=browser_test_credential_repo,
        user_repo=user_repo,
        linear_issue_repo=linear_issue_repo,
        linear_workflow_state_repo=linear_workflow_state_repo,
        linear_team_repo=linear_team_repo,
        project_repo=project_repo,
        task_repo=task_repo,
        project_integration_repo=project_integration_repo,
        project_member_repo=project_member_repo,
        conversation_repo=conversation_repo,
        artifact_repo=artifact_repo,
        file_repo=file_repo,
        document_repo=document_repo,
        llm_usage_repo=llm_usage_repo,
        ingest_event_repo=ingest_event_repo,
        graph_grounding_service=DeterministicGraphGroundingService(),
        meeting_intelligence_service=meeting_intelligence_service,
        memory_runtime_status=memory_runtime_status,
        meeting_preferences_repo=meeting_preferences_repo,
        meeting_proxy_service=meeting_intelligence_service,
        cron_orchestration_service=meeting_intelligence_service,
        e2e_seed_service=meeting_intelligence_service,
        github_app_config_repo=github_app_config_repo,
        github_app_installations_repo=github_app_installations_repo,
        user_github_installations_repo=user_github_installations_repo,
        automation_repo=automation_repo,
        automation_run_repo=automation_run_repo,
        code_session_repo=code_session_repo,
        telemetry_device_repo=telemetry_device_repo,
        telemetry_event_repo=telemetry_event_repo,
        telemetry_session_repo=telemetry_session_repo,
        telemetry_agg_repo=telemetry_agg_repo,
        telemetry_parallelism_repo=telemetry_parallelism_repo,
        todo_repo=todo_repo,
        slack_control_event_repo=slack_control_event_repo,
        user_codex_auth_repo=user_codex_auth_repo,
        memory_mcp_credentials_repo=memory_mcp_credentials_repo,
        user_identity_link_repo=user_identity_link_repo,
        github_pr_repo=github_pr_repo,
        github_pr_comment_repo=github_pr_comment_repo,
        github_issue_repo=github_issue_repo,
        github_issue_comment_repo=github_issue_comment_repo,
        database_view_repo=database_view_repo,
        s3_storage=s3_storage,
    )


def _is_database_configured(settings: Settings) -> bool:
    """Return whether settings carry enough DB config to attempt pool wiring."""
    default_local = settings.POSTGRES_HOST in ("localhost", "127.0.0.1", "::1")
    return bool(
        settings.DATABASE_URL
        or settings.POSTGRES_PASSWORD
        or (settings.POSTGRES_HOST and settings.POSTGRES_DATABASE and not default_local)
        or settings.POSTGRES_DATABASE != "neura"
    )


def build_mcp_runtime(settings: Settings) -> tuple[Any | None, list[Any], Any | None]:
    """Build MCP manager/configs and the optional memory query service."""

    mcp_manager = None
    mcp_configs: list[Any] = []
    if _MCP_SERVERS_DIR.is_dir():
        from neura.mcp.client_manager import MCPClientManager
        from neura.mcp.server_config import load_mcp_configs

        allowed_mcp_server_names = _allowed_mcp_server_names(settings)
        mcp_configs = [
            config
            for config in load_mcp_configs(_MCP_SERVERS_DIR)
            if config.name in allowed_mcp_server_names and _mcp_config_has_required_auth(config)
        ]
        if mcp_configs:
            mcp_manager = MCPClientManager()
            logger.info("bootstrap.mcp_configs_loaded", count=len(mcp_configs))

    memory_query_service = _build_memory_query_service(
        settings=settings,
        mcp_manager=mcp_manager,
    )
    return mcp_manager, mcp_configs, memory_query_service


def _build_memory_runtime_status(
    *,
    settings: Settings,
    memory_query_service: Any | None,
    mcp_manager: Any | None,
) -> Any:
    """Build provider-neutral memory readiness metadata for initial bootstrap."""

    from neura.intelligence.memory_runtime import memory_runtime_status

    if not settings.NEURA_MEMORY_QUERY_ENABLED:
        return memory_runtime_status("disabled")
    if memory_query_service is not None:
        return memory_runtime_status("runtime_ready")
    if mcp_manager is not None:
        return memory_runtime_status("runtime_available")
    return memory_runtime_status("not_configured")


def _mcp_config_has_required_auth(config: Any) -> bool:
    """Skip chat MCP configs whose auth placeholders resolved empty."""
    values = [*config.resolve_env().values(), *config.resolve_headers().values()]
    oauth = config.resolve_oauth_client_credentials()
    if oauth is not None:
        values.extend(
            [
                oauth.get("token_url", ""),
                oauth.get("client_id", ""),
                oauth.get("client_secret", ""),
            ]
        )
    for value in values:
        stripped = value.strip()
        if stripped in {"", "Bearer"} or stripped.endswith("Bearer"):
            return False
    return True


def _allowed_mcp_server_names(settings: Settings) -> set[str]:
    """Return MCP servers that may be loaded for chat and memory surfaces."""

    allowed = set(_CHAT_MCP_SERVER_NAMES)
    if settings.NEURA_MEMORY_QUERY_ENABLED and settings.NEURA_MEMORY_MCP_TOOL_NAME.strip():
        memory_server_name = settings.NEURA_MEMORY_MCP_SERVER_NAME.strip()
        if memory_server_name:
            allowed.add(memory_server_name)
    return allowed


def _build_memory_query_service(*, settings: Settings, mcp_manager: Any | None) -> Any | None:
    """Wire the optional MCP-backed Neura memory provider."""

    if not settings.NEURA_MEMORY_QUERY_ENABLED:
        return None
    server_name = settings.NEURA_MEMORY_MCP_SERVER_NAME.strip()
    tool_name = settings.NEURA_MEMORY_MCP_TOOL_NAME.strip()
    if not (mcp_manager and server_name and tool_name):
        return None

    from neura.intelligence.memory_query import MCPMemoryQueryProvider, MemoryQueryService

    return MemoryQueryService(
        MCPMemoryQueryProvider(
            mcp_manager=mcp_manager,
            server_name=server_name,
            tool_name=tool_name,
        )
    )
