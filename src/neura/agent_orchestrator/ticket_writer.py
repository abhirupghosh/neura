"""GitHub Issues ticket comment writeback.

Phase D of the GitHub Issues cutover. Canonical ``ticket_id`` values in
``owner/repo#number`` form write to GitHub via
:meth:`GitHubClient.post_issue_comment`. Non-GitHub ticket ids are
skipped with a clear reason — Linear writeback has been removed.

Failure mode: never raise — every path returns a :class:`CommentResult`
so fan-out cannot block the primary DB write.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import structlog

from neura.agent_orchestrator.ticket_id import parse_github_ticket_id

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


MirrorStatus = Literal["ok", "skipped", "failed"]
"""Outcome of a single ticket-comment mirror attempt.

* ``ok``      — provider returned a comment id.
* ``skipped`` — non-error skip (e.g. missing client, non-GitHub ticket_id).
* ``failed``  — provider raised / returned no comment id.
"""


@dataclass(slots=True)
class CommentResult:
    """Outcome of posting one ticket comment via fan-out."""

    status: MirrorStatus
    reason: str | None = None
    comment_id: str | None = None
    raw: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Body formatters — markdown shared by GitHub Issues comments
# ---------------------------------------------------------------------------


def _short_token(claim_token: str | None) -> str:
    """Return the first 8 chars of a claim_token UUID, or ``unknown``."""
    if not claim_token:
        return "unknown"
    raw = str(claim_token).replace("-", "")
    return raw[:8] if raw else "unknown"


def format_claim_comment_body(
    *,
    claim_token: str,
    claimed_by_user: str,
    ttl_seconds: int,
    agent_label: str | None = None,
) -> str:
    """Build the comment body for a fresh claim."""
    who = agent_label or claimed_by_user
    short = _short_token(claim_token)
    return (
        f"**Agent**: `{who}` claimed this ticket\n\n"
        f"TTL: `{ttl_seconds}s` — heartbeat at least every "
        f"`{max(ttl_seconds // 3, 1)}s` to avoid the reaper.\n\n"
        f"_claim `{short}` — see `agent_orchestrator.ticket_claim`_"
    )


def format_release_comment_body(
    *,
    claim_token: str,
    reason: str,
) -> str:
    """Build the comment body for a release event."""
    short = _short_token(claim_token)
    return (
        f"**Agent**: released claim — `reason={reason}`\n\n"
        f"_claim `{short}` — see `agent_orchestrator.ticket_claim`_"
    )


def format_progress_comment_body(
    *,
    summary: str,
    details: str | None = None,
    evidence_refs: list[dict[str, Any]] | None = None,
    claim_token: str | None = None,
    agent_label: str | None = None,
) -> str:
    """Build the comment body for a progress event."""
    short = _short_token(claim_token)
    who = agent_label or "agent"
    parts: list[str] = [f"**Agent**: `{who}` posted progress", "", summary.strip()]
    if details and details.strip():
        parts.append("")
        parts.append(details.strip())
    if evidence_refs:
        parts.append("")
        parts.append("**Evidence**:")
        for ref in evidence_refs:
            kind = ref.get("kind", "ref") if isinstance(ref, dict) else "ref"
            ref_id = ref.get("id", "") if isinstance(ref, dict) else ""
            if ref_id:
                parts.append(f"- `{kind}` → `{ref_id}`")
            else:
                parts.append(f"- `{kind}`")
    parts.append("")
    parts.append(f"_claim `{short}` — see `agent_orchestrator.ticket_progress`_")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Writeback
# ---------------------------------------------------------------------------


async def post_ticket_comment(
    *,
    ticket_id: str | None = None,
    body_md: str,
    user_id: str | None = None,
    linear_issue_id: str | None = None,
) -> CommentResult:
    """Post a comment on the GitHub issue identified by ``ticket_id``.

    Accepts legacy ``linear_issue_id`` as an alias for the id parameter.
    Only ``owner/repo#number`` ids are written; everything else is
    skipped with ``reason='non_github_ticket_id'``.
    """
    tid = (ticket_id if ticket_id is not None else linear_issue_id) or ""
    tid = str(tid).strip()
    if not tid:
        return CommentResult(status="failed", reason="missing_ticket_id")

    gh_ref = parse_github_ticket_id(tid)
    if gh_ref is None:
        logger.info(
            "ticket_writer.skipped_non_github",
            ticket_id=tid,
            user_id=user_id,
            reason="non_github_ticket_id",
        )
        return CommentResult(status="skipped", reason="non_github_ticket_id")

    return await _post_github_comment(
        owner=gh_ref.owner,
        repo=gh_ref.repo,
        number=gh_ref.number,
        body_md=body_md,
        ticket_id=tid,
        user_id=user_id,
    )


async def _post_github_comment(
    *,
    owner: str,
    repo: str,
    number: int,
    body_md: str,
    ticket_id: str,
    user_id: str | None,
) -> CommentResult:
    """Post one GitHub issue comment; never raise."""
    client = await _resolve_github_client(owner)
    if client is None:
        logger.info(
            "ticket_writer.github_skipped",
            ticket_id=ticket_id,
            user_id=user_id,
            reason="no_github_client",
        )
        return CommentResult(status="skipped", reason="no_github_client")

    try:
        data = await client.post_issue_comment(owner, repo, number, body_md)
    except Exception as exc:  # noqa: BLE001 — never raise from fan-out
        logger.warning(
            "ticket_writer.github_failed",
            ticket_id=ticket_id,
            user_id=user_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return CommentResult(status="failed", reason="github_api_error")
    finally:
        close = getattr(client, "aclose", None) or getattr(client, "close", None)
        if callable(close):
            try:
                result = close()
                if hasattr(result, "__await__"):
                    await result  # type: ignore[misc]
            except Exception:  # noqa: BLE001
                pass

    comment_id: str | None = None
    raw: dict[str, Any] | None = data if isinstance(data, dict) else None
    if raw and raw.get("id") is not None:
        comment_id = str(raw["id"])
    if not comment_id:
        logger.warning(
            "ticket_writer.github_no_comment_id",
            ticket_id=ticket_id,
            user_id=user_id,
        )
        return CommentResult(status="failed", reason="no_comment_id", raw=raw)

    logger.info(
        "ticket_writer.github_posted",
        ticket_id=ticket_id,
        user_id=user_id,
        comment_id=comment_id,
    )
    return CommentResult(status="ok", comment_id=comment_id, raw=raw)


async def _resolve_github_client(owner: str) -> Any | None:
    """Build a GitHub App installation client for ``owner``, or None."""
    try:
        from neura.github.app_auth import resolve_github_client_for_repo

        return await resolve_github_client_for_repo(owner)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "ticket_writer.github_client_lookup_failed",
            owner=owner,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None


__all__ = [
    "CommentResult",
    "MirrorStatus",
    "format_claim_comment_body",
    "format_progress_comment_body",
    "format_release_comment_body",
    "post_ticket_comment",
]
