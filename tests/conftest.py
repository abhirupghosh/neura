"""Shared test fixtures."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from runners.config import Settings


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Provide test settings with env vars overridden for isolation."""
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
    monkeypatch.setenv("REPO_OWNER", "test-owner")
    monkeypatch.setenv("REPO_NAME", "test-repo")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    return Settings()


@pytest.fixture
def redis_client() -> AsyncMock:
    """Provide a mock Redis client."""
    return AsyncMock()


@pytest.fixture
def tmp_work_dir(tmp_path: Path) -> Path:
    """Provide a temporary work directory."""
    work_dir = tmp_path / "runners-work"
    work_dir.mkdir()
    return work_dir
