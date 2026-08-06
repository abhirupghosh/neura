"""Custom exceptions raised by ``neura.agent_orchestrator.repositories``.

These are the surface MCP tools (PR 2) map to structured errors. Each
carries the smallest payload the caller needs to recover or report.
"""

from __future__ import annotations

from datetime import datetime


class ClaimConflictError(Exception):
    """A ``claim_ticket`` call lost the race against an existing active claim.

    Carries the active claim's metadata so the caller can surface a
    helpful "this ticket is already claimed by X since Y" message
    without a second round-trip.
    """

    def __init__(
        self,
        *,
        ticket_id: str | None = None,
        claim_token: str,
        claimed_by_user_id: str,
        claimed_at: datetime,
        last_heartbeat_at: datetime,
        linear_issue_id: str | None = None,
    ) -> None:
        tid = ticket_id if ticket_id is not None else linear_issue_id
        if not tid:
            raise ValueError("ticket_id is required")
        super().__init__(
            f"ticket {tid!r} already claimed "
            f"by user {claimed_by_user_id} since {claimed_at.isoformat()}"
        )
        self.ticket_id = tid
        self.linear_issue_id = tid  # Phase C compat alias
        self.claim_token = claim_token
        self.claimed_by_user_id = claimed_by_user_id
        self.claimed_at = claimed_at
        self.last_heartbeat_at = last_heartbeat_at


class ClaimReleasedError(Exception):
    """``heartbeat`` / ``release`` was called against an already-released claim."""

    def __init__(self, claim_token: str) -> None:
        super().__init__(f"claim {claim_token!r} is already released")
        self.claim_token = claim_token


class QuestionAlreadyAnsweredError(Exception):
    """``answer`` was called on a ``ticket_question`` row already answered."""

    def __init__(self, question_id: str) -> None:
        super().__init__(f"question {question_id!r} is already answered")
        self.question_id = question_id


__all__ = [
    "ClaimConflictError",
    "ClaimReleasedError",
    "QuestionAlreadyAnsweredError",
]
