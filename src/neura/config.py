"""Configuration system using pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from neura.db._dialects import detect_dialect_from_scheme as _detect_dialect_from_scheme
from neura.llm.models import BACKGROUND_MODEL

# asyncpg accepts exactly these string aliases for the ``ssl`` kwarg.
_VALID_SSL_MODES: frozenset[str] = frozenset(
    {"require", "prefer", "allow", "disable", "verify-ca", "verify-full"}
)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # GitHub
    GITHUB_WEBHOOK_SECRET: str
    GITHUB_APP_ID: str = ""
    GITHUB_APP_PRIVATE_KEY: str = ""
    GITHUB_APP_CLIENT_ID: str = ""
    # GitHub App client secret, env fallback for the user access token flow
    # (``/api/github-user``) when the App was not registered through the manifest
    # flow (which stores it encrypted in ``github_app_config``).
    GITHUB_APP_CLIENT_SECRET: str = ""
    GITHUB_APP_WEBHOOK_SECRET: str = ""
    # User-to-server identity OAuth (read:user + user:email). Not the App JWT.
    GITHUB_OAUTH_CLIENT_ID: str = ""
    GITHUB_OAUTH_CLIENT_SECRET: str = ""

    # Slack
    SLACK_BOT_TOKEN: str = ""
    SLACK_SIGNING_SECRET: str = ""
    SLACK_APP_TOKEN: str = ""
    SLACK_USER_MAP: str = ""  # JSON: Slack IDs to emails or [canonical, ...aliases]
    NEURA_INTELLIGENCE_ENABLED: bool = False
    # Project 036. Mesh routes stay hidden until a later slice turns this on.
    AGENT_MESH_ENABLED: bool = False
    NEURA_SLACK_CONTROL_ENABLED: bool = False
    NEURA_SLACK_AUTOMATION_CONTROL_ENABLED: bool = False
    NEURA_SLACK_SOURCE_REFRESH_ENABLED: bool = False
    NEURA_SLACK_REVIEW_CONTROL_ENABLED: bool = False
    NEURA_SCHEDULE_RECONCILIATION_ENABLED: bool = False
    NEURA_SCHEDULE_ADOPTION_ENABLED: bool = False
    NEURA_SCHEDULE_HANDOFF_ENABLED: bool = False
    GITNEXUS_NIGHTLY_ENABLED: bool = False
    GITNEXUS_INDEX_ROOT: str = "/var/lib/neura/gitnexus"
    NEURA_MEMORY_QUERY_ENABLED: bool = True
    NEURA_MEMORY_CREDENTIALS_ENABLED: bool = False
    NEURA_MEMORY_CREDENTIAL_ENCRYPTION_KEY: str = ""
    NEURA_MEMORY_MCP_SERVER_NAME: str = "neura-memory"
    NEURA_MEMORY_MCP_TOOL_NAME: str = ""
    NEURA_MEMORY_MCP_URL: str = ""
    NEURA_MEMORY_MCP_TOKEN_URL: str = ""
    NEURA_MEMORY_MCP_CLIENT_ID: str = ""
    NEURA_MEMORY_MCP_CLIENT_SECRET: str = ""
    NEURA_MEMORY_MCP_SCOPE: str = "read"
    COMPANY_AGENT_BASE_URL: str = "https://brain.neura.abhirupghosh.com"
    COMPANY_AGENT_API_KEY: str = ""
    COMPANY_AGENT_TIMEOUT_S: int = 90
    COMPANY_AGENT_MODEL: str = ""
    COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH: str = ""
    NEURA_SLACK_CONTROL_ALLOWED_EMAIL_DOMAINS: str = "abhirupghosh.com"
    NEURA_MANAGED_AUTOMATIONS_MANIFEST_PATH: str = ""
    NEURA_MANAGED_AUTOMATION_OUTPUTS_ENABLED: bool = False
    NEURA_MANAGED_AUTOMATION_OUTPUTS_PATH: str = ""

    # API Keys
    ANTHROPIC_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    NOTION_TOKEN: str = ""
    NOTION_TOKEN_ENCRYPTION_KEY: str = ""
    PARALLEL_API_KEY: str = ""  # Parallel.ai web search (real-time internet search tool)

    # Database URL (composite — alternative to individual POSTGRES_* fields).
    # Postgres is the only supported app database.
    DATABASE_URL: str = ""
    DATABASE_DIALECT: str = ""  # explicit override: "" (auto) or "postgres"

    # Postgres
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "neura"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DATABASE: str = "neura"
    # asyncpg ssl mode: "" (auto: require for non-localhost), "require",
    # "prefer", "allow", "disable", "verify-ca", "verify-full". Railway and
    # most managed Postgres providers reject unencrypted connections.
    POSTGRES_SSL: str = ""

    @model_validator(mode="before")
    @classmethod
    def _parse_database_url(cls, values: dict) -> dict:
        explicit_dialect = str(values.get("DATABASE_DIALECT") or "").strip().lower()
        if explicit_dialect and explicit_dialect != "postgres":
            raise ValueError("DATABASE_DIALECT must be empty or 'postgres'")

        url = values.get("DATABASE_URL") or ""
        if not url:
            return values
        parsed = urlparse(url)
        dialect = _detect_dialect_from_scheme(parsed.scheme)
        if dialect != "postgres":
            raise ValueError("DATABASE_URL must use a Postgres URL scheme")
        values["POSTGRES_HOST"] = parsed.hostname or "localhost"
        values["POSTGRES_PORT"] = parsed.port or 5432
        values["POSTGRES_USER"] = parsed.username or "neura"
        values["POSTGRES_PASSWORD"] = parsed.password or ""
        values["POSTGRES_DATABASE"] = (parsed.path or "/neura").lstrip("/") or "neura"
        return values

    @property
    def database_dialect(self) -> str:
        """Return the active database dialect."""
        return "postgres"

    @property
    def database_url_postgres_async(self) -> str:
        """SQLAlchemy async URL for Postgres (used by asyncpg via SQLAlchemy or Alembic)."""
        user = quote(self.POSTGRES_USER, safe="")
        password = quote(self.POSTGRES_PASSWORD, safe="")
        database = quote(self.POSTGRES_DATABASE, safe="")
        return (
            f"postgresql+asyncpg://{user}:{password}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{database}"
        )

    @property
    def database_url_sqlalchemy(self) -> str:
        """SQLAlchemy async Postgres URL for Alembic/runtime helpers."""
        return self.database_url_postgres_async

    @property
    def postgres_ssl_mode(self) -> str | None:
        """Resolve the asyncpg ``ssl`` argument for the active Postgres host.

        Resolution order:
        1. Explicit ``POSTGRES_SSL`` env (validated, then returned as-is).
        2. ``?ssl=`` or ``?sslmode=`` query string on ``DATABASE_URL``.
        3. Auto: ``"require"`` when ``POSTGRES_HOST`` is anything other than
           localhost; ``None`` (no SSL) for local development.

        asyncpg accepts: ``"require"``, ``"prefer"``, ``"allow"``,
        ``"disable"``, ``"verify-ca"``, ``"verify-full"``.

        Railway and most managed Postgres providers reject unencrypted
        connections, so the auto path defaults to ``"require"`` whenever the
        host looks remote.
        """
        if self.POSTGRES_SSL:
            if self.POSTGRES_SSL not in _VALID_SSL_MODES:
                raise ValueError(
                    f"POSTGRES_SSL must be one of {sorted(_VALID_SSL_MODES)}, "
                    f"got {self.POSTGRES_SSL!r}"
                )
            return self.POSTGRES_SSL
        url = self.DATABASE_URL
        if url:
            from urllib.parse import parse_qs

            parsed = urlparse(url)
            query = parse_qs(parsed.query)
            if "ssl" in query and query["ssl"]:
                return query["ssl"][0]
            if "sslmode" in query and query["sslmode"]:
                return query["sslmode"][0]
        if self.POSTGRES_HOST not in ("localhost", "127.0.0.1", "::1"):
            return "require"
        return None

    # Vercel AI Gateway: every Neura LLM call (chat, Slack, titles, to-do capture, sales
    # extraction via neura.llm.gateway) and the project 033 evaluation models (typesafe-ai/jev).
    AI_GATEWAY_API_KEY: str = ""
    JEV_MODEL: str = "typesafe-ai/jev"
    JEV_ENABLED: bool = False
    # Run-level jev budget for the hourly prompt-quality job (its arq timeout is 1800 s). Work over
    # budget is deferred to the jev retry queue, never dropped; answers are written as they arrive.
    JEV_RUN_MAX_CALLS: int = 2000
    JEV_RUN_MAX_SECONDS: int = 1200
    # Real-time prompt coach (project 033). "log_only" never returns nudge text to the hook;
    # "nudge" would return ``additional_context`` built from missing spec criteria.
    COACH_MODE: Literal["log_only", "nudge"] = "log_only"
    COACH_BUDGET_MS: int = 800  # whole request, jev + log write
    COACH_JEV_TIMEOUT_MS: int = 600
    # Session-family digests (telemetry migration 025): one LLM-written page per human session
    # family, via the same gateway key with zero data retention. Spends money, so OFF by default;
    # the hourly job also needs TELEMETRY_ROLLUPS_ENABLED. The daily cap counts input + output
    # tokens across the job and the backfill (UTC day); work over it waits for the next day.
    TELEMETRY_DIGESTS_ENABLED: bool = False
    TELEMETRY_DIGEST_MODEL: str = "openai/gpt-6-luna"
    TELEMETRY_DIGEST_IDLE_MINUTES: int = Field(default=120, ge=1)
    TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET: int = Field(default=4_000_000, ge=0)
    # jev repository attribution (telemetry migration 028): one typesafe-ai/jev call per human
    # session family names its primary repo and the others it touched, written below every
    # deterministic source. Spends money (input tokens only, $0.042 / 1M), so OFF by default;
    # the hourly job also needs TELEMETRY_ROLLUPS_ENABLED and AI_GATEWAY_API_KEY (JEV_MODEL is
    # the model). The daily cap counts jev input tokens across the job and the backfill (UTC day).
    TELEMETRY_REPO_INFERENCE_ENABLED: bool = False
    TELEMETRY_REPO_INFERENCE_IDLE_MINUTES: int = Field(default=120, ge=1)
    TELEMETRY_REPO_INFERENCE_MAX_FAMILIES: int = Field(default=200, ge=1)
    TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET: int = Field(default=2_000_000, ge=0)
    # GET /api/telemetry/export/digests (the knowledge-base collector's feed) authenticates a
    # dedicated service bearer, never a person's token: this holds the SHA-256 hex digest of it
    # (comma-separated to accept the next one during a rotation). Empty = the export is off (503).
    TELEMETRY_EXPORT_TOKEN_HASH: str = ""

    # Chat (models are gateway ids from neura.llm.models)
    chat_max_tool_calls: int = Field(default=25)
    chat_title_model: str = Field(default=BACKGROUND_MODEL)

    # GTM sales vertical (per-field enrichment Neuron).
    # SALES_ENRICH_ENABLED is the master switch for live mode: with it off (or
    # any key absent) the discovery backend + field extractor fall back to stub
    # mode, so the vertical imports and runs without provisioned credentials.
    # Extraction runs on SALES_EXTRACT_MODEL through the Vercel AI Gateway.
    # The research backend is a Neura-provided websets-style web-research
    # capability; the hiring-signals source is optional and user-toggled.
    SALES_ENRICH_ENABLED: bool = False
    NEURA_RESEARCH_API_KEY: str = ""  # research backend (websets capability)
    NEURA_RESEARCH_BASE_URL: str = "https://api.research.abhirupghosh.com"
    SALES_EXTRACT_MODEL: str = BACKGROUND_MODEL  # gateway model id for field extraction
    SALES_HIRING_SIGNALS_ENABLED: bool = False  # optional hiring-intent signal source
    HIRING_SIGNALS_API_KEY: str = ""
    HIRING_SIGNALS_BASE_URL: str = ""

    # To-do capture (project 016). The Slack @mention capture branch is a
    # *Slack event flow*, gated OFF by default: with TODO_CAPTURE_ENABLED unset
    # a mention only answers (no extraction, no DB writes). TODO_CAPTURE_TRIGGER
    # is the keyword that must appear in the mention text for capture to fire —
    # so an ordinary @Neura question never spawns suggested to-dos.
    TODO_CAPTURE_ENABLED: bool = False
    TODO_CAPTURE_TRIGGER: str = "capture"
    TODO_CAPTURE_MODEL: str = BACKGROUND_MODEL

    # Slack OAuth (identity popup — openid/email/profile, token discarded)
    SLACK_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting Slack OAuth tokens
    SLACK_OAUTH_REDIRECT_URI: str = ""  # OAuth callback URL
    SLACK_OAUTH_CLIENT_ID: str = ""
    SLACK_OAUTH_CLIENT_SECRET: str = ""
    IDENTITY_EMAIL_DOMAIN: str = "abhirupghosh.com"
    # Public API origin used as the Slack/GitHub OAuth redirect_uri.
    # Must match the URLs registered on those apps. Do not derive this
    # from X-Forwarded-Host (the dashboard proxy would make it
    # neura.abhirupghosh.com and break the handshake).
    IDENTITY_OAUTH_PUBLIC_BASE: str = "https://api.neura.abhirupghosh.com"

    # GitHub App secrets encryption (Fernet, used for client_secret/private_key/webhook_secret
    # and for per-user GitHub App user access tokens in ``user_github_tokens``)
    GITHUB_TOKEN_ENCRYPTION_KEY: str = ""

    # Sentry
    SENTRY_DSN: str = ""
    SENTRY_ORG: str = ""
    SENTRY_AUTH_TOKEN: str = ""

    # Langfuse
    LANGFUSE_ENABLED: bool = True
    LANGFUSE_PUBLIC_KEY: str = ""
    LANGFUSE_SECRET_KEY: str = ""
    LANGFUSE_HOST: str = ""
    LANGFUSE_BASE_URL: str = ""
    LANGFUSE_TRACING_ENVIRONMENT: str = "development"
    LANGFUSE_RELEASE: str = ""
    LANGFUSE_SAMPLE_RATE: float = 1.0
    LANGFUSE_TIMEOUT_SECONDS: int = 10

    @property
    def langfuse_base_url(self) -> str:
        """Return the configured Langfuse host/base URL."""
        return self.LANGFUSE_BASE_URL or self.LANGFUSE_HOST

    @property
    def langfuse_configured(self) -> bool:
        """Return whether Langfuse tracing can be initialized."""
        return bool(
            self.LANGFUSE_ENABLED
            and self.LANGFUSE_PUBLIC_KEY
            and self.LANGFUSE_SECRET_KEY
            and self.langfuse_base_url
        )

    # Greptile
    GREPTILE_API_KEY: str = ""

    # Figma
    FIGMA_ACCESS_TOKEN: str = ""
    FIGMA_TEAM_ID: str = ""
    FIGMA_PROJECT_IDS: str = ""
    FIGMA_FILE_KEYS: str = ""

    # Microsoft Graph
    MICROSOFT_GRAPH_WEBHOOK_CLIENT_STATE: str = ""

    # Automations primitive (project 014)
    # AUTOMATIONS_ENABLED gates tick dispatch, worker job execution, and
    # intelligence/slack control paths. Default off so the bits ship
    # dormant. Management ``/api/automations`` is product-unmounted
    # (deployment-plane PR3); the package stays for hard deps
    # (todo_daily_brief, source_refresh, schedule_adoption).
    # AUTOMATIONS_TICK_SECRET is the HMAC shared secret between Railway
    # cron and the /automations/tick endpoint. Empty disables the endpoint
    # (returns 503) — every tick must carry a valid signature.
    AUTOMATIONS_ENABLED: bool = False
    AUTOMATIONS_TICK_SECRET: str = ""

    # Website inquiries (project 030)
    # WEBSITE_INQUIRIES_ENABLED gates POST /webhook/website-inquiry. Default
    # off so the endpoint ships dormant; it is checked BEFORE signature
    # verification (same order as the automations tick) so a disabled
    # deployment never does crypto work on unauthenticated input.
    # WEBSITE_INQUIRY_INGEST_SECRET is the HMAC shared secret with the
    # neura-website repo. Empty ⇒ the endpoint 503s — never fail open,
    # because a 2xx from this route is the website's durability signal.
    # POSTHOG_* back the deferred interaction-set pull. An empty
    # POSTHOG_PERSONAL_API_KEY makes the snapshot job a quiet no-op.
    WEBSITE_INQUIRIES_ENABLED: bool = False
    WEBSITE_INQUIRY_INGEST_SECRET: str = ""
    POSTHOG_PERSONAL_API_KEY: str = ""
    POSTHOG_PROJECT_ID: str = "12345"
    POSTHOG_API_HOST: str = "https://us.posthog.com"

    # Phase 1 ingest polling
    PHASE1_POLLING_ENABLED: bool = True
    RAILWAY_API_TOKEN: str = ""
    RAILWAY_PROJECT_ID: str = ""
    RAILWAY_ENVIRONMENT_ID: str = ""
    RAILWAY_SERVICE_IDS: str = ""

    # Serve /docs, /redoc and /openapi.json on the main API. Off by default so
    # deployed environments never publish the route schema (admin, purge,
    # telemetry routes included); local agent slots opt in via agent-env.sh.
    NEURA_API_DOCS_ENABLED: bool = False

    # NEURA-562: Skip the FastAPI lifespan handlers that connect to Postgres
    # (the main ``db_pool`` plus agent-workbench / orchestrator pools).
    # Used by Railway PR-preview envs, which are duplicated from production
    # but do NOT spin up their own Postgres service. With this flag set, the
    # app boots, ``/health`` answers 200, and any route that hits the DB
    # returns ``external/db_not_configured`` (or the per-pool equivalent)
    # instead of crashing the lifespan with ``socket.gaierror`` on
    # ``postgres.railway.internal``. Default is False — production and any
    # env with a reachable Postgres must NOT set this.
    NEURA_SKIP_DB_LIFESPAN: bool = False
    # Bounded retry for the API's startup DB-pool connect. Absorbs the Railway
    # preview boot race (per-PR Postgres private DNS not up yet) and transient
    # deploy blips; after the window it still raises so real outages surface.
    # ~10 x 3s ≈ 30s, comfortably inside the 60s healthcheck timeout.
    DB_CONNECT_MAX_ATTEMPTS: int = 10
    DB_CONNECT_RETRY_DELAY_SECONDS: float = 3.0

    # Codex / ChatGPT subscription (per-user credentials via `neura codex connect`)
    CODEX_API_KEY: str = ""
    CODEX_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting ChatGPT JWTs

    SESSION_STATE_ENCRYPTION_KEY: str = ""
    # Optional dedicated bucket for version-two native-session ciphertext objects;
    # empty reuses R2_BUCKET under the employee-sessions/ prefix.
    SESSION_STATE_BUCKET: str = ""
    # Kill switch for the worker cron jobs that delete abandoned/orphaned objects under
    # employee-sessions/ (never objects referenced by a snapshot row).
    SESSION_OBJECT_CLEANUP_ENABLED: bool = True
    # Daily worker cron (process_ingest_events_retention) that deletes ingest_events
    # rows older than INGEST_EVENTS_RETENTION_DAYS. Nothing reads a row back after
    # the webhook request that wrote it. Deletes run in batches, oldest first, with
    # a pause between batches and a per-run row cap; False turns the cron off.
    INGEST_EVENTS_RETENTION_ENABLED: bool = True
    INGEST_EVENTS_RETENTION_DAYS: int = Field(default=30, ge=1)
    INGEST_EVENTS_RETENTION_BATCH_SIZE: int = Field(default=5000, ge=1, le=50_000)
    INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN: int = Field(default=500_000, ge=1)
    INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS: float = Field(default=0.5, ge=0, le=60)
    # Version-two finalize runs as an arq worker job (the worker then needs
    # SESSION_STATE_ENCRYPTION_KEY and R2 credentials); False finishes it in-request.
    SESSION_FINALIZE_ASYNC: bool = True
    # Per-employee requests per 60 s on /api/employee/sessions/* (v1 and v2), a bucket
    # separate from the shared 100/60 s API limiter. One object-transport upload is
    # 2N + 3 calls or more (N artifacts, plus finalize polls), and a backfill publishes
    # sessions back to back, so the shared bucket throttled it (and starved the
    # telemetry daemon on the same token). 1200 is about 20 req/s per employee.
    EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE: int = Field(default=1200, ge=1)
    # Per-employee sub-limits inside that bucket for the two v2 upload calls that cost
    # the server most. ``begin`` (POST /v2/uploads) parses and validates a manifest of
    # up to 2048 artifacts and is needed once per session, so 120/60 s still carries a
    # backfill of 2 sessions a second. ``complete`` streams and verifies a whole object
    # (up to 64 MiB) and is needed once per artifact: production backfills ran about
    # 170/min, so 600/60 s keeps 3x headroom while bounding verification work.
    EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE: int = Field(default=120, ge=1)
    EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE: int = Field(default=600, ge=1)
    # ``POST /v2/uploads/exists`` answers up to 500 owner-bound snapshot IDs with one
    # indexed query; a CLI with no local upload ledger (fresh machine, lost state) asks
    # before ``begin``, so 30/60 s still covers 15,000 sessions a minute.
    EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE: int = Field(default=30, ge=1)

    # Devin
    DEVIN_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting Devin API keys

    # Repository
    REPO_OWNER: str = "abhirupghosh"
    REPO_NAME: str = "platform"

    # Redis
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_KEY_PREFIX: str = ""  # Prefix for all Redis keys (set by agent-env)

    # Claude CLI
    CLAUDE_CLI_PATH: str = "claude"

    # Frontend
    FRONTEND_URL: str = (
        ""  # Internal frontend origin for OAuth redirects (e.g. http://localhost:7891)
    )
    # Public frontend origin used in links embedded in artifacts posted to
    # external services (e.g. the GitHub PR Companion comment). Defaults to the
    # production domain so the bot never emits a localhost link even when
    # FRONTEND_URL is a local-dev origin (the committed .env sets it to
    # localhost for OAuth callbacks). Falls back to FRONTEND_URL when blank.
    FRONTEND_PUBLIC_URL: str = "https://neura.abhirupghosh.com"

    # Server
    PORT: int = 7891
    BACKEND_PORT: int = 7892  # Backend API port (overridden per agent slot)
    ALLOWED_IPS: str = ""  # Comma-separated CIDRs; empty = allow all (rely on HMAC)

    # Hookdeck event gateway (project 028)
    HOOKDECK_SIGNATURE_SECRET: str = ""  # Verify x-hookdeck-signature; empty = disabled
    OUTBOUND_DRY_RUN: bool = False  # Log instead of send for outbound side effects (previews)

    # neura-review shadow intake (migration 088, neura.reviews.intake).
    # Comma-separated owner/name repos whose pull_request webhooks record a
    # queued review run. Empty (the default) turns the intake off. Shadow only:
    # nothing is posted to GitHub.
    REVIEW_SHADOW_REPOS: str = ""
    # Live repos (LIVE-CONTRACT 1.2, 5): same intake as REVIEW_SHADOW_REPOS; the
    # two lists are unioned. Posting is governed by review_repo_settings and
    # the REVIEW_POSTING=off kill switch, not by which list a repo is on.
    REVIEW_LIVE_REPOS: str = ""
    # Dispatch seam for queued review runs: "noop" records only (shadow);
    # "queue" inserts review_jobs rows for neura.reviews.worker (live).
    REVIEW_DISPATCHER: Literal["noop", "queue"] = "noop"

    # API Authentication
    API_AUTH_TOKEN: str = ""  # Bearer token for /api/ routes; empty = auth disabled
    # HMAC key for the dashboard proxy's X-User-Id-Signature. Empty falls back
    # to API_AUTH_TOKEN, which makes the shared bearer token double as an
    # identity-minting key for everyone holding it (including MCP clients).
    # Set the same value here and on the proxy to separate the two.
    PROXY_IDENTITY_SIGNING_KEY: str = ""

    # Logging
    LOG_LEVEL: str = "INFO"

    # Paths
    WORK_DIR: Path = Path("/tmp/neura-work")
    BARE_CLONE_PATH: Path = Path("/tmp/neura-work/bare")
    WORKTREES_PATH: Path = Path("/tmp/neura-work/worktrees")

    # Agent isolation
    AGENT_SLOT: str = ""  # Agent slot ID (empty = production)
    WEBHOOK_FANOUT_ENABLED: bool = True  # Enable webhook fan-out to agent environments

    # Per-worktree isolation
    LOG_DIR: Path = Path("/tmp/neura/logs")
    WORKER_PORT: int = 8001
    WORKTREE_ID: str = ""  # Set by agent runtime, used in PM2 process names

    # S3 / MinIO blob storage
    S3_ENDPOINT_URL: str = ""  # e.g. https://minio-production-xxx.up.railway.app
    S3_ACCESS_KEY: str = ""  # MINIO_ROOT_USER on MinIO
    S3_SECRET_KEY: str = ""  # MINIO_ROOT_PASSWORD on MinIO
    S3_BUCKET: str = "neura-uploads"
    S3_REGION: str = "us-east-1"  # MinIO ignores but boto3 wants it
    S3_PUBLIC_BASE_URL: str = ""  # Public-facing base, defaults to S3_ENDPOINT_URL/{bucket}
    S3_FORCE_PATH_STYLE: bool = True  # MinIO requires path-style; R2 also works with it
    S3_SUPPORTS_OBJECT_ACL: bool = False  # MinIO/AWS S3: True. Cloudflare R2: False.
    S3_MAX_UPLOAD_BYTES: int = 100 * 1024 * 1024  # 100 MB

    # Hosted documents (project-scoped markdown / HTML hosting + share links)
    # ``PUBLIC_DOCS_BASE_URL`` is the origin of the separate, origin-isolated
    # share service (Railway ``neura-share`` → ``share.neura.abhirupghosh.com``) that
    # serves ``public`` documents. ``APP_PUBLIC_BASE_URL`` is the dashboard
    # origin used to build the auth-gated viewer link for ``project`` docs.
    # Both default empty → share links fall back to relative paths.
    PUBLIC_DOCS_BASE_URL: str = ""  # e.g. https://share.neura.abhirupghosh.com
    APP_PUBLIC_BASE_URL: str = ""  # e.g. https://neura.abhirupghosh.com
    DOCUMENTS_MAX_BYTES: int = 5 * 1024 * 1024  # 5 MB — docs are text, not media

    # Telemetry ingest bounds (Project 031, Phase 1C). A real daemon batch is
    # ≤500 events of JSONL-sized payloads, so every default here sits well
    # above production traffic — the caps exist to stop a malformed or hostile
    # client from OOMing the API process, not to shape normal ingest.
    # Limits, status codes and the truncate-vs-reject rule: docs/telemetry-analytics.md §7.2.
    TELEMETRY_MAX_REQUEST_BYTES: int = 32 * 1024 * 1024  # wire bytes, pre-inflate
    TELEMETRY_MAX_DECOMPRESSED_BYTES: int = 64 * 1024 * 1024  # post-gunzip ceiling
    TELEMETRY_MAX_EVENT_PAYLOAD_BYTES: int = 1 * 1024 * 1024  # per event: truncated, not rejected

    @property
    def s3_enabled(self) -> bool:
        return bool(self.S3_ENDPOINT_URL and self.S3_ACCESS_KEY and self.S3_SECRET_KEY)

    @property
    def s3_public_base(self) -> str:
        if self.S3_PUBLIC_BASE_URL:
            return self.S3_PUBLIC_BASE_URL.rstrip("/")
        if self.S3_ENDPOINT_URL:
            return f"{self.S3_ENDPOINT_URL.rstrip('/')}/{self.S3_BUCKET}"
        return ""

    # Agent Workbench / R2
    # Cloudflare R2 (S3v4-compatible) bucket backing the /mcp/pr-evidence MCP
    # server. One bucket, all keys prefixed `agents/`. Postgres metadata lives
    # in the `agent_workbench` schema of the MAIN app database (ADR-0027);
    # AGENT_WORKBENCH_DATABASE_URL defaults to DATABASE_URL when blank
    # (resolved at pool-init time, not here).
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET: str = "neura-agent-workbench"
    R2_ENDPOINT_URL: str = ""
    R2_PUBLIC_BASE_URL: str = ""
    R2_REGION: str = "auto"
    R2_PUBLIC_BY_DEFAULT: bool = False
    AGENT_WORKBENCH_DATABASE_URL: str = ""
    AGENT_WORKBENCH_MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024
    AGENT_WORKBENCH_MAX_PRESIGN_BYTES: int = 100 * 1024 * 1024
    AGENT_WORKBENCH_MCP_ALLOWED_HOSTS: str = (
        "api.neura.abhirupghosh.com,"
        "neura-api.up.railway.app,"
        "127.0.0.1:*,localhost:*,[::1]:*"
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
