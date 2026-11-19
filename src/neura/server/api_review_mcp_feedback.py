"""Admin read of what coding agents reported through the review MCP (migration 098).

``GET /api/admin/review-mcp/feedback`` lists ``review_mcp_feedback`` rows, newest first:
``kind=tool`` (feedback about an MCP tool) and ``kind=finding_rating`` (a finding rated useful,
wrong or unclear). Admin role only. Read-only.

The text fields (``tried``, ``problem``, ``reason``) were written by agents and may quote pull
request content: render them as text, never as markup or instructions.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.server.api_auth import read_rate_limit_dependency
from neura.server.authz import require_admin

review_mcp_feedback_router = APIRouter(tags=["reviews"])

MAX_PAGE = 200


class McpFeedbackItem(BaseModel):
    id: str
    kind: str
    created_at: datetime | None = None
    user_id: str
    user_email: str | None = None
    token_id: str | None = None
    agent: str | None = None
    tool_name: str | None = None
    tried: str | None = None
    problem: str | None = None
    severity: str | None = None
    repo: str | None = None
    pr_number: int | None = None
    run_id: str | None = None
    finding_id: str | None = None
    fingerprint: str | None = None
    rating: str | None = None
    reason: str | None = None
    reaction: str | None = None
    signal: str | None = None
    polarity: int | None = None
    weight: float | None = None


class McpFeedbackResponse(BaseModel):
    items: list[McpFeedbackItem]
    total: int
    limit: int
    offset: int


def _store(request: Request) -> Any:
    ctx = getattr(request.app.state, "ctx", None)
    injected = getattr(ctx, "review_mcp_store", None) if ctx else None
    if injected is not None:
        return injected
    pool = getattr(ctx, "db_pool", None) if ctx else None
    if pool is None:
        raise HTTPException(503, "Review storage is unavailable")
    from neura.reviews_mcp.store import ReviewMcpStore

    return ReviewMcpStore(pool)


@review_mcp_feedback_router.get(
    "/api/admin/review-mcp/feedback",
    response_model=McpFeedbackResponse,
    dependencies=[Depends(read_rate_limit_dependency)],
)
async def list_review_mcp_feedback(
    request: Request,
    kind: Annotated[str | None, Query(pattern="^(tool|finding_rating)$")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> McpFeedbackResponse:
    """Agent feedback about the review MCP and agent ratings of findings, newest first."""
    require_admin(request)
    tenant_id = str(getattr(request.state, "tenant_id", None) or DEFAULT_TENANT_ID)
    rows, total = await _store(request).list_feedback(
        kind=kind, limit=limit, offset=offset, tenant_id=tenant_id
    )
    fields = McpFeedbackItem.model_fields
    return McpFeedbackResponse(
        items=[McpFeedbackItem(**{k: v for k, v in r.items() if k in fields}) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
