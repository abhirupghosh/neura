"""Graphite / Sapling-style stacked-PR resolution.

In a stacked workflow, each PR's ``base.ref`` points at the ``head.ref`` of
the next-lower PR rather than at ``main``. The bottom-most PR's base is the
repo default branch. Given any PR in the chain, this module walks both
directions over the set of *open* PRs in the repo and returns the ordered
stack (root → tip).

The resolver is pure logic — it takes a :class:`~neura.github.client.GitHubClient`
and a numeric PR id, and returns dataclasses. No FastAPI / HTTP concerns leak
in, so it can be unit-tested with a fake client.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog

from neura.github.client import GitHubClient

logger = structlog.get_logger(__name__)

_DEFAULT_MAX_DEPTH = 25


@dataclass(frozen=True)
class StackEntry:
    """One PR in a stack chain, with its position relative to the root."""

    number: int
    title: str
    state: str
    head_ref: str
    base_ref: str
    author_login: str
    html_url: str
    is_current: bool
    position: int
    head_sha: str = ""
    base_sha: str = ""
    head_repo: str = ""
    """``head.repo.full_name``, lowercased: a fork's PR can share a branch name with ours."""


@dataclass(frozen=True)
class StackResolution:
    """Ordered stack (root → tip) plus truncation flags."""

    entries: list[StackEntry]
    default_branch: str
    truncated_parents: bool
    truncated_children: bool


def _author_login(pr: dict[str, Any]) -> str:
    user = pr.get("user") or {}
    login = user.get("login")
    return login if isinstance(login, str) else ""


def _entry_from_pr(
    pr: dict[str, Any],
    *,
    is_current: bool,
    position: int,
) -> StackEntry:
    """Build a :class:`StackEntry` from a GitHub PR record.

    Tolerant of missing fields — webhook payloads and REST records can vary
    on which subset of the schema they carry. We coerce missing strings to
    ``""`` and missing ints to ``0`` rather than raising; the response shape
    is meant to be a hint for the UI, not a strict schema.
    """
    head = pr.get("head") or {}
    base = pr.get("base") or {}
    number = pr.get("number")
    title = pr.get("title")
    state = pr.get("state")
    html_url = pr.get("html_url")
    return StackEntry(
        number=number if isinstance(number, int) else 0,
        title=title if isinstance(title, str) else "",
        state=state if isinstance(state, str) else "open",
        head_ref=head.get("ref") if isinstance(head.get("ref"), str) else "",
        base_ref=base.get("ref") if isinstance(base.get("ref"), str) else "",
        author_login=_author_login(pr),
        html_url=html_url if isinstance(html_url, str) else "",
        is_current=is_current,
        position=position,
        head_sha=head.get("sha") if isinstance(head.get("sha"), str) else "",
        base_sha=base.get("sha") if isinstance(base.get("sha"), str) else "",
        head_repo=_head_repo(head),
    )


def _head_repo(head: dict[str, Any]) -> str:
    repo = head.get("repo")
    name = repo.get("full_name") if isinstance(repo, dict) else None
    return name.lower() if isinstance(name, str) else ""


async def resolve_stack(
    client: GitHubClient,
    owner: str,
    repo: str,
    number: int,
    *,
    max_depth: int = _DEFAULT_MAX_DEPTH,
) -> StackResolution:
    """Resolve the full stack chain for a PR.

    Strategy:

    1. Fetch the requested PR (``get_pr_status``) to learn its head/base and
       the repo default branch.
    2. Walk **parents** by looking up ``base.ref`` in the open-PR head index.
       Stops cleanly when the parent is closed/merged (no longer in the
       open-PR set) or when ``base.ref`` matches the repo default branch.
    3. Walk **children** by looking up the current ``head.ref`` in the
       open-PR base index. Multi-child branching returns the lowest-numbered
       child and flags ``truncated_children=True`` (multi-tip stacks are a
       v1 caveat — rare in practice).
    4. Cycle guard: a ``seen`` set keeps the walk from looping if a malformed
       pair of PRs point at each other. Hitting a cycle flags the
       corresponding ``truncated_*`` field so the UI can warn.

    Returns a :class:`StackResolution` even for lone PRs — in that case
    ``entries`` is a single record with ``position=0`` and ``is_current=True``.
    """
    pr_meta = await client.get_pr_status(owner, repo, number)
    base = pr_meta.get("base") or {}
    default_branch = (
        base.get("repo", {}).get("default_branch") if isinstance(base.get("repo"), dict) else None
    )
    if not isinstance(default_branch, str) or not default_branch:
        default_branch = "main"

    index = await client.list_open_prs_index(owner, repo)

    # ---- walk parents (current.base.ref → some PR's head.ref) -------------
    parents: list[dict[str, Any]] = []
    truncated_parents = False
    seen: set[int] = {number}
    cursor = pr_meta
    for _ in range(max_depth):
        cursor_base = cursor.get("base") or {}
        cursor_base_ref = cursor_base.get("ref")
        if not isinstance(cursor_base_ref, str) or cursor_base_ref == default_branch:
            break
        parent = index.by_head_ref.get(cursor_base_ref)
        if parent is None:
            # The parent's PR is closed/merged or doesn't exist — natural stop,
            # not a truncation. The chain breaks here.
            break
        parent_number = parent.get("number")
        if isinstance(parent_number, int) and parent_number in seen:
            # Cycle: stop and flag.
            truncated_parents = True
            break
        if isinstance(parent_number, int):
            seen.add(parent_number)
        parents.append(parent)
        cursor = parent
    else:
        # Loop hit max_depth without a natural break.
        # Only flag truncation if the chain could still extend.
        cursor_base = cursor.get("base") or {}
        cursor_base_ref = cursor_base.get("ref")
        if (
            isinstance(cursor_base_ref, str)
            and cursor_base_ref != default_branch
            and index.by_head_ref.get(cursor_base_ref) is not None
        ):
            truncated_parents = True

    # ---- walk children (current.head.ref → some PR's base.ref) ------------
    children: list[dict[str, Any]] = []
    truncated_children = False
    cursor = pr_meta
    for _ in range(max_depth):
        cursor_head = cursor.get("head") or {}
        cursor_head_ref = cursor_head.get("ref")
        if not isinstance(cursor_head_ref, str) or not cursor_head_ref:
            break
        candidates = index.by_base_ref.get(cursor_head_ref) or []
        if not candidates:
            break
        # Multi-child: pick the lowest-numbered, flag the rest.
        if len(candidates) > 1:
            truncated_children = True
        ordered = sorted(
            candidates,
            key=lambda p: p.get("number") if isinstance(p.get("number"), int) else 1 << 31,
        )
        child = ordered[0]
        child_number = child.get("number")
        if isinstance(child_number, int) and child_number in seen:
            truncated_children = True
            break
        if isinstance(child_number, int):
            seen.add(child_number)
        children.append(child)
        cursor = child
    else:
        cursor_head = cursor.get("head") or {}
        cursor_head_ref = cursor_head.get("ref")
        if isinstance(cursor_head_ref, str) and index.by_base_ref.get(cursor_head_ref):
            truncated_children = True

    # ---- assemble entries (root → tip) ------------------------------------
    # parents was built nearest-first (depth-1, depth-2, …); reverse to root-first.
    ordered_prs: list[tuple[dict[str, Any], bool]] = []
    for p in reversed(parents):
        ordered_prs.append((p, False))
    ordered_prs.append((pr_meta, True))
    for c in children:
        ordered_prs.append((c, False))

    entries = [
        _entry_from_pr(pr, is_current=is_current, position=position)
        for position, (pr, is_current) in enumerate(ordered_prs)
    ]

    logger.info(
        "resolve_stack",
        owner=owner,
        repo=repo,
        number=number,
        size=len(entries),
        truncated_parents=truncated_parents,
        truncated_children=truncated_children,
    )

    return StackResolution(
        entries=entries,
        default_branch=default_branch,
        truncated_parents=truncated_parents,
        truncated_children=truncated_children,
    )
