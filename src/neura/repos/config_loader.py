"""YAML-based repository configuration loader."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)


@dataclass
class RepoConfig:
    """Configuration for a managed repository."""

    owner: str
    name: str
    default_branch: str = "main"
    default_provider: str = "claude"
    auto_merge: bool = False
    labels: list[str] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        """Return ``owner/name`` form used by GitHub APIs."""
        return f"{self.owner}/{self.name}"

    @property
    def slug(self) -> str:
        """Return ``owner__name`` form used for filesystem paths."""
        return f"{self.owner}__{self.name}"


def load_repo_config(path: Path) -> RepoConfig:
    """Load a single repository config from a YAML file.

    Args:
        path: Path to the YAML configuration file.

    Returns:
        A populated RepoConfig dataclass.

    Raises:
        FileNotFoundError: If the path does not exist.
        yaml.YAMLError: If the file is not valid YAML.
        TypeError: If required fields are missing.
    """
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with open(path) as f:
        data = yaml.safe_load(f)

    if not isinstance(data, dict):
        raise TypeError(f"Expected a YAML mapping in {path}, got {type(data).__name__}")

    return RepoConfig(
        owner=data["owner"],
        name=data["name"],
        default_branch=data.get("default_branch", "main"),
        default_provider=data.get("default_provider", "claude"),
        auto_merge=data.get("auto_merge", False),
        labels=data.get("labels", []),
    )


def load_all_configs(dir_path: Path) -> list[RepoConfig]:
    """Load all ``*.yaml`` repository configs from a directory.

    Args:
        dir_path: Directory containing YAML config files.

    Returns:
        A list of RepoConfig instances, sorted by full_name.

    Raises:
        FileNotFoundError: If the directory does not exist.
    """
    if not dir_path.is_dir():
        raise FileNotFoundError(f"Config directory not found: {dir_path}")

    configs: list[RepoConfig] = []
    for yaml_file in sorted(dir_path.glob("*.yaml")):
        try:
            configs.append(load_repo_config(yaml_file))
            logger.info("Loaded repo config: %s", yaml_file.name)
        except Exception:
            logger.exception("Failed to load config from %s", yaml_file)
            raise

    return configs
