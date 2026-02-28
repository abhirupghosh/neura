"""Project context: frozen dataclasses for project scoping (NEURA-337)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RepoBinding:
    """Binding between a project and a repository."""

    name: str
    path: str
    branch: str


@dataclass(frozen=True)
class ProjectContext:
    """Immutable project context used for scope enforcement.

    Carries Notion page IDs, Linear project ID, and repo bindings
    so that tools can resolve resources without accepting raw IDs
    from agents.
    """

    project_id: str
    notion_root_page_id: str
    linear_project_id: str
    allowed_notion_page_ids: frozenset[str]
    repo_bindings: tuple[RepoBinding, ...]
