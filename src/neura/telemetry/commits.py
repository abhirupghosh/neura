"""``git_commit`` telemetry events → ``telemetry_commits`` rows (project 033).

The agent-skills global ``post-commit`` git hook reports every commit made on a
Neura laptop, whichever harness (or none) made it. The event carries::

    sha            full commit SHA
    remote_url     the repo's remote (userinfo is stripped again server-side)
    branch         branch at commit time (nullable: detached HEAD)
    cwd            working directory the commit was made from
    committed_at   commit timestamp (ISO-8601)
    tool           'human' | 'claude' | 'codex' | 'grok' | 'cursor' (others → 'other')
    session_id     the harness's external session id, when it knew one

It may arrive either as a ``POST /api/telemetry/commits`` item or as an event of
``type='git_commit'`` in a ``POST /api/telemetry/events`` batch (fields in
``payload``; the event's ``tool`` / ``external_session_id`` / ``occurred_at``
fill the gaps). Both paths go through :func:`normalize_commit`, which returns
``None`` for anything that cannot be keyed (no valid SHA, no remote) so a bad
item is dropped and counted, never a batch-level error.

Pure module; the repository is :mod:`neura.db.repositories.telemetry_commit_repo`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from neura.telemetry.git_context import parse_remote

EVENT_TYPE = "git_commit"
COMMIT_TOOLS: frozenset[str] = frozenset(
    {"human", "claude", "codex", "grok", "cursor", "devin", "other"}
)
_SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_MAX_TEXT = 1024
_MAX_SESSION = 255
_MAX_REMOTE = 2048


@dataclass(frozen=True)
class CommitRecord:
    repo: str
    sha: str
    user_id: str
    tool: str
    session_id: str | None
    remote_url: str | None
    branch: str | None
    cwd: str | None
    committed_at: datetime


def _text(value: Any, cap: int = _MAX_TEXT) -> str | None:
    if not isinstance(value, str) or "\x00" in value:
        return None  # Postgres text cannot hold NUL
    value = value.strip()
    return value[:cap] if value else None


def _ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    elif isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
        try:
            dt = datetime.fromtimestamp(float(value), UTC)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def repo_key(remote_url: str | None) -> tuple[str | None, str | None]:
    """``(repo, stripped_remote)``: lower ``owner/name`` for GitHub, else the stripped URL."""
    stripped, owner, name = parse_remote(remote_url)
    if owner and name:
        return f"{owner}/{name}".lower(), stripped
    if stripped:
        return stripped.lower()[:_MAX_TEXT], stripped
    return None, None


def normalize_tool(value: Any) -> str:
    tool = value.strip().lower() if isinstance(value, str) else ""
    return tool if tool in COMMIT_TOOLS else "other"


def normalize_commit(
    user_id: str,
    item: Mapping[str, Any],
    *,
    default_tool: str | None = None,
    default_session: str | None = None,
    default_time: datetime | None = None,
) -> CommitRecord | None:
    """One hook item → a keyed record, or ``None`` when it cannot be stored."""
    sha = item.get("sha")
    sha = sha.strip().lower() if isinstance(sha, str) else ""
    if not _SHA_RE.match(sha):
        return None
    raw = item.get("remote_url") or item.get("remote") or item.get("repo_url")
    if any(isinstance(v, str) and "\x00" in v for v in item.values()):
        return None  # one un-storable field must not fail the batch around it
    if not isinstance(raw, str) or len(raw) > _MAX_REMOTE:
        return None  # sanitize the whole URL, never a truncated one (credentials may follow)
    repo, stripped = repo_key(raw.strip() or None)
    if repo is None or stripped is None:
        return None
    stripped = stripped[:_MAX_TEXT]
    committed_at = _ts(item.get("committed_at")) or default_time
    if committed_at is None:
        return None
    tool = item.get("tool") or default_tool
    session = _text(item.get("session_id"), _MAX_SESSION) or _text(default_session, _MAX_SESSION)
    return CommitRecord(
        repo=repo,
        sha=sha,
        user_id=user_id,
        tool=normalize_tool(tool),
        session_id=session,
        remote_url=stripped,
        branch=_text(item.get("branch")),
        cwd=_text(item.get("cwd")),
        committed_at=committed_at,
    )
