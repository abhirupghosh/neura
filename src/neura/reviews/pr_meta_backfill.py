"""Background backfill of PR metadata the Reviews UI needs but the GitHub cache lacks.

The review tables know a PR only by repo and number. Title, author, branches,
size, state and head SHA come from the ``github_prs`` cache, which only holds
PRs of repos linked to a project (or seen by a webhook). When the Reviews inbox
or panel meets a reviewed PR that the cache has never seen, it calls
:meth:`PrMetaBackfill.schedule`: the PR is fetched with the GitHub App
installation token (``pull_requests: read``) and upserted as an unlinked row
(``project_id`` NULL), so the next load shows it.

Never blocks the request that asked: ``schedule`` only starts a task. Bounded:
at most ``max_concurrency`` fetches run at once and at most ``max_pending``
are queued; every PR is tried at most once per ``cooldown_seconds``, success or
failure, so a missing or private PR cannot cause a retry storm.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import structlog

log = structlog.get_logger(__name__)

FetchPr = Callable[[str, int], Awaitable[Mapping[str, Any] | None]]
UpsertPr = Callable[..., Awaitable[Any]]

DEFAULT_MAX_CONCURRENCY = 2
DEFAULT_MAX_PENDING = 25
DEFAULT_COOLDOWN_SECONDS = 15 * 60.0


class PrMetaBackfill:
    def __init__(
        self,
        fetch_pr: FetchPr,
        upsert: UpsertPr,
        *,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        max_pending: int = DEFAULT_MAX_PENDING,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch_pr
        self._upsert = upsert
        self._sem = asyncio.Semaphore(max_concurrency)
        self._max_pending = max_pending
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._last_try: dict[tuple[str, int], float] = {}
        self._tasks: dict[tuple[str, int], asyncio.Task[None]] = {}

    @property
    def pending(self) -> int:
        return len(self._tasks)

    def schedule(self, repo: str, pr_number: int) -> bool:
        """Start a background fetch for one PR; False when skipped (busy, cooling down)."""
        key = (repo.lower(), int(pr_number))
        if key in self._tasks or len(self._tasks) >= self._max_pending:
            return False
        now = self._clock()
        last = self._last_try.get(key)
        if last is not None and now - last < self._cooldown:
            return False
        self._last_try[key] = now
        if len(self._last_try) > 10_000:
            # Forget the oldest attempts; their cooldowns have long passed.
            for stale in sorted(self._last_try, key=self._last_try.__getitem__)[:5_000]:
                self._last_try.pop(stale, None)
        task = asyncio.get_running_loop().create_task(self._run(*key))
        self._tasks[key] = task
        task.add_done_callback(lambda _t, k=key: self._tasks.pop(k, None))
        return True

    async def wait_idle(self) -> None:
        """Wait for every scheduled fetch (tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks.values()), return_exceptions=True)

    async def _run(self, repo: str, pr_number: int) -> None:
        from neura.github.sync import _map_pr_fields

        async with self._sem:
            try:
                pr = await self._fetch(repo, pr_number)
                if not pr or int(pr.get("number") or 0) != pr_number:
                    log.info("reviews.pr_backfill_missing", repo=repo, pr=pr_number)
                    return
                base_repo = ((pr.get("base") or {}).get("repo") or {}).get("full_name")
                full_name = base_repo if isinstance(base_repo, str) and base_repo else repo
                if full_name.lower() != repo:
                    log.warning("reviews.pr_backfill_repo_mismatch", repo=repo, got=full_name)
                    return
                # A webhook may have written a newer snapshot while this fetch
                # was queued: never replace it with this older response.
                await self._upsert(
                    project_id=None,
                    repo_full_name=full_name,
                    pr_number=pr_number,
                    only_if_newer=True,
                    **_map_pr_fields(dict(pr)),
                )
                log.info("reviews.pr_backfilled", repo=repo, pr=pr_number)
            except Exception:
                log.warning("reviews.pr_backfill_failed", repo=repo, pr=pr_number, exc_info=True)


_DEFAULT: PrMetaBackfill | None = None


def default_pr_meta_backfill(github_pr_repo: Any) -> PrMetaBackfill | None:
    """The process-wide backfill over the App's installation tokens, or None without a cache."""
    global _DEFAULT
    if github_pr_repo is None:
        return None
    if _DEFAULT is None:
        from neura.reviews.intake import default_installation_resolver, github_fetchers

        fetch_pr, _ = github_fetchers(default_installation_resolver())
        _DEFAULT = PrMetaBackfill(fetch_pr, github_pr_repo.upsert)
    return _DEFAULT


__all__ = ["PrMetaBackfill", "default_pr_meta_backfill"]
