from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RepoBinding:
    """Bind a repository to a project."""

    name: str
    path: str
    branch: str


@dataclass(frozen=True)
class ProjectContext:
    """Immutable snapshot of a project's configuration."""

    project_id: str
    notion_root_page_id: str
    linear_project_id: str
    allowed_notion_page_ids: frozenset[str]
    repo_bindings: tuple[RepoBinding, ...]
