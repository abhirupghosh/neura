from __future__ import annotations

from datetime import UTC, datetime, timedelta

from neura.telemetry.attention import (
    Touch,
    build_space,
    count_bursts,
    uniqueness_weight,
)


def _t(seconds: int) -> datetime:
    return datetime(2026, 8, 19, tzinfo=UTC) + timedelta(seconds=seconds)


def test_burst_collapses_rapid_edits() -> None:
    times = [_t(0), _t(10), _t(20), _t(40), _t(80)]
    assert count_bursts(times) == 1


def test_gap_over_90s_starts_a_new_burst() -> None:
    times = [_t(0), _t(20), _t(200), _t(210)]
    assert count_bursts(times) == 2


def test_session_bursts_raise_weight_more_than_one_burst() -> None:
    one = uniqueness_weight(bursts=1, sessions=1)
    three = uniqueness_weight(bursts=3, sessions=1)
    assert three == 3 * one
    spread = uniqueness_weight(bursts=4, sessions=4)
    stacked = uniqueness_weight(bursts=4, sessions=1)
    assert spread > stacked


def test_build_space_splits_code_and_memory_trees() -> None:
    touches = [
        Touch("src/main.py", "file", "edit", _t(0), "s1"),
        Touch("src/main.py", "file", "edit", _t(5), "s1"),
        Touch("src/main.py", "file", "edit", _t(400), "s1"),
        Touch("src/util.py", "file", "read", _t(10), "s1"),
        Touch("proj/MEMORY.md", "memory", "inject", _t(0), "s1"),
        Touch("proj/topic.md", "memory", "read", _t(50), "s1"),
    ]
    space = build_space(touches)
    assert space["files"] == 2
    assert space["memory_files"] == 2
    src = space["code"]["children"][0]["children"]
    main = next(child for child in src if child["name"] == "main.py")
    assert main["bursts"] == 2
    assert main["edits"] == 3
    assert space["memory"]["children"][0]["name"] == "proj"
