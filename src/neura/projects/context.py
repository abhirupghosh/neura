"""Project context: immutable scope boundaries for a project session.

Defines the frozen data structures that describe what resources
(Notion pages, Linear projects, Git repos) belong to a given project.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RepoBinding:
    """A repository bound to a project scope."""

    name: str
    path: str
    branch: str = "main"


@dataclass(frozen=True)
class ProjectContext:
    """Immutable snapshot of a project's scope boundaries.

    Attributes:
        project_id: Internal project identifier.
        notion_root_page_id: Notion root page for the project.
        linear_project_id: Linear project this scope is bound to.
        allowed_notion_page_ids: Extra Notion pages allowed beyond the root.
        repo_bindings: Repositories the project may access.
    """

    project_id: str
    notion_root_page_id: str = ""
    linear_project_id: str = ""
    allowed_notion_page_ids: frozenset[str] = frozenset()
    repo_bindings: tuple[RepoBinding, ...] = ()
