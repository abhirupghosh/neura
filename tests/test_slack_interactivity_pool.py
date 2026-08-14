"""Import-identity check: Slack answers must land in the orchestrator pool."""

from __future__ import annotations

from neura.agent_orchestrator.pool import get_pool as orch_get_pool
from neura.agent_workbench.pool import get_pool as wb_get_pool
from neura.server.slack_interactivity import get_pool as si_get_pool


def test_slack_interactivity_uses_orchestrator_pool() -> None:
    assert si_get_pool is orch_get_pool
    assert si_get_pool is not wb_get_pool
