"""The sticky review comment names the coding sessions that produced the pull request.

A session is listed when it opened the pull request, worked on its branch, or
committed on it. The same rule as the reviews inbox. A URL only pasted in a
prompt is not involvement. The family root is the transcript a person opens.
A telemetry miss leaves the comment without this section. The review still posts.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

import structlog

logger = structlog.get_logger(__name__)

DEFAULT_ORIGIN = "https://neura.abhirupghosh.com"
MAX_LISTED = 8
SECTION_MARK = "<!-- neura:coding-sessions -->"
_CHILD_KINDS = frozenset({"spawned_subagent", "workflow_run", "workflow_agent"})
_HARNESS = re.compile(
    r"^(?:<\w+_(?:mode|role)>|you are\s+(?:grok|claude|codex|chatgpt)\b)",
    re.IGNORECASE,
)


def public_origin(env: Mapping[str, str] | None = None) -> str:
    """Public Neura origin. ``FRONTEND_PUBLIC_URL``, else production."""
    source = os.environ if env is None else env
    raw = (source.get("FRONTEND_PUBLIC_URL") or "").strip().rstrip("/")
    return raw or DEFAULT_ORIGIN


def transcript_path(session: Mapping[str, Any]) -> str:
    """Family-root transcript path. An agent child opens on its own page."""
    session_id = quote(str(session.get("session_id") or ""), safe="")
    child = bool(session.get("parent_external_id")) or session.get("kind") in _CHILD_KINDS
    folder = "agents/" if child else ""
    return f"/transcripts/{folder}{session_id}"


def link_reason(session: Mapping[str, Any]) -> str:
    """Why this session is on the pull request, in the inbox's words."""
    evidence = str(session.get("evidence") or "")
    if "ambiguous" in evidence:
        return "same branch name"
    if evidence.startswith("gh_pr_create") or evidence in {
        "mcp_create_pull_request",
        "gh_pr_create_existing",
        "git_push_existing_pr",
    }:
        return "opened the pull request"
    source = session.get("source")
    if source == "sha":
        return "committed on it"
    if source == "branch":
        return "worked on the branch"
    if evidence == "prompt" or session.get("confidence") == "low":
        return "mentioned in the prompt"
    return "touched the pull request"


def _title(session: Mapping[str, Any]) -> str | None:
    raw = str(session.get("digest_title") or "").strip()
    if not raw or _HARNESS.match(raw):
        return None
    text = " ".join(raw.split())
    text = text.replace("[", "(").replace("]", ")")
    return text[:120]


def coding_sessions_section(
    sessions: Sequence[Mapping[str, Any]],
    *,
    origin: str,
) -> str:
    """Markdown appended to the sticky summary. Empty when nothing is linked."""
    rows = [row for row in sessions if row.get("session_id")]
    if not rows:
        return ""
    base = origin.rstrip("/") or DEFAULT_ORIGIN
    total = rows[0].get("session_count")
    if not isinstance(total, int):
        total = len(rows)
    shown = rows[:MAX_LISTED]
    lines = [SECTION_MARK, "<h4>Coding sessions</h4>", ""]
    for session in shown:
        session_id = str(session["session_id"])
        href = base + transcript_path(session)
        label = _title(session) or "transcript"
        lines.append(f"- `{session_id}` [{label}]({href}), {link_reason(session)}")
    extra = total - len(shown)
    if extra > 0:
        owner = shown[0].get("repo_owner")
        name = shown[0].get("repo_name")
        number = shown[0].get("pr_number")
        if owner and name and number:
            more = (
                f"{base}/reviews/{quote(str(owner), safe='')}/"
                f"{quote(str(name), safe='')}/{int(number)}#sessions"
            )
            lines.append(f"- and {extra} more on [Neura]({more})")
        else:
            lines.append(f"- and {extra} more")
    return "\n".join(lines) + "\n"


def append_coding_sessions(body: str, section: str) -> str:
    """Add the section once. A body that already carries the mark is left as it is."""
    if not section or SECTION_MARK in body:
        return body
    return body.rstrip("\n") + "\n\n" + section


async def sessions_for_pr(repo: str, pr_number: int) -> list[dict[str, Any]]:
    """Family roots for ``owner/name`` and a pull request number.

    Telemetry is a separate database. When it is down or unset, this returns
    an empty list so the review comment still posts.
    """
    owner, sep, name = str(repo).partition("/")
    if not sep or not owner or not name or "/" in name:
        return []
    try:
        from neura.db.repositories.telemetry_repo import TelemetrySessionRepository
        from neura.db.telemetry_pool import get_telemetry_pool

        pool = await get_telemetry_pool()
        rows = await TelemetrySessionRepository(pool).list_pr_sessions(
            [(owner.lower(), name.lower(), int(pr_number))],
            per_pr=MAX_LISTED,
        )
    except Exception:
        logger.warning(
            "reviews.pr_sessions_unavailable",
            repo=repo,
            pr=pr_number,
            exc_info=True,
        )
        return []
    return list(rows)
