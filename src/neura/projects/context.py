"""ProjectContext dataclass and loader.

Loads project configuration from the database (projects + project_integrations
tables). The manifest-based loader has been replaced by DB-only loading as part
of the Projects as Resource Hub feature.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import structlog

log = structlog.get_logger(__name__)


class ProjectContextError(Exception):
    """Raised when project context cannot be loaded or is inconsistent."""


@dataclass(frozen=True)
class RepoBinding:
    """A repository bound to a project."""

    name: str
    path: str
    branch: str


@dataclass(frozen=True)
class ProjectContext:
    """Immutable project context loaded from DB.

    Uses frozenset and tuple (not set/list) because the dataclass is frozen.
    """

    project_id: str
    linear_project_id: str
    repo_bindings: tuple[RepoBinding, ...] = ()
    linear_team_id: str = ""
    github_repo_full_name: str = ""
    github_default_branch: str = ""
    # Legacy fields kept for backward compat with gate.py Notion checks
    notion_root_page_id: str = ""
    allowed_notion_page_ids: frozenset[str] = frozenset()

    def get_github_owner_repo(self) -> tuple[str, str]:
        """Split github_repo_full_name into (owner, repo)."""
        if "/" in self.github_repo_full_name:
            owner, repo = self.github_repo_full_name.split("/", 1)
            return owner, repo
        return "", self.github_repo_full_name

    def get_page_id(self, name: str) -> str | None:
        """Look up a Notion page ID by name. Returns None (Notion is V2)."""
        return None


async def load_project_context(
    project_id: str,
    db_pool: Any,
    workspace_path: Any = None,
) -> ProjectContext:
    """Load project context from DB (projects + project_integrations).

    Args:
        project_id: The project UUID.
        db_pool: Database pool (has execute method returning list[dict]).
        workspace_path: Ignored (kept for backward compat with existing callers).

    Returns:
        Frozen ProjectContext.

    Raises:
        ProjectContextError: If project not found or missing required integrations.
    """
    # 1. Load project record
    try:
        rows = await db_pool.execute(
            "SELECT * FROM projects WHERE project_id = %s",
            (project_id,),
        )
    except Exception as exc:
        raise ProjectContextError(
            f"DB query failed for project '{project_id}': {exc}"
        ) from exc

    if not rows:
        raise ProjectContextError(f"Project '{project_id}' not found in database")

    db_record = rows[0]

    # 2. Load integrations
    try:
        integrations = await db_pool.execute(
            "SELECT * FROM project_integrations WHERE project_id = %s",
            (project_id,),
        )
    except Exception as exc:
        raise ProjectContextError(
            f"Failed to load integrations for project '{project_id}': {exc}"
        ) from exc

    # 3. Extract typed configs from integrations
    linear_project_id = ""
    linear_team_id = ""
    github_repo_full_name = ""
    github_default_branch = "main"

    for integration in integrations:
        config = integration.get("config", {})
        if isinstance(config, str):
            try:
                config = json.loads(config)
            except (json.JSONDecodeError, TypeError):
                log.warning(
                    "project_context.malformed_config",
                    project_id=project_id,
                    integration_id=integration.get("id"),
                )
                config = {}

        itype = integration.get("integration_type", "")
        if itype == "linear":
            linear_project_id = config.get("linear_project_id", "")
            linear_team_id = config.get("linear_team_id", "")
        elif itype == "github":
            github_repo_full_name = config.get("repo_full_name", "")
            github_default_branch = config.get("default_branch", "main")

    # 4. Build repo binding from GitHub integration
    repo_bindings: tuple[RepoBinding, ...] = ()
    workspace_root = db_record.get("workspace_root", "")
    if github_repo_full_name and workspace_root:
        repo_bindings = (
            RepoBinding(
                name=github_repo_full_name,
                path=workspace_root,
                branch=github_default_branch,
            ),
        )

    ctx = ProjectContext(
        project_id=project_id,
        linear_project_id=linear_project_id,
        linear_team_id=linear_team_id,
        github_repo_full_name=github_repo_full_name,
        github_default_branch=github_default_branch,
        repo_bindings=repo_bindings,
    )

    log.info(
        "project_context_loaded",
        project_id=project_id,
        linear=linear_project_id,
        github=github_repo_full_name,
    )
    return ctx
