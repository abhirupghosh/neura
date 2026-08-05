"""Dual-path ticket comment writeback (GitHub Issues + Linear).

Phase C of the GitHub Issues cutover. Canonical ``ticket_id`` values
in ``owner/repo#number`` form write to GitHub via
:meth:`GitHubClient.post_issue_comment`. Legacy Linear ids still route
through :mod:`neura.agent_orchestrator.linear_writer` until Phase D
purges the Linear package.

Failure mode matches linear_writer: never raise — every path returns
a :class:`CommentResult` so fan-out cannot block the primary DB write.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.agent_orchestrator.linear_writer import (
    CommentResult,
    format_claim_comment_body,
    format_progress_comment_body,
    format_release_comment_body,
)
from neura.agent_orchestrator.linear_writer import (
    post_claim_comment as post_linear_comment,
)
from neura.agent_orchestrator.ticket_id import parse_github_ticket_id

logger = structlog.get_logger(__name__)


async def post_ticket_comment(
    *,
    ticket_id: str | None = None,
    body_md: str,
    user_id: str | None = None,
    linear_issue_id: str | None = None,
) -> CommentResult:
    """Post a comment on the ticket identified by ``ticket_id``.

    Accepts legacy ``linear_issue_id`` as an alias. GitHub-shaped ids
    (``owner/repo#number``) go to GitHub Issues; everything else goes
    to Linear.
    """
    tid = (ticket_id if ticket_id is not None else linear_issue_id) or ""
    tid = str(tid).strip()
    if not tid:
        return CommentResult(status="failed", reason="missing_ticket_id")

    gh_ref = parse_github_ticket_id(tid)
    if gh_ref is not None:
        return await _post_github_comment(
            owner=gh_ref.owner,
            repo=gh_ref.repo,
            number=gh_ref.number,
            body_md=body_md,
            ticket_id=tid,
            user_id=user_id,
        )

    return await post_linear_comment(
        linear_issue_id=tid,
        body_md=body_md,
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


# Re-export formatters so fan-out callers can import from one module.
__all__ = [
    "CommentResult",
    "format_claim_comment_body",
    "format_progress_comment_body",
    "format_release_comment_body",
    "post_ticket_comment",
]
