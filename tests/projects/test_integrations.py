"""Tests for project integration config models and merge logic."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from neura.projects.integrations import (
    GitHubIntegrationConfig,
    LinearIntegrationConfig,
    merge_integration_config,
    parse_integration_config,
)


class TestLinearIntegrationConfig:
    """Tests for LinearIntegrationConfig construction and merge."""

    def test_construction_with_valid_fields(self) -> None:
        """LinearIntegrationConfig accepts valid fields."""
        cfg = LinearIntegrationConfig(
            linear_project_id="lp-1",
            linear_team_id="lt-1",
        )
        assert cfg.type == "linear"
        assert cfg.linear_project_id == "lp-1"
        assert cfg.linear_team_id == "lt-1"

    def test_merge_config_same_value_allowed(self) -> None:
        """Updating an immutable field with the same value is a no-op."""
        existing = LinearIntegrationConfig(
            linear_project_id="lp-1",
            linear_team_id="lt-1",
        )
        merged = LinearIntegrationConfig.merge_config(
            existing, {"linear_project_id": "lp-1"}
        )
        assert merged.linear_project_id == "lp-1"

    def test_merge_config_changed_immutable_project_id_raises(self) -> None:
        """Changing linear_project_id raises ValueError."""
        existing = LinearIntegrationConfig(
            linear_project_id="lp-1",
            linear_team_id="lt-1",
        )
        with pytest.raises(ValueError, match="linear_project_id is immutable"):
            LinearIntegrationConfig.merge_config(
                existing, {"linear_project_id": "lp-999"}
            )

    def test_merge_config_changed_immutable_team_id_raises(self) -> None:
        """Changing linear_team_id raises ValueError."""
        existing = LinearIntegrationConfig(
            linear_project_id="lp-1",
            linear_team_id="lt-1",
        )
        with pytest.raises(ValueError, match="linear_team_id is immutable"):
            LinearIntegrationConfig.merge_config(
                existing, {"linear_team_id": "lt-999"}
            )


class TestGitHubIntegrationConfig:
    """Tests for GitHubIntegrationConfig construction and merge."""

    def test_construction_with_valid_fields(self) -> None:
        """GitHubIntegrationConfig accepts valid fields."""
        cfg = GitHubIntegrationConfig(
            repo_full_name="owner/repo",
            repo_id=12345,
        )
        assert cfg.type == "github"
        assert cfg.repo_full_name == "owner/repo"
        assert cfg.repo_id == 12345
        assert cfg.default_branch == "main"

    def test_construction_with_custom_default_branch(self) -> None:
        """GitHubIntegrationConfig uses the provided default_branch."""
        cfg = GitHubIntegrationConfig(
            repo_full_name="owner/repo",
            repo_id=12345,
            default_branch="develop",
        )
        assert cfg.default_branch == "develop"

    def test_merge_config_updates_default_branch(self) -> None:
        """GitHub merge updates mutable fields like default_branch."""
        existing = GitHubIntegrationConfig(
            repo_full_name="owner/repo",
            repo_id=12345,
            default_branch="main",
        )
        merged = GitHubIntegrationConfig.merge_config(
            existing, {"default_branch": "develop"}
        )
        assert merged.default_branch == "develop"
        assert merged.repo_full_name == "owner/repo"
        assert merged.repo_id == 12345

    def test_merge_config_ignores_type_field(self) -> None:
        """The type field in updates is silently ignored (not overwritten)."""
        existing = GitHubIntegrationConfig(
            repo_full_name="owner/repo",
            repo_id=12345,
        )
        merged = GitHubIntegrationConfig.merge_config(
            existing, {"type": "something_else", "default_branch": "release"}
        )
        assert merged.type == "github"
        assert merged.default_branch == "release"


class TestDiscriminatedUnion:
    """Tests for the discriminated union (parse_integration_config)."""

    def test_parse_linear_config(self) -> None:
        """Parsing a dict with type=linear yields LinearIntegrationConfig."""
        data = {
            "type": "linear",
            "linear_project_id": "lp-1",
            "linear_team_id": "lt-1",
        }
        result = parse_integration_config(data)
        assert isinstance(result, LinearIntegrationConfig)
        assert result.linear_project_id == "lp-1"

    def test_parse_github_config(self) -> None:
        """Parsing a dict with type=github yields GitHubIntegrationConfig."""
        data = {
            "type": "github",
            "repo_full_name": "owner/repo",
            "repo_id": 42,
        }
        result = parse_integration_config(data)
        assert isinstance(result, GitHubIntegrationConfig)
        assert result.repo_id == 42

    def test_parse_unknown_type_raises(self) -> None:
        """An unknown type value raises ValidationError."""
        with pytest.raises(ValidationError):
            parse_integration_config({"type": "jira", "url": "https://jira.example.com"})

    def test_parse_missing_type_raises(self) -> None:
        """A missing type field raises ValidationError."""
        with pytest.raises(ValidationError):
            parse_integration_config({"linear_project_id": "lp-1"})


class TestMergeIntegrationConfig:
    """Tests for the merge_integration_config helper."""

    def test_merge_linear_type(self) -> None:
        """Merging a linear config returns a dict with merged values."""
        existing = {
            "type": "linear",
            "linear_project_id": "lp-1",
            "linear_team_id": "lt-1",
        }
        result = merge_integration_config(existing, {"linear_project_id": "lp-1"})
        assert result["type"] == "linear"
        assert result["linear_project_id"] == "lp-1"
        assert result["linear_team_id"] == "lt-1"

    def test_merge_github_type(self) -> None:
        """Merging a github config updates mutable fields."""
        existing = {
            "type": "github",
            "repo_full_name": "owner/repo",
            "repo_id": 42,
            "default_branch": "main",
        }
        result = merge_integration_config(existing, {"default_branch": "release"})
        assert result["default_branch"] == "release"
        assert result["repo_full_name"] == "owner/repo"

    def test_merge_immutable_violation_raises(self) -> None:
        """Merging a change to an immutable linear field raises ValueError."""
        existing = {
            "type": "linear",
            "linear_project_id": "lp-1",
            "linear_team_id": "lt-1",
        }
        with pytest.raises(ValueError, match="linear_team_id is immutable"):
            merge_integration_config(existing, {"linear_team_id": "lt-999"})

    def test_json_roundtrip(self) -> None:
        """model_dump -> parse_integration_config roundtrip preserves data."""
        original = GitHubIntegrationConfig(
            repo_full_name="owner/repo",
            repo_id=42,
            default_branch="develop",
        )
        dumped = original.model_dump()
        restored = parse_integration_config(dumped)
        assert isinstance(restored, GitHubIntegrationConfig)
        assert restored.repo_full_name == original.repo_full_name
        assert restored.repo_id == original.repo_id
        assert restored.default_branch == original.default_branch

    def test_empty_updates_no_change(self) -> None:
        """An empty updates dict returns the existing config unchanged."""
        existing = {
            "type": "github",
            "repo_full_name": "owner/repo",
            "repo_id": 42,
            "default_branch": "main",
        }
        result = merge_integration_config(existing, {})
        assert result == existing
