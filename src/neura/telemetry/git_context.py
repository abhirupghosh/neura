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
from urllib.parse import urlsplit, urlunsplit

from neura.telemetry.chat_network import parse_github_repo_url
from neura.telemetry.repo_derivation import modal_repo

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


def match_root(path: str | None, roots: Iterable[GitContextRoot]) -> GitContextRoot | None:
    """The longest root that *path* sits under, or None."""
    best: GitContextRoot | None = None
    for root in roots:
        if path_under_root(path, root.root_path) and (
            best is None or len(root.root_path) > len(best.root_path)
        ):
            best = root
    return best


def attribute_from_contexts(
    cwd: str | None,
    touched: Iterable[tuple[str | None, int]],
    roots: Sequence[GitContextRoot],
) -> GitContextAttribution:
    """Decide a session's ``git_context`` attribution.

    *touched* is ``(path_abs, count)`` pairs — the ingest batch's touches
    with count 1 each, or the re-attribution sweep's grouped
    ``telemetry_fact_knowledge_touch`` rows. It is only iterated when the
    cwd matched nothing.
    """
    if not roots:
        return NO_ATTRIBUTION
    hit = match_root(cwd, roots)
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

    candidates: list[tuple[str | None, str | None]] = []
    for path, count in touched:
        touched_hit = match_root(path, roots)
        if touched_hit is None or not touched_hit.repo_name:
            continue
        candidates.extend([(touched_hit.repo_owner, touched_hit.repo_name)] * max(int(count), 1))
    owner, name = modal_repo(candidates)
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

    ``https://token@github.com/o/r`` → ``https://github.com/o/r`` (any
    scheme, ``user:password@`` too). The scp form keeps a bare ``git@`` —
    that is the SSH login, not a secret — and drops any other user part.
    Returns None for an empty value; anything unparseable is returned
    with an ``@``-prefixed user part removed rather than risk storing a
    token.
    """
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw:
        return None
    if "://" in raw:
        try:
            parts = urlsplit(raw)
        except ValueError:
            return raw.rpartition("@")[2] or None
        netloc = parts.netloc.rpartition("@")[2]
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    head, sep, rest = raw.partition(":")
    if sep and "@" in head and "/" not in head:
        user, _, host = head.rpartition("@")
        prefix = "git@" if user == "git" else ""
        return f"{prefix}{host}:{rest}"
    return raw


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
