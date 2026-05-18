"""Configuration system using pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from neura.db._dialects import detect_dialect_from_scheme as _detect_dialect_from_scheme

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
    GITHUB_APP_WEBHOOK_SECRET: str = ""

    # Slack
    SLACK_BOT_TOKEN: str = ""
    SLACK_SIGNING_SECRET: str = ""
    SLACK_APP_TOKEN: str = ""
    SLACK_USER_MAP: str = ""  # JSON: Slack IDs to emails or [canonical, ...aliases]

    # API Keys
    ANTHROPIC_API_KEY: str = ""
    OPENAI_API_KEY: str = ""

    # Database URL (composite — alternative to individual MYSQL_*/POSTGRES_* fields)
    # Railway sets MYSQL_URL automatically via ${{MySQL.MYSQL_URL}}.
    # The URL scheme determines the active dialect; see `database_dialect`.
    DATABASE_URL: str = ""
    MYSQL_URL: str = ""  # Railway alias for DATABASE_URL (MySQL plugin)
    DATABASE_DIALECT: str = ""  # explicit override: "" (auto), "mysql", or "postgres"

    # MySQL
    MYSQL_HOST: str = "localhost"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "neura"
    MYSQL_PASSWORD: str = ""
    MYSQL_DATABASE: str = "neura"

    # Postgres (Phase 0a cutover; see docs/designs/neura-postgres-cutover.md)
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
        url = values.get("DATABASE_URL") or values.get("MYSQL_URL") or ""
        if not url:
            return values
        parsed = urlparse(url)
        dialect = _detect_dialect_from_scheme(parsed.scheme)
        if dialect == "postgres":
            values["POSTGRES_HOST"] = parsed.hostname or "localhost"
            values["POSTGRES_PORT"] = parsed.port or 5432
            values["POSTGRES_USER"] = parsed.username or "neura"
            values["POSTGRES_PASSWORD"] = parsed.password or ""
            values["POSTGRES_DATABASE"] = (parsed.path or "/neura").lstrip("/") or "neura"
        else:
            # MySQL parsing (default for unknown schemes preserves legacy behaviour).
            values["MYSQL_HOST"] = parsed.hostname or "localhost"
            values["MYSQL_PORT"] = parsed.port or 3306
            values["MYSQL_USER"] = parsed.username or "neura"
            values["MYSQL_PASSWORD"] = parsed.password or ""
            values["MYSQL_DATABASE"] = (parsed.path or "/neura").lstrip("/") or "neura"
        return values

    @property
    def database_dialect(self) -> str:
        """Return the active database dialect: 'mysql' or 'postgres'.

        Resolution order:
        1. Explicit `DATABASE_DIALECT` env (only 'mysql' or 'postgres' honoured).
        2. URL scheme of `DATABASE_URL` / `MYSQL_URL`.
        3. Default: 'mysql'.
        """
        if self.DATABASE_DIALECT in ("mysql", "postgres"):
            return self.DATABASE_DIALECT
        url = self.DATABASE_URL or self.MYSQL_URL
        if url:
            detected = _detect_dialect_from_scheme(urlparse(url).scheme)
            if detected:
                return detected
        return "mysql"

    @property
    def database_url_mysql_sync(self) -> str:
        """SQLAlchemy sync URL for MySQL (used by Alembic via pymysql)."""
        user = quote(self.MYSQL_USER, safe="")
        password = quote(self.MYSQL_PASSWORD, safe="")
        database = quote(self.MYSQL_DATABASE, safe="")
        return f"mysql+pymysql://{user}:{password}@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{database}"

    @property
    def database_url_mysql_async(self) -> str:
        """SQLAlchemy async URL for MySQL (used by aiomysql via SQLAlchemy or directly)."""
        user = quote(self.MYSQL_USER, safe="")
        password = quote(self.MYSQL_PASSWORD, safe="")
        database = quote(self.MYSQL_DATABASE, safe="")
        return f"mysql+aiomysql://{user}:{password}@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{database}"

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
        """Dialect-aware SQLAlchemy URL.

        For MySQL → `mysql+pymysql://...` (sync, drives Alembic directly).
        For Postgres → `postgresql+asyncpg://...` (async; Alembic env runs it via
        `create_async_engine` + `connection.run_sync`).
        """
        if self.database_dialect == "postgres":
            return self.database_url_postgres_async
        return self.database_url_mysql_sync

    @property
    def postgres_ssl_mode(self) -> str | None:
        """Resolve the asyncpg ``ssl`` argument for the active Postgres host.

        Resolution order:
        1. Explicit ``POSTGRES_SSL`` env (validated, then returned as-is).
        2. ``?ssl=`` or ``?sslmode=`` query string on ``DATABASE_URL`` only
           (never ``MYSQL_URL`` — MySQL SSL params must not bleed into Postgres
           resolution).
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
        # Scan only the Postgres DATABASE_URL — never MYSQL_URL.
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

    # OpenRouter
    OPENROUTER_API_KEY: str = ""
    DEFAULT_AGENT_MODEL: str = "minimax/minimax-m2.5"
    chat_max_tool_calls: int = Field(default=6)
    chat_title_model: str = Field(default="openai/gpt-5.4-nano")

    # Linear
    LINEAR_API_KEY: str = ""
    LINEAR_TEAM_ID: str = ""
    LINEAR_WEBHOOK_SECRET: str = ""
    LINEAR_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting OAuth tokens
    LINEAR_OAUTH_REDIRECT_URI: str = ""  # OAuth callback URL
    LINEAR_OAUTH_CLIENT_ID: str = ""
    LINEAR_OAUTH_CLIENT_SECRET: str = ""

    # Slack OAuth
    SLACK_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting Slack OAuth tokens
    SLACK_OAUTH_REDIRECT_URI: str = ""  # OAuth callback URL
    SLACK_OAUTH_CLIENT_ID: str = ""
    SLACK_OAUTH_CLIENT_SECRET: str = ""

    # GitHub App secrets encryption (Fernet, used for client_secret/private_key/webhook_secret)
    GITHUB_TOKEN_ENCRYPTION_KEY: str = ""

    # Sentry
    SENTRY_DSN: str = ""
    SENTRY_ORG: str = ""
    SENTRY_AUTH_TOKEN: str = ""

    # Greptile
    GREPTILE_API_KEY: str = ""

    # Figma
    FIGMA_ACCESS_TOKEN: str = ""
    FIGMA_TEAM_ID: str = ""
    FIGMA_PROJECT_IDS: str = ""
    FIGMA_FILE_KEYS: str = ""

    # Microsoft Graph
    MICROSOFT_GRAPH_WEBHOOK_CLIENT_STATE: str = ""

    # Phase 1 ingest polling
    PHASE1_POLLING_ENABLED: bool = True
    RAILWAY_API_TOKEN: str = ""
    RAILWAY_PROJECT_ID: str = ""
    RAILWAY_ENVIRONMENT_ID: str = ""
    RAILWAY_SERVICE_IDS: str = ""

    # Codex / ChatGPT subscription
    CODEX_API_KEY: str = ""
    CODEX_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting ChatGPT JWTs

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
    FRONTEND_URL: str = ""  # Full frontend origin (e.g. http://localhost:7891)

    # Server
    PORT: int = 7891
    BACKEND_PORT: int = 7892  # Backend API port (overridden per agent slot)
    ALLOWED_IPS: str = ""  # Comma-separated CIDRs; empty = allow all (rely on HMAC)

    # API Authentication
    API_AUTH_TOKEN: str = ""  # Bearer token for /api/ routes; empty = auth disabled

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

    # Browser Testing
    BROWSER_TEST_ENCRYPTION_KEY: str = ""  # Fernet key for credential encryption
    BROWSER_TEST_ARTIFACTS_DIR: Path = Path("/tmp/neura-work/browser-artifacts")
    AGENT_BROWSER_PATH: str = "agent-browser"  # CLI binary path

    # Agent Workbench / R2
    # Cloudflare R2 (S3v4-compatible) bucket backing the /mcp/pr-evidence MCP
    # server. One bucket, all keys prefixed `agents/`. Postgres metadata lives
    # in the `agent_workbench` schema on the same instance as the design-system
    # DB; AGENT_WORKBENCH_DATABASE_URL defaults to DESIGN_SYSTEM_DATABASE_URL
    # when blank (resolved at pool-init time, not here).
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET: str = "neura-agent-workbench"
    R2_ENDPOINT_URL: str = ""
    R2_PUBLIC_BASE_URL: str = ""
    R2_REGION: str = "auto"
    R2_PUBLIC_BY_DEFAULT: bool = False
    AGENT_WORKBENCH_DATABASE_URL: str = ""
    AGENT_WORKBENCH_MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024
    AGENT_WORKBENCH_MCP_ALLOWED_HOSTS: str = (
        "api.neura.abhirupghosh.com,"
        "neura-api.up.railway.app,"
        "127.0.0.1:*,localhost:*,[::1]:*"
    )

    # Prototype Shotgun (design-system image generation)
    # ``openai_api_key`` mirrors ``OPENAI_API_KEY`` for lowercase access from
    # the shotgun engine; required only when the shotgun is invoked.
    openai_api_key: str | None = None
    prototype_asset_dir: Path = Path("./var/prototype-assets")
    prototype_asset_url_prefix: str = "/static/prototypes"
    shotgun_default_image_size: Literal["1024x1024", "1024x1536", "1536x1024"] = "1024x1024"
    # Cap on parallel variant generations within a single run; image API is
    # rate-limited so the fan-out stays small.
    shotgun_max_concurrent_variants: int = 4

    @model_validator(mode="after")
    def _sync_openai_keys(self) -> Settings:
        """Fall back to ``OPENAI_API_KEY`` when ``openai_api_key`` isn't set.

        Lets callers reach either casing; the env loader populates the
        uppercase variant by default, so the lowercase property mirrors it.
        """
        if self.openai_api_key is None and self.OPENAI_API_KEY:
            object.__setattr__(self, "openai_api_key", self.OPENAI_API_KEY)
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
