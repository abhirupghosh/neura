"""Join harness memory files to the chat sessions that loaded them.

Claude auto-memory lives at ``~/.claude/projects/<project_key>/memory/``.
The project key is the cwd with ``/`` replaced by ``-``, so a session
cwd ``/home/a/data/code/neura`` joins to
``-home-a-data-code-neura``. Topic files are on-demand; the
index ``MEMORY.md`` is loaded at session start.

Codex/Grok global stores apply to every session of that tool. Grok
workspace dirs are ``<slug>-<hash8>/``.
"""

from __future__ import annotations

from typing import Any


def claude_project_key(cwd: str | None) -> str | None:
    """Encode a cwd the way Claude names ``~/.claude/projects/<key>``."""
    if not cwd:
        return None
    normalized = cwd.replace("\\", "/").rstrip("/")
    if not normalized:
        return None
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    return normalized.replace("/", "-")


def project_key_matches(session_key: str | None, memory_key: str | None) -> bool:
    """True when a session's encoded cwd is this memory tree (or a subdir)."""
    if not session_key or not memory_key:
        return False
    if session_key == memory_key:
        return True
    return session_key.startswith(memory_key + "-")


def grok_workspace_matches(repo_name: str | None, memory_key: str | None) -> bool:
    """Grok workspace dirs are ``<repo-slug>-<hash8>``."""
    if not repo_name or not memory_key:
        return False
    if memory_key == repo_name:
        return True
    return memory_key.startswith(repo_name + "-") and len(memory_key) >= len(repo_name) + 9


def is_harness_memory_path(path: str | None) -> bool:
    if not path:
        return False
    normalized = path.replace("\\", "/")
    if "/.claude/projects/" in normalized and "/memory/" in normalized:
        return True
    if "/.grok/memory/" in normalized:
        return True
    return "/.codex/memories/" in normalized


def on_path_status(*, role: str | None, session_id: str, source_session_id: str) -> str:
    """How this file sat on the agent path.

    * ``read`` — the session explicitly opened it
    * ``loaded`` — index auto-injected at start (MEMORY.md)
    * ``available`` — topic file in the same tree, not opened this session
    """
    if source_session_id == session_id:
        return "read"
    if role == "index":
        return "loaded"
    return "available"


def merge_memory_rows(
    *,
    session_id: str,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep the latest snapshot per locator; prefer a same-session read."""
    by_locator: dict[str, dict[str, Any]] = {}
    for raw in rows:
        locator = str(raw.get("locator") or "")
        if not locator:
            continue
        extras = raw.get("extras") or {}
        if not isinstance(extras, dict):
            extras = {}
        role = raw.get("role") or extras.get("role")
        source_session = str(raw.get("session_id") or "")
        status = on_path_status(
            role=str(role) if role else None,
            session_id=session_id,
            source_session_id=source_session,
        )
        candidate = {
            "locator": locator,
            "role": role or "topic",
            "scope": extras.get("scope") or raw.get("scope"),
            "project_key": extras.get("project_key") or raw.get("project_key"),
            "action": raw.get("action"),
            "via": raw.get("via"),
            "on_path": status,
            "bytes": extras.get("bytes") or raw.get("bytes"),
            "lines": extras.get("lines") or raw.get("lines"),
            "sha256": extras.get("sha256") or raw.get("sha256"),
            "content": raw.get("content"),
            "occurred_at": raw.get("occurred_at"),
            "path_abs": extras.get("path_abs"),
        }
        current = by_locator.get(locator)
        if current is None:
            by_locator[locator] = candidate
            continue
        if current["on_path"] != "read" and status == "read":
            candidate["content"] = candidate["content"] or current["content"]
            by_locator[locator] = candidate
            continue
        if current["on_path"] == "read" and status != "read":
            if not current.get("content") and candidate.get("content"):
                current["content"] = candidate["content"]
            continue
        cur_at = current.get("occurred_at")
        new_at = candidate.get("occurred_at")
        if new_at and (cur_at is None or new_at >= cur_at):
            if not candidate.get("content"):
                candidate["content"] = current.get("content")
            by_locator[locator] = candidate
    index_first = {"index": 0, "topic": 1, "log": 2, "store": 3}
    return sorted(
        by_locator.values(),
        key=lambda row: (index_first.get(str(row.get("role")), 9), str(row.get("locator"))),
    )
