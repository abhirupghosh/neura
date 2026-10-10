"""Periodic reclamation of abandoned native-session object uploads (project 034).

Two arq cron jobs (house pattern for deterministic periodic work, like
``process_todo_suggestion_sweep``); the logic lives in :mod:`neura.sessions.cleanup`.

* ``process_native_session_upload_cleanup`` (hourly): expired/abandoned and failed
  uploads, plus finalized uploads that lost the duplicate-snapshot race.
* ``process_native_session_orphan_sweep`` (daily): aged objects under
  ``employee-sessions/`` whose upload ID has no upload row and no snapshot reference.
  The listing cursor persists in Redis so large prefixes are covered across runs.

Gating, in order: ``SESSION_OBJECT_CLEANUP_ENABLED`` (kill switch, default on), object
storage configured (R2 credentials), worker ``db_pool``. Both are safe to run on
several workers at once (``FOR UPDATE SKIP LOCKED``; deletes are idempotent).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import structlog

from neura.config import get_settings
from neura.redis_keys import _prefix
from neura.sessions.cleanup import clean_abandoned_uploads, report_payload, sweep_orphans
from neura.sessions.object_store import KEY_PREFIX, build_native_object_store
from neura.sessions.repository import EmployeeSessionRepository

logger = structlog.get_logger(__name__)

_CURSOR_TTL_SECONDS = 14 * 24 * 60 * 60


def _cursor_key() -> str:
    return _prefix("native-sessions:orphan-sweep:cursor")


def _dependencies(ctx: dict[str, Any]) -> tuple[Any, Any] | dict[str, Any]:
    settings = get_settings()
    if not settings.SESSION_OBJECT_CLEANUP_ENABLED:
        return {"status": "disabled"}
    store = build_native_object_store(settings)
    if store is None:
        return {"status": "skipped", "reason": "object_storage_unconfigured"}
    db_pool = ctx.get("db_pool")
    if db_pool is None:
        return {"status": "unavailable", "reason": "db_pool_missing"}
    return EmployeeSessionRepository(db_pool), store


async def process_native_session_upload_cleanup(ctx: dict[str, Any]) -> dict[str, Any]:
    deps = _dependencies(ctx)
    if isinstance(deps, dict):
        return deps
    repo, store = deps
    report = await clean_abandoned_uploads(repo, store)
    logger.info("native_session.upload_cleanup.done", **report.as_dict())
    return report_payload("completed", report)


async def _load_cursor(redis: Any) -> str | None:
    if redis is None:
        return None
    try:
        raw = await redis.get(_cursor_key())
    except Exception:
        return None
    value = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    return value if isinstance(value, str) and value.startswith(KEY_PREFIX) else None


async def _save_cursor(redis: Any, cursor: str | None) -> None:
    if redis is None:
        return
    try:
        if cursor is None:
            await redis.delete(_cursor_key())
        else:
            await redis.set(_cursor_key(), cursor, ex=_CURSOR_TTL_SECONDS)
    except Exception:
        logger.warning("native_session.orphan_sweep.cursor_unsaved")


async def process_native_session_orphan_sweep(ctx: dict[str, Any]) -> dict[str, Any]:
    deps = _dependencies(ctx)
    if isinstance(deps, dict):
        return deps
    repo, store = deps
    redis = ctx.get("redis")
    report, cursor = await sweep_orphans(
        repo, store, now=datetime.now(UTC), start_after=await _load_cursor(redis)
    )
    await _save_cursor(redis, cursor)
    logger.info("native_session.orphan_sweep.done", resumes=cursor is not None, **report.as_dict())
    return report_payload("completed", report, resumes=cursor is not None)
