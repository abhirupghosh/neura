"""Pydantic models for project integration configurations.

Each integration type (Linear, GitHub, etc.) has a typed config model
with a discriminated union for polymorphic JSON storage.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, field_validator


class LinearIntegrationConfig(BaseModel):
    """Configuration for a Linear project integration."""

    type: Literal["linear"] = "linear"
    linear_project_id: str
    linear_team_id: str

    @classmethod
    def merge_config(
        cls,
        existing: LinearIntegrationConfig,
        updates: dict[str, Any],
    ) -> LinearIntegrationConfig:
        """Shallow merge with immutability enforcement on key fields."""
        for immutable in ("linear_project_id", "linear_team_id"):
            if immutable in updates and updates[immutable] != getattr(existing, immutable):
                raise ValueError(f"{immutable} is immutable after creation")
        merged = existing.model_dump()
        merged.update({k: v for k, v in updates.items() if k != "type"})
        return cls.model_validate(merged)


class GitHubIntegrationConfig(BaseModel):
    """Configuration for a GitHub repository integration."""

    type: Literal["github"] = "github"
    repo_full_name: str  # "owner/repo"
    repo_id: int  # GitHub numeric repo ID
    default_branch: str = "main"

    @field_validator("repo_full_name")
    @classmethod
    def validate_repo_full_name(cls, v: str) -> str:
        if "/" not in v or v.startswith("/") or v.endswith("/"):
            raise ValueError("repo_full_name must be in 'owner/repo' format")
        return v

    @classmethod
    def merge_config(
        cls,
        existing: GitHubIntegrationConfig,
        updates: dict[str, Any],
    ) -> GitHubIntegrationConfig:
        """Shallow merge — all fields are mutable for GitHub."""
        merged = existing.model_dump()
        merged.update({k: v for k, v in updates.items() if k != "type"})
        return cls.model_validate(merged)


class NotionIntegrationConfig(BaseModel):
    """Configuration for a Notion workspace integration."""

    type: Literal["notion"] = "notion"
    workspace_id: str
    workspace_name: str = ""
    notion_token: str

    @field_validator("workspace_id")
    @classmethod
    def validate_workspace_id(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("workspace_id is required")
        return v

    @field_validator("notion_token")
    @classmethod
    def validate_notion_token(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("notion_token is required")
        return stripped

    @classmethod
    def merge_config(
        cls,
        existing: NotionIntegrationConfig,
        updates: dict[str, Any],
    ) -> NotionIntegrationConfig:
        """Shallow merge with immutability enforcement on workspace binding."""
        if "workspace_id" in updates and updates["workspace_id"] != existing.workspace_id:
            raise ValueError("workspace_id is immutable after creation")
        if "notion_token" in updates and not str(updates["notion_token"]).strip():
            raise ValueError("notion_token cannot be empty")
        merged = existing.model_dump()
        merged.update({k: v for k, v in updates.items() if k != "type"})
        return cls.model_validate(merged)


IntegrationConfig = Annotated[
    LinearIntegrationConfig | GitHubIntegrationConfig | NotionIntegrationConfig,
    Field(discriminator="type"),
]

_integration_adapter: TypeAdapter[
    LinearIntegrationConfig | GitHubIntegrationConfig | NotionIntegrationConfig
] = TypeAdapter(IntegrationConfig)


def parse_integration_config(
    data: dict[str, Any],
) -> LinearIntegrationConfig | GitHubIntegrationConfig | NotionIntegrationConfig:
    """Parse a config dict through the discriminated union."""
    return _integration_adapter.validate_python(data)


def merge_integration_config(
    existing_config: dict[str, Any],
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Parse existing config, merge updates, validate, return dict."""
    parsed = parse_integration_config(existing_config)
    if isinstance(parsed, LinearIntegrationConfig):
        merged = LinearIntegrationConfig.merge_config(parsed, updates)
    elif isinstance(parsed, GitHubIntegrationConfig):
        merged = GitHubIntegrationConfig.merge_config(parsed, updates)
    elif isinstance(parsed, NotionIntegrationConfig):
        merged = NotionIntegrationConfig.merge_config(parsed, updates)
    else:
        raise ValueError(f"Unknown integration type: {existing_config.get('type')}")
    return merged.model_dump()
