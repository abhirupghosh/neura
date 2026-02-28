"""Project context: frozen dataclass for project-scoped operations (NEURA-332)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RepoBinding:
    """A repository bound to a project."""

    name: str
    path: str
    branch: str


@dataclass(frozen=True)
class ProjectContext:
    """Immutable context for a project, used to scope all operations."""

    project_id: str
    notion_root_page_id: str
    linear_project_id: str
    allowed_notion_page_ids: frozenset[str]
    repo_bindings: tuple[RepoBinding, ...]
