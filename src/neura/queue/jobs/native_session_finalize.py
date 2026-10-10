"""Asynchronous version-two native-snapshot finalize (project 034).

``POST /api/employee/sessions/v2/uploads/<id>/finalize`` claims the upload and enqueues
``process_native_session_finalize``; the CLI polls ``GET`` on the same path. The job
streams every ciphertext object back, decrypts and re-verifies it, re-runs full
validation in memory and appends the immutable record. Outcomes are written to the
upload row (``finalized``, ``failed`` + constant code, or released back to
``pending`` on transient storage/configuration trouble), never raised for retry:
``max_tries=1`` and a stale claim is re-claimed only by the owner's next request.

Needs the same ``SESSION_STATE_ENCRYPTION_KEY`` and R2 credentials as the API.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.config import get_settings

logger = structlog.get_logger(__name__)

FINALIZE_JOB_TIMEOUT_SEC = 30 * 60  # equals repository.FINALIZE_LEASE_SECONDS


async def process_native_session_finalize(
    ctx: dict[str, Any], *, upload_id: str, owner_user_id: str, claim: str | None = None
) -> dict[str, Any]:
    service = ctx.get("employee_sessions_service")
    if service is None:
        db_pool = ctx.get("db_pool")
        if db_pool is None:
            # The claim stays 'finalizing' until its lease lapses; the owner re-requests.
            logger.warning("native_session.finalize.db_pool_missing")
            return {"status": "unavailable", "reason": "db_pool_missing"}
        from neura.sessions.service import build_employee_session_service

        service = build_employee_session_service(get_settings(), db_pool)
        ctx["employee_sessions_service"] = service
    # ``claim`` fences every write to the claim that enqueued this job.
    status = await service.run_finalize(owner_user_id, upload_id, claim=claim)
    logger.info("native_session.finalize.done", status=status)
    return {"status": status}
