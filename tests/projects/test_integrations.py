"""Tests for project integration config models and merge logic."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from neura.projects.integrations import (
    GitHubIntegrationConfig,
    merge_integration_config,
    parse_integration_config,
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
        merged = GitHubIntegrationConfig.merge_config(existing, {"default_branch": "develop"})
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

    def test_parse_linear_type_raises(self) -> None:
        """Linear integration type is rejected after Phase D."""
        with pytest.raises(ValidationError):
            parse_integration_config(
                {"type": "linear", "linear_project_id": "lp", "linear_team_id": "lt"}
            )

    def test_parse_unknown_type_raises(self) -> None:
        """An unknown type value raises ValidationError."""
        with pytest.raises(ValidationError):
            parse_integration_config({"type": "jira", "url": "https://jira.example.com"})

    def test_parse_missing_type_raises(self) -> None:
        """A missing type field raises ValidationError."""
        with pytest.raises(ValidationError):
            parse_integration_config({"repo_full_name": "o/r", "repo_id": 1})


class TestMergeIntegrationConfig:
    """Tests for the merge_integration_config helper."""

    def test_merge_linear_type_rejected(self) -> None:
        """Merging a linear config is rejected after Phase D."""
        existing = {
            "type": "linear",
            "linear_project_id": "lp-1",
            "linear_team_id": "lt-1",
        }
        with pytest.raises(ValueError, match="no longer supported"):
            merge_integration_config(existing, {"linear_project_id": "lp-1"})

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

    def test_json_roundtrip(self) -> None:
        """model_dump -> parse_integration_config roundtrip preserves data."""
        original = GitHubIntegrationConfig(
            repo_full_name="owner/repo",
            repo_id=1,
            default_branch="main",
        )
        parsed = parse_integration_config(original.model_dump())
        assert parsed == original
