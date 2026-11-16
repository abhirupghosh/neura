"""Stacked PRs: which base decides a PR's review policy (owner decision 2 of 2026-11-16).

A Graphite-style stack has its bottom PR on a long-lived branch (``staging``) and every PR above
it based on the branch of the PR below. Today's policy lookup reads a PR's own base branch, so
a child of a ``staging`` PR got the ordinary review. In stack mode the policy follows the stack
root: :func:`policy_base_ref` walks down the stack that :func:`neura.github.stack.resolve_stack`
returns and stops at the first PR whose base is a policy base (``REVIEW_ENSEMBLE_BASES``), else
the bottom PR. A child of a ``staging`` PR therefore gets the staging ensemble, all inline, like
any staging PR, under the same once-per-PR, budget and concurrency rules.

Bounds: :class:`StackResolver` caches every resolution per PR for ``REVIEW_STACK_CACHE_S``
(300 s; a failure for 60 s), keeps at most 512 entries, and passes ``resolve_stack`` its own
maximum depth (25), so one review costs at most one PR read and one paginated open-PR listing
(5 pages), and none when cached. It runs in the worker, never per webhook.

Fallback: when stack mode is off (``REVIEW_STACK_POLICY=off``), there is no installation, the
resolution fails, or the parent walk was truncated (a cycle or the depth cap), the PR's own base
decides, as today, and the failure is logged (``reviews.stack_resolution_failed``).
"""

from __future__ import annotations

import os
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import structlog

from neura.github.stack import StackEntry, StackResolution

log = structlog.get_logger(__name__)

_OFF = frozenset({"off", "0", "false", "no", "disabled"})
CACHE_S = 300.0
FAILURE_CACHE_S = 60.0
MAX_ENTRIES = 512

Resolve = Callable[[int, str, int], Awaitable[StackResolution]]
Pull = Callable[[int, str, int], Awaitable[Mapping[str, Any] | None]]


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get("REVIEW_STACK_POLICY", "on").strip().lower() not in _OFF


DEFAULT_ROOT_BRANCHES = ("main", "master")


def long_lived(base_ref: str | None, env: Mapping[str, str] | None = None) -> bool:
    """True for a branch a stack sits on, never a stacked PR's head: the policy bases and
    ``REVIEW_STACK_ROOT_BRANCHES`` (default ``main,master``). A PR on one needs no stack
    lookup (no GitHub call): it has no parent layer and its own base picks its policy.
    """
    from neura.reviews.review_policy import ensemble_bases

    if not base_ref:
        return False
    env = os.environ if env is None else env
    raw = env.get("REVIEW_STACK_ROOT_BRANCHES")
    roots = (
        tuple(b.strip() for b in raw.split(",") if b.strip())
        if raw is not None and raw.strip()
        else DEFAULT_ROOT_BRANCHES
    )
    return base_ref in roots or base_ref in ensemble_bases(env)


def _cache_s(env: Mapping[str, str] | None = None) -> float:
    env = os.environ if env is None else env
    try:
        value = float(env.get("REVIEW_STACK_CACHE_S", "") or CACHE_S)
    except ValueError:
        return CACHE_S
    return value if value >= 0 else CACHE_S


async def _github_resolve(installation_id: int, repo: str, pr_number: int) -> StackResolution:
    from neura.github.client import GitHubClient
    from neura.github.stack import resolve_stack

    owner, name = repo.split("/", 1)
    async with GitHubClient.from_installation(installation_id) as client:
        # resolve_stack keeps its own maximum depth (25).
        return await resolve_stack(client, owner, name, pr_number)


async def _github_pull(installation_id: int, repo: str, pr_number: int) -> Mapping[str, Any]:
    from neura.github.client import GitHubClient

    owner, name = repo.split("/", 1)
    async with GitHubClient.from_installation(installation_id) as client:
        return await client.get_pr_status(owner, name, pr_number)


class StackResolver:
    """``resolve_stack`` behind a bounded per-PR cache (see the module docstring)."""

    def __init__(
        self,
        resolve: Resolve | None = None,
        *,
        pull: Pull | None = None,
        ttl_s: float | None = None,
        failure_ttl_s: float = FAILURE_CACHE_S,
        max_entries: int = MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._resolve = resolve or _github_resolve
        self._pull = pull or _github_pull
        self._ttl = _cache_s() if ttl_s is None else ttl_s
        self._failure_ttl = failure_ttl_s
        self._max = max_entries
        self._clock = clock
        self._cache: OrderedDict[tuple[str, int], tuple[float, StackResolution | None]] = (
            OrderedDict()
        )
        self.calls = 0

    async def resolve(
        self, installation_id: int, repo: str, pr_number: int
    ) -> StackResolution | None:
        """The stack of ``repo#pr_number``, or None when GitHub could not say (logged)."""
        key = (repo.lower(), int(pr_number))
        hit = self._cache.get(key)
        now = self._clock()
        if hit is not None:
            ttl = self._ttl if hit[1] is not None else self._failure_ttl
            if now - hit[0] < ttl:
                self._cache.move_to_end(key)
                return hit[1]
        self.calls += 1
        try:
            resolution: StackResolution | None = await self._resolve(
                installation_id, key[0], key[1]
            )
        except Exception:
            log.warning(
                "reviews.stack_resolution_failed",
                repo=key[0],
                pr=key[1],
                reason="github_error",
                exc_info=True,
            )
            resolution = None
        self._cache[key] = (now, resolution)
        self._cache.move_to_end(key)
        while len(self._cache) > self._max:
            self._cache.popitem(last=False)
        return resolution

    async def pull(
        self, installation_id: int, repo: str, pr_number: int
    ) -> Mapping[str, Any] | None:
        """One uncached read of a PR (state and head), or None when GitHub cannot say."""
        try:
            return await self._pull(installation_id, repo.lower(), int(pr_number))
        except Exception:
            log.warning("reviews.stack_pull_failed", repo=repo, pr=pr_number, exc_info=True)
            return None


_DEFAULT: StackResolver | None = None


def default_resolver() -> StackResolver:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = StackResolver()
    return _DEFAULT


def current_entry(resolution: StackResolution) -> StackEntry | None:
    return next((e for e in resolution.entries if e.is_current), None)


def stack_roots(resolution: StackResolution, bases: Sequence[str] = ()) -> frozenset[str]:
    """Long-lived branches a stack sits on: the default branch and the policy bases.

    A PR whose base is one of these has no stack parent, even when an open PR (a release PR
    ``staging -> main``) has that branch as its head.
    """
    return frozenset({resolution.default_branch, *bases})


def _foreign(entry: StackEntry, repo: str | None) -> bool:
    """A PR from another repository (a fork) whose head branch name matches ours."""
    return bool(repo and entry.head_repo and entry.head_repo != repo.lower())


def parent_entry(
    resolution: StackResolution, bases: Sequence[str] = (), repo: str | None = None
) -> StackEntry | None:
    """The open PR directly below the current one, or None (also on a long-lived base, and for
    a fork's PR that only shares the base's branch name)."""
    current = current_entry(resolution)
    if current is None or current.position == 0:
        return None
    if current.base_ref in stack_roots(resolution, bases):
        return None
    below = resolution.entries[current.position - 1]
    if _foreign(below, repo):
        return None
    return below if below.head_ref and below.head_ref == current.base_ref else None


@dataclass(frozen=True)
class PolicyBase:
    base_ref: str | None
    root: int | None = None
    """The stack PR whose base decided, when it is not the PR itself."""
    stack_size: int = 1
    source: str = "own_base"
    """``stack_root``, ``own_base`` (lone PR) or ``fallback`` (stack mode could not decide)."""

    def record(self) -> dict[str, Any]:
        out: dict[str, Any] = {"policy_base_source": self.source}
        if self.root is not None:
            out["stack_root"] = self.root
            out["stack_size"] = self.stack_size
        return out


def policy_base_ref(
    resolution: StackResolution, bases: Sequence[str], repo: str | None = None
) -> PolicyBase | None:
    """The base branch that decides the policy, or None when the stack cannot say.

    The walk stops at a PR from another repository (a fork sharing a branch name): from there
    down the stack is not ours, so the PR's own base decides.
    """
    current = current_entry(resolution)
    if current is None or resolution.truncated_parents:
        return None
    below = resolution.entries[: current.position + 1]
    if any(_foreign(e, repo) for e in below[:-1]):
        return _base(current, current, len(resolution.entries))
    wanted = set(bases)
    for entry in reversed(below):
        if entry.base_ref in wanted:
            return _base(entry, current, len(resolution.entries))
    return _base(below[0], current, len(resolution.entries))


def _base(entry: StackEntry, current: StackEntry, size: int) -> PolicyBase:
    if entry.number == current.number:
        return PolicyBase(base_ref=entry.base_ref or None, stack_size=size)
    return PolicyBase(
        base_ref=entry.base_ref or None, root=entry.number, stack_size=size, source="stack_root"
    )


async def stack_base_ref(ctx: Any, repo: str, pr_number: int, own_base: str) -> PolicyBase:
    """The base that picks this PR's review policy: its stack root's in stack mode.

    ``own_base`` is the PR's base as intake recorded it (``staging.resolve_base_ref``); it
    decides whenever stack mode is off or cannot say (logged).
    """
    from neura.reviews import review_policy

    resolver = getattr(ctx.runner, "stack_resolver", None)
    if not enabled() or ctx.installation_id is None or resolver is None or long_lived(own_base):
        return PolicyBase(base_ref=own_base)
    resolution = await resolver.resolve(ctx.installation_id, repo, pr_number)
    decided = (
        policy_base_ref(resolution, review_policy.ensemble_bases(), repo)
        if resolution is not None
        else None
    )
    if decided is None or not decided.base_ref:
        log.warning(
            "reviews.stack_resolution_failed",
            repo=repo,
            pr=pr_number,
            reason="unresolved" if resolution is None else "truncated_or_unknown",
            fallback="own_base",
        )
        return PolicyBase(base_ref=own_base, source="fallback")
    if decided.root is not None:
        log.info(
            "reviews.stack_policy_base",
            repo=repo,
            pr=pr_number,
            root=decided.root,
            base_ref=decided.base_ref,
            stack_size=decided.stack_size,
        )
    return decided
