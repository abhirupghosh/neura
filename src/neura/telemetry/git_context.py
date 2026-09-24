"""Pure helpers for daemon-resolved git contexts (git-context contract v1).

The ``code-telemetry`` daemon resolves the git toplevel of a session's
cwd and of the files it touched, and uploads one entry per toplevel to
``POST /api/telemetry/git-context``. The server stores them per
``(user, hostname, root_path)`` and attributes sessions to them:

* **cwd first.** A session whose cwd equals a root, or sits under it
  (``cwd.startswith(root + "/")``), belongs to that root. The **longest**
  matching root wins, so a nested checkout (a submodule, a worktree
  inside the main clone) beats its parent.
* **Touched paths second.** Only when the cwd matches *no* root: each
  touched absolute path is matched the same way and the modal repo across
  them wins (:func:`neura.telemetry.repo_derivation.modal_repo`).

A cwd that matches a root with no parseable GitHub identity (a GitLab
remote, a local-only repo) is still a match: the session is known to live
in that repo, so its touched paths are *not* consulted — a file it read
elsewhere is not evidence of where it ran. Such a session yields no
``git_context`` attribution and falls through to the older rules.

Everything here is pure (no IO) so ingest, the re-attribution sweep and
the tests share one implementation.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from neura.telemetry.chat_network import parse_github_repo_url
from neura.telemetry.repo_derivation import weighted_modal_repo

GIT_CONTEXT_KINDS = ("cwd", "touched_path")


@dataclass(frozen=True)
class GitContextRoot:
    """The slice of a stored context that attribution needs."""

    root_path: str
    repo_owner: str | None
    repo_name: str | None
    branch: str | None = None


@dataclass(frozen=True)
class GitContextAttribution:
    """Outcome of matching one session against a host's roots.

    ``cwd_matched`` is True whenever the cwd sat under *some* root, named
    or not — that is what stops the touched-path fallback. ``repo_name``
    is set only when the decision produced an attribution; ``via`` says
    which rule produced it (``"cwd"`` or ``"touched_path"``).
    """

    cwd_matched: bool
    repo_owner: str | None = None
    repo_name: str | None = None
    branch: str | None = None
    via: str | None = None


NO_ATTRIBUTION = GitContextAttribution(cwd_matched=False)


def normalize_root_path(path: str | None) -> str | None:
    """Canonical form of a daemon-supplied absolute path, or None if unusable.

    Strips a stray ``file://`` (the daemon already should), surrounding
    whitespace and trailing slashes. Relative paths are rejected — they
    cannot be prefix-matched against a session cwd — and so is ``/``
    itself, which would claim every session on the host.
    """
    if not isinstance(path, str):
        return None
    raw = path.strip()
    if raw.lower().startswith("file://"):
        raw = raw[len("file://") :]
    if not raw.startswith("/"):
        return None
    raw = raw.rstrip("/")
    if not raw:
        return None
    return raw


def path_under_root(path: str | None, root: str) -> bool:
    """True when *path* equals *root* or sits beneath it.

    Segment-aware: ``/home/u/code/app`` is not under ``/home/u/code/ap``.
    """
    if not path or not root:
        return False
    candidate = path.rstrip("/") or path
    return candidate == root or candidate.startswith(root + "/")


class RootIndex:
    """A host's roots keyed by path, for O(depth) longest-root lookups.

    :func:`path_under_root` holds for a root exactly when the root is the
    path itself or one of its ``/``-separated ancestors, so walking the
    path upward and taking the first stored hit *is* the longest match —
    without scanning every root per path. The sweep matches up to 2000
    sessions × their distinct touched paths against up to
    ``MAX_GIT_CONTEXT_ROOTS_PER_HOST`` roots; a linear scan there is
    quadratic work on the API event loop.
    """

    __slots__ = ("_by_path", "roots")

    def __init__(self, roots: Iterable[GitContextRoot]) -> None:
        self.roots: tuple[GitContextRoot, ...] = tuple(roots)
        by_path: dict[str, GitContextRoot] = {}
        for root in self.roots:
            if root.root_path:
                # First one wins, matching the linear scan's strict ``>``.
                by_path.setdefault(root.root_path, root)
        self._by_path = by_path

    def __bool__(self) -> bool:
        return bool(self._by_path)

    def match(self, path: str | None) -> GitContextRoot | None:
        if not path or not self._by_path:
            return None
        candidate = path.rstrip("/") or path
        while candidate:
            hit = self._by_path.get(candidate)
            if hit is not None:
                return hit
            head, sep, _ = candidate.rpartition("/")
            if not sep:
                return None
            candidate = head
        return None


def _as_index(roots: Sequence[GitContextRoot] | RootIndex) -> RootIndex:
    return roots if isinstance(roots, RootIndex) else RootIndex(roots)


def match_root(
    path: str | None, roots: Iterable[GitContextRoot] | RootIndex
) -> GitContextRoot | None:
    """The longest root that *path* sits under, or None."""
    index = roots if isinstance(roots, RootIndex) else RootIndex(roots)
    return index.match(path)


def attribute_from_contexts(
    cwd: str | None,
    touched: Iterable[tuple[str | None, int]],
    roots: Sequence[GitContextRoot] | RootIndex,
) -> GitContextAttribution:
    """Decide a session's ``git_context`` attribution.

    *touched* is ``(path_abs, count)`` pairs — the ingest batch's touches
    with count 1 each, or the re-attribution sweep's grouped
    ``telemetry_fact_knowledge_touch`` rows. It is only iterated when the
    cwd matched nothing, and counts are summed, never expanded. Pass a
    prebuilt :class:`RootIndex` when calling this in a loop.
    """
    index = _as_index(roots)
    if not index:
        return NO_ATTRIBUTION
    hit = index.match(cwd)
    if hit is not None:
        if hit.repo_name:
            return GitContextAttribution(
                cwd_matched=True,
                repo_owner=hit.repo_owner,
                repo_name=hit.repo_name,
                branch=hit.branch,
                via="cwd",
            )
        return GitContextAttribution(cwd_matched=True)

    candidates: list[tuple[str | None, str | None, int]] = []
    for path, count in touched:
        touched_hit = index.match(path)
        if touched_hit is None or not touched_hit.repo_name:
            continue
        candidates.append((touched_hit.repo_owner, touched_hit.repo_name, int(count)))
    owner, name = weighted_modal_repo(candidates)
    if not name:
        return NO_ATTRIBUTION
    return GitContextAttribution(
        cwd_matched=False,
        repo_owner=owner,
        repo_name=name,
        via="touched_path",
    )


def strip_userinfo(url: str | None) -> str | None:
    """Drop credentials from a git remote before it is stored or logged.

    Works on the raw string, not ``urlsplit``: a password holding an
    unencoded ``#``, ``?`` or ``/`` ends ``urlsplit``'s netloc early and
    leaves the ``@`` — and the secret — in the fragment/query/path.

    * ``scheme://…`` — everything between ``://`` and the **last** ``@``
      is dropped (``https://u:p#ss@github.com/o/r`` → ``https://github.com/o/r``),
      and so is any query or fragment (``?access_token=…``). A git remote
      never needs either; an ``@`` inside a path costs that remote its
      host, which only means it will not parse as GitHub.
    * scp form ``[user@]host:path`` — the user part is everything before
      the last ``@`` that precedes the first ``/``, so a ``user:token@``
      prefix is dropped whole. A bare ``git@`` (the SSH login, not a
      secret) is kept.
    * Anything else (a local path, a bare name) is returned unchanged.

    Returns None for an empty value.
    """
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw:
        return None
    scheme, sep, rest = raw.partition("://")
    if sep:
        rest = rest.rpartition("@")[2]
        for marker in ("?", "#"):
            rest = rest.split(marker, 1)[0]
        return f"{scheme}://{rest}" if rest else None
    head = raw.split("/", 1)[0]
    user, at, _ = head.rpartition("@")
    if not at:
        return raw
    host_and_path = raw[len(user) + 1 :]
    if ":" not in host_and_path.split("/", 1)[0]:
        # ``user@host/path`` without a host ``:`` is not scp syntax; still
        # never keep the user part.
        return host_and_path or None
    prefix = "git@" if user == "git" else ""
    return f"{prefix}{host_and_path}"


def parse_remote(url: str | None) -> tuple[str | None, str | None, str | None]:
    """``(stripped_url, owner, name)`` for a daemon-supplied remote.

    The daemon strips userinfo already; the server strips it again (never
    trust the client with a token) and re-parses with the host-checked
    :func:`parse_github_repo_url`. A non-GitHub or unparseable remote
    keeps its (stripped) URL with owner/name None.
    """
    stripped = strip_userinfo(url)
    owner, name = parse_github_repo_url(stripped)
    return stripped, owner, name
