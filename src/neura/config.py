"""Configuration system using pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Database URL (composite — alternative to individual MYSQL_* fields)
    # Railway sets MYSQL_URL automatically via ${{MySQL.MYSQL_URL}}
    DATABASE_URL: str = ""
    MYSQL_URL: str = ""  # Railway alias for DATABASE_URL

    # MySQL
    MYSQL_HOST: str = "localhost"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "neura"
    MYSQL_PASSWORD: str = ""
    MYSQL_DATABASE: str = "neura"

    @model_validator(mode="before")
    @classmethod
    def _parse_database_url(cls, values: dict) -> dict:
        url = values.get("DATABASE_URL") or values.get("MYSQL_URL") or ""
        if url:
            parsed = urlparse(url)
            values["MYSQL_HOST"] = parsed.hostname or "localhost"
            values["MYSQL_PORT"] = parsed.port or 3306
            values["MYSQL_USER"] = parsed.username or "neura"
            values["MYSQL_PASSWORD"] = parsed.password or ""
            values["MYSQL_DATABASE"] = (parsed.path or "/neura").lstrip("/") or "neura"
        return values

    @property
    def database_url_sqlalchemy(self) -> str:
        """Build SQLAlchemy connection URL from individual MySQL fields."""
        user = quote(self.MYSQL_USER, safe="")
        password = quote(self.MYSQL_PASSWORD, safe="")
        database = quote(self.MYSQL_DATABASE, safe="")
        return f"mysql+pymysql://{user}:{password}@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{database}"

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


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
