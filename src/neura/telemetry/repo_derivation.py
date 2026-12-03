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
from collections import Counter
from collections.abc import Iterable

from neura.telemetry.repo_catalog import canonicalize, is_canonical_sql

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

# Devbox / extra clone root: ``~/data/code/<repo>[/<tail>]``.
_HOMEDIR_DATA_CODE_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/data/code/([^/]+)(?:/(.*))?$",
)

# T3 worktrees: ``~/.t3/worktrees/<repo>/<worktree-id>[/<tail>]``.
# The last segment is a worktree hash, not the repo name.
_T3_WORKTREE_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/\.t3/worktrees/([^/]+)(?:/([^/]+))?(?:/(.*))?$",
)

# Clone roots seen in production cwds (2026-08-31 scan of 25k sessions,
# PR #374). Each is ``<root>/<repo>[/<tail>]``; group 1 is the repo and
# group 2 the tail, exactly like :data:`_HOMEDIR_CODE_RE`.
_HOMEDIR_REPOS_RE = re.compile(r"^(?:/Users|/home)/[^/]+/repos/([^/]+)(?:/(.*))?$")
# GitHub Desktop's default clone root.
_DOCS_GITHUB_RE = re.compile(r"^(?:/Users|/home)/[^/]+/Documents/GitHub/([^/]+)(?:/(.*))?$")
# Codex desktop dated checkouts: ``~/Documents/Codex/<YYYY-MM-DD…>/<repo>``.
# The date segment must look like a date: an undated
# ``Documents/Codex/my project`` is itself the checkout, and reading its
# ``src/`` as the repo would mint a repo called ``src``.
_DOCS_CODEX_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/Documents/Codex/\d{4}-\d{2}-\d{2}[^/]*/([^/]+)(?:/(.*))?$",
)
# Conductor clones: ``~/conductor/repos/<repo>``.
_CONDUCTOR_REPOS_RE = re.compile(r"^(?:/Users|/home)/[^/]+/conductor/repos/([^/]+)(?:/(.*))?$")
# Codex CLI worktrees: ``~/.codex/worktrees/<id>/<repo>`` — the id is a hash,
# the repo is the segment after it.
_CODEX_WORKTREE_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/\.codex/worktrees/[^/]+/([^/]+)(?:/(.*))?$",
)
# Devbox Codex worktrees: ``~/data/codex-worktrees/<id>/<repo>``.
_DATA_CODEX_WORKTREE_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/data/codex-worktrees/[^/]+/([^/]+)(?:/(.*))?$",
)
# Shared clone root on the team boxes.
_DATA_REPOS_RE = re.compile(r"^/data/repos/([^/]+)(?:/(.*))?$")

_EXTRA_CLONE_ROOTS = (
    _HOMEDIR_REPOS_RE,
    _DOCS_GITHUB_RE,
    _DOCS_CODEX_RE,
    _CONDUCTOR_REPOS_RE,
    _CODEX_WORKTREE_RE,
    _DATA_CODEX_WORKTREE_RE,
    _DATA_REPOS_RE,
)

# Conductor workspaces: ``~/conductor/workspaces/<repo>/<workspace>[/tail]``.
# The workspace is a city name (``riga``, ``miami``) — a branch-like
# worktree id, never the repo. Same shape as :data:`_T3_WORKTREE_RE`.
_CONDUCTOR_WORKSPACES_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/conductor/workspaces/([^/]+)(?:/([^/]+))?(?:/(.*))?$",
)

# Tool state that is never a clone: OpenClaw's agent workspace (2,371 prod
# sessions were keyed ``workspace``) and Claude Code's transcript store.
_NO_REPO_ROOTS_RE = re.compile(
    r"^(?:/Users|/home)/[^/]+/(?:\.openclaw|\.claude/projects)(?:/.*)?$",
)

# Matches a bare homedir like ``/home/abhirup`` or ``/Users/abhirup`` (no trailing path).
_BARE_HOMEDIR_RE = re.compile(r"^(?:/Users|/home)/[^/]+/?$")

# ``<anything>/<repo>-worktrees/<branch>[/tail]`` — the sibling-directory
# worktree convention (``~/platform-worktrees/acme-gmail``). The repo key is
# the prefix before ``-worktrees``; the next segment is the branch. The repo
# part must not start with ``.`` so the dot-prefixed shapes below win.
_NAMED_WORKTREES_RE = re.compile(r"^.*/([^/.][^/]*)-worktrees/([^/]+)(?:/.*)?$")
# The same shape for a *file* path: group 2 is the repo-relative locator
# after the branch directory, so one file in two worktrees shares it.
_NAMED_WORKTREES_PATH_RE = re.compile(r"^.*/([^/.][^/]*)-worktrees/[^/]+/(.+)$")

# ``<root>/.<x>-worktrees/<name>[/tail]`` — a tool-private worktree root
# (``~/code/.responsive-worktrees/s3c-seal``). The leading dot segment names
# the *tool*, not the repo, so the repo is unrecoverable: return the branch
# only rather than inventing a repo key like ``.responsive-worktrees``.
_ANON_WORKTREES_RE = re.compile(r"^.*/\.[^/]*-worktrees/([^/]+)(?:/.*)?$")

# ``<root>/.codex-workspaces/<name>[/tail]`` — same deal, different tool.
_CODEX_WORKSPACES_RE = re.compile(r"^.*/\.codex-workspaces/([^/]+)(?:/.*)?$")

# ``<anything>/worktrees/<name>[/tail]`` with no repo-bearing prefix, e.g.
# ``~/.local/state/agent/teams/<team>/worktrees/<branch>``. Checked *after*
# the clone-root rules so ``~/code/<repo>/.claude/worktrees/<branch>`` keeps
# its repo. The parent segment is a team/tool id, never a repo.
_BARE_WORKTREES_RE = re.compile(r"^.*/worktrees/([^/]+)(?:/.*)?$")

# ``~/<repo>`` — a clone one level under the homedir, not a dotfile and with
# no tail. Explicit rather than left to the last-segment fallback so the
# intent is testable.
_HOMEDIR_DIRECT_RE = re.compile(r"^(?:/Users|/home)/[^/]+/([^/.][^/]*)$")

# Last-segment fallback deny-list. These are container directories people
# clone *into*, never repos themselves; stamping one as a repo key mints a
# bogus repo that then out-ranks nothing and shows up in every facet.
NON_REPO_SEGMENTS = frozenset(
    {
        "code",
        "worksheets",
        "scratch",
        "tmp",
        "src",
        "projects",
        "home",
        "Users",
        "worktrees",
        # ``~/repos`` itself, and OpenClaw-style ``…/workspace`` dirs.
        "repos",
        "workspace",
        # ``~/Documents/GitHub`` with no clone under it.
        "Documents",
        "GitHub",
    }
)

# Directories directly under a clone root (``~/code/<x>``) that hold scratch
# work or other checkouts rather than being a clone themselves. Observed on
# the team boxes (2026-09-24): ``~/code/worksheets/**`` is not a git repo.
CLONE_ROOT_CONTAINERS = frozenset({"code", "worksheets", "worktrees"})

# In-repo worktree prefixes. Branch is the next segment.
_WORKTREE_PREFIX_RE = re.compile(r"^(?:\.claude/worktrees|worktrees|\.worktrees)/([^/]+)(?:/.*)?$")
# Locator after the worktree id — must not consume the file tail.
_WORKTREE_LOCATOR_RE = re.compile(r"^(?:\.claude/worktrees|worktrees|\.worktrees)/[^/]+/(.*)$")

REPO_SOURCE_GIT_REMOTE = "git_remote"
REPO_SOURCE_CWD = "cwd_heuristic"
REPO_SOURCE_MCP = "mcp"
REPO_SOURCE_FILE_PATHS = "file_paths"
# The daemon resolved the git toplevel on the laptop and uploaded it via
# ``POST /api/telemetry/git-context`` (migration 017). As authoritative as a
# payload remote: both are git's own answer, not a path heuristic.
REPO_SOURCE_GIT_CONTEXT = "git_context"

# The jev evaluation model read the session's transcript and evidence and
# named the repo (``neura.telemetry.repo_attribution``, migration 028). A
# model's reading, not an observation: it fills a slot nothing else could, and
# every deterministic source replaces it.
REPO_SOURCE_JEV = "jev"

# How much a given provenance is trusted when two batches disagree about
# ``telemetry_sessions.repo_owner/repo_name``. A strictly higher rank
# overwrites; equal ranks are first-write-wins (``COALESCE``). ``file_paths``
# sits below every observed source because it is inferred from what the
# session *touched*, not from where it was launched — it is the last resort,
# not a correction. ``jev`` sits below even that: it is inferred from what the
# session *said*, so any deterministic evidence that arrives later wins.
# Callers compare ranks, never literals (``rank(file_paths) + 1`` and the like),
# so the ladder can grow a rung without touching them.
REPO_SOURCE_RANKS: dict[str, int] = {
    REPO_SOURCE_GIT_REMOTE: 4,
    REPO_SOURCE_GIT_CONTEXT: 4,
    REPO_SOURCE_MCP: 3,
    REPO_SOURCE_CWD: 3,
    REPO_SOURCE_FILE_PATHS: 2,
    REPO_SOURCE_JEV: 1,
}

#: Sources that are observations rather than inferences: a
#: ``telemetry_session_repos`` row from one of these is never replaced,
#: downgraded or removed by the jev attribution.
DETERMINISTIC_REPO_SOURCES = frozenset(set(REPO_SOURCE_RANKS) - {REPO_SOURCE_JEV} | {"path_prefix"})


def repo_source_rank(source: str | None) -> int:
    """Rank a ``repo_source`` value; unknown/NULL is 0 (always overwritable)."""
    return REPO_SOURCE_RANKS.get(source or "", 0)


def repo_source_rank_sql(column: str) -> str:
    """Render :data:`REPO_SOURCE_RANKS` as a SQL ``CASE`` over *column*.

    Kept beside the Python ranks so the ingest UPDATE, the upsert
    ``ON CONFLICT`` clause and the backfill script cannot drift apart.
    """
    whens = " ".join(
        f"WHEN '{source}' THEN {rank}"
        for source, rank in sorted(REPO_SOURCE_RANKS.items(), key=lambda kv: -kv[1])
    )
    return f"(CASE {column} {whens} ELSE 0 END)"


def session_repo_rank(repo_source: str | None, repo_name: str | None) -> int:
    """Rank an existing session attribution, including legacy and empty rows."""
    if not repo_name:
        return 0
    if repo_source is None:
        return repo_source_rank(REPO_SOURCE_CWD)
    return repo_source_rank(repo_source)


def session_repo_rank_sql(source_col: str, name_col: str) -> str:
    """SQL twin of :func:`session_repo_rank` for a row already stored."""
    return (
        f"(CASE WHEN {name_col} IS NULL THEN 0 "
        f"WHEN {source_col} IS NULL "
        f"THEN {repo_source_rank(REPO_SOURCE_CWD)} "
        f"ELSE {repo_source_rank_sql(source_col)} END)"
    )


SESSION_REPO_RANK_SQL = session_repo_rank_sql("repo_source", "repo_name")
SESSION_REPO_RANK_SQL_QUALIFIED = session_repo_rank_sql(
    "telemetry_sessions.repo_source", "telemetry_sessions.repo_name"
)

GIT_VERIFIED_SOURCES = (REPO_SOURCE_GIT_REMOTE, REPO_SOURCE_GIT_CONTEXT)


def root_named_sql(alias: str = "s") -> str:
    """SQL: a git root stored for the session's host names its repository."""
    return (
        "EXISTS (SELECT 1 FROM telemetry_git_contexts g "
        "JOIN telemetry_devices d ON d.user_id = g.user_id AND d.hostname = g.hostname "
        f"WHERE d.id = {alias}.device_id AND d.user_id = {alias}.user_id "
        f"AND g.repo_name = {alias}.repo_name "
        f"AND g.repo_owner IS NOT DISTINCT FROM {alias}.repo_owner)"
    )


def slot_sql(alias: str = "s") -> str:
    """SQL: the session's repository is jev's to fill or replace."""
    return (
        f"({alias}.repo_name IS NULL OR {alias}.repo_source = '{REPO_SOURCE_JEV}' "
        f"OR (NOT {is_canonical_sql(f'{alias}.repo_name')} "
        f"AND {alias}.repo_source IS DISTINCT FROM '{REPO_SOURCE_GIT_REMOTE}' "
        f"AND {alias}.repo_source IS DISTINCT FROM '{REPO_SOURCE_GIT_CONTEXT}' "
        f"AND NOT {root_named_sql(alias)}))"
    )


def is_slot(repo_name: str | None, repo_source: str | None, *, root_named: bool = False) -> bool:
    """Python twin of :func:`slot_sql` for a row already read."""
    if repo_name is None or repo_source == REPO_SOURCE_JEV:
        return True
    return (
        canonicalize(None, repo_name) is None
        and repo_source not in GIT_VERIFIED_SOURCES
        and not root_named
    )


def modal_repo(
    candidates: Iterable[tuple[str | None, str | None]],
) -> tuple[str | None, str | None]:
    """Return the most-touched ``(repo_owner, repo_name)`` from *candidates*.

    Every candidate counts once; :func:`weighted_modal_repo` is the same
    decision over pre-aggregated ``(owner, name, count)`` triples.

    The last-resort attribution path: when a session's ``cwd`` yields no
    repo, the files it actually read and edited usually do. Ties break on
    first-seen order so the result is deterministic for a given batch.
    ``repo_owner`` is the most common non-empty owner observed *for the
    winning name* — an owner from a different repo is never borrowed.

    The mode is taken over repo *identity*, not name: ``alice/api`` and
    ``bob/api`` are different repositories, so ``alice/api`` ×3 +
    ``bob/api`` ×3 never out-votes ``company/web`` ×5. An ownerless
    observation of a name is folded into that name's owned bucket only
    when exactly one owner was ever seen for it; otherwise it stays its
    own ``(None, name)`` bucket.

    Dot-prefixed names (``.responsive-worktrees``) and *ownerless* container
    segments (``code``, ``worksheets``) are directories that older ingest
    stored as repo keys; they are ignored so they cannot be re-promoted. An
    owner-qualified candidate is an established identity and always counts.

    Pure: no IO. Safe to call from inside a transaction.
    """
    return weighted_modal_repo((owner, name, 1) for owner, name in candidates)


def weighted_modal_repo(
    candidates: Iterable[tuple[str | None, str | None, int]],
) -> tuple[str | None, str | None]:
    """:func:`modal_repo` over ``(owner, name, weight)`` triples.

    A grouped query (``COUNT(*) … GROUP BY path``) feeds this directly, so
    a session with millions of touches never becomes millions of Python
    tuples. Non-positive weights count as 1, like a single observation.
    Same ignore rules, owner folding and first-seen tie-break.
    """
    counts: Counter[tuple[str | None, str]] = Counter()
    order: dict[tuple[str | None, str], int] = {}
    owners_by_name: dict[str, set[str]] = {}
    for owner, name, weight in candidates:
        repo = (name or "").strip()
        who = (owner or "").strip() or None
        if not repo or repo.startswith("."):
            continue
        if who is None and repo in NON_REPO_SEGMENTS:
            # An ownerless ``code`` is a directory guess; ``my-org/code``
            # is an established identity and is kept.
            continue
        key = (who, repo)
        counts[key] += max(int(weight), 1)
        order.setdefault(key, len(order))
        if who:
            owners_by_name.setdefault(repo, set()).add(who)
    if not counts:
        return (None, None)
    for (who, repo), n in list(counts.items()):
        known = owners_by_name.get(repo)
        if who is None and known and len(known) == 1:
            owned = (next(iter(known)), repo)
            counts[owned] += n
            order[owned] = min(order[owned], order[(None, repo)])
            del counts[(None, repo)]
    best = min(counts, key=lambda key: (-counts[key], order[key]))
    return best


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

    # Normalize: drop a ``file://`` scheme, then strip trailing slashes
    # (but keep a leading ``/``).
    normalized = _strip_file_scheme(cwd).rstrip("/")
    if not normalized:
        # All-slashes input (``"///"``) collapses to root, which has no repo.
        return (None, None)

    # 0. Tool-private worktree roots. The dot segment names the *tool*
    #    (``.responsive-worktrees``, ``.codex-workspaces``), so the repo is
    #    unrecoverable from the path — but the worktree name is still a
    #    branch. Returning ``(None, <name>)`` keeps the session in the
    #    "unattributed" bucket instead of minting a repo key nobody has.
    #    Checked first: ``~/code/.responsive-worktrees/x`` would otherwise
    #    fall into the ``~/code/<repo>`` rule and yield ``.responsive-worktrees``.
    for pattern in (_CODEX_WORKSPACES_RE, _ANON_WORKTREES_RE):
        anon = pattern.match(normalized)
        if anon:
            return (None, anon.group(1))

    # ``~/data/codex-worktrees/<id>/<repo>`` would otherwise read as the
    # sibling-worktree shape below and mint a repo called ``codex``.
    codex_data = _DATA_CODEX_WORKTREE_RE.match(normalized)
    if codex_data:
        return (codex_data.group(1), None)

    # 1. Sibling-directory worktrees: ``<anything>/<repo>-worktrees/<branch>``.
    named = _NAMED_WORKTREES_RE.match(normalized)
    if named:
        return (named.group(1), named.group(2))

    t3 = _T3_WORKTREE_RE.match(normalized)
    if t3:
        return (t3.group(1), t3.group(2))

    conductor = _CONDUCTOR_WORKSPACES_RE.match(normalized)
    if conductor:
        return (conductor.group(1), conductor.group(2))

    if _NO_REPO_ROOTS_RE.match(normalized):
        return (None, None)

    for pattern in (_HOMEDIR_CODE_RE, _HOMEDIR_DATA_CODE_RE, *_EXTRA_CLONE_ROOTS):
        m = pattern.match(normalized)
        if m:
            repo_key = m.group(1)
            tail = m.group(2) or ""
            branch: str | None = None
            if tail:
                worktree_match = _WORKTREE_PREFIX_RE.match(tail)
                if worktree_match:
                    branch = worktree_match.group(1)
            return (repo_key, branch)

    # 2. Generic ``.../worktrees/<name>`` with no repo-bearing prefix, e.g.
    #    ``~/.local/state/agent/teams/<team>/worktrees/<branch>``. Only
    #    reached after the clone-root rules above, so an in-repo
    #    ``.claude/worktrees/<branch>`` keeps its repo.
    bare_worktree = _BARE_WORKTREES_RE.match(normalized)
    if bare_worktree:
        return (None, bare_worktree.group(1))

    # 3. Bare homedir, e.g. ``/home/abhirup`` — no repo identity.
    if _BARE_HOMEDIR_RE.match(normalized):
        return (None, None)

    # 4. A clone one level under the homedir: ``~/neura-frontend``.
    direct = _HOMEDIR_DIRECT_RE.match(normalized)
    if direct:
        if direct.group(1) in NON_REPO_SEGMENTS:
            # ``/home/dev/code`` is the clone *root*, not a repo called ``code``.
            return (None, None)
        return (direct.group(1), None)

    # 5. Fallback: last non-empty path segment as the repo key. This catches
    #    ad-hoc dirs (``/tmp/ct-review-pr2``, ``/private/tmp/foo``,
    #    ``/opt/projects/my-thing``) that aren't under a homedir but still
    #    have a recoverable identity. Container directories people clone
    #    *into* are excluded — ``/home/dev/code`` is not a repo called
    #    ``code``.
    segments = [seg for seg in normalized.split("/") if seg]
    if not segments:
        return (None, None)
    last = segments[-1]
    # A dotdir (``~/.config``, ``~/.cache/foo``) is tool state, not a clone.
    if last in NON_REPO_SEGMENTS or last.startswith("."):
        return (None, None)
    return (last, None)


def _strip_file_scheme(path: str) -> str:
    """Drop a leading ``file://`` so URL-shaped cwds classify like paths."""
    if path.startswith("file://"):
        return path[len("file://") :] or "/"
    return path


def _strip_worktree_prefix(tail: str) -> str:
    """Drop ``.claude/worktrees/<id>/`` (and siblings) so locators match."""
    if not tail:
        return ""
    worktree_match = _WORKTREE_LOCATOR_RE.match(tail)
    if worktree_match:
        return worktree_match.group(1)
    return tail


def repo_locator_from_path(path: str | None) -> tuple[str, str] | None:
    """Return ``(repo_key, locator)`` from a known clone/worktree prefix.

    Repo identity comes from the *path*, not the session cwd:

    * ``~/code/<repo>/...`` / ``~/data/code/<repo>/...``
    * ``~/.t3/worktrees/<repo>/<id>/...``

    Worktree segments are stripped so the same file in two worktrees
    shares a locator. Returns ``None`` when the path is not under a
    known prefix (caller may fall back to session cwd / git_root).
    """
    if not path or not isinstance(path, str):
        return None
    raw = _strip_file_scheme(path.strip())
    if not raw:
        return None
    normalized = raw.rstrip("/")
    if not normalized:
        return None

    # Same precedence as :func:`derive_repo_from_cwd`, so a file and the
    # cwd it was edited from can never disagree about the repo. A
    # tool-private root (``~/code/.responsive-worktrees/<wt>/…``) names the
    # tool, not the repo: no prefix match, and the caller falls back to
    # relativising against the session cwd. Without this the
    # ``~/code/<repo>`` rule below would read ``.responsive-worktrees`` as
    # the repo key and the ``file_paths`` fallback would stamp it.
    if _CODEX_WORKSPACES_RE.match(normalized) or _ANON_WORKTREES_RE.match(normalized):
        return None

    codex_data = _DATA_CODEX_WORKTREE_RE.match(normalized)
    if codex_data:
        locator = _strip_worktree_prefix(codex_data.group(2) or "")
        return (codex_data.group(1), locator) if locator else None

    named = _NAMED_WORKTREES_PATH_RE.match(normalized)
    if named:
        return (named.group(1), named.group(2))

    t3 = _T3_WORKTREE_RE.match(normalized) or _CONDUCTOR_WORKSPACES_RE.match(normalized)
    if t3:
        repo_key = t3.group(1)
        locator = t3.group(3) or ""
        return (repo_key, locator) if locator else None

    if _NO_REPO_ROOTS_RE.match(normalized):
        return None

    for pattern in (_HOMEDIR_CODE_RE, _HOMEDIR_DATA_CODE_RE, *_EXTRA_CLONE_ROOTS):
        match = pattern.match(normalized)
        if not match:
            continue
        repo_key = match.group(1)
        if repo_key in CLONE_ROOT_CONTAINERS:
            # ``~/code/worksheets/…`` is a container of scratch dirs, not a
            # clone called ``worksheets``. Deliberately narrower than
            # :data:`NON_REPO_SEGMENTS`: a path under a clone root is strong
            # evidence, so only names seen as non-repos in the wild are refused.
            return None
        locator = _strip_worktree_prefix(match.group(2) or "")
        return (repo_key, locator) if locator else None
    return None


def relativize_repo_path(
    path: str | None,
    *,
    git_root: str | None = None,
    cwd: str | None = None,
    repo_name: str | None = None,
) -> str | None:
    """Turn an absolute path into a repo-relative path. Pure, no IO.

    Prefers a known clone/worktree prefix on *path* so a file in clone B
    is not dropped (or attributed to session cwd A).
    """
    if not path or not isinstance(path, str):
        return None
    raw = path.strip()
    if not raw:
        return None
    prefixed = repo_locator_from_path(raw)
    if prefixed:
        return prefixed[1]
    for root in (git_root, cwd):
        if not root:
            continue
        prefix = root.rstrip("/") + "/"
        if raw.startswith(prefix):
            rel = raw[len(prefix) :]
            return rel or None
        if raw.rstrip("/") == root.rstrip("/"):
            return None
    if repo_name and raw.startswith("/"):
        # Absolute paths only: a relative path is already repo-relative, and a
        # package directory named like the repo (``src/neura/``) is not a clone root.
        marker = f"/{repo_name}/"
        idx = raw.find(marker)
        if idx >= 0:
            return raw[idx + len(marker) :] or None
    if raw.startswith("/"):
        return None
    return raw.lstrip("./") or None
