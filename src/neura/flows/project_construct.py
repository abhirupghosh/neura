"""ProjectConstructFlow -- create a new Neura project with all integrations.

Pipeline: receive project_create event -> create DB record -> scaffold workspace
-> attach Linear project -> scaffold Notion pages -> write manifest -> create
worktree.

NEURA-340
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import structlog

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent

log = structlog.get_logger(__name__)


class ProjectConstructFlow(FlowDefinition):
    """Flow for creating a new Neura project with all integrations.

    Steps:
    1. Create Project DB record
    2. Create workspace directory structure
    3. Scaffold Notion pages (via tool executor, if available)
    4. Write manifest
    5. Create initial worktree for repo (optional)
    """

    def __init__(
        self,
        db_pool: Any | None = None,
        tool_executor: Any | None = None,
        worktree_manager: Any | None = None,
    ) -> None:
        self._db_pool = db_pool
        self._executor = tool_executor
        self._worktree_mgr = worktree_manager

    @property
    def name(self) -> str:
        return "project_construct"

    @property
    def description(self) -> str:
        return "Create a new Neura project with all integrations."

    def matches(self, event: NormalizedEvent) -> bool:
        """Match only project_create events."""
        return event.event_type == "project_create"

    async def execute(
        self, event: NormalizedEvent, context: dict[str, Any]
    ) -> FlowResult:
        """Execute the full project construction pipeline."""
        start = time.monotonic()

        try:
            payload = event.payload or {}
            project_slug = payload.get("project_slug", "")
            linear_project_id = payload.get("linear_project_id", "")
            notion_root_page_id = payload.get("notion_root_page_id", "")

            if not project_slug:
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error="Missing required field: project_slug",
                )

            if not linear_project_id or not notion_root_page_id:
                return FlowResult(
                    success=False,
                    output="",
                    duration_seconds=time.monotonic() - start,
                    error=(
                        "Missing required fields: "
                        "linear_project_id and notion_root_page_id"
                    ),
                )

            log.info(
                "project_construct.start",
                project_slug=project_slug,
                linear_project_id=linear_project_id,
            )

            steps_completed: list[str] = []

            # Step 1: Create DB record
            project_id = await self._create_db_record(
                project_slug,
                linear_project_id,
                notion_root_page_id,
                payload,
            )
            steps_completed.append("db_record")

            # Step 2: Create workspace directory
            workspace_path = await self._create_workspace(
                project_id, context
            )
            steps_completed.append("workspace")

            # Step 3: Scaffold Notion pages
            await self._scaffold_notion(notion_root_page_id)
            steps_completed.append("notion_scaffold")

            # Step 4: Write manifest
            await self._write_manifest(
                workspace_path,
                project_id,
                linear_project_id,
                notion_root_page_id,
                payload,
            )
            steps_completed.append("manifest")

            # Step 5: Create worktree (optional)
            if self._worktree_mgr and payload.get("repo_name"):
                branch = f"neura/project/{project_slug}"
                await self._create_worktree(branch)
                steps_completed.append("worktree")

            elapsed = time.monotonic() - start
            log.info(
                "project_construct.complete",
                project_id=project_id,
                steps=steps_completed,
                duration=round(elapsed, 2),
            )

            return FlowResult(
                success=True,
                output=(
                    f"Project '{project_slug}' created successfully. "
                    f"Steps: {', '.join(steps_completed)}"
                ),
                duration_seconds=elapsed,
            )

        except Exception as exc:
            elapsed = time.monotonic() - start
            log.error(
                "project_construct.failed",
                error=str(exc),
                exc_info=True,
            )
            return FlowResult(
                success=False,
                output="",
                duration_seconds=elapsed,
                error=f"Project construction failed: {exc}",
            )

    # ------------------------------------------------------------------
    # Step implementations
    # ------------------------------------------------------------------

    async def _create_db_record(
        self,
        project_slug: str,
        linear_project_id: str,
        notion_root_page_id: str,
        payload: dict[str, Any],
    ) -> str:
        """Create project record in database."""
        project_id = str(uuid.uuid4())

        if self._db_pool:
            await self._db_pool.execute(
                "INSERT INTO projects "
                "(project_id, project_slug, "
                "linear_project_id, notion_root_page_id) "
                "VALUES (%s, %s, %s, %s)",
                (
                    project_id,
                    project_slug,
                    linear_project_id,
                    notion_root_page_id,
                ),
            )
            log.info(
                "project_construct.db_record_created",
                project_id=project_id,
            )

        return project_id

    async def _create_workspace(
        self,
        project_id: str,
        context: dict[str, Any],
    ) -> str:
        """Create workspace directory structure."""
        base = context.get("workspaces_root", "workspaces")
        workspace = Path(base) / project_id
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "repos").mkdir(exist_ok=True)
        (workspace / ".neura").mkdir(exist_ok=True)
        log.info(
            "project_construct.workspace_created",
            path=str(workspace),
        )
        return str(workspace)

    async def _scaffold_notion(
        self, notion_root_page_id: str
    ) -> dict[str, str]:
        """Scaffold Notion pages for the project.

        Uses the tool executor to call Notion APIs if available.
        Returns a mapping of page-type to page-id.
        """
        if not self._executor:
            log.info("project_construct.notion_scaffold_skipped")
            return {}

        try:
            result = await self._executor.execute(
                "notion_create_page",
                {"parent_page_id": notion_root_page_id},
            )
            if hasattr(result, "output") and result.output:
                return json.loads(result.output)
        except Exception as exc:
            log.warning(
                "project_construct.notion_scaffold_error",
                error=str(exc),
            )
        return {}

    async def _write_manifest(
        self,
        workspace_path: str,
        project_id: str,
        linear_project_id: str,
        notion_root_page_id: str,
        payload: dict[str, Any],
    ) -> None:
        """Write project manifest to the workspace .neura directory."""
        repos: list[dict[str, str]] = []
        if payload.get("repo_name"):
            repos.append({
                "name": payload["repo_name"],
                "path": f"repos/{payload['repo_name']}",
                "branch": (
                    f"neura/project/"
                    f"{payload.get('project_slug', '')}"
                ),
            })

        manifest = {
            "project_id": project_id,
            "linear_project_id": linear_project_id,
            "notion_root_page_id": notion_root_page_id,
            "repos": repos,
        }

        manifest_path = Path(workspace_path) / ".neura" / "manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
        log.info(
            "project_construct.manifest_written",
            path=str(manifest_path),
        )

    async def _create_worktree(
        self, branch: str
    ) -> dict[str, Any]:
        """Create initial worktree for the project repo."""
        if self._worktree_mgr:
            return await self._worktree_mgr.create_worktree(branch)
        return {}
