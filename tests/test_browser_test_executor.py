"""Tests for the browser test ArQ executor job."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from neura.agents.providers.base import SessionHandle, SessionStatus
from neura.browser.executor import (
    _build_translation_prompt,
    _translate_instructions,
    execute_browser_test,
)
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
            result = await execute_browser_test({}, run_id="run-1", test_config=_make_test_config())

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
            result = await execute_browser_test({}, run_id="run-2", test_config=_make_test_config())

        assert result["status"] == "failed"

    async def test_browser_test_error(self) -> None:
        settings = _make_settings()
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(side_effect=BrowserTestError("browser crashed"))

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test({}, run_id="run-3", test_config=_make_test_config())

        assert result["status"] == "errored"
        assert "browser crashed" in result["error"]

    async def test_unexpected_error(self) -> None:
        settings = _make_settings()
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(side_effect=RuntimeError("unexpected"))

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test({}, run_id="run-4", test_config=_make_test_config())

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
            result = await execute_browser_test({}, run_id="run-5", test_config=config)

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
            result = await execute_browser_test({}, run_id="run-6", test_config=config)

        assert result["status"] == "passed"
        # Verify credentials were passed through
        call_args = mock_provider.start_session.call_args
        task = call_args[0][0]
        desc = json.loads(task.description)
        assert desc["credentials"]["username"] == "testuser"
        assert desc["credentials"]["password"] == "testpass"


class TestExecutorCredentialLookup:
    """Tests for credential lookup from worker context repos."""

    async def test_lookup_credential_by_id_from_ctx(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)

        f = Fernet(key.encode())
        enc_user = f.encrypt(b"ctxuser").decode()
        enc_pass = f.encrypt(b"ctxpass").decode()

        mock_cred_repo = AsyncMock()
        mock_cred_repo.get = AsyncMock(
            return_value={
                "id": "cred-1",
                "user_id": "user-1",
                "created_by": "user-1",
                "username_encrypted": enc_user,
                "password_encrypted": enc_pass,
            }
        )

        handle = SessionHandle(
            session_id="run-lookup",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={"video_path": "", "screenshots": [], "report": {"result": "passed"}},
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        # Config has credential_id but no credential dict
        config = _make_test_config(credential_id="cred-1", created_by="user-1")

        ctx = {"browser_test_credential_repo": mock_cred_repo}
        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.crypto.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(ctx, run_id="run-lookup", test_config=config)

        assert result["status"] == "passed"
        mock_cred_repo.get.assert_called_once_with("cred-1")
        # Verify decrypted credentials passed to provider
        task = mock_provider.start_session.call_args[0][0]
        desc = json.loads(task.description)
        assert desc["credentials"]["username"] == "ctxuser"
        assert desc["credentials"]["password"] == "ctxpass"

    async def test_lookup_credential_rejects_owner_mismatch(self) -> None:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key().decode()
        settings = _make_settings(BROWSER_TEST_ENCRYPTION_KEY=key)
        f = Fernet(key.encode())

        mock_cred_repo = AsyncMock()
        mock_cred_repo.get = AsyncMock(
            return_value={
                "id": "cred-1",
                "user_id": "user-2",
                "created_by": "user-2",
                "username_encrypted": f.encrypt(b"ctxuser").decode(),
                "password_encrypted": f.encrypt(b"ctxpass").decode(),
            }
        )
        handle = SessionHandle(
            session_id="run-owner-mismatch",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={"video_path": "", "screenshots": [], "report": {"result": "passed"}},
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)
        config = _make_test_config(credential_id="cred-1", created_by="user-1")

        ctx = {"browser_test_credential_repo": mock_cred_repo}
        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.crypto.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                ctx, run_id="run-owner-mismatch", test_config=config
            )

        assert result["status"] == "passed"
        task = mock_provider.start_session.call_args[0][0]
        desc = json.loads(task.description)
        assert desc["credentials"] is None

    async def test_no_credential_repo_no_lookup(self) -> None:
        """When no cred repo in ctx and only credential_id, credentials stay None."""
        settings = _make_settings()
        handle = SessionHandle(
            session_id="run-norepo",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={"video_path": "", "screenshots": [], "report": {"result": "passed"}},
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        config = _make_test_config(credential_id="cred-1")

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test({}, run_id="run-norepo", test_config=config)

        assert result["status"] == "passed"
        task = mock_provider.start_session.call_args[0][0]
        desc = json.loads(task.description)
        assert desc["credentials"] is None


class TestExecutorResultPersistence:
    """Tests for result persistence to run repo in worker context."""

    async def test_persists_success_to_run_repo(self) -> None:
        settings = _make_settings()
        handle = SessionHandle(
            session_id="run-persist",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={
                "video_path": "/tmp/v.webm",
                "screenshots": ["/tmp/s.png"],
                "report": {"result": "passed"},
            },
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)
        mock_run_repo = AsyncMock()

        ctx = {"browser_test_run_repo": mock_run_repo}
        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                ctx, run_id="run-persist", test_config=_make_test_config()
            )

        assert result["status"] == "passed"
        # Should call update_status twice: once for "running", once for result
        assert mock_run_repo.update_status.call_count == 2

        # First call: mark as running
        first_call = mock_run_repo.update_status.call_args_list[0]
        assert first_call[0] == ("run-persist", "running")

        # Second call: persist results
        second_call = mock_run_repo.update_status.call_args_list[1]
        assert second_call[0] == ("run-persist", "passed")
        assert second_call[1]["video_path"] == "/tmp/v.webm"

    async def test_persists_error_to_run_repo(self) -> None:
        settings = _make_settings()
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(side_effect=BrowserTestError("crash"))
        mock_run_repo = AsyncMock()

        ctx = {"browser_test_run_repo": mock_run_repo}
        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                ctx, run_id="run-err", test_config=_make_test_config()
            )

        assert result["status"] == "errored"
        # Should call update_status twice: "running" then "errored"
        assert mock_run_repo.update_status.call_count == 2
        last_call = mock_run_repo.update_status.call_args_list[1]
        assert last_call[0] == ("run-err", "errored")
        assert "crash" in last_call[1]["error_message"]

    async def test_no_persistence_without_repo(self) -> None:
        """Without run_repo in ctx, executor still returns result (no error)."""
        settings = _make_settings()
        handle = SessionHandle(
            session_id="run-nodb",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={"video_path": "", "screenshots": [], "report": {"result": "passed"}},
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
        ):
            result = await execute_browser_test(
                {}, run_id="run-nodb", test_config=_make_test_config()
            )

        assert result["status"] == "passed"


class TestBuildTranslationPrompt:
    """Tests for _build_translation_prompt()."""

    def test_includes_target_url(self) -> None:
        prompt = _build_translation_prompt("https://app.example.com")
        assert "https://app.example.com" in prompt

    def test_includes_command_reference(self) -> None:
        prompt = _build_translation_prompt("https://example.com")
        assert "open <url>" in prompt
        assert "click <selector>" in prompt
        assert "fill <selector> <value>" in prompt
        assert "wait <ms>" in prompt

    def test_no_credential_note_without_credentials(self) -> None:
        prompt = _build_translation_prompt("https://example.com")
        assert "Credentials are handled automatically" not in prompt

    def test_includes_credential_note_with_credentials(self) -> None:
        prompt = _build_translation_prompt(
            "https://example.com",
            credentials={"username": "user", "password": "pass"},
        )
        assert "Credentials are handled automatically" in prompt


class TestTranslateInstructions:
    """Tests for _translate_instructions()."""

    async def test_translates_via_openrouter(self) -> None:
        settings = _make_settings(OPENROUTER_API_KEY="test-key")
        mock_request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
        mock_response = httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": 'click "Login"\nfill input[name=email] user@test.com'}}
                ]
            },
            request=mock_request,
        )

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("httpx.AsyncClient.post", return_value=mock_response),
        ):
            result = await _translate_instructions(
                "Navigate to login and enter user@test.com",
                target_url="https://example.com",
            )

        assert 'click "Login"' in result
        assert "fill input[name=email] user@test.com" in result

    async def test_fallback_when_no_api_key(self) -> None:
        settings = _make_settings(OPENROUTER_API_KEY="")
        original = "Navigate to the login page"

        with patch("neura.browser.executor.get_settings", return_value=settings):
            result = await _translate_instructions(original, target_url="https://example.com")

        assert result == original

    async def test_fallback_on_http_error(self) -> None:
        settings = _make_settings(OPENROUTER_API_KEY="test-key")

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch(
                "httpx.AsyncClient.post",
                side_effect=httpx.HTTPStatusError(
                    "Server Error",
                    request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
                    response=httpx.Response(500),
                ),
            ),
            pytest.raises(httpx.HTTPStatusError),
        ):
            await _translate_instructions("Navigate to login", target_url="https://example.com")

    async def test_strips_markdown_fencing(self) -> None:
        settings = _make_settings(OPENROUTER_API_KEY="test-key")
        fenced_response = '```\nclick "Login"\nfill input[name=email] user@test.com\n```'
        mock_request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
        mock_response = httpx.Response(
            200,
            json={"choices": [{"message": {"content": fenced_response}}]},
            request=mock_request,
        )

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("httpx.AsyncClient.post", return_value=mock_response),
        ):
            result = await _translate_instructions(
                "Login with user@test.com", target_url="https://example.com"
            )

        assert "```" not in result
        assert 'click "Login"' in result

    async def test_translation_error_caught_in_execute(self) -> None:
        """When translation raises, execute_browser_test falls back to raw instructions."""
        settings = _make_settings(OPENROUTER_API_KEY="test-key")
        handle = SessionHandle(
            session_id="run-t",
            provider="browser-test",
            status=SessionStatus.COMPLETED,
            metadata={"video_path": "", "screenshots": [], "report": {"result": "passed"}},
        )
        mock_provider = AsyncMock()
        mock_provider.start_session = AsyncMock(return_value=handle)

        with (
            patch("neura.browser.executor.get_settings", return_value=settings),
            patch("neura.browser.executor.BrowserTestProvider", return_value=mock_provider),
            patch(
                "neura.browser.executor._translate_instructions",
                side_effect=RuntimeError("LLM down"),
            ),
        ):
            result = await execute_browser_test({}, run_id="run-t", test_config=_make_test_config())

        assert result["status"] == "passed"
        # Verify original instructions were used as fallback
        task = mock_provider.start_session.call_args[0][0]
        desc = json.loads(task.description)
        assert desc["instructions"] == "Click login"
