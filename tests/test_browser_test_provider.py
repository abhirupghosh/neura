"""Tests for BrowserTestProvider — subprocess calls are fully mocked."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from neura.agents.providers.base import CodingTask, SessionHandle, SessionStatus
from neura.agents.providers.browser_test_provider import (
    BrowserTestProvider,
    _normalize_command,
)
from neura.errors import BrowserTestError


def _make_task(
    task_id: str = "bt-1",
    title: str = "Login Test",
    description: str | None = None,
) -> CodingTask:
    if description is None:
        description = json.dumps(
            {
                "target_url": "https://example.com",
                "instructions": "Click login button",
                "assertions": ['contains "Welcome"'],
                "timeout_seconds": 30,
            }
        )
    return CodingTask(task_id=task_id, title=title, description=description)


def _mock_run_cmd(return_values: dict[str, str] | None = None) -> AsyncMock:
    """Build a mock for _run_cmd that returns appropriate values per command."""
    defaults = {
        "open": "",
        "record": "",
        "execute": "",
        "screenshot": "",
        "snapshot": "Welcome to the dashboard",
        "get": "https://example.com/dashboard",
        "close": "",
        "wait": "",
        "fill": "",
        "click": "",
    }
    if return_values:
        defaults.update(return_values)

    async def side_effect(session_name: str, *args: str, timeout: float = 30.0) -> str:
        cmd = args[0] if args else ""
        return defaults.get(cmd, "")

    return AsyncMock(side_effect=side_effect)


@pytest.fixture
def provider(tmp_path) -> BrowserTestProvider:
    return BrowserTestProvider(
        browser_path="/usr/bin/agent-browser",
        artifacts_dir=str(tmp_path / "artifacts"),
    )


class TestBrowserTestProviderName:
    def test_name(self, provider: BrowserTestProvider) -> None:
        assert provider.name == "browser-test"


class TestBrowserTestProviderStartSession:
    async def test_start_session_returns_completed_handle(
        self, provider: BrowserTestProvider
    ) -> None:
        with patch.object(provider, "_run_cmd", _mock_run_cmd()):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert handle.provider == "browser-test"
        assert handle.status == SessionStatus.COMPLETED
        assert handle.session_id == "bt-1"

    async def test_start_session_creates_artifacts_dir(
        self, provider: BrowserTestProvider, tmp_path
    ) -> None:
        with patch.object(provider, "_run_cmd", _mock_run_cmd()):
            await provider.start_session(_make_task(), "/tmp/work")

        assert (tmp_path / "artifacts" / "bt-1").is_dir()

    async def test_start_session_contains_report_in_metadata(
        self, provider: BrowserTestProvider
    ) -> None:
        with patch.object(provider, "_run_cmd", _mock_run_cmd()):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert "report" in handle.metadata
        report = handle.metadata["report"]
        assert report["target_url"] == "https://example.com"
        assert report["result"] == "passed"

    async def test_start_session_captures_screenshots(self, provider: BrowserTestProvider) -> None:
        with patch.object(provider, "_run_cmd", _mock_run_cmd()):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        # Should have per-step screenshots plus final
        assert "screenshots" in handle.metadata
        assert len(handle.metadata["screenshots"]) >= 1

    async def test_start_session_with_failing_assertion(
        self, provider: BrowserTestProvider
    ) -> None:
        mock = _mock_run_cmd({"snapshot": "Error page not found"})
        with patch.object(provider, "_run_cmd", mock):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        report = handle.metadata["report"]
        assert report["result"] == "failed"
        assert report["assertions"][0]["passed"] is False

    async def test_start_session_with_credentials(self, provider: BrowserTestProvider) -> None:
        task = CodingTask(
            task_id="bt-2",
            title="Auth Test",
            description=json.dumps(
                {
                    "target_url": "https://example.com/login",
                    "instructions": "Check dashboard",
                    "assertions": [],
                    "credentials": {"username": "user@test.com", "password": "secret"},
                }
            ),
        )
        mock = _mock_run_cmd()
        with patch.object(provider, "_run_cmd", mock):
            handle = await provider.start_session(task, "/tmp/work")

        assert handle.status == SessionStatus.COMPLETED
        # Verify fill was called for credentials
        calls = [str(c) for c in mock.call_args_list]
        fill_calls = [c for c in calls if "'fill'" in c]
        assert len(fill_calls) >= 2  # username + password

    async def test_start_session_plain_text_description(
        self, provider: BrowserTestProvider
    ) -> None:
        """When description is not JSON, treat it as instructions."""
        task = CodingTask(
            task_id="bt-3",
            title="Simple Test",
            description="Go to the homepage",
        )
        with patch.object(provider, "_run_cmd", _mock_run_cmd()):
            handle = await provider.start_session(task, "/tmp/work")

        assert handle.status == SessionStatus.COMPLETED


class TestBrowserTestProviderRunCmdErrors:
    async def test_run_cmd_timeout_raises(self, provider: BrowserTestProvider) -> None:
        async def timeout_side_effect(*args, **kwargs):
            raise TimeoutError

        with (
            patch(
                "neura.agents.providers.browser_test_provider.asyncio.create_subprocess_exec",
                side_effect=timeout_side_effect,
            ),
            pytest.raises(BrowserTestError, match="timed out"),
        ):
            await provider._run_cmd("test-session", "open", "https://example.com")

    async def test_run_cmd_binary_not_found_raises(self, provider: BrowserTestProvider) -> None:
        with (
            patch(
                "neura.agents.providers.browser_test_provider.asyncio.create_subprocess_exec",
                side_effect=FileNotFoundError,
            ),
            pytest.raises(BrowserTestError, match="not found"),
        ):
            await provider._run_cmd("test-session", "open", "https://example.com")

    async def test_run_cmd_nonzero_exit_raises(self, provider: BrowserTestProvider) -> None:
        mock_proc = AsyncMock()
        mock_proc.communicate = AsyncMock(return_value=(b"", b"some error"))
        mock_proc.returncode = 1

        with (
            patch(
                "neura.agents.providers.browser_test_provider.asyncio.create_subprocess_exec",
                return_value=mock_proc,
            ),
            pytest.raises(BrowserTestError, match="some error"),
        ):
            await provider._run_cmd("test-session", "open", "https://example.com")


class TestBrowserTestProviderAssertions:
    def test_contains_assertion_passes(self) -> None:
        assert BrowserTestProvider._check_assertion(
            'contains "Hello"', "Hello World", "https://example.com"
        )

    def test_contains_assertion_fails(self) -> None:
        assert not BrowserTestProvider._check_assertion(
            'contains "Goodbye"', "Hello World", "https://example.com"
        )

    def test_not_contains_assertion_passes(self) -> None:
        assert BrowserTestProvider._check_assertion(
            'not contains "Error"', "Hello World", "https://example.com"
        )

    def test_not_contains_assertion_fails(self) -> None:
        assert not BrowserTestProvider._check_assertion(
            'not contains "Hello"', "Hello World", "https://example.com"
        )

    def test_url_contains_assertion_passes(self) -> None:
        assert BrowserTestProvider._check_assertion(
            'url contains "dashboard"', "page text", "https://example.com/dashboard"
        )

    def test_url_contains_assertion_fails(self) -> None:
        assert not BrowserTestProvider._check_assertion(
            'url contains "settings"', "page text", "https://example.com/dashboard"
        )

    def test_default_substring_check(self) -> None:
        assert BrowserTestProvider._check_assertion("Hello", "Hello World", "https://example.com")


class TestBrowserTestProviderSendFollowup:
    async def test_send_followup_executes_command(self, provider: BrowserTestProvider) -> None:
        mock = _mock_run_cmd()
        with patch.object(provider, "_run_cmd", mock):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        mock.reset_mock()
        with patch.object(provider, "_run_cmd", mock):
            await provider.send_followup(handle, "Click the button")

        mock.assert_called_once()

    async def test_send_followup_raises_for_unknown_session(
        self, provider: BrowserTestProvider
    ) -> None:
        handle = SessionHandle(session_id="unknown", provider="browser-test")
        with pytest.raises(BrowserTestError, match="not found"):
            await provider.send_followup(handle, "message")


class TestBrowserTestProviderGetStatus:
    async def test_get_status_returns_stopped_for_unknown(
        self, provider: BrowserTestProvider
    ) -> None:
        handle = SessionHandle(session_id="unknown", provider="browser-test")
        status = await provider.get_status(handle)
        assert status == SessionStatus.STOPPED

    async def test_get_status_returns_completed_after_session(
        self, provider: BrowserTestProvider
    ) -> None:
        with patch.object(provider, "_run_cmd", _mock_run_cmd()):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        status = await provider.get_status(handle)
        assert status == SessionStatus.COMPLETED


class TestBrowserTestProviderStop:
    async def test_stop_closes_session(self, provider: BrowserTestProvider) -> None:
        mock = _mock_run_cmd()
        with patch.object(provider, "_run_cmd", mock):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        mock.reset_mock()
        with patch.object(provider, "_run_cmd", mock):
            await provider.stop(handle)

        # Should have called close
        assert any("close" in str(c) for c in mock.call_args_list)

    async def test_stop_noop_for_unknown(self, provider: BrowserTestProvider) -> None:
        handle = SessionHandle(session_id="unknown", provider="browser-test")
        await provider.stop(handle)  # Should not raise


class TestNormalizeCommand:
    """Tests for _normalize_command — lowercasing + alias resolution."""

    # -- Lowercasing: agent-browser commands are all lowercase ---------------
    def test_lowercase_passthrough(self) -> None:
        assert _normalize_command("open") == "open"

    def test_uppercase_lowered(self) -> None:
        assert _normalize_command("Click") == "click"

    def test_mixed_case_lowered(self) -> None:
        assert _normalize_command("ScreenShot") == "screenshot"

    # -- Alias resolution: common synonyms → canonical CLI names -------------
    def test_navigate_alias(self) -> None:
        assert _normalize_command("Navigate") == "open"

    def test_goto_alias(self) -> None:
        assert _normalize_command("goto") == "open"

    def test_visit_alias(self) -> None:
        assert _normalize_command("Visit") == "open"

    def test_enter_alias(self) -> None:
        assert _normalize_command("enter") == "fill"

    def test_tap_alias(self) -> None:
        assert _normalize_command("Tap") == "click"

    def test_pause_alias(self) -> None:
        assert _normalize_command("pause") == "wait"

    def test_capture_alias(self) -> None:
        assert _normalize_command("Capture") == "screenshot"

    def test_refresh_alias(self) -> None:
        assert _normalize_command("refresh") == "reload"

    # -- Unknown commands pass through unchanged (lowered) -------------------
    def test_unknown_command_passthrough(self) -> None:
        assert _normalize_command("foobar") == "foobar"


class TestInstructionNormalization:
    """Integration: instructions with aliased commands resolve correctly."""

    async def test_navigate_instruction_calls_open(self, provider: BrowserTestProvider) -> None:
        """'Navigate https://...' in instructions should call 'open', not 'Navigate'."""
        task = _make_task(
            description=json.dumps(
                {
                    "target_url": "https://example.com",
                    "instructions": "Navigate https://example.com/login",
                    "assertions": ['contains "Welcome"'],
                    "timeout_seconds": 30,
                }
            )
        )
        mock = _mock_run_cmd()
        with patch.object(provider, "_run_cmd", mock):
            await provider.start_session(task, "/tmp/work")

        # Find the call that used the normalized command (not "Navigate")
        cmd_calls = [c for c in mock.call_args_list if len(c.args) >= 2 and c.args[1] == "open"]
        # At least 2 "open" calls: initial open + the Navigate instruction
        assert len(cmd_calls) >= 2
