"""Unit tests for ticket_id parse/format helpers (Phase C)."""

from __future__ import annotations

import pytest

from neura.agent_orchestrator.ticket_id import (
    format_github_ticket_id,
    parse_github_ticket_id,
    resolve_ticket_id,
)


def test_format_github_ticket_id() -> None:
    assert format_github_ticket_id("abhirupghosh", "neura", 42) == (
        "abhirupghosh/neura#42"
    )
    assert format_github_ticket_id("o", "r", "7") == "o/r#7"


def test_format_github_ticket_id_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        format_github_ticket_id("", "r", 1)
    with pytest.raises(ValueError):
        format_github_ticket_id("o", "", 1)
    with pytest.raises(ValueError):
        format_github_ticket_id("o", "r", 0)


def test_parse_github_ticket_id() -> None:
    ref = parse_github_ticket_id("abhirupghosh/neura#42")
    assert ref is not None
    assert ref.owner == "abhirupghosh"
    assert ref.repo == "neura"
    assert ref.number == 42
    assert ref.repo_full_name == "abhirupghosh/neura"
    assert ref.ticket_id == "abhirupghosh/neura#42"


@pytest.mark.parametrize(
    "raw",
    [
        "NEURA-42",
        "NEU-1",
        "uuid-looking-string",
        "owner/repo",
        "owner/repo#",
        "owner/repo#abc",
        "",
        "  ",
        None,
    ],
)
def test_parse_github_ticket_id_non_github(raw: str | None) -> None:
    assert parse_github_ticket_id(raw) is None  # type: ignore[arg-type]


def test_resolve_ticket_id_prefers_ticket_id() -> None:
    assert resolve_ticket_id("owner/repo#1", "NEURA-1") == "owner/repo#1"
    assert resolve_ticket_id(None, "NEURA-1") == "NEURA-1"
    assert resolve_ticket_id("  x  ", None) == "x"


def test_resolve_ticket_id_required() -> None:
    with pytest.raises(ValueError):
        resolve_ticket_id(None, None)
    assert resolve_ticket_id(None, None, required=False) is None
