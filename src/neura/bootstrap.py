"""Application bootstrap — wires agents, flows, routing, and services."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from neura.agents.lifecycle import AgentLifecycleManager
from neura.agents.registry import AgentRegistry
from neura.config import Settings
from neura.flows.slack_mention import SlackMentionFlow
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter
from neura.slack.client import SlackClient

logger = structlog.get_logger(__name__)

# Default path to agent YAML definitions (relative to project root)
_AGENTS_DIR = Path(__file__).resolve().parent.parent.parent / "agents"


@dataclass
class AppContext:
    """Container for all wired application services."""

    agent_registry: AgentRegistry
    lifecycle_manager: AgentLifecycleManager
    flow_registry: FlowRegistry
    event_router: EventRouter
    slack_client: SlackClient | None

    # Database — populated when MYSQL_HOST is configured (NEURA-273)
    db_pool: Any | None = None
    session_repo: Any | None = None
    action_repo: Any | None = None
    task_repo: Any | None = None
    repo_config_repo: Any | None = None

    # MCP — populated when MCP servers are configured (NEURA-276)
    mcp_manager: Any | None = None


def create_app_context(settings: Settings) -> AppContext:
    """Build and wire all application components.

    1. Load agent definitions from agents/ YAML files
    2. Create AgentLifecycleManager
    3. Create SlackClient (if configured)
    4. Register flows
    5. Create EventRouter
    6. Optionally create DB pool and repositories
    """
    # 1. Agent registry
    AgentRegistry.reset()
    registry = AgentRegistry()
    agents_dir = _AGENTS_DIR
    if agents_dir.is_dir():
        registry.load_from_directory(agents_dir)
        logger.info("bootstrap.agents_loaded", count=len(registry.list_agents()))
    else:
        logger.warning("bootstrap.agents_dir_missing", path=str(agents_dir))

    # 2. Lifecycle manager
    lifecycle = AgentLifecycleManager(registry=registry)

    # 3. Slack client
    slack_client: SlackClient | None = None
    if settings.SLACK_BOT_TOKEN:
        slack_client = SlackClient(token=settings.SLACK_BOT_TOKEN)
        logger.info("bootstrap.slack_client_created")

    # 3b. Configure Slack user map
    if settings.SLACK_USER_MAP:
        import json

        from neura.slack.thread_store import configure_user_map

        try:
            user_map = json.loads(settings.SLACK_USER_MAP)
            configure_user_map(user_map)
            logger.info("bootstrap.slack_user_map_configured", count=len(user_map))
        except json.JSONDecodeError:
            logger.error("bootstrap.slack_user_map_invalid", raw=settings.SLACK_USER_MAP[:100])

    # 4. Flow registry
    flow_registry = FlowRegistry()
    flow_registry.register(SlackMentionFlow())
    logger.info("bootstrap.flows_registered", count=len(flow_registry.list_flows()))

    # 5. Event router
    event_router = EventRouter(registry=flow_registry)

    logger.info("bootstrap.complete")
    return AppContext(
        agent_registry=registry,
        lifecycle_manager=lifecycle,
        flow_registry=flow_registry,
        event_router=event_router,
        slack_client=slack_client,
    )
