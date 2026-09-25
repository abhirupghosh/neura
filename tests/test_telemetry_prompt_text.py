"""Unit tests for :mod:`neura.telemetry.prompt_text` (page-bounded full prompt text)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from neura.telemetry.prompt_text import PromptRef, cap, latest_before, match_full_texts

T = datetime(2026, 9, 20, 10, tzinfo=UTC)


def _ev(sid: str, at: datetime, content) -> dict:
    return {"session_id": sid, "occurred_at": at, "payload": {"userType": "external",
            "message": {"content": content}}}  # fmt: skip


def test_matches_by_preview_then_nearest_and_skips_non_human():
    refs = [
        PromptRef("s1", 1, T, "claude", "second prompt"),
        PromptRef("s2", 1, T, "claude", None),
        PromptRef("s3", 1, T, "claude", "x"),
    ]
    rows = [
        _ev("s1", T, "first prompt"),  # nearest, but preview differs
        _ev("s1", T + timedelta(seconds=1), "second prompt"),
        _ev("s2", T + timedelta(seconds=1), "nearest"),
        _ev("s2", T + timedelta(seconds=2), "further"),
        _ev("s2", T, [{"type": "tool_result", "content": "ok"}]),
        _ev("s3", T, "<task-notification>injected"),  # not a human prompt
        _ev("s3", T + timedelta(seconds=5), "outside window"),
    ]
    out = match_full_texts(refs, rows, limit=100)
    assert out[("s1", 1)].text == "second prompt"
    assert out[("s2", 1)].text == "nearest"
    assert ("s3", 1) not in out


def test_cap_and_truncation_flag():
    assert cap("abc", 5).truncated is False
    c = cap("a" * 10, 4)
    assert c.text == "aaaa" and c.truncated is True
    out = match_full_texts([PromptRef("s", 1, T, "claude")], [_ev("s", T, "y" * 50)], limit=20)
    assert len(out[("s", 1)].text) == 20 and out[("s", 1)].truncated


def test_latest_before_picks_closest_preceding_prompt():
    prompts = [
        {"session_id": "a", "prompt_index": 1, "occurred_at": T - timedelta(hours=3)},
        {"session_id": "b", "prompt_index": 4, "occurred_at": T - timedelta(hours=1)},
        {"session_id": "a", "prompt_index": 2, "occurred_at": T + timedelta(hours=1)},
        {"session_id": "z", "prompt_index": 1, "occurred_at": T - timedelta(minutes=1)},
    ]
    assert latest_before(prompts, ["a", "b"], T)["prompt_index"] == 4
    assert latest_before(prompts, ["a"], T)["prompt_index"] == 1
    assert latest_before(prompts, ["a"], None)["prompt_index"] == 2
    assert latest_before(prompts, ["a"], T - timedelta(days=1)) is None
