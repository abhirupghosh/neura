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
from neura.telemetry.session_text import EXTRACTION_VERSION


def _session(tool: str, kind: str, parent: str | None) -> std.TextSession:
    return std.TextSession(
        id="00000000-0000-0000-0000-000000000001",
        user_id="u",
        tool=tool,
        external_session_id="s",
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
        s = _session("claude", "human_root", "parent-session")
        assert s.context.is_child is True
        assert s.context_key == "claude:1:0"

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
        fingerprint(std._EVENTS_SQL, std._CODEX_COPY_TYPES, std._CHILD_KINDS, std.TextSession),
    ) == ("4", "0951c8d7554bc16e")
