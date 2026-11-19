"""Tests for :mod:`neura.reviews.pr_meta_backfill` with GitHub and the cache mocked."""

from __future__ import annotations

import asyncio
from typing import Any

from neura.reviews.pr_meta_backfill import PrMetaBackfill

REPO = "abhirupghosh/platform"


def _pr(number: int = 7, **over: Any) -> dict[str, Any]:
    base = {
        "number": number,
        "title": "feat: inbox",
        "body": "## Summary",
        "state": "open",
        "draft": False,
        "user": {"login": "dev", "avatar_url": "https://a/x.png"},
        "head": {"ref": "feat/inbox", "sha": "d" * 40},
        "base": {"ref": "main", "repo": {"full_name": REPO}},
        "additions": 10,
        "deletions": 2,
        "changed_files": 3,
        "html_url": f"https://github.com/{REPO}/pull/{number}",
        "updated_at": "2026-11-18T01:00:00Z",
    }
    return {**base, **over}


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_fetches_and_upserts_an_unlinked_row() -> None:
    upserts: list[dict[str, Any]] = []

    async def fetch(repo: str, number: int):
        assert (repo, number) == (REPO.lower(), 7)
        return _pr()

    async def upsert(**kw: Any) -> None:
        upserts.append(kw)

    bf = PrMetaBackfill(fetch, upsert)
    assert bf.schedule(REPO, 7) is True
    await bf.wait_idle()
    (row,) = upserts
    assert row["project_id"] is None and row["repo_full_name"] == REPO and row["pr_number"] == 7
    # A newer webhook snapshot of the row is never replaced by this fetch.
    assert row["only_if_newer"] is True
    assert row["title"] == "feat: inbox" and row["author_login"] == "dev"
    assert row["head_sha"] == "d" * 40 and row["head_branch"] == "feat/inbox"
    assert (row["additions"], row["deletions"]) == (10, 2)


async def test_each_pr_is_tried_once_per_cooldown_success_or_failure() -> None:
    clock = _Clock()
    calls: list[int] = []

    async def fetch(repo: str, number: int):
        calls.append(number)
        if number == 8:
            raise RuntimeError("github down")
        return _pr(number)

    async def upsert(**kw: Any) -> None:
        return None

    bf = PrMetaBackfill(fetch, upsert, cooldown_seconds=60, clock=clock)
    assert bf.schedule(REPO, 7) and bf.schedule(REPO, 8)
    await bf.wait_idle()
    # No retry storm: neither a success nor a failure is fetched again inside the cooldown.
    assert not bf.schedule(REPO, 7) and not bf.schedule(REPO.upper(), 8)
    clock.now += 61
    assert bf.schedule(REPO, 8)
    await bf.wait_idle()
    assert calls == [7, 8, 8]


async def test_concurrency_and_queue_are_bounded() -> None:
    gate = asyncio.Event()
    running = 0
    peak = 0

    async def fetch(repo: str, number: int):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await gate.wait()
        running -= 1
        return None

    async def upsert(**kw: Any) -> None:
        raise AssertionError("missing PRs are not upserted")

    bf = PrMetaBackfill(fetch, upsert, max_concurrency=2, max_pending=3)
    assert [bf.schedule(REPO, n) for n in range(1, 6)] == [True, True, True, False, False]
    assert not bf.schedule(REPO, 1)  # already in flight
    await asyncio.sleep(0)
    gate.set()
    await bf.wait_idle()
    assert peak == 2 and bf.pending == 0


async def test_a_pr_from_another_repo_is_not_written() -> None:
    upserts: list[dict[str, Any]] = []

    async def fetch(repo: str, number: int):
        return _pr(base={"ref": "main", "repo": {"full_name": "someone/else"}})

    async def upsert(**kw: Any) -> None:
        upserts.append(kw)

    bf = PrMetaBackfill(fetch, upsert)
    bf.schedule(REPO, 7)
    await bf.wait_idle()
    assert upserts == []


async def test_upsert_failure_is_swallowed() -> None:
    async def fetch(repo: str, number: int):
        return _pr()

    async def upsert(**kw: Any) -> None:
        raise RuntimeError("db down")

    bf = PrMetaBackfill(fetch, upsert)
    bf.schedule(REPO, 7)
    await bf.wait_idle()
    assert bf.pending == 0
