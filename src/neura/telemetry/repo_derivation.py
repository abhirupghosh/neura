"""Derive a stable ``(repo_key, worktree_branch)`` pair from a daemon-side ``cwd``.

The ``code-telemetry`` daemon ships Claude Code + Codex CLI events with
a ``cwd`` field (Claude: ``payload.cwd``; Codex: ``payload.payload.cwd``)
but does **not** populate ``telemetry_sessions.repo_name`` /
``telemetry_sessions.branch``. NEURA-656 enriches those columns
server-side at ingest time using only the ``cwd`` string — no shell-out,
no git probe, no daemon protocol change.

The rule of thumb:

* ``~/code/<repo>`` is the canonical place every employee clones into,
  so the directory immediately under ``code/`` is the repo key.
* A ``.claude/worktrees/<branch>`` subtree inside a repo is the
  worktree convention used by this stack; the segment after
  ``worktrees/`` is the worktree branch.
* Anything else (ad-hoc ``/tmp/foo``, ``/private/tmp/bar``) falls back
  to the last meaningful path segment as the repo key. A bare homedir
  (``/home/abhirup``) has no recoverable repo identity.

See :mod:`neura.telemetry` for context.
"""

from __future__ import annotations

import re

# Sentinel ``repo_key`` clients pass to the telemetry read endpoints to
# request the "no recoverable repo" bucket (rows with ``repo_name IS
# NULL``). Lives here — the telemetry domain layer — so both the ingest
# derivation, the matcher (:mod:`neura.telemetry.repo_matcher`), and the
# API layer (:mod:`neura.server.api_telemetry`, which re-exports it) share
# one definition. Chosen to never collide with a real repo name: repos
# under ``~/code/`` are unix-filename-safe so no real key starts with
# ``__``.
REPO_KEY_NONE_SENTINEL = "__none__"

# Matches ``/home/<user>/code/<repo>[/<tail>]`` or ``/Users/<user>/code/<repo>[/<tail>]``.
# Group 1: repo. Group 2: optional tail (post-repo path, with leading ``/`` stripped).
_HOMEDIR_CODE_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/code/([^/]+)(?:/(.*))?$",
)

# Matches a bare homedir like ``/home/abhirup`` or ``/Users/abhirup`` (no trailing path).
_BARE_HOMEDIR_RE = re.compile(r"^(?:/Users|/home)/[^/]+/?$")

# Matches a ``.claude/worktrees/<branch>`` prefix inside a tail path. The
# branch is the next segment; anything after is "deeper inside the worktree"
# which still maps to the same (repo, branch) pair.
_WORKTREE_PREFIX_RE = re.compile(r"^\.claude/worktrees/([^/]+)(?:/.*)?$")


def derive_repo_from_cwd(cwd: str | None) -> tuple[str | None, str | None]:
    """Return ``(repo_key, worktree_branch)`` derived from a daemon-side ``cwd``.

    ``repo_key`` is the canonical repo name (typically the directory under
    ``~/code/``), or the last meaningful path segment for ad-hoc dirs.
    ``worktree_branch`` is the branch name if the ``cwd`` is inside a
    ``.claude/worktrees/<branch>`` subtree, else ``None``.

    Returns ``(None, None)`` for ``cwd`` values that look like a user's
    homedir or don't carry a recoverable repo identity (``None`` / empty
    string).

    Pure: no IO. Safe to call from inside a transaction.
    """
    if not cwd:
        return (None, None)

    # Normalize: strip trailing slashes (but keep a leading ``/``).
    normalized = cwd.rstrip("/")
    if not normalized:
        # All-slashes input (``"///"``) collapses to root, which has no repo.
        return (None, None)

    # 1. Canonical case: ``~/code/<repo>`` plus optional ``.claude/worktrees/...`` tail.
    m = _HOMEDIR_CODE_RE.match(normalized)
    if m:
        repo_key = m.group(1)
        tail = m.group(2) or ""
        branch: str | None = None
        if tail:
            worktree_match = _WORKTREE_PREFIX_RE.match(tail)
            if worktree_match:
                branch = worktree_match.group(1)
        return (repo_key, branch)

    # 2. Bare homedir, e.g. ``/home/abhirup`` — no repo identity.
    if _BARE_HOMEDIR_RE.match(normalized):
        return (None, None)

    # 3. Fallback: last non-empty path segment as the repo key. This catches
    #    ad-hoc dirs (``/tmp/ct-review-pr2``, ``/private/tmp/foo``,
    #    ``/opt/projects/my-thing``) that aren't under a homedir but still
    #    have a recoverable identity.
    segments = [seg for seg in normalized.split("/") if seg]
    if not segments:
        return (None, None)
    return (segments[-1], None)
