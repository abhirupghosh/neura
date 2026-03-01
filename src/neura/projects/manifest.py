"""Project manifest reader/writer for .neura/project.yaml files."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog
import yaml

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


def _validate_manifest_data(data: dict[str, Any]) -> None:
    """Validate required fields are present."""
    required = ("project_id", "linear_project_id", "notion_root_page_id")
    for key in required:
        if key not in data or not data[key]:
            raise ManifestError(f"Manifest missing required field: '{key}'")


def read_manifest(workspace_path: Path) -> ProjectManifest:
    """Read and parse the project manifest from workspace_path/.neura/project.yaml.

    Args:
        workspace_path: Root of the project workspace directory.

    Returns:
        Parsed ProjectManifest.

    Raises:
        ManifestError: If file missing, invalid YAML, or validation fails.
    """
    manifest_path = workspace_path / MANIFEST_DIR / MANIFEST_FILENAME
    if not manifest_path.exists():
        raise ManifestError(f"Manifest not found: {manifest_path}")

    try:
        raw = manifest_path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ManifestError(f"Invalid YAML in manifest: {exc}") from exc

    if not isinstance(data, dict):
        raise ManifestError("Manifest must be a YAML mapping")

    _validate_manifest_data(data)

    repos = [
        RepoBinding(name=r["name"], path=r["path"], branch=r["branch"])
        for r in data.get("repos", [])
    ]

    return ProjectManifest(
        project_id=data["project_id"],
        linear_project_id=data["linear_project_id"],
        notion_root_page_id=data["notion_root_page_id"],
        repos=repos,
        notion_sources=data.get("notion_sources", []),
    )


def write_manifest(workspace_path: Path, manifest: ProjectManifest) -> Path:
    """Write the project manifest to workspace_path/.neura/project.yaml.

    Creates the .neura/ directory if it doesn't exist.

    Args:
        workspace_path: Root of the project workspace directory.
        manifest: The manifest to write.

    Returns:
        Path to the written manifest file.
    """
    manifest_dir = workspace_path / MANIFEST_DIR
    manifest_dir.mkdir(parents=True, exist_ok=True)

    data: dict[str, Any] = {
        "project_id": manifest.project_id,
        "linear_project_id": manifest.linear_project_id,
        "notion_root_page_id": manifest.notion_root_page_id,
        "repos": [{"name": r.name, "path": r.path, "branch": r.branch} for r in manifest.repos],
        "notion_sources": manifest.notion_sources,
    }

    manifest_path = manifest_dir / MANIFEST_FILENAME
    manifest_path.write_text(
        yaml.dump(data, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )

    logger.info("manifest_written", path=str(manifest_path))
    return manifest_path
