"""Tests for the browser test ArQ executor job."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from neura.agents.providers.base import SessionHandle, SessionStatus
from neura.browser.executor import execute_browser_test
from neura.errors import BrowserTestError


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _make_settings(**overrides):
    from neura.config import Settings

    defaults = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "BROWSER_TEST_ENCRYPTION_KEY": "",
        "AGENT_BROWSER_PATH": "/usr/bin/agent-browser",
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


def _make_test_config(**overrides) -> dict:
    config = {
        "name": "Login Test",
        "target_url": "https://example.com",
        "instructions": "Click login",
        "assertions_json": json.dumps(['contains "Welcome"']),
        "timeout_seconds": 30,
        "viewport_width": 1280,
        "viewport_height": 720,
    }
    config.update(overrides)
    return config


class TestExecuteBrowserTest:
    async def test_successful_execution(self) -> None:
        settings = _make_settings()
        handle = SessionHandle(
            session_id="run-1",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={
                "video_path": "/tmp/video.webm",
                "screenshots": ["/tmp/s1.png"],
                "report": {"result": "passed", "target_url": "https://example.com"},
            },
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                {}, run_id="run-1", test_config=_make_test_config()
            )

        assert result["run_id"] == "run-1"
        assert result["status"] == "passed"
        assert result["video_path"] == "/tmp/video.webm"
        assert "duration_ms" in result

    async def test_failed_assertions(self) -> None:
        settings = _make_settings()
        handle = SessionHandle(
            session_id="run-2",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={
                "video_path": "",
                "screenshots": [],
                "report": {"result": "failed"},
            },
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                {}, run_id="run-2", test_config=_make_test_config()
            )

        assert result["status"] == "failed"

    async def test_browser_test_error(self) -> None:
        settings = _make_settings()
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(
            side_effect=BrowserTestError("browser crashed")
        )

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                {}, run_id="run-3", test_config=_make_test_config()
            )

        assert result["status"] == "errored"
        assert "browser crashed" in result["error"]

    async def test_unexpected_error(self) -> None:
        settings = _make_settings()
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(
            side_effect=RuntimeError("unexpected")
        )

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                {}, run_id="run-4", test_config=_make_test_config()
            )

        assert result["status"] == "errored"
        assert "unexpected" in result["error"].lower()

    async def test_credential_decryption_failure(self) -> None:
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY="")

        config = _make_test_config(
            credential={
                "username_encrypted": "invalid",
                "password_encrypted": "invalid",
            }
        )

        with patch("neura.browser.executor.get_settings", return_value=settings):
            result = await execute_browser_test(
                {}, run_id="run-5", test_config=config
            )

        assert result["status"] == "errored"
        assert "decrypt" in result["error"].lower()

    async def test_credential_decryption_success(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)

        # Encrypt credentials
        f = Fernet(key.encode())
        enc_user = f.encrypt(b"testuser").decode()
        enc_pass = f.encrypt(b"testpass").decode()

        config = _make_test_config(
            credential={
                "username_encrypted": enc_user,
                "password_encrypted": enc_pass,
            }
        )

        handle = SessionHandle(
            session_id="run-6",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={
                "video_path": "",
                "screenshots": [],
                "report": {"result": "passed"},
            },
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.crypto.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                {}, run_id="run-6", test_config=config
            )

        assert result["status"] == "passed"
        # Verify credentials were passed through
        call_args = mock_provider.start_session.call_args
        task = call_args[0][0]
        desc = json.loads(task.description)
        assert desc["credentials"]["username"] == "testuser"
        assert desc["credentials"]["password"] == "testpass"
