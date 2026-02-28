"""Project context: frozen dataclass carrying project-scoped identifiers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RepoBinding:
    """Associates an external repository with a project."""

    repo_full_name: str
    default_branch: str = "main"


@dataclass(frozen=True)
class ProjectContext:
    """Immutable snapshot of identifiers that scope a project.

    Attributes:
        project_id: Internal unique identifier for the project.
        notion_root_page_id: Root Notion page for the project.
        linear_project_id: Corresponding Linear project ID.
        allowed_notion_page_ids: Explicit allowlist of Notion page IDs
            considered in-scope (beyond descendants of *notion_root_page_id*).
        repo_bindings: GitHub/GitLab repositories bound to the project.
    """

    project_id: str
    notion_root_page_id: str = ""
    linear_project_id: str = ""
    allowed_notion_page_ids: frozenset[str] = field(default_factory=frozenset)
    repo_bindings: tuple[RepoBinding, ...] = ()
