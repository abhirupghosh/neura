"""Workflow-terminal hook for the agent-orchestrator.

ADR-0017 §Decision 5 — when a Linear issue transitions into a terminal
workflow state (``completed`` or ``canceled``), any active claim on
that issue should auto-release with ``released_reason='workflow_terminal'``.
This module owns that transition.

Wiring
------
The Linear webhook processor in :mod:`neura.linear.webhook_processor`
calls :func:`on_workflow_state_transition` after every
``Issue.update`` event once it has the new ``state.type`` in hand. The
hook is intentionally **decoupled from the webhook handler** so other
event sources (manual API writes, the kanban sync loop) can call it
with the same semantics.

Failure mode
------------
The hook silently no-ops on every error path — a webhook processor
crash because of a workflow-terminal release is worse than a stale
claim. Errors are logged at WARNING level; the next claim attempt or
heartbeat-timeout reaper will surface the stale state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from neura.agent_orchestrator.repositories import TicketClaimRepository

if TYPE_CHECKING:
    import asyncpg

logger = structlog.get_logger(__name__)


# Workflow state types Linear emits in the ``state.type`` field.
# Mirrors the values the kanban already filters by.
TERMINAL_STATES = frozenset({"completed", "canceled"})


async def on_workflow_state_transition(
    *,
    linear_issue_id: str,
    new_state_type: str,
    old_state_type: str | None = None,
    pool: asyncpg.Pool | None = None,
) -> bool:
    """Auto-release a claim when ``new_state_type`` is terminal.

    Returns ``True`` iff a claim was released by this call. ``False``
    for the no-op paths (non-terminal transition, no active claim,
    pool unavailable, release-on-already-released).

    Args:
        linear_issue_id: The Linear issue id whose state changed.
        new_state_type: The new ``state.type`` (e.g. ``started``,
            ``completed``, ``canceled``).
        old_state_type: Optional previous state. Not used for the
            release decision — kept on the signature so call sites can
            log full transition tuples without re-fetching.
        pool: An :mod:`asyncpg` pool over the ``agent_orchestrator``
            schema. When ``None`` the hook resolves it via
            :func:`neura.agent_workbench.pool.get_pool`.
    """
    if new_state_type not in TERMINAL_STATES:
        return False

    if pool is None:
        # Late import keeps the unit-test import surface tiny.
        try:
            from neura.agent_orchestrator.pool import get_pool
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "workflow_hook.pool_resolution_failed",
                linear_issue_id=linear_issue_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            return False
        try:
            pool = await get_pool()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "workflow_hook.pool_unavailable",
                linear_issue_id=linear_issue_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            return False

    claim_repo = TicketClaimRepository(pool)
    try:
        active = await claim_repo.get_active_for_issue(linear_issue_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "workflow_hook.claim_lookup_failed",
            linear_issue_id=linear_issue_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return False

    if active is None:
        logger.debug(
            "workflow_hook.no_active_claim",
            linear_issue_id=linear_issue_id,
            new_state_type=new_state_type,
        )
        return False

    try:
        released = await claim_repo.release(active.claim_token, "workflow_terminal")
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "workflow_hook.release_failed",
            linear_issue_id=linear_issue_id,
            claim_token=active.claim_token,
            error=f"{type(exc).__name__}: {exc}",
        )
        return False

    if released is None:
        # Race: another caller released between our SELECT and UPDATE.
        # Treat as a no-op so the metric doesn't double-count.
        return False

    logger.info(
        "workflow_hook.released",
        linear_issue_id=linear_issue_id,
        claim_token=active.claim_token,
        old_state_type=old_state_type,
        new_state_type=new_state_type,
    )
    return True


__all__ = ["TERMINAL_STATES", "on_workflow_state_transition"]
