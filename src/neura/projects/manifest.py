"""Project manifest reader/writer for .neura/project.yaml files."""

from __future__ import annotations

from dataclasses import dataclass, field

import structlog

logger = structlog.get_logger(__name__)

MANIFEST_FILENAME = "project.yaml"
MANIFEST_DIR = ".neura"


@dataclass
class RepoBinding:
    """A repository bound to a project."""

    name: str
    path: str
    branch: str


@dataclass
class ProjectManifest:
    """Deserialized project manifest."""

    project_id: str
    linear_project_id: str
    notion_root_page_id: str
    repos: list[RepoBinding] = field(default_factory=list)
    notion_sources: list[str] = field(default_factory=list)


class ManifestError(Exception):
    """Raised when manifest read/write/validation fails."""
