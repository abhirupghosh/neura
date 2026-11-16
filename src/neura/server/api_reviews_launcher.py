"""Host review launcher API (LIVE-CONTRACT amendment A1).

The launcher ``sr-launcher`` runs on the host with the Daytona key and the review
seats; the app sandbox has neither. It long-polls ``GET /next`` for a request the
worker's ``RemoteRunnerBridge`` queued, heartbeats, and posts the result.

The ``request_id`` handed to the launcher is ``<row id>.<claim token>``: every
later call carries the claim, so a heartbeat or result from a stale claim (a lease
that expired and was re-claimed) is refused with 409 or 410 and changes nothing.

Auth: a review-bot token with scope ``reviews:launcher`` (``require_review_launcher``).
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository
from neura.server.review_bot_auth import ReviewActor, require_review_launcher

log = structlog.get_logger(__name__)

LauncherActor = Annotated[ReviewActor, Depends(require_review_launcher)]

launcher_router = APIRouter(prefix="/api/reviews/launcher", tags=["reviews"])

LEASE_SECONDS = 900
POLL_STEP_S = 1.0


def _repo(request: Request) -> ReviewLauncherRepository:
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "review_launcher_repo", None) if ctx else None
    if repo is not None:
        return repo
    pool = getattr(ctx, "db_pool", None) if ctx else None
    if pool is None:
        raise HTTPException(status_code=503, detail="database unavailable")
    return ReviewLauncherRepository(pool)


def _split(request_id: str) -> tuple[str, str]:
    row_id, _, claim = request_id.partition(".")
    try:
        return str(uuid.UUID(row_id)), str(uuid.UUID(claim))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="unknown request") from exc


_CAP = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def parse_caps(raw: str) -> list[str]:
    """The capabilities a launcher advertised in ``caps`` (neura-review LIVE-CONTRACT A5).

    Comma-separated tokens; anything that is not a lower-case token is dropped. A launcher that
    sends nothing (any launcher before A5) has no capabilities.
    """
    return sorted({c.strip() for c in (raw or "").split(",") if _CAP.match(c.strip())})


@launcher_router.get("/next")
async def next_request(
    request: Request,
    actor: LauncherActor,
    wait: Annotated[int, Query(ge=0, le=30)] = 30,
    caps: Annotated[str, Query(max_length=256)] = "",
) -> Any:
    repo = _repo(request)
    advertised = parse_caps(caps)
    launcher = f"launcher:{actor.id}"
    try:
        await repo.record_presence(launcher, advertised)
    except Exception:  # the gate keeps the previous record (none: full mirror); claim anyway
        log.warning("reviews.launcher_presence_failed", launcher=launcher, exc_info=True)
    deadline = asyncio.get_running_loop().time() + wait
    while True:
        await repo.requeue_expired()
        row = await repo.claim(launcher, lease_seconds=LEASE_SECONDS, caps=advertised)
        if row is not None:
            log.info(
                "reviews.launcher_claimed",
                request=str(row["id"]),
                kind=row["kind"],
                attempts=row["attempts"],
                caps=advertised,
            )
            return {
                "request_id": f"{row['id']}.{row['claim_token']}",
                "job_id": str(row["job_id"]) if row.get("job_id") else None,
                "kind": row["kind"],
                "repo": row["repo"],
                "pr_number": row["pr_number"],
                "labels": row.get("labels") or {},
                "payload": row["payload"],
            }
        if asyncio.get_running_loop().time() >= deadline:
            return Response(status_code=204)
        await asyncio.sleep(POLL_STEP_S)


@launcher_router.post("/{request_id}/heartbeat")
async def heartbeat(
    request_id: str,
    request: Request,
    actor: LauncherActor,
) -> dict[str, bool]:
    row_id, claim = _split(request_id)
    repo = _repo(request)
    row = await repo.heartbeat(row_id, claim, lease_seconds=LEASE_SECONDS)
    if row is None:
        raise HTTPException(status_code=410, detail="claim is no longer held")
    try:  # a busy launcher (no free slot, so no poll) stays fresh for the A5 gate
        await repo.touch_presence(f"launcher:{actor.id}")
    except Exception:
        log.warning(
            "reviews.launcher_presence_failed", launcher=f"launcher:{actor.id}", exc_info=True
        )
    return {"cancel": bool(row.get("cancel_requested"))}


class ReleaseBody(BaseModel):
    reason: str = Field("released", max_length=200)


@launcher_router.post("/{request_id}/release")
async def release(
    request_id: str,
    body: ReleaseBody,
    request: Request,
    actor: LauncherActor,
) -> dict[str, bool]:
    row_id, claim = _split(request_id)
    if not await _repo(request).release(row_id, claim, body.reason):
        raise HTTPException(status_code=409, detail="claim is no longer held")
    return {"released": True}


class ResultBody(BaseModel):
    status: Literal["succeeded", "failed", "cancelled"]
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


@launcher_router.post("/{request_id}/result")
async def post_result(
    request_id: str,
    body: ResultBody,
    request: Request,
    actor: LauncherActor,
) -> dict[str, bool]:
    row_id, claim = _split(request_id)
    if body.status == "succeeded" and body.result is None:
        raise HTTPException(status_code=422, detail="a succeeded request needs a result")
    ok = await _repo(request).complete(
        row_id, claim, status=body.status, result=body.result, error=body.error
    )
    if not ok:
        raise HTTPException(status_code=409, detail="claim is no longer held or already done")
    log.info("reviews.launcher_result", request=row_id, status=body.status)
    return {"accepted": True}
