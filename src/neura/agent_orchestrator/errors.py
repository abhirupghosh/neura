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
        linear_issue_id: str,
        claim_token: str,
        claimed_by_user_id: str,
        claimed_at: datetime,
        last_heartbeat_at: datetime,
    ) -> None:
        super().__init__(
            f"ticket {linear_issue_id!r} already claimed "
            f"by user {claimed_by_user_id} since {claimed_at.isoformat()}"
        )
        self.linear_issue_id = linear_issue_id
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
