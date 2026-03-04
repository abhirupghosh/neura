"""Cascading memory loader -- assembles L0-L3 context layers (NEURA-341).

Loads memory from Notion pages and local files, falling back gracefully
when layers are unavailable.  Each layer is loaded independently so a
single failure never blocks the rest.
"""

from __future__ import annotations

from pathlib import Path

import structlog

from neura.memory.types import CascadedMemory
from neura.projects.context import ProjectContext
from neura.tools.executor import ToolExecutor

log = structlog.get_logger(__name__)


async def load_memory(
    issue_id: str | None,
    project_context: ProjectContext,
    tool_executor: ToolExecutor,
    page_registry: dict[str, str] | None = None,
    layers: list[str] | None = None,
) -> CascadedMemory:
    """Load cascading memory from Notion pages and local files.

    Layers:
        - **L0** -- Issue scratchpad + last N run notes (requires *issue_id*).
        - **L1** -- Project scratchpad, decisions / ADR.
        - **L2** -- Repo notes, ``agent.yaml`` constraints.
        - **L3** -- Org-wide conventions.

    Graceful fallback: missing layers return empty, never raise.

    Args:
        issue_id: Optional Linear issue ID for L0 context.
        project_context: The project context with repo bindings.
        tool_executor: Tool executor for Notion API calls.
        page_registry: Map of logical page names to Notion page IDs.
        layers: Which layers to load.  Defaults to all four.

    Returns:
        :class:`CascadedMemory` with loaded layers.
    """
    layers = layers or ["L0", "L1", "L2", "L3"]
    page_registry = page_registry or {}
    memory = CascadedMemory()

    for layer in layers:
        try:
            if layer == "L0":
                await _load_l0(
                    memory,
                    issue_id,
                    tool_executor,
                    page_registry,
                )
            elif layer == "L1":
                await _load_l1(memory, tool_executor, page_registry)
            elif layer == "L2":
                await _load_l2(memory, project_context)
            elif layer == "L3":
                await _load_l3(memory)
        except Exception:
            log.warning(
                "memory_layer_load_failed",
                layer=layer,
                exc_info=True,
            )

    log.info(
        "memory_loaded",
        layers=len(memory.layers),
        has_content=not memory.is_empty,
    )
    return memory


# ------------------------------------------------------------------
# Layer loaders
# ------------------------------------------------------------------


async def _load_l0(
    memory: CascadedMemory,
    issue_id: str | None,
    tool_executor: ToolExecutor,
    page_registry: dict[str, str],
) -> None:
    """L0: Issue-level context (scratchpad)."""
    if not issue_id:
        return

    page_id = page_registry.get(f"issue:{issue_id}")
    if page_id:
        result = await tool_executor.execute(
            "get_block_children",
            {"block_id": page_id},
        )
        if result.output and not result.error:
            memory.add_layer("L0", result.output, "issue_scratchpad")


async def _load_l1(
    memory: CascadedMemory,
    tool_executor: ToolExecutor,
    page_registry: dict[str, str],
) -> None:
    """L1: Project-level context (scratchpad + decisions)."""
    # Project scratchpad
    sp_id = page_registry.get("scratchpad")
    if sp_id:
        result = await tool_executor.execute(
            "get_block_children",
            {"block_id": sp_id},
        )
        if result.output and not result.error:
            memory.add_layer("L1", result.output, "project_scratchpad")

    # Decisions / ADR
    dec_id = page_registry.get("decisions")
    if dec_id:
        result = await tool_executor.execute(
            "get_block_children",
            {"block_id": dec_id},
        )
        if result.output and not result.error:
            memory.add_layer("L1", result.output, "project_decisions")


async def _load_l2(
    memory: CascadedMemory,
    project_context: ProjectContext,
) -> None:
    """L2: Repo-level context (agent.yaml constraints)."""
    for binding in project_context.repo_bindings:
        agent_yaml_path = Path(binding.path) / ".neura" / "agent.yaml"
        if agent_yaml_path.exists():
            try:
                content = agent_yaml_path.read_text(encoding="utf-8")
                memory.add_layer(
                    "L2",
                    content,
                    f"agent_yaml:{binding.name}",
                )
            except OSError:
                log.debug(
                    "agent_yaml_read_failed",
                    path=str(agent_yaml_path),
                )


async def _load_l3(memory: CascadedMemory) -> None:
    """L3: Org-wide conventions (placeholder for future)."""
    # Currently empty -- org conventions will be added later.
