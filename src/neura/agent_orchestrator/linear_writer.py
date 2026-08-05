"""Linear comment writeback for the agent-orchestrator fan-out.

Phase 3 of project 013 (NEU-4). The orchestrator MCP server posts
progress, claim, and release events to the database first
(``ticket_progress`` + ``ticket_claim``) and then mirrors them out to
Linear and Slack via fire-and-forget fan-out tasks. This module owns
the Linear half of that mirror: it pulls the org-wide
``LINEAR_API_KEY`` from settings, constructs a
:class:`LinearGraphQLClient`, calls
:meth:`LinearGraphQLClient.create_comment`, and returns a structured
:class:`CommentResult`.

Per-user Linear OAuth was retired in favour of the org-wide API key
(see ADR-046 / migration ``046_drop_linear_oauth_surfaces``). Every
mirror writes as the shared Neura service identity; there is no
fan-out path that depends on a Neura user having connected their own
Linear account.

Failure mode (ADR-0017 §Decision 4)
-----------------------------------
Mirror failures **must not** block the underlying tool call. Every
exit path returns a :class:`CommentResult` — missing API key, GraphQL
error, transport error, all of them. The caller writes the resulting
status back to ``ticket_progress.mirrored_to_linear`` /
``linear_comment_id`` so the kanban UI can render a "mirror failed"
badge without dropping the in-memory work.

Comment style
-------------
The body is Linear-flavored markdown (Linear supports a strict subset
of CommonMark — bold, italic, inline-code, fenced code blocks, lists,
links, quotes). We start every comment with a small ``**Agent**``
header, then the human-readable content, then a footer carrying the
``claim_token`` short hash so humans can correlate the row in the
``ticket_claim`` audit table without ever surfacing the full UUID.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import structlog

from neura.linear.client import LinearGraphQLClient
from neura.linear.errors import LinearAPIError, LinearAuthError

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


MirrorStatus = Literal["ok", "skipped", "failed"]
"""Outcome of a single Linear-mirror attempt.

* ``ok``      — Linear returned a comment id; the row should be marked
                ``mirrored_to_linear=true``.
* ``skipped`` — non-error skip (e.g. ``LINEAR_API_KEY`` is not
                configured in this environment). The row stays
                ``mirrored_to_linear=false``.
* ``failed``  — Linear raised an exception. The row stays
                ``mirrored_to_linear=false``; the caller may surface a
                "retry" affordance in the kanban UI.
"""


@dataclass(slots=True)
class CommentResult:
    """Outcome of posting one Linear comment via fan-out."""

    status: MirrorStatus
    reason: str | None = None
    comment_id: str | None = None
    raw: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Body formatters — Linear-flavored markdown
# ---------------------------------------------------------------------------


def _short_token(claim_token: str | None) -> str:
    """Return the first 8 chars of a claim_token UUID, or ``unknown``.

    Comments quote the short hash (never the full UUID) so a human
    grepping the audit table can correlate without enabling
    UUID-correlation attacks on screenshots / Linear exports.
    """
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
    """Build the Linear comment body for a fresh claim.

    The ``agent_label`` is an optional short human-readable identifier
    (e.g. ``"pepper"``) — when unset we fall back to ``claimed_by_user``
    so the comment still attributes the claim to *someone*.
    """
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
    """Build the Linear comment body for a release event."""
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
    """Build the Linear comment body for a progress event.

    ``evidence_refs`` is rendered as a bullet list — each ref's
    ``kind`` and ``id`` (when present) are surfaced inline so the
    Linear reader can grep them. We deliberately do not embed
    long-form payload bodies; that's the kanban UI's job.
    """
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
# Token resolution + writeback
# ---------------------------------------------------------------------------


def _resolve_workspace_token() -> str | None:
    """Return the org-wide Linear API key, or ``None`` when unset.

    The fan-out callers translate ``None`` into a
    :class:`CommentResult` with ``status='skipped'`` /
    ``reason='no_api_key'`` so a Linear-less deployment still succeeds
    at the primary DB write.
    """
    from neura.config import get_settings

    key = get_settings().LINEAR_API_KEY
    return key.strip() if key else None


async def post_claim_comment(
    *,
    linear_issue_id: str | None = None,
    body_md: str,
    user_id: str | None = None,
    ticket_id: str | None = None,
) -> CommentResult:
    """Post one Linear comment on ``linear_issue_id``.

    Used for claim / progress / release fan-out. The function never
    raises — every failure mode (missing API key, GraphQL error,
    transport error) is collapsed into a :class:`CommentResult` with
    the relevant ``status`` / ``reason`` so the caller can persist the
    mirror state to ``ticket_progress.mirrored_to_linear``.

    Args:
        linear_issue_id: The Linear issue id (UUID or ``TEAM-123`` form;
            Linear accepts either as ``issueId`` on commentCreate).
        body_md: Linear-flavored markdown body.
        user_id: Optional Neura user id — kept purely for telemetry so
            logs can correlate a fan-out attempt with the user who
            triggered the underlying tool call. The Linear write itself
            is always authenticated by the org-wide ``LINEAR_API_KEY``.
    """
    linear_issue_id = linear_issue_id or ticket_id
    if not linear_issue_id:
        return CommentResult(status="failed", reason="missing_ticket_id")
    access_token = _resolve_workspace_token()
    if access_token is None:
        logger.info(
            "linear_writer.skipped",
            linear_issue_id=linear_issue_id,
            user_id=user_id,
            reason="no_api_key",
        )
        return CommentResult(status="skipped", reason="no_api_key")

    try:
        async with LinearGraphQLClient(access_token) as client:
            data = await client.create_comment(issue_id=linear_issue_id, body=body_md)
    except LinearAuthError as exc:
        logger.warning(
            "linear_writer.auth_error",
            linear_issue_id=linear_issue_id,
            user_id=user_id,
            error=str(exc),
        )
        return CommentResult(status="failed", reason="auth_error")
    except LinearAPIError as exc:
        logger.warning(
            "linear_writer.api_error",
            linear_issue_id=linear_issue_id,
            user_id=user_id,
            error=str(exc),
        )
        return CommentResult(status="failed", reason="api_error")
    except Exception as exc:  # noqa: BLE001 — never raise from fan-out
        logger.warning(
            "linear_writer.unexpected",
            linear_issue_id=linear_issue_id,
            user_id=user_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return CommentResult(status="failed", reason="unexpected_error")

    comment = data.get("comment") if isinstance(data, dict) else None
    comment_id = (
        str(comment.get("id"))
        if isinstance(comment, dict) and comment.get("id") is not None
        else None
    )
    if not comment_id:
        logger.warning(
            "linear_writer.no_comment_id",
            linear_issue_id=linear_issue_id,
            user_id=user_id,
            payload_keys=list(data.keys()) if isinstance(data, dict) else None,
        )
        return CommentResult(status="failed", reason="no_comment_id", raw=data)

    logger.info(
        "linear_writer.posted",
        linear_issue_id=linear_issue_id,
        user_id=user_id,
        comment_id=comment_id,
    )
    return CommentResult(status="ok", comment_id=comment_id, raw=data)


__all__ = [
    "CommentResult",
    "MirrorStatus",
    "format_claim_comment_body",
    "format_progress_comment_body",
    "format_release_comment_body",
    "post_claim_comment",
]
