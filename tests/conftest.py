"""Shared test fixtures."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from neura.config import Settings

# The PR-review engine (neura_review) is an optional install. Skip the suites that
# import it at module load when it is absent.
if importlib.util.find_spec("neura_review") is None:
    collect_ignore = [
        "test_reviews_mcp_pg.py",
        "reviews/test_status_bridge_store_integration.py",
    ]


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Provide test settings with env vars overridden for isolation."""
    # Clear DB URLs first — CI exports DATABASE_URL for the services step, but
    # the validator would otherwise parse it and override the per-field values
    # we set below (tests that assume MYSQL_HOST=localhost would fail).
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MYSQL_URL", raising=False)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
    monkeypatch.setenv("REPO_OWNER", "test-owner")
    monkeypatch.setenv("REPO_NAME", "test-repo")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    # Override path defaults to avoid stale .env file interference
    monkeypatch.setenv("WORK_DIR", "/tmp/neura-work")
    monkeypatch.setenv("BARE_CLONE_PATH", "/tmp/neura-work/bare")
    monkeypatch.setenv("WORKTREES_PATH", "/tmp/neura-work/worktrees")
    # MySQL defaults — use localhost so tests don't try to connect
    monkeypatch.setenv("MYSQL_HOST", "localhost")
    monkeypatch.setenv("MYSQL_PORT", "3306")
    monkeypatch.setenv("MYSQL_USER", "neura")
    monkeypatch.setenv("MYSQL_PASSWORD", "")
    monkeypatch.setenv("MYSQL_DATABASE", "neura_test")
    return Settings()


@pytest.fixture
def redis_client() -> AsyncMock:
    """Provide a mock Redis client."""
    return AsyncMock()


@pytest.fixture
def tmp_work_dir(tmp_path: Path) -> Path:
    """Provide a temporary work directory."""
    work_dir = tmp_path / "neura-work"
    work_dir.mkdir()
    return work_dir
