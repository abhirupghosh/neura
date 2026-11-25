"""Unit tests for :mod:`neura.telemetry.session_text_derivation` that need no database.

The projection itself is exercised against Timescale in
``tests/test_telemetry_session_text_integration.py``; these pin the pure
pieces that suite would otherwise only reach when a test database is set.
"""

from __future__ import annotations

import asyncpg
import pytest

import neura.telemetry.session_prompt as session_prompt
import neura.telemetry.session_text as session_text
import neura.telemetry.session_text_derivation as std
from neura.telemetry.rule_fingerprint import fingerprint
from neura.telemetry.session_text import EXTRACTION_VERSION
from neura.telemetry.session_text_derivation import TextSession, UnitRow

#: A Claude main session is named by a UUID; a subagent by its hex ``agentId``.
CLAUDE_MAIN_ID = "6f1c2a3b-4d5e-4f60-8a71-92b3c4d5e6f7"
CLAUDE_AGENT_ID = "a1b2c3d4e5f6a7b8d"


def test_connection_errors_are_told_apart() -> None:
    assert std.is_connection_error(asyncpg.ConnectionDoesNotExistError("x"))
    assert std.is_connection_error(asyncpg.InterfaceError("connection is closed"))
    assert std.is_connection_error(ConnectionResetError())
    assert std.is_connection_error(asyncpg.AdminShutdownError("x"))
    assert not std.is_connection_error(asyncpg.QueryCanceledError("statement timeout"))
    assert not std.is_connection_error(asyncpg.DataError("invalid input"))
    assert not std.is_connection_error(RuntimeError("x"))


def _session(tool: str, kind: str, parent: str | None, external_id: str = "ext") -> TextSession:
    return TextSession(
        id="00000000-0000-0000-0000-000000000001",
        user_id="u",
        tool=tool,
        external_session_id=external_id,
        kind=kind,
        parent_external_id=parent,
    )


class TestSessionContext:
    """Review round 3: who a fork's prompts are attributed to."""

    def test_codex_user_fork_keeps_human_prompts(self) -> None:
        """A Codex ``human_root`` naming a parent is a user fork, not a subagent."""
        s = _session("codex", "human_root", "parent-ext")
        assert s.context.is_child is False
        assert s.context.agent_driven is False
        assert s.context_key == "codex:0:0"

    def test_claude_subagent_naming_a_parent_is_a_child(self) -> None:
        s = _session("claude", "human_root", "parent-ext", CLAUDE_AGENT_ID)
        assert s.context.is_child is True
        assert s.context_key == "claude:1:0"

    def test_claude_main_session_naming_a_parent_keeps_human_attribution(self) -> None:
        """A quoted ``<source_thread_id>`` sets a parent on a UUID-named main session.

        Ingest reads that tag from free text, so it is not proof of a subagent:
        the person typing in the main session is still the human speaker.
        """
        s = _session("claude", "human_root", "abc123", CLAUDE_MAIN_ID)
        assert s.context.is_child is False
        assert s.context_key == "claude:0:0"
        line = {
            "type": "user",
            "userType": "external",
            "message": {"content": "how does codex delegation work?"},
        }
        units = session_text.project_event("user_message", line, s.context)
        assert [u.speaker for u in units] == ["human"]

    def test_claude_spawned_kind_is_a_child_whatever_its_name(self) -> None:
        assert _session("claude", "spawned_subagent", None, CLAUDE_MAIN_ID).context.is_child

    def test_codex_spawned_subagent_is_a_child(self) -> None:
        s = _session("codex", "spawned_subagent", "parent-ext")
        assert s.context.is_child is True
        assert s.context_key == "codex:1:0"

    def test_codex_fork_prompt_is_stored_as_human(self) -> None:
        payload = {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "now try the other approach"}],
            },
        }
        ctx = _session("codex", "human_root", "parent-ext").context
        units = session_text.project_event("user_message", payload, ctx)
        assert [(u.speaker, u.text) for u in units] == [("human", "now try the other approach")]


class TestRulesLiveWithTheExtraction:
    """Review round 3: the SQL prefilter and copy / child rules are fingerprinted."""

    def test_events_query_applies_the_pinned_filter(self) -> None:
        assert session_text.TEXT_EVENT_FILTER_SQL in std._EVENTS_SQL

    def test_copy_and_child_rules_come_from_the_extraction_module(self) -> None:
        assert std.CODEX_COPY_TYPES is session_text.CODEX_COPY_TYPES
        assert std.CHILD_KINDS is session_text.CHILD_KINDS
        assert not hasattr(std, "_CODEX_COPY_TYPES") and not hasattr(std, "_CHILD_KINDS")


class TestUnitRow:
    def test_columns_follow_the_row(self) -> None:
        assert UnitRow._fields == std._UNIT_COLUMNS
        assert std._UNIT_COLUMNS[-1] == "redaction_hits"
        placeholders = std._UPSERT_UNIT_SQL.split("VALUES (")[1].split(")")[0]
        assert placeholders.count("$") == len(UnitRow._fields)
        assert "$1::uuid" in placeholders and "$4::uuid" in placeholders


@pytest.mark.parametrize(
    ("deadline", "past"),
    [(None, False), (0.0, True), (float("inf"), False)],
)
def test_past_deadline(deadline: float | None, past: bool) -> None:
    assert std._past(deadline) is past


def test_session_context_rule_is_pinned_to_the_extraction_version() -> None:
    """Changed who a session's prompts are attributed to? Bump EXTRACTION_VERSION, then re-pin.

    ``TextSession.context`` delegates to :func:`session_prompt.session_prompt_context`.
    That rule (and the UUID shape that tells a Claude main session from a
    subagent) decides human vs parent-agent attribution. It lives outside
    :mod:`~neura.telemetry.session_text`, so
    :func:`~neura.telemetry.session_text.extraction_fingerprint` does not see
    it; stored sessions are only re-projected when the rule version moves.
    """
    assert (
        EXTRACTION_VERSION,
        fingerprint(std.TextSession, session_prompt.session_prompt_context),
    ) == (
        "7",
        "3b105394897e9dc2",
    )
