"""Commit-level evidence for :mod:`neura.telemetry.originating_sessions` (project 033).

Pure helpers — no I/O. A PR's commits come from the main DB / GitHub
(:class:`PrContext`, assembled by the caller); what the telemetry DB knows about
them comes through the :class:`~neura.telemetry.originating_sessions.TelemetryReader`.
The two are joined here, in application code (ADR-0023).

Evidence, most precise first:

* **trailer** — ``Claude-Session:`` / ``Agent-Session:`` lines in a commit
  message name the session that wrote it (:func:`trailer_session_refs`).
* **commit log** — ``telemetry_commits`` (the agent-skills ``post-commit`` hook)
  records the harness and its session id for each SHA.
* **SHA in output** — ``telemetry_session_commits``: the abbreviated SHA the
  session printed when it committed, prefix-matched against the PR's full SHAs,
  in the same repo (:func:`match_prefixes`).

When no session is found, :func:`unattributed_reason` says why.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

#: Every reason a comment can end up without an originating session.
UNATTRIBUTED_REASONS: tuple[str, ...] = (
    "written_by_hand",
    "author_no_telemetry",
    "bot",
    "tool_not_captured",
    "no_match",
)
#: ``telemetry_commits.tool`` values that are not an agent harness.
NON_AGENT_TOOLS: frozenset[str] = frozenset({"human", "other"})
#: Shortest abbreviation git prints; shorter prefixes are too ambiguous to trust.
MIN_PREFIX = 7

_TRAILER_RE = re.compile(r"^(?:claude|agent)-session:[ \t]*(\S+)[ \t]*$", re.I | re.M)


@dataclass(frozen=True)
class PrCommit:
    sha: str
    message: str = ""
    committed_at: datetime | None = None
    author_login: str | None = None


@dataclass(frozen=True)
class CommitLogRow:
    """One ``telemetry_commits`` row."""

    sha: str
    user_id: str
    tool: str
    session_id: str | None = None
    cwd: str | None = None
    branch: str | None = None
    committed_at: datetime | None = None


@dataclass
class PrContext:
    """What the caller knows about the PR beyond its number.

    ``line_sha`` is the PR commit that last touched the commented line (inline
    comments only; ``None`` when unknown or not a PR commit). ``author_user_id``
    is the PR author's Neura user (``user_identity_links``), when linked.
    """

    commits: list[PrCommit] = field(default_factory=list)
    line_sha: str | None = None
    author_login: str | None = None
    author_user_id: str | None = None

    @property
    def shas(self) -> list[str]:
        return [c.sha for c in self.commits]


def trusted_log(
    log: Mapping[str, CommitLogRow], author_user_id: str | None
) -> dict[str, CommitLogRow]:
    """Commit-log rows usable for a PR: only those the PR author's linked Neura user
    reported, and none when the author is not linked. Any authenticated user can report any
    ``(repo, sha)``, so another person's report never speaks for the author's commits (not
    as a session, not as ``human``)."""
    if author_user_id is None:
        return {}  # fail closed: an unverified reporter never speaks for the PR
    return {sha: r for sha, r in log.items() if r.user_id == author_user_id}


def is_bot_login(login: str | None) -> bool:
    return bool(login) and login.lower().endswith("[bot]")


def trailer_session_refs(message: str | None) -> list[str]:
    """External session ids named by ``Claude-Session:`` / ``Agent-Session:`` trailers.

    A value may be a bare id, ``<tool>:<id>``, or a URL whose last path segment is
    the id (``https://claude.ai/code/session_01…``); each form yields its candidates,
    most specific first, deduplicated.
    """
    out: list[str] = []
    for raw in _TRAILER_RE.findall(message or ""):
        value = raw.strip().rstrip(".,;")
        cands = [value]
        if "://" in value:
            tail = urlparse(value).path.rstrip("/").rsplit("/", 1)[-1]
            cands.append(tail)
        elif ":" in value:
            cands.append(value.split(":", 1)[1])
        for c in cands:
            if c and c not in out:
                out.append(c)
    return out


def match_prefixes(short_shas: Iterable[str], full_shas: Sequence[str]) -> dict[str, str]:
    """``short -> full`` for each abbreviation that is a prefix of exactly one full SHA.

    Scoped by the caller to one repo's PR commits; an abbreviation shorter than
    :data:`MIN_PREFIX` or matching two PR commits is dropped rather than guessed.
    """
    fulls = [f.lower() for f in full_shas]
    out: dict[str, str] = {}
    for short in short_shas:
        s = short.lower()
        if len(s) < MIN_PREFIX:
            continue
        hits = [f for f in fulls if f.startswith(s)]
        if len(hits) == 1:
            out[short] = hits[0]
    return out


def prefix_keys(full_shas: Iterable[str]) -> list[str]:
    """The indexed ``left(short_sha, 7)`` keys for ``full_shas``."""
    return sorted({f.lower()[:MIN_PREFIX] for f in full_shas if len(f) >= MIN_PREFIX})


def unattributed_reason(
    ctx: PrContext | None,
    log: Mapping[str, CommitLogRow],
    *,
    author_has_telemetry: bool,
) -> str:
    """Why no session was found, first match wins (see :data:`UNATTRIBUTED_REASONS`).

    * ``bot`` — the PR (or every one of its commits) was authored by a bot account.
    * ``written_by_hand`` — the commit hook saw the relevant commits made with no agent
      (the commented line's commit when known, else every logged PR commit).
    * ``tool_not_captured`` — an agent made the commit (hook or trailer says so) but no
      human-steered session of it is in telemetry (a harness the daemon does not tail,
      or a session never uploaded).
    * ``author_no_telemetry`` — the PR author has no linked Neura user or no sessions.
    * ``no_match`` — the author has telemetry, yet nothing links it to this PR.
    """
    ctx = ctx or PrContext()
    if is_bot_login(ctx.author_login) or (
        ctx.commits and all(is_bot_login(c.author_login) for c in ctx.commits)
    ):
        return "bot"
    if ctx.line_sha and ctx.line_sha in log and log[ctx.line_sha].tool == "human":
        return "written_by_hand"
    if ctx.line_sha and ctx.line_sha in log:
        relevant = [log[ctx.line_sha]]
    else:
        relevant = [log[s] for s in ctx.shas if s in log]
    if relevant and all(r.tool == "human" for r in relevant):
        return "written_by_hand"
    agent_made = any(r.tool not in NON_AGENT_TOOLS for r in relevant) or any(
        trailer_session_refs(c.message) for c in ctx.commits
    )
    if agent_made:
        return "tool_not_captured"
    if not author_has_telemetry:
        return "author_no_telemetry"
    return "no_match"
