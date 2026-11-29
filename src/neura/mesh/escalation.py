"""Send pending Slack deliveries and escalate wake or hook deliveries."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.mesh.slack import mesh_dm_blocks, post_mesh_dm_with_status

logger = structlog.get_logger(__name__)

DEFAULT_ESCALATION_INTERVAL_SECONDS = 60
_ESCALATE_AFTER = timedelta(minutes=5)
_EXPIRE_AFTER = timedelta(days=7)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _field(row: Any, key: str) -> Any:
    if row is None:
        return None
    if isinstance(row, dict):
        return row.get(key)
    return getattr(row, key, None)


def _reason(row: dict[str, Any], *, escalation: bool) -> str:
    if not escalation:
        return "to you"
    tool = (row.get("session_tool") or "").strip()
    repo = (row.get("session_repo") or "").strip()
    target = f"your {tool} session" if tool else "your session"
    if repo:
        target = f"{target} on {repo}"
    return f"to {target} (not delivered yet)"


async def _load_user(cache: dict[str, Any], user_repo: Any, user_id: str) -> Any:
    if user_id not in cache:
        cache[user_id] = await user_repo.get_by_id(user_id)
    return cache[user_id]


async def _post(
    row: dict[str, Any],
    *,
    user_repo: Any,
    slack_client: Any,
    cache: dict[str, Any],
    escalation: bool,
) -> tuple[str | None, bool]:
    """Return ``(ts, unresolved)``. ``unresolved`` is true only when no Slack user exists."""
    recipient = await _load_user(cache, user_repo, row["recipient_user_id"])
    email = _field(recipient, "email")
    if not isinstance(email, str) or not email:
        return None, True
    sender = await _load_user(cache, user_repo, row["from_user_id"])
    sender_name = _field(sender, "name") or "Someone"
    reason = _reason(row, escalation=escalation)
    blocks = mesh_dm_blocks(
        message=row,
        sender_name=sender_name,
        reason=reason,
        message_id=str(row["message_id"]),
    )
    text = f"{sender_name} sent a {row['kind']} {reason}"
    try:
        return await post_mesh_dm_with_status(slack_client, email=email, blocks=blocks, text=text)
    except Exception as exc:  # noqa: BLE001 — one bad post must not stop the tick
        logger.warning(
            "agent_mesh.slack_dm_failed",
            delivery_id=str(row["delivery_id"]),
            error=f"{type(exc).__name__}: {exc}",
        )
        return None, False


async def run_escalation_tick(
    repo: Any,
    user_repo: Any,
    slack_client: Any,
    now: datetime | None = None,
) -> dict[str, int]:
    """Expire stale deliveries, deliver pending Slack DMs, and escalate stuck wake/hook rows."""
    lock_cm = repo.escalation_lock() if callable(getattr(repo, "escalation_lock", None)) else None
    if lock_cm is not None:
        async with lock_cm as acquired:
            if not acquired:
                return {"delivered": 0, "failed": 0, "escalated": 0, "expired": 0}
            return await _run_escalation_tick_locked(repo, user_repo, slack_client, now=now)
    with nullcontext():
        return await _run_escalation_tick_locked(repo, user_repo, slack_client, now=now)


async def _run_escalation_tick_locked(
    repo: Any,
    user_repo: Any,
    slack_client: Any,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    escalate_before = current - _ESCALATE_AFTER
    expire_before = current - _EXPIRE_AFTER
    cache: dict[str, Any] = {}
    delivered = failed = escalated = 0

    # Expire old deliveries FIRST so >7d pending Slack deliveries expire instead of posting.
    expired = await repo.expire_open_deliveries(expire_before)
    if expired:
        logger.info("agent_mesh.expired", count=expired)

    for row in await repo.list_pending_slack_deliveries():
        ts, unresolved = await _post(
            row,
            user_repo=user_repo,
            slack_client=slack_client,
            cache=cache,
            escalation=False,
        )
        if ts:
            await repo.mark_slack_delivered(
                row["delivery_id"],
                delivered_at=current,
                slack_message_ts=ts,
            )
            delivered += 1
            logger.info(
                "agent_mesh.slack_delivered",
                delivery_id=str(row["delivery_id"]),
                message_id=str(row["message_id"]),
            )
        elif unresolved:
            await repo.mark_slack_failed(row["delivery_id"], detail="slack_user_not_found")
            failed += 1
            logger.info(
                "agent_mesh.slack_failed",
                delivery_id=str(row["delivery_id"]),
                detail="slack_user_not_found",
            )

    for row in await repo.list_unescalated_deliveries(escalate_before, expire_before):
        if row.get("escalated_at") is not None:
            continue
        created = _aware(row["created_at"])
        if created is None or not (expire_before <= created < escalate_before):
            continue
        dnd = _aware(row.get("dnd_until"))
        if dnd is not None and dnd > current:
            continue
        ts, unresolved = await _post(
            row,
            user_repo=user_repo,
            slack_client=slack_client,
            cache=cache,
            escalation=True,
        )
        if not ts:
            logger.warning(
                "agent_mesh.escalation_not_sent",
                delivery_id=str(row["delivery_id"]),
                recipient_user_id=row["recipient_user_id"],
                unresolved=unresolved,
            )
            if unresolved:
                # Prevent 60s retry spam over 7 days when recipient has no Slack account.
                await repo.mark_escalated(row["delivery_id"], current)
            continue
        await repo.mark_escalated(row["delivery_id"], current)
        escalated += 1
        logger.info(
            "agent_mesh.escalated",
            delivery_id=str(row["delivery_id"]),
            message_id=str(row["message_id"]),
        )

    return {
        "delivered": delivered,
        "failed": failed,
        "escalated": escalated,
        "expired": expired,
    }


async def run_escalation_cron(
    repo: Any,
    user_repo: Any,
    slack_client: Any,
    *,
    interval_seconds: int = DEFAULT_ESCALATION_INTERVAL_SECONDS,
) -> None:
    """Run :func:`run_escalation_tick` until cancelled."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be > 0")
    if slack_client is None:
        logger.info("agent_mesh.escalation_disabled", reason="no_slack_client")
        return
    logger.info("agent_mesh.escalation_started", interval_seconds=interval_seconds)
    try:
        while True:
            try:
                await run_escalation_tick(repo, user_repo, slack_client)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — keep the loop alive
                logger.warning(
                    "agent_mesh.escalation_tick_failed",
                    error=f"{type(exc).__name__}: {exc}",
                )
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        logger.info("agent_mesh.escalation_stopped")
        raise
