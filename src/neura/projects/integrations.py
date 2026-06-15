"""Pydantic models for project integration configurations.

Each integration type (Linear, GitHub, etc.) has a typed config model
with a discriminated union for polymorphic JSON storage.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, field_validator

if TYPE_CHECKING:
    from neura.db.repositories.project_integration_repo import (
        ProjectIntegrationRepository,
    )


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
    """Configuration for a Notion workspace integration.

    ``page_ids`` is the optional scope a user picks via the page/database
    picker — when empty the integration ingests every page the token can
    see; when set, ingestion is scoped to those page/database IDs (and
    their descendants). The picker writes this list back via ``PATCH``.
    """

    type: Literal["notion"] = "notion"
    workspace_id: str
    workspace_name: str = ""
    notion_token: str
    page_ids: list[str] = Field(default_factory=list)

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

    @field_validator("page_ids")
    @classmethod
    def validate_page_ids(cls, v: list[str]) -> list[str]:
        # De-duplicate while preserving order, drop blanks/non-strings.
        seen: set[str] = set()
        out: list[str] = []
        for raw in v or []:
            pid = str(raw).strip()
            if pid and pid not in seen:
                seen.add(pid)
                out.append(pid)
        return out

    @classmethod
    def merge_config(
        cls,
        existing: NotionIntegrationConfig,
        updates: dict[str, Any],
    ) -> NotionIntegrationConfig:
        """Shallow merge with immutability enforcement on workspace binding.

        ``page_ids`` is mutable (the picker replaces the whole list);
        ``notion_token`` may be rotated but not blanked; ``workspace_id``
        is immutable once bound.
        """
        if "workspace_id" in updates and updates["workspace_id"] != existing.workspace_id:
            raise ValueError("workspace_id is immutable after creation")
        if "notion_token" in updates and not str(updates["notion_token"]).strip():
            raise ValueError("notion_token cannot be empty")
        merged = existing.model_dump()
        merged.update({k: v for k, v in updates.items() if k != "type"})
        return cls.model_validate(merged)


class SlackIntegrationConfig(BaseModel):
    """Configuration for a Slack channel integration.

    A project may bind multiple Slack channels (multi-binding, ADR 0026);
    each channel is its own ``project_integrations`` row of type ``slack``.
    """

    type: Literal["slack"] = "slack"
    channel_id: str
    channel_name: str = ""

    @field_validator("channel_id")
    @classmethod
    def validate_channel_id(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("channel_id is required")
        return v.strip()

    @classmethod
    def merge_config(
        cls,
        existing: SlackIntegrationConfig,
        updates: dict[str, Any],
    ) -> SlackIntegrationConfig:
        """Shallow merge with immutability enforcement on channel binding."""
        if "channel_id" in updates and updates["channel_id"] != existing.channel_id:
            raise ValueError("channel_id is immutable after creation")
        merged = existing.model_dump()
        merged.update({k: v for k, v in updates.items() if k != "type"})
        return cls.model_validate(merged)


# Discriminated union over every integration config. Adding a new type means
# adding a model above + a new branch here + (if it has a singular reader) a
# ``list_*_integrations`` helper below.
AnyIntegrationConfig = (
    LinearIntegrationConfig
    | GitHubIntegrationConfig
    | NotionIntegrationConfig
    | SlackIntegrationConfig
)

IntegrationConfig = Annotated[
    AnyIntegrationConfig,
    Field(discriminator="type"),
]

_integration_adapter: TypeAdapter[AnyIntegrationConfig] = TypeAdapter(IntegrationConfig)


def parse_integration_config(data: dict[str, Any]) -> AnyIntegrationConfig:
    """Parse a config dict through the discriminated union."""
    return _integration_adapter.validate_python(data)


def _coerce_config_dict(raw_config: Any) -> dict[str, Any] | None:
    """Normalise a stored ``config`` (JSON string or dict) to a dict."""
    if isinstance(raw_config, str):
        try:
            raw_config = json.loads(raw_config)
        except (json.JSONDecodeError, TypeError):
            return None
    return raw_config if isinstance(raw_config, dict) else None


async def get_github_integration(
    repo: ProjectIntegrationRepository,
    project_id: str,
) -> GitHubIntegrationConfig | None:
    """Fetch and parse a project's *first* GitHub integration config.

    .. deprecated:: multi-binding
        A project may now bind N GitHub repos. This returns the oldest
        binding only; new code should call :func:`list_github_integrations`
        and fan out. Kept for legacy callers.
    """
    configs = await list_github_integrations(repo, project_id)
    return configs[0] if configs else None


def _parse_rows(
    rows: list[dict],
    expected: type[Any],
) -> list[Any]:
    """Parse + filter a list of integration rows to one config type.

    Malformed rows (bad JSON, wrong type, validation failure) are skipped
    silently — the same lenient stance the singular helper took, applied
    per-row so one bad binding never drops the rest.
    """
    out: list[Any] = []
    for row in rows:
        cfg = _coerce_config_dict(row.get("config"))
        if cfg is None:
            continue
        try:
            parsed = parse_integration_config(cfg)
        except Exception:
            continue
        if isinstance(parsed, expected):
            out.append(parsed)
    return out


async def list_github_integrations(
    repo: ProjectIntegrationRepository,
    project_id: str,
) -> list[GitHubIntegrationConfig]:
    """Return every GitHub repo binding for a project (multi-binding)."""
    rows = await repo.list_by_type(project_id, "github")
    return _parse_rows(rows, GitHubIntegrationConfig)


async def list_linear_integrations(
    repo: ProjectIntegrationRepository,
    project_id: str,
) -> list[LinearIntegrationConfig]:
    """Return every Linear project/team binding for a project (multi-binding)."""
    rows = await repo.list_by_type(project_id, "linear")
    return _parse_rows(rows, LinearIntegrationConfig)


async def list_notion_integrations(
    repo: ProjectIntegrationRepository,
    project_id: str,
) -> list[NotionIntegrationConfig]:
    """Return every Notion workspace binding for a project (multi-binding)."""
    rows = await repo.list_by_type(project_id, "notion")
    return _parse_rows(rows, NotionIntegrationConfig)


async def list_slack_integrations(
    repo: ProjectIntegrationRepository,
    project_id: str,
) -> list[SlackIntegrationConfig]:
    """Return every Slack channel binding for a project (multi-binding)."""
    rows = await repo.list_by_type(project_id, "slack")
    return _parse_rows(rows, SlackIntegrationConfig)


async def list_projects_for_github_repo(
    repo: ProjectIntegrationRepository,
    repo_full_name: str,
) -> list[str]:
    """Return every ``project_id`` linked to the given GitHub repo.

    A single repo can fan out to multiple projects (rare today, but the
    schema allows it), so the webhook processor needs every match.
    Implemented as a JSONB ``->>`` query against
    ``project_integrations.config``.
    """
    # Direct SQL via the repository's internal ``_execute``: keeps the
    # JSONB query in one place and matches the project-integration_repo
    # helpers' style (project_integration_repo.get_by_project uses the
    # same access pattern).
    rows = await repo._execute(  # noqa: SLF001 — same module family
        "SELECT project_id FROM project_integrations "
        "WHERE integration_type = %s AND config->>'repo_full_name' = %s",
        ("github", repo_full_name),
    )
    return [r["project_id"] for r in rows if r.get("project_id")]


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
    elif isinstance(parsed, SlackIntegrationConfig):
        merged = SlackIntegrationConfig.merge_config(parsed, updates)
    else:
        raise ValueError(f"Unknown integration type: {existing_config.get('type')}")
    return merged.model_dump()
