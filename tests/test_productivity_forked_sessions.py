"""Unit coverage for forked-transcript dedup wiring (no database).

The copy test itself is SQL and is exercised against Timescale in
``test_productivity_forked_sessions_integration.py``; this checks that every
per-session input is loaded with the copied event ids excluded.
"""

from __future__ import annotations

from typing import Any

from neura.telemetry import productivity_derivation as pd
from neura.telemetry.productivity import SessionInput


async def test_copied_event_ids_are_excluded_from_every_loader(monkeypatch):
    seen: dict[str, Any] = {}

    async def fake_sessions(_c, ids):
        return [SessionInput(id=i, user_id="u", tool="claude") for i in ids]

    async def fake_previous(_c, _ids):
        return {}

    async def fake_copied(_c, ids):
        seen["copied_for"] = list(ids)
        return ["e-copy-1", "e-copy-2"]

    def recorder(name: str, value: Any):
        async def _load(_c, _ids, exclude=()):
            seen[name] = list(exclude)
            return value

        return _load

    async def fake_write(_c, _facts, _questions):
        return None

    monkeypatch.setattr(pd, "load_sessions", fake_sessions)
    monkeypatch.setattr(pd, "load_previous_spans", fake_previous)
    monkeypatch.setattr(pd, "load_copied_event_ids", fake_copied)
    monkeypatch.setattr(pd, "load_user_lines", recorder("lines", {}))
    monkeypatch.setattr(pd, "load_active_minutes", recorder("minutes", {}))
    monkeypatch.setattr(pd, "load_questions", recorder("questions", {}))
    monkeypatch.setattr(pd, "write_session_facts", fake_write)

    result = await pd.derive_session_batch(object(), ["s-fork"])

    assert seen["copied_for"] == ["s-fork"]
    assert seen["lines"] == seen["minutes"] == seen["questions"] == ["e-copy-1", "e-copy-2"]
    assert result.copied_lines == 2 and result.sessions == 1


async def test_no_sessions_means_no_copy_lookup():
    assert await pd.load_copied_event_ids(object(), []) == []
    assert await pd.list_fork_candidates(object(), []) == []
