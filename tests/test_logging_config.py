"""Tests for structured logging configuration."""

from __future__ import annotations

import pytest

from neura.logging_config import add_agent_slot, setup_logging


class TestAddAgentSlot:
    def test_adds_slot_when_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_SLOT", "agent-1")
        event_dict: dict = {"event": "test"}
        result = add_agent_slot(None, "info", event_dict)
        assert result["agent_slot"] == "agent-1"

    def test_no_slot_when_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_SLOT", "")
        event_dict: dict = {"event": "test"}
        result = add_agent_slot(None, "info", event_dict)
        assert "agent_slot" not in result

    def test_no_slot_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AGENT_SLOT", raising=False)
        event_dict: dict = {"event": "test"}
        result = add_agent_slot(None, "info", event_dict)
        assert "agent_slot" not in result

    def test_preserves_existing_keys(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AGENT_SLOT", "agent-2")
        event_dict: dict = {"event": "test", "level": "info"}
        result = add_agent_slot(None, "info", event_dict)
        assert result["event"] == "test"
        assert result["level"] == "info"
        assert result["agent_slot"] == "agent-2"


class TestSetupLogging:
    def test_setup_logging_runs_without_error(self) -> None:
        setup_logging("INFO")

    def test_setup_logging_accepts_debug(self) -> None:
        setup_logging("DEBUG")

    def test_tracebacks_render_as_plain_text_without_locals(self) -> None:
        import structlog

        setup_logging("INFO")
        processors = structlog.get_config()["processors"]
        assert structlog.processors.format_exc_info in processors
        assert processors.index(structlog.processors.format_exc_info) < len(processors) - 1

    def test_a_logged_exception_has_its_traceback_but_no_frame_locals(self, monkeypatch) -> None:
        import io
        import json
        import sys

        import structlog

        saved = structlog.get_config()
        buf = io.StringIO()
        monkeypatch.setattr(sys, "stderr", buf)

        def fail() -> None:
            secret = "ghs_TOPSECRETVALUE"  # noqa: F841 - a local the traceback must not show
            raise RuntimeError("boom")

        try:
            setup_logging("INFO")
            try:
                fail()
            except RuntimeError:
                structlog.get_logger("t").exception("failed")
        finally:
            # Later tests must not log into this buffer.
            structlog.configure(**saved)
        line = buf.getvalue().strip().splitlines()[-1]
        record = json.loads(line)
        assert "RuntimeError: boom" in record["exception"]
        assert "ghs_TOPSECRETVALUE" not in line
