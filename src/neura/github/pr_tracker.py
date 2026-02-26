"""PR Tracker -- tracks pull-request lifecycle and notifies Slack on updates.

Maintains in-memory state for each tracked PR, handling CI check updates
and review events and forwarding status notifications to Slack.

NEURA-291
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


class PRState(StrEnum):
    """High-level state of a tracked pull request."""

    OPEN = "open"
    CI_PENDING = "ci_pending"
    CI_PASSING = "ci_passing"
    CI_FAILING = "ci_failing"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    MERGED = "merged"
    CLOSED = "closed"


@dataclass
class TrackedPR:
    """In-memory tracking record for a single pull request."""

    owner: str
    repo: str
    pr_number: int
    session_id: str
    state: PRState = PRState.OPEN
    ci_status: str = ""
    reviews: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    @property
    def pr_key(self) -> str:
        return f"{self.owner}/{self.repo}#{self.pr_number}"


class PRTracker:
    """Tracks PR lifecycle events and posts Slack notifications.

    Stores tracking state in an in-memory dictionary keyed by
    ``owner/repo#pr_number``.
    """

    def __init__(self, slack_client: Any | None = None) -> None:
        self._slack = slack_client
        self._tracked: dict[str, TrackedPR] = {}

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def track_pr(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        session_id: str,
    ) -> TrackedPR:
        """Start tracking a pull request.

        Args:
            owner: Repository owner (org or user).
            repo: Repository name.
            pr_number: Pull request number.
            session_id: ID of the coding session that created this PR.

        Returns:
            The newly created TrackedPR record.
        """
        pr = TrackedPR(
            owner=owner,
            repo=repo,
            pr_number=pr_number,
            session_id=session_id,
        )
        self._tracked[pr.pr_key] = pr
        logger.info(
            "pr_tracker.tracking",
            pr_key=pr.pr_key,
            session_id=session_id,
        )
        return pr

    async def on_check_update(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        status: str,
    ) -> TrackedPR | None:
        """Handle a CI check status update for a tracked PR.

        Args:
            owner: Repository owner.
            repo: Repository name.
            pr_number: Pull request number.
            status: The CI status string (e.g. "success", "failure", "pending").

        Returns:
            The updated TrackedPR, or None if the PR is not tracked.
        """
        pr_key = f"{owner}/{repo}#{pr_number}"
        pr = self._tracked.get(pr_key)
        if pr is None:
            logger.debug("pr_tracker.untracked_check_update", pr_key=pr_key)
            return None

        old_status = pr.ci_status
        pr.ci_status = status
        pr.updated_at = time.time()

        if status in ("success",):
            pr.state = PRState.CI_PASSING
        elif status in ("failure", "error"):
            pr.state = PRState.CI_FAILING
        else:
            pr.state = PRState.CI_PENDING

        logger.info(
            "pr_tracker.check_update",
            pr_key=pr_key,
            old_status=old_status,
            new_status=status,
            state=pr.state.value,
        )

        # Notify Slack on meaningful transitions
        if old_status != status:
            await self._notify_check_change(pr, old_status, status)

        return pr

    async def on_review(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        review: dict[str, Any],
    ) -> TrackedPR | None:
        """Handle a review event for a tracked PR.

        Args:
            owner: Repository owner.
            repo: Repository name.
            pr_number: Pull request number.
            review: The review payload dict (must contain "state" and "user").

        Returns:
            The updated TrackedPR, or None if the PR is not tracked.
        """
        pr_key = f"{owner}/{repo}#{pr_number}"
        pr = self._tracked.get(pr_key)
        if pr is None:
            logger.debug("pr_tracker.untracked_review", pr_key=pr_key)
            return None

        pr.reviews.append(review)
        pr.updated_at = time.time()

        review_state = review.get("state", "").upper()
        reviewer = review.get("user", {}).get("login", "unknown")

        if review_state == "APPROVED":
            pr.state = PRState.APPROVED
        elif review_state == "CHANGES_REQUESTED":
            pr.state = PRState.CHANGES_REQUESTED

        logger.info(
            "pr_tracker.review",
            pr_key=pr_key,
            reviewer=reviewer,
            review_state=review_state,
            pr_state=pr.state.value,
        )

        await self._notify_review(pr, reviewer, review_state)
        return pr

    async def notify_slack(self, channel: str, message: str) -> None:
        """Post a status update to Slack.

        Args:
            channel: Slack channel ID or name.
            message: The message text to post.
        """
        if not self._slack:
            logger.debug("pr_tracker.no_slack_client", message=message[:100])
            return

        try:
            await self._slack.post_message(channel=channel, text=message)
            logger.info("pr_tracker.slack_notified", channel=channel)
        except Exception as exc:
            logger.warning("pr_tracker.slack_failed", error=str(exc))

    # -----------------------------------------------------------------
    # Query helpers
    # -----------------------------------------------------------------

    def get_tracked(self, owner: str, repo: str, pr_number: int) -> TrackedPR | None:
        """Return the tracking record for a PR, or None."""
        return self._tracked.get(f"{owner}/{repo}#{pr_number}")

    def get_tracked_by_session(self, session_id: str) -> list[TrackedPR]:
        """Return all tracked PRs associated with a session ID."""
        return [pr for pr in self._tracked.values() if pr.session_id == session_id]

    def list_tracked(self) -> list[TrackedPR]:
        """Return all currently tracked PRs."""
        return list(self._tracked.values())

    def untrack(self, owner: str, repo: str, pr_number: int) -> bool:
        """Stop tracking a PR. Returns True if it was being tracked."""
        pr_key = f"{owner}/{repo}#{pr_number}"
        removed = self._tracked.pop(pr_key, None)
        if removed:
            logger.info("pr_tracker.untracked", pr_key=pr_key)
        return removed is not None

    # -----------------------------------------------------------------
    # Internal notification helpers
    # -----------------------------------------------------------------

    async def _notify_check_change(
        self, pr: TrackedPR, old_status: str, new_status: str
    ) -> None:
        """Notify Slack about a CI status change."""
        emoji = {
            "success": "white_check_mark",
            "failure": "x",
            "error": "warning",
            "pending": "hourglass_flowing_sand",
        }.get(new_status, "grey_question")

        message = (
            f":{emoji}: CI status for *{pr.pr_key}* changed: "
            f"`{old_status or 'none'}` -> `{new_status}`"
        )
        # Use a default channel; callers can override via notify_slack()
        await self.notify_slack("general", message)

    async def _notify_review(
        self, pr: TrackedPR, reviewer: str, review_state: str
    ) -> None:
        """Notify Slack about a review event."""
        state_desc = {
            "APPROVED": "approved",
            "CHANGES_REQUESTED": "requested changes on",
            "COMMENTED": "commented on",
        }.get(review_state, f"submitted a '{review_state}' review on")

        message = f"*{reviewer}* {state_desc} *{pr.pr_key}*"
        await self.notify_slack("general", message)
