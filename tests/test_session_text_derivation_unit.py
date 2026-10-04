"""Unit tests for :mod:`neura.telemetry.session_text_derivation` that need no database.

The projection itself is covered against Timescale in
``tests/test_telemetry_session_text_integration.py`` (opt-in, skipped unless
``TELEMETRY_TEST_DATABASE_URL`` is set); what is pure lives here so it runs
in every CI pass.
"""

from __future__ import annotations

import asyncpg

import neura.telemetry.session_text_derivation as std
from neura.telemetry.rule_fingerprint import fingerprint
from neura.telemetry.session_text import EXTRACTION_VERSION, project_event

#: A Claude main session is named by a UUID; a subagent by its hex ``agentId``.
CLAUDE_MAIN_ID = "6f1c2a3b-4d5e-4f60-8a71-92b3c4d5e6f7"
CLAUDE_AGENT_ID = "a1b2c3d4e5f6a7b8d"


def _session(tool: str, kind: str, parent: str | None, external_id: str = "s") -> std.TextSession:
    return std.TextSession(
        id="00000000-0000-0000-0000-000000000001",
        user_id="u",
        tool=tool,
        external_session_id=external_id,
        kind=kind,
        parent_external_id=parent,
    )


def test_connection_errors_are_told_apart() -> None:
    assert std._is_connection_error(asyncpg.ConnectionDoesNotExistError("x"))
    assert std._is_connection_error(asyncpg.InterfaceError("connection is closed"))
    assert std._is_connection_error(ConnectionResetError())
    assert std._is_connection_error(asyncpg.AdminShutdownError("x"))
    assert not std._is_connection_error(asyncpg.QueryCanceledError("statement timeout"))
    assert not std._is_connection_error(asyncpg.DataError("invalid input"))
    assert not std._is_connection_error(RuntimeError("x"))


class TestTextSessionContext:
    def test_codex_user_fork_keeps_human_attribution(self) -> None:
        """A Codex ``human_root`` with a parent is a user fork, not a subagent."""
        s = _session("codex", "human_root", "parent-thread")
        assert s.context.is_child is False
        assert s.context_key == "codex:0:0"

    def test_claude_subagent_with_human_root_kind_is_a_child(self) -> None:
        s = _session("claude", "human_root", "parent-session", CLAUDE_AGENT_ID)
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
        assert [u.speaker for u in project_event("user_message", line, s.context)] == ["human"]

    def test_claude_spawned_kind_is_a_child_whatever_its_name(self) -> None:
        assert _session("claude", "spawned_subagent", None, CLAUDE_MAIN_ID).context.is_child

    def test_codex_spawned_subagent_is_a_child(self) -> None:
        assert _session("codex", "spawned_subagent", "parent-thread").context.is_child


def test_derivation_rules_are_pinned_to_the_extraction_version() -> None:
    """Changed what the derivation feeds extraction? Bump EXTRACTION_VERSION, then re-pin.

    ``_EVENTS_SQL`` prefilters which lines reach :func:`project_event`,
    ``_CODEX_COPY_TYPES`` / ``_CHILD_KINDS`` decide which lines are a fork's
    copies and which roots are provisional, and ``TextSession.context``
    decides human vs parent-agent attribution. They live outside
    :mod:`~neura.telemetry.session_text`, so its fingerprint does not see
    them; stored sessions are only re-projected when the rule version moves.
    """
    assert (
        EXTRACTION_VERSION,
        fingerprint(
            std._EVENTS_SQL, std._CODEX_COPY_TYPES, std._CHILD_KINDS, std.TextSession, std._UUID_RE
        ),
    ) == ("6", "fd33d1d1b00c8708")
