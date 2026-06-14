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
class LinearBinding:
    """A Linear project/team pair bound to a project."""

    linear_project_id: str
    linear_team_id: str


@dataclass(frozen=True)
class ProjectContext:
    """Immutable project context loaded from DB.

    Uses frozenset and tuple (not set/list) because the dataclass is frozen.

    Multi-binding (ADR 0026): ``linear_bindings`` carries EVERY Linear
    binding and ``repo_bindings`` every GitHub repo. The singular fields
    (``linear_project_id`` / ``linear_team_id`` / ``github_repo_full_name``)
    are LEGACY mirrors of the first binding, kept so single-scope consumers
    (gate.py, scoped.py) keep working until they fan out.
    """

    project_id: str
    linear_project_id: str
    repo_bindings: tuple[RepoBinding, ...] = ()
    linear_bindings: tuple[LinearBinding, ...] = ()
    # Every bound GitHub repo "owner/repo", independent of whether a
    # workspace_root exists (repo_bindings only covers cloned workspaces).
    github_repo_names: tuple[str, ...] = ()
    linear_team_id: str = ""
    github_repo_full_name: str = ""
    github_default_branch: str = ""
    # Legacy fields kept for backward compat with gate.py Notion checks
    notion_root_page_id: str = ""
    allowed_notion_page_ids: frozenset[str] = frozenset()

    def get_github_owner_repo(self) -> tuple[str, str]:
        """Split the first github_repo_full_name into (owner, repo)."""
        if "/" in self.github_repo_full_name:
            owner, repo = self.github_repo_full_name.split("/", 1)
            return owner, repo
        return "", self.github_repo_full_name

    def linear_project_ids(self) -> tuple[str, ...]:
        """Every bound Linear project id (multi-binding)."""
        return tuple(b.linear_project_id for b in self.linear_bindings if b.linear_project_id)

    def linear_team_ids(self) -> tuple[str, ...]:
        """Every bound Linear team id, de-duplicated, order-preserving."""
        seen: dict[str, None] = {}
        for b in self.linear_bindings:
            if b.linear_team_id:
                seen.setdefault(b.linear_team_id, None)
        return tuple(seen)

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
        raise ProjectContextError(f"DB query failed for project '{project_id}': {exc}") from exc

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

    # 3. Extract typed configs from integrations. Multi-binding (ADR 0026):
    #    accumulate ALL linear + github bindings, not just the last one. The
    #    singular fields below mirror the FIRST binding for back-compat.
    workspace_root = db_record.get("workspace_root", "")
    linear_bindings: list[LinearBinding] = []
    repo_bindings_list: list[RepoBinding] = []
    github_repo_names: list[str] = []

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
            lpid = config.get("linear_project_id", "")
            ltid = config.get("linear_team_id", "")
            if lpid or ltid:
                linear_bindings.append(LinearBinding(linear_project_id=lpid, linear_team_id=ltid))
        elif itype == "github":
            repo_name = config.get("repo_full_name", "")
            branch = config.get("default_branch", "main")
            if repo_name:
                github_repo_names.append(repo_name)
                if workspace_root:
                    repo_bindings_list.append(
                        RepoBinding(name=repo_name, path=workspace_root, branch=branch)
                    )

    # First-binding mirrors for legacy single-scope consumers.
    first_linear = linear_bindings[0] if linear_bindings else None
    first_repo = repo_bindings_list[0] if repo_bindings_list else None

    ctx = ProjectContext(
        project_id=project_id,
        linear_project_id=first_linear.linear_project_id if first_linear else "",
        linear_team_id=first_linear.linear_team_id if first_linear else "",
        linear_bindings=tuple(linear_bindings),
        github_repo_names=tuple(github_repo_names),
        github_repo_full_name=github_repo_names[0] if github_repo_names else "",
        github_default_branch=first_repo.branch if first_repo else "main",
        repo_bindings=tuple(repo_bindings_list),
    )

    log.info(
        "project_context_loaded",
        project_id=project_id,
        linear_binding_count=len(linear_bindings),
        github_binding_count=len(github_repo_names),
    )
    return ctx
