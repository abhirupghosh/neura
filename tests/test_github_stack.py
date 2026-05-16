"""Tests for Graphite-style stacked-PR resolution (NEURA-500 phase 3)."""

from __future__ import annotations

from typing import Any

import pytest

from neura.github.client import OpenPRsIndex
from neura.github.stack import resolve_stack


def _make_pr(
    *,
    number: int,
    head_ref: str,
    base_ref: str,
    title: str | None = None,
    state: str = "open",
    author: str = "alice",
    default_branch: str = "main",
) -> dict[str, Any]:
    """Build a GitHub PR record with the subset of fields the resolver reads."""
    return {
        "number": number,
        "title": title if title is not None else f"PR {number}",
        "state": state,
        "html_url": f"https://github.com/o/r/pull/{number}",
        "user": {"login": author},
        "head": {"ref": head_ref},
        "base": {"ref": base_ref, "repo": {"default_branch": default_branch}},
    }


def _build_index(prs: list[dict[str, Any]]) -> OpenPRsIndex:
    by_head: dict[str, dict[str, Any]] = {}
    by_base: dict[str, list[dict[str, Any]]] = {}
    for pr in prs:
        by_head[pr["head"]["ref"]] = pr
        by_base.setdefault(pr["base"]["ref"], []).append(pr)
    return OpenPRsIndex(by_head_ref=by_head, by_base_ref=by_base, has_more=False)


class _FakeClient:
    """Minimal GitHubClient stand-in for stack-resolution unit tests."""

    def __init__(self, prs: list[dict[str, Any]], queried: dict[str, Any]) -> None:
        self._prs = prs
        self._queried = queried

    async def get_pr_status(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        return self._queried

    async def list_open_prs_index(self, owner: str, repo: str) -> OpenPRsIndex:
        return _build_index(self._prs)


@pytest.mark.asyncio
async def test_five_pr_chain_query_middle_returns_all_five_in_order() -> None:
    chain = [
        _make_pr(number=10, head_ref="b/a", base_ref="main"),
        _make_pr(number=11, head_ref="b/b", base_ref="b/a"),
        _make_pr(number=12, head_ref="b/c", base_ref="b/b"),
        _make_pr(number=13, head_ref="b/d", base_ref="b/c"),
        _make_pr(number=14, head_ref="b/e", base_ref="b/d"),
    ]
    fake = _FakeClient(prs=chain, queried=chain[2])

    result = await resolve_stack(fake, "o", "r", 12)  # type: ignore[arg-type]

    assert [e.number for e in result.entries] == [10, 11, 12, 13, 14]
    assert [e.position for e in result.entries] == [0, 1, 2, 3, 4]
    assert [e.is_current for e in result.entries] == [False, False, True, False, False]
    assert result.default_branch == "main"
    assert result.truncated_parents is False
    assert result.truncated_children is False


@pytest.mark.asyncio
async def test_three_pr_chain_query_tip_returns_all_three() -> None:
    chain = [
        _make_pr(number=20, head_ref="x/a", base_ref="main"),
        _make_pr(number=21, head_ref="x/b", base_ref="x/a"),
        _make_pr(number=22, head_ref="x/c", base_ref="x/b"),
    ]
    fake = _FakeClient(prs=chain, queried=chain[-1])

    result = await resolve_stack(fake, "o", "r", 22)  # type: ignore[arg-type]

    assert [e.number for e in result.entries] == [20, 21, 22]
    assert result.entries[-1].is_current is True
    assert result.entries[-1].position == 2


@pytest.mark.asyncio
async def test_lone_pr_with_main_base_and_no_children_returns_single_entry() -> None:
    only = _make_pr(number=42, head_ref="feat/lone", base_ref="main")
    fake = _FakeClient(prs=[only], queried=only)

    result = await resolve_stack(fake, "o", "r", 42)  # type: ignore[arg-type]

    assert len(result.entries) == 1
    assert result.entries[0].number == 42
    assert result.entries[0].is_current is True
    assert result.entries[0].position == 0
    assert result.truncated_parents is False
    assert result.truncated_children is False


@pytest.mark.asyncio
async def test_branching_returns_lowest_numbered_child_and_flags_truncation() -> None:
    chain = [
        _make_pr(number=30, head_ref="root/a", base_ref="main"),
        _make_pr(number=31, head_ref="branch/x", base_ref="root/a"),
        _make_pr(number=32, head_ref="branch/y", base_ref="root/a"),  # sibling
    ]
    fake = _FakeClient(prs=chain, queried=chain[0])

    result = await resolve_stack(fake, "o", "r", 30)  # type: ignore[arg-type]

    assert [e.number for e in result.entries] == [30, 31]
    assert result.truncated_children is True


@pytest.mark.asyncio
async def test_cycle_guard_stops_walk_no_infinite_loop() -> None:
    # A's base = B's head AND B's base = A's head — pathological pair.
    a = _make_pr(number=50, head_ref="ref-a", base_ref="ref-b")
    b = _make_pr(number=51, head_ref="ref-b", base_ref="ref-a")
    fake = _FakeClient(prs=[a, b], queried=a)

    result = await resolve_stack(fake, "o", "r", 50, max_depth=10)  # type: ignore[arg-type]

    numbers = [e.number for e in result.entries]
    # Must terminate; current PR is included; no PR appears twice.
    assert 50 in numbers
    assert len(numbers) == len(set(numbers))
    # Cycle is detected on either walk direction.
    assert result.truncated_parents or result.truncated_children


@pytest.mark.asyncio
async def test_parent_closed_or_merged_stops_walk_without_truncation_flag() -> None:
    # PR 60 has base=feat/closed-base which no open PR matches → walk stops cleanly.
    current = _make_pr(number=60, head_ref="feat/current", base_ref="feat/closed-base")
    fake = _FakeClient(prs=[current], queried=current)

    result = await resolve_stack(fake, "o", "r", 60)  # type: ignore[arg-type]

    assert [e.number for e in result.entries] == [60]
    assert result.truncated_parents is False
    assert result.truncated_children is False


@pytest.mark.asyncio
async def test_max_depth_stress_30_pr_chain_returns_26_entries_truncated() -> None:
    # Build a 30-PR chain rooted at main. Query the tip.
    chain: list[dict[str, Any]] = []
    chain.append(_make_pr(number=100, head_ref="b/0", base_ref="main"))
    for i in range(1, 30):
        chain.append(_make_pr(number=100 + i, head_ref=f"b/{i}", base_ref=f"b/{i - 1}"))
    tip = chain[-1]
    fake = _FakeClient(prs=chain, queried=tip)

    result = await resolve_stack(fake, "o", "r", tip["number"], max_depth=25)  # type: ignore[arg-type]

    # Current + 25 walked parents = 26 entries.
    assert len(result.entries) == 26
    assert result.entries[-1].is_current is True
    assert result.truncated_parents is True
    assert result.truncated_children is False


@pytest.mark.asyncio
async def test_default_branch_other_than_main_is_respected() -> None:
    # Repo default branch is "trunk", not "main".
    root = _make_pr(number=70, head_ref="b/a", base_ref="trunk", default_branch="trunk")
    mid = _make_pr(number=71, head_ref="b/b", base_ref="b/a", default_branch="trunk")
    fake = _FakeClient(prs=[root, mid], queried=mid)

    result = await resolve_stack(fake, "o", "r", 71)  # type: ignore[arg-type]

    assert result.default_branch == "trunk"
    assert [e.number for e in result.entries] == [70, 71]


@pytest.mark.asyncio
async def test_two_pr_chain_query_root_walks_children_only() -> None:
    chain = [
        _make_pr(number=80, head_ref="b/a", base_ref="main"),
        _make_pr(number=81, head_ref="b/b", base_ref="b/a"),
    ]
    fake = _FakeClient(prs=chain, queried=chain[0])

    result = await resolve_stack(fake, "o", "r", 80)  # type: ignore[arg-type]

    assert [e.number for e in result.entries] == [80, 81]
    assert result.entries[0].is_current is True
    assert result.entries[0].position == 0
