"""Project context dataclasses for scoped memory and tool access (NEURA-341)."""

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
    """Immutable project context used to scope memory, tools, and access."""

    project_id: str
    notion_root_page_id: str
    linear_project_id: str
    allowed_notion_page_ids: frozenset[str]
    repo_bindings: tuple[RepoBinding, ...]
