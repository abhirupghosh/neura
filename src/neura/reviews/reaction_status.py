"""Best-effort PR-body reactions around an admitted review's execution."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

import structlog

log = structlog.get_logger(__name__)


@dataclass
class ReviewProgress:
    completed: bool = False


async def set_review_reaction(
    ctx: Any, state: Literal["in_progress", "completed", "failed"]
) -> None:
    if ctx.job["kind"] != "review" or not ctx.posting or ctx.installation_id is None:
        return
    lost = ctx.extras.get("lease_lost")
    if lost is not None and lost.is_set():
        return
    method = getattr(ctx.poster, "set_review_reaction", None)
    if not callable(method):
        return
    try:
        async with asyncio.timeout(10):
            await method(ctx.job["repo"], ctx.job["pr_number"], state, head_sha=ctx.job["head_sha"])
    except Exception as exc:
        # A cosmetic permission/rate-limit/network failure must not fail the review.
        log.warning(
            "reviews.reaction_failed",
            job_id=ctx.job["id"],
            state=state,
            error_type=type(exc).__name__,
        )


@asynccontextmanager
async def review_reactions(ctx: Any) -> AsyncIterator[ReviewProgress]:
    progress = ReviewProgress()
    try:
        await set_review_reaction(ctx, "in_progress")
        yield progress
    finally:
        await set_review_reaction(ctx, "completed" if progress.completed else "failed")
