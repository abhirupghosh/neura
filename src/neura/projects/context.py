"""ProjectContext dataclass and loader for NEURA-332.

Loads project configuration from both the database and the on-disk manifest,
validates consistency between the two sources (drift detection), and returns
a frozen, immutable ProjectContext dataclass.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

from neura.projects.manifest import ManifestError, read_manifest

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
    """Immutable project context loaded from DB + manifest.

    Uses frozenset and tuple (not set/list) because the dataclass is frozen.
    """

    project_id: str
    notion_root_page_id: str
    linear_project_id: str
    allowed_notion_page_ids: frozenset[str]
    repo_bindings: tuple[RepoBinding, ...]
    page_registry: tuple[tuple[str, str], ...] = ()

    def get_page_id(self, name: str) -> str | None:
        """Look up a Notion page ID by name from the page registry."""
        for page_name, page_id in self.page_registry:
            if page_name == name:
                return page_id
        return None


async def load_project_context(
    project_id: str,
    db_pool: Any,
    workspace_path: Path,
) -> ProjectContext:
    """Load and validate project context from DB and manifest.

    1. Load project record from DB
    2. Load manifest from workspace
    3. Validate both sources agree on immutable fields
    4. Return frozen ProjectContext

    Args:
        project_id: The project UUID.
        db_pool: Database pool (has execute method returning list[dict]).
        workspace_path: Root path of the project workspace.

    Returns:
        Frozen ProjectContext.

    Raises:
        ProjectContextError: If project not found, manifest missing,
            or drift detected.
    """
    # 1. Load from DB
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

    # 2. Load from manifest
    try:
        manifest = read_manifest(workspace_path)
    except ManifestError as exc:
        raise ProjectContextError(
            f"Failed to load manifest for project '{project_id}': {exc}"
        ) from exc

    # 3. Validate consistency (drift detection)
    if db_record["linear_project_id"] != manifest.linear_project_id:
        raise ProjectContextError(
            f"Drift detected: DB linear_project_id="
            f"'{db_record['linear_project_id']}' "
            f"!= manifest linear_project_id="
            f"'{manifest.linear_project_id}'"
        )
    if db_record["notion_root_page_id"] != manifest.notion_root_page_id:
        raise ProjectContextError(
            f"Drift detected: DB notion_root_page_id="
            f"'{db_record['notion_root_page_id']}' "
            f"!= manifest notion_root_page_id="
            f"'{manifest.notion_root_page_id}'"
        )

    # 4. Build frozen context
    # Parse allowed_notion_page_ids from DB (stored as JSON string)
    raw_allowed = db_record.get("allowed_notion_page_ids", "[]")
    allowed = json.loads(raw_allowed) if isinstance(raw_allowed, str) else raw_allowed or []

    repo_bindings = tuple(
        RepoBinding(name=r.name, path=r.path, branch=r.branch) for r in manifest.repos
    )

    ctx = ProjectContext(
        project_id=project_id,
        notion_root_page_id=manifest.notion_root_page_id,
        linear_project_id=manifest.linear_project_id,
        allowed_notion_page_ids=frozenset(allowed),
        repo_bindings=repo_bindings,
    )

    log.info(
        "project_context_loaded",
        project_id=project_id,
        repos=len(repo_bindings),
        allowed_pages=len(allowed),
    )
    return ctx
