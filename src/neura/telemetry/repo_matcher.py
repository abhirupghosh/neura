"""Match a cwd-derived ``repo_key`` to an authoritative GitHub ``owner/repo``.

:mod:`neura.telemetry.repo_derivation` turns a daemon-side ``cwd`` into a
bare ``repo_key`` (e.g. ``"neura"``) — the directory name, with
no owner attached. That's enough to group sessions, but the
``/transcripts`` UI wants the *canonical* GitHub identity
(``abhirupghosh/neura``) so it can deep-link to the repo, show
the owner, and disambiguate two same-named clones under different orgs.

The authoritative registry is the set of repos the Neura GitHub App can
see — :func:`neura.github.repos_enumerator.enumerate_app_accessible_repos`,
already Redis-cached ~5 minutes. This module is a **read-time** layer: it
fetches that registry once per request, builds a name-keyed index, and
resolves each derived ``repo_key`` against it.

Match rule ("name-match only"):

* Case-insensitive compare of ``repo_key`` against the ``name`` segment
  (everything after the last ``/``) of each ``repo_full_name``.
* Exactly one hit → :attr:`RepoMatch.matched` with ``repo_owner`` /
  ``repo_full_name`` populated.
* The same name under multiple owners → :attr:`RepoMatch.ambiguous`;
  ``repo_owner`` is left ``None`` (we never guess which org you meant).
* Zero hits → ``matched=False``.
* The ``__none__`` sentinel and ``None`` / empty keys pass through as a
  plain unmatched result.

Resilience contract: a failed or empty registry fetch (no GitHub App
configured, Redis down + GitHub unreachable, …) degrades to "every key
is unmatched" — :func:`build_registry_index` never raises into the
request path.

This module deliberately does not import FastAPI types or touch the DB —
it's a pure helper plus one async registry-fetch wrapper. Keep the fetch
OUT of any DB transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog

from neura.github.repos_enumerator import (
    AppAccessibleRepo,
    enumerate_app_accessible_repos,
)
from neura.telemetry.repo_derivation import REPO_KEY_NONE_SENTINEL

logger = structlog.get_logger(__name__)

# Type alias for the name-keyed registry index: a lowercased repo *name*
# (the segment after ``/``) → the list of registry entries sharing that
# name. A list (not a single value) so multi-owner collisions surface as
# ``ambiguous`` rather than silently picking one.
RegistryIndex = dict[str, list[AppAccessibleRepo]]


@dataclass(frozen=True)
class RepoMatch:
    """Outcome of matching one derived ``repo_key`` against the registry.

    * ``matched`` is True iff exactly one registry repo's name segment
      equals ``repo_key`` (case-insensitive). ``repo_owner`` /
      ``repo_name`` / ``repo_full_name`` are populated only then.
    * ``ambiguous`` is True when two or more *distinct owners* share the
      name. In that case ``matched`` is False and ``repo_owner`` stays
      ``None`` — we surface the ambiguity instead of guessing.
    * An unmatched, non-ambiguous result carries only ``repo_key``.
    """

    repo_key: str | None
    repo_full_name: str | None = None
    repo_owner: str | None = None
    repo_name: str | None = None
    matched: bool = False
    ambiguous: bool = False


def _split_owner_name(repo_full_name: str) -> tuple[str | None, str | None]:
    """Split ``owner/repo`` into ``(owner, name)``.

    Tolerant of malformed registry entries: a value with no ``/`` (just a
    bare name) yields ``(None, name)``; an empty value yields
    ``(None, None)``. Only the final ``/`` is treated as the separator so
    a hypothetical ``owner/group/repo`` keeps ``group/repo`` distinct
    from the owner — though GitHub ``full_name`` is always two segments.
    """
    if not repo_full_name:
        return (None, None)
    if "/" not in repo_full_name:
        return (None, repo_full_name)
    owner, _, name = repo_full_name.rpartition("/")
    return (owner or None, name or None)


async def build_registry_index(
    *,
    redis: Any | None = None,
    cache_key: str | None = None,
) -> RegistryIndex:
    """Fetch the App-accessible repo registry and index it by lowercased name.

    Builds the index ONCE so a request can resolve many rows against a
    single dict without re-hitting the (cached) enumerator per row. Pass
    ``redis`` to share the cross-process cache; ``None`` falls back to the
    enumerator's in-process LRU.

    Resilience: every failure mode — no GitHub App configured (the
    enumerator returns ``[]``), Redis down, GitHub unreachable, a stray
    exception in the enumerator — collapses to an empty index. This
    function never raises into the request path; an empty index simply
    means every key resolves to ``matched=False``.

    Keep this OUT of any DB transaction — it does network/cache IO.
    """
    try:
        repos = await enumerate_app_accessible_repos(
            redis=redis,
            cache_key=cache_key,
        )
    except Exception:  # noqa: BLE001 — degraded mode: unmatched, never raise
        logger.warning("telemetry.repo_matcher.registry_fetch_failed", exc_info=True)
        return {}

    index: RegistryIndex = {}
    for repo in repos:
        _owner, name = _split_owner_name(repo.repo_full_name)
        if not name:
            continue
        index.setdefault(name.lower(), []).append(repo)
    return index


def match(
    repo_key: str | None,
    index: RegistryIndex,
    *,
    repo_owner: str | None = None,
) -> RepoMatch:
    """Resolve one derived ``repo_key`` against a prebuilt registry index.

    Pure + synchronous so it's cheap to call per row inside a list
    comprehension. Build the index once with :func:`build_registry_index`
    and pass it in.

    Returns an unmatched :class:`RepoMatch` for:

    * ``None`` / empty ``repo_key`` (no recoverable repo identity).
    * The ``__none__`` sentinel (the explicit "unknown repo" bucket).
    * A key with zero registry hits.

    Returns ``ambiguous=True`` (still ``matched=False``) when the name
    resolves to two or more distinct owners — we never guess an owner.

    ``repo_owner`` is the session's stored git owner (from a payload remote
    or a daemon git-context), when ingest had one. It does not invent a
    match the registry cannot back; it only picks *which* registry repo a
    name means when two owners share it (``alice/api`` vs ``bob/api``),
    instead of leaving the session ambiguous and unlinked.
    """
    if not repo_key or repo_key == REPO_KEY_NONE_SENTINEL:
        return RepoMatch(repo_key=repo_key)

    candidates = index.get(repo_key.lower())
    if not candidates:
        return RepoMatch(repo_key=repo_key)

    # Collapse to distinct owners. The same (owner, repo) can legitimately
    # appear twice if it's installed under multiple GitHub App
    # installations (user + org); that is NOT ambiguity. Two *different*
    # owners with the same repo name IS.
    distinct_owners: dict[str | None, AppAccessibleRepo] = {}
    for repo in candidates:
        owner, _name = _split_owner_name(repo.repo_full_name)
        distinct_owners.setdefault(owner, repo)

    if len(distinct_owners) > 1:
        hinted = _owner_hint_pick(distinct_owners, repo_owner)
        if hinted is None:
            return RepoMatch(repo_key=repo_key, ambiguous=True)
        distinct_owners = {hinted[0]: hinted[1]}

    repo = next(iter(distinct_owners.values()))
    owner, name = _split_owner_name(repo.repo_full_name)
    return RepoMatch(
        repo_key=repo_key,
        repo_full_name=repo.repo_full_name,
        repo_owner=owner,
        repo_name=name,
        matched=True,
    )


def _owner_hint_pick(
    distinct_owners: dict[str | None, AppAccessibleRepo],
    repo_owner: str | None,
) -> tuple[str | None, AppAccessibleRepo] | None:
    """The one candidate whose owner equals *repo_owner* (case-insensitive)."""
    hint = (repo_owner or "").strip().lower()
    if not hint:
        return None
    hits = [
        (owner, repo) for owner, repo in distinct_owners.items() if (owner or "").lower() == hint
    ]
    return hits[0] if len(hits) == 1 else None
