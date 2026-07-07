"""Project CRUD API router."""

from __future__ import annotations

import json
import uuid
from typing import Any, Literal

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, model_validator

from neura.errors import CredentialDecryptionError
from neura.notion.crypto import encrypt_token as encrypt_notion_token
from neura.projects.integrations import (
    GitHubIntegrationConfig,
    LinearIntegrationConfig,
    NotionIntegrationConfig,
    SlackIntegrationConfig,
    merge_integration_config,
    parse_integration_config,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import (
    get_current_user_id,
    require_project_role_for_request,
)
from neura.server.models.tasks import (
    TaskCreateRequest,
    TaskListResponse,
    TaskResponse,
    TaskUpdateRequest,
)

logger = structlog.get_logger(__name__)

project_router = APIRouter(
    prefix="/api/projects",
    tags=["projects"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------


IntegrationType = Literal["linear", "github", "notion", "slack"]
ProjectIntegrationDraft = tuple[str, str, str | None] | tuple[str, str, str | None, str | None]


class IntegrationResponse(BaseModel):
    """A single project integration binding (one row of project_integrations).

    Multi-binding contract (ADR 0026): a project may hold N bindings of the
    same ``integration_type``. Each binding is independently addressable by
    ``id`` (for PATCH / DELETE). ``label`` is an optional per-binding display
    name; when empty the UI falls back to the natural identifier in ``config``
    (repo_full_name, workspace_name, channel_name, …). Notion bindings have
    their ``notion_token`` redacted out of ``config`` on read.
    """

    id: str
    project_id: str = ""
    integration_type: str
    label: str | None = None
    config: dict[str, Any] = {}
    created_at: str | None = None
    updated_at: str | None = None


class ProjectResponse(BaseModel):
    """A project plus all of its integration bindings.

    ``integrations`` is the canonical flat list (every binding, any type).
    ``integrations_by_type`` is a convenience grouping the UI can consume
    without re-bucketing — keys are the integration types, values are the
    bindings of that type in ``created_at`` order.

    The top-level ``linear_project_id`` / ``linear_team_id`` are LEGACY
    single-value mirrors kept only for back-compat; they reflect the first
    Linear binding (if any) and are no longer the source of truth. New code
    must read ``integrations`` / ``integrations_by_type``.
    """

    project_id: str
    project_slug: str = ""
    name: str = ""
    description: str = ""
    linear_project_id: str = ""  # DEPRECATED: legacy mirror of first linear binding
    linear_team_id: str = ""  # DEPRECATED: legacy mirror of first linear binding
    workspace_root: str = ""
    branch_name: str = ""
    integrations: list[IntegrationResponse] = []
    integrations_by_type: dict[str, list[IntegrationResponse]] = {}
    created_at: str | None = None
    updated_at: str | None = None


class AddIntegrationRequest(BaseModel):
    """Request body for adding a single integration binding.

    A ``type`` discriminator plus the fields that type requires. ``label``
    is an optional per-binding display name. The same type may be added
    multiple times (multi-binding) — there is no one-per-type rejection.
    """

    type: IntegrationType
    label: str = ""
    # Linear fields (required when type=linear)
    linear_project_id: str = ""
    linear_team_id: str = ""
    # GitHub fields (required when type=github)
    repo_full_name: str = ""
    repo_id: int = 0
    default_branch: str = "main"
    # Notion fields (required when type=notion)
    workspace_id: str = ""
    workspace_name: str = ""
    notion_token: str = ""
    # Slack fields (required when type=slack)
    channel_id: str = ""
    channel_name: str = ""

    @model_validator(mode="after")
    def validate_type_fields(self) -> AddIntegrationRequest:
        if self.type == "linear" and (not self.linear_project_id or not self.linear_team_id):
            raise ValueError("linear_project_id and linear_team_id are required for type='linear'")
        if self.type == "github" and (not self.repo_full_name or not self.repo_id):
            raise ValueError("repo_full_name and repo_id are required for type='github'")
        if self.type == "notion" and (
            not self.workspace_id.strip() or not self.notion_token.strip()
        ):
            raise ValueError("workspace_id and notion_token are required for type='notion'")
        if self.type == "slack" and not self.channel_id.strip():
            raise ValueError("channel_id is required for type='slack'")
        return self


# --- Per-type binding inputs accepted by create (lists, full fan-out) -------


class GitHubBindingInput(BaseModel):
    """One GitHub repo binding in a create request."""

    repo_full_name: str
    repo_id: int
    default_branch: str = "main"
    label: str = ""


class LinearBindingInput(BaseModel):
    """One Linear binding in a create request.

    ``binding_mode`` mirrors the legacy single-binding flow: ``attach`` binds
    an existing Linear project (``linear_project_id`` required), ``create``
    mints a new Linear project on ``linear_team_id``.
    """

    binding_mode: Literal["attach", "create"] = "attach"
    linear_project_id: str = ""
    linear_project_name: str = ""
    linear_project_description: str = ""
    linear_team_id: str = ""
    label: str = ""


class NotionBindingInput(BaseModel):
    """One Notion workspace binding in a create request."""

    workspace_id: str
    workspace_name: str = ""
    notion_token: str
    label: str = ""

    @model_validator(mode="after")
    def validate_required_fields(self) -> NotionBindingInput:
        if not self.workspace_id.strip() or not self.notion_token.strip():
            raise ValueError("workspace_id and notion_token are required")
        return self


class SlackBindingInput(BaseModel):
    """One Slack channel binding in a create request."""

    channel_id: str
    channel_name: str = ""
    label: str = ""


class ProjectCreateRequest(BaseModel):
    """Request to create a project with N bindings of each integration type.

    Multi-binding contract (ADR 0026): pass lists. Every entry becomes its
    own ``project_integrations`` row — no "primary", full fan-out.

    Backward-compatibility shims: the legacy single-value fields
    (``linear_binding_mode`` + ``linear_*``, ``github_repo_*``) are still
    accepted. When present they are folded into the corresponding list as an
    extra binding, so existing callers (and PR-1's own pre-existing tests)
    keep working unchanged.
    """

    project_slug: str
    name: str = ""
    description: str = ""

    # --- New list-based bindings (canonical) ---
    github_repos: list[GitHubBindingInput] = []
    linear_bindings: list[LinearBindingInput] = []
    notion_workspaces: list[NotionBindingInput] = []
    slack_channels: list[SlackBindingInput] = []

    # --- Legacy single-binding fields (back-compat shims) ---
    linear_binding_mode: Literal["none", "attach", "create"] = "none"
    linear_project_id: str = ""
    linear_project_name: str = ""
    linear_project_description: str = ""
    linear_team_id: str = ""
    github_repo_full_name: str = ""
    github_repo_id: int = 0
    github_default_branch: str = "main"

    # Optional
    workspace_root: str = ""
    branch_name: str = ""

    @model_validator(mode="after")
    def validate_optional_integrations(self) -> ProjectCreateRequest:
        has_github_name = bool(self.github_repo_full_name.strip())
        has_github_id = bool(self.github_repo_id)
        if has_github_name != has_github_id:
            raise ValueError("github_repo_full_name and github_repo_id must be provided together")
        return self

    def all_github_bindings(self) -> list[GitHubBindingInput]:
        """List bindings + the legacy single-field binding (if provided)."""
        out = list(self.github_repos)
        if self.github_repo_full_name.strip() and self.github_repo_id:
            out.append(
                GitHubBindingInput(
                    repo_full_name=self.github_repo_full_name,
                    repo_id=self.github_repo_id,
                    default_branch=self.github_default_branch,
                )
            )
        return out

    def all_linear_bindings(self) -> list[LinearBindingInput]:
        """List bindings + the legacy ``linear_binding_mode`` binding (if any)."""
        out = list(self.linear_bindings)
        if self.linear_binding_mode != "none":
            out.append(
                LinearBindingInput(
                    binding_mode=self.linear_binding_mode,
                    linear_project_id=self.linear_project_id,
                    linear_project_name=self.linear_project_name,
                    linear_project_description=self.linear_project_description,
                    linear_team_id=self.linear_team_id,
                )
            )
        return out


class ProjectUpdateRequest(BaseModel):
    """Request to update a project."""

    project_slug: str | None = None
    name: str | None = None
    description: str | None = None
    linear_binding_mode: Literal["none", "attach", "create"] | None = None
    linear_project_id: str | None = None
    linear_project_name: str | None = None
    linear_project_description: str | None = None
    linear_team_id: str | None = None
    workspace_root: str | None = None
    branch_name: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_project_repo(request: Request) -> Any:
    """Extract the project repo from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "project_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Project repository not available")
    return repo


def _get_integration_repo(request: Request) -> Any:
    """Extract the project integration repo from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "project_integration_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Project integration repository not available")
    return repo


def _get_task_repo(request: Request) -> Any:
    """Extract the task repo from app context."""
    ctx = getattr(request.app.state, "ctx", None)
    repo = getattr(ctx, "task_repo", None) if ctx else None
    if not repo:
        raise HTTPException(503, "Task repository not available")
    return repo


def _get_member_repo(request: Request) -> Any | None:
    """Extract the project member repo from app context when available."""
    ctx = getattr(request.app.state, "ctx", None)
    return getattr(ctx, "project_member_repo", None) if ctx else None


async def _get_linear_client(request: Request) -> Any:  # noqa: ARG001 — kept for symmetry
    """Get a :class:`LinearGraphQLClient` authenticated with the org token.

    Per-user Linear OAuth was retired in favour of the org-wide
    ``LINEAR_API_KEY`` (see migration ``046_drop_linear_oauth_surfaces``).
    """
    from neura.config import get_settings
    from neura.linear.client import LinearGraphQLClient

    api_key = (get_settings().LINEAR_API_KEY or "").strip()
    if not api_key:
        raise HTTPException(503, "Linear is not configured (LINEAR_API_KEY missing)")

    # Linear personal API keys go in the Authorization header *raw* (no "Bearer"
    # prefix); only OAuth access tokens use Bearer. Passing the bearer scheme here
    # makes Linear reject the request with INPUT_ERROR (regressed in #225 when
    # per-user OAuth was dropped in favour of LINEAR_API_KEY).
    return LinearGraphQLClient(api_key, authorization_scheme="raw")


def _extract_team_ids(project: dict[str, Any]) -> list[str]:
    teams = (project.get("teams") or {}).get("nodes") or []
    return [team.get("id", "") for team in teams if team.get("id")]


async def _resolve_linear_binding(
    request: Request,
    *,
    binding_mode: Literal["attach", "create"],
    linear_team_id: str,
    linear_project_id: str,
    linear_project_name: str,
    linear_project_description: str,
) -> tuple[str, str]:
    """Resolve the desired Linear binding, creating or validating a project as needed."""
    if not linear_team_id:
        raise HTTPException(400, "linear_team_id is required when binding a Linear project")

    client = await _get_linear_client(request)
    try:
        if binding_mode == "create":
            input_data: dict[str, Any] = {
                "name": linear_project_name or linear_project_id or linear_team_id,
                "teamIds": [linear_team_id],
            }
            if linear_project_description:
                input_data["description"] = linear_project_description
            result = await client.create_project(input_data)
            project = result.get("project", {})
            if not result.get("success") or not project.get("id"):
                raise HTTPException(502, "Linear project creation failed")
            return project["id"], linear_team_id

        if not linear_project_id:
            raise HTTPException(
                400,
                "linear_project_id is required when attaching a Linear project",
            )

        project = await client.get_project(linear_project_id)
        if not project:
            raise HTTPException(404, "Linear project not found")
        team_ids = _extract_team_ids(project)
        if team_ids and linear_team_id not in team_ids:
            raise HTTPException(400, "Linear project does not belong to the selected team")
        return project.get("id", linear_project_id), linear_team_id
    finally:
        await client.close()


def _integration_row_to_response(row: dict) -> IntegrationResponse:
    """Convert a project_integrations DB row to an IntegrationResponse."""
    config = row.get("config", {})
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except (json.JSONDecodeError, TypeError):
            config = {}
    if isinstance(config, dict):
        config = dict(config)
        # Redact the Notion token on every read path. Key off BOTH the config's
        # own ``type`` and the row's ``integration_type`` column so a malformed
        # config (missing/wrong ``type``) on a notion row can never leak it.
        if config.get("type") == "notion" or row.get("integration_type") == "notion":
            config.pop("notion_token", None)
    created = row.get("created_at")
    updated = row.get("updated_at")
    label = row.get("label")
    return IntegrationResponse(
        id=row.get("id", ""),
        project_id=row.get("project_id", ""),
        integration_type=row.get("integration_type", ""),
        label=str(label) if label else None,
        config=config if isinstance(config, dict) else {},
        created_at=str(created) if created else None,
        updated_at=str(updated) if updated else None,
    )


def _encrypt_notion_token_for_storage(token: str) -> str:
    """Encrypt a Notion token for project-integration storage."""
    try:
        return encrypt_notion_token(token)
    except (CredentialDecryptionError, ValueError) as exc:
        raise HTTPException(503, "Notion token encryption is not configured") from exc


def _notion_config_without_token(
    config: dict[str, Any] | NotionIntegrationConfig,
) -> dict[str, Any]:
    """Return Notion integration config metadata without credential material."""
    payload = config.model_dump() if isinstance(config, NotionIntegrationConfig) else dict(config)
    payload.pop("notion_token", None)
    return payload


def _prepare_new_notion_integration(
    cfg: NotionIntegrationConfig,
) -> tuple[str, str]:
    """Return metadata-only config JSON plus encrypted token for a new binding."""
    if not cfg.notion_token.strip():
        raise HTTPException(422, "Invalid Notion integration config: notion_token is required")
    return json.dumps(_notion_config_without_token(cfg)), _encrypt_notion_token_for_storage(
        cfg.notion_token
    )


def _prepare_existing_notion_integration(
    *,
    merged: dict[str, Any],
    existing: dict[str, Any],
    token_update_requested: bool,
) -> tuple[dict[str, Any], str | None]:
    """Strip token from a merged Notion config and encrypt it when needed.

    Legacy rows may still carry plaintext ``config.notion_token``. Any Notion
    update that sees such a token encrypts it into the dedicated column and
    returns metadata-only config for persistence.
    """
    token = str(merged.get("notion_token") or "").strip()
    encrypted = existing.get("notion_token_encrypted")
    notion_token_encrypted = None
    if token and (token_update_requested or not encrypted):
        notion_token_encrypted = _encrypt_notion_token_for_storage(token)
    return _notion_config_without_token(merged), notion_token_encrypted


def _row_to_response(
    row: dict,
    integrations: list[dict] | None = None,
) -> ProjectResponse:
    """Convert a projects DB row + optional integration rows to a ProjectResponse.

    Integrations are the canonical source of truth. The legacy
    ``linear_project_id`` / ``linear_team_id`` mirrors are derived from the
    first Linear binding when present (falling back to the legacy column on
    the projects row for rows created before the multi-binding cutover).
    """
    created = row.get("created_at")
    updated = row.get("updated_at")
    int_responses = [_integration_row_to_response(i) for i in (integrations or [])]

    # Group by type (created_at order is preserved by the repo query).
    grouped: dict[str, list[IntegrationResponse]] = {}
    for ir in int_responses:
        grouped.setdefault(ir.integration_type, []).append(ir)

    # Legacy mirror: first linear binding wins, else the stored column.
    linear_bindings = grouped.get("linear", [])
    if linear_bindings:
        first_linear = linear_bindings[0].config
        legacy_linear_project = first_linear.get("linear_project_id", "") or ""
        legacy_linear_team = first_linear.get("linear_team_id", "") or ""
    else:
        legacy_linear_project = row.get("linear_project_id", "") or ""
        legacy_linear_team = row.get("linear_team_id", "") or ""

    return ProjectResponse(
        project_id=row.get("project_id", ""),
        project_slug=row.get("project_slug", ""),
        name=row.get("name", ""),
        description=row.get("description") or "",
        linear_project_id=legacy_linear_project,
        linear_team_id=legacy_linear_team,
        workspace_root=row.get("workspace_root") or "",
        branch_name=row.get("branch_name") or "",
        integrations=int_responses,
        integrations_by_type=grouped,
        created_at=str(created) if created else None,
        updated_at=str(updated) if updated else None,
    )


# ---------------------------------------------------------------------------
# Project CRUD endpoints
# ---------------------------------------------------------------------------


@project_router.get("/", response_model=list[ProjectResponse])
async def list_projects(request: Request) -> list[ProjectResponse]:
    """List all projects with their integrations."""
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)
    member_repo = _get_member_repo(request)
    if member_repo:
        rows = await repo.list_for_user(get_current_user_id(request))
    else:
        rows = await repo.list_all()
    if not rows:
        return []

    project_ids = [r["project_id"] for r in rows]
    all_integrations = await int_repo.get_by_project_ids(project_ids)

    # Group integrations by project_id
    int_map: dict[str, list[dict]] = {}
    for i in all_integrations:
        int_map.setdefault(i["project_id"], []).append(i)

    return [_row_to_response(r, int_map.get(r["project_id"], [])) for r in rows]


@project_router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(project_id: str, request: Request) -> ProjectResponse:
    """Get a single project by ID with its integrations."""
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)
    row = await repo.get(project_id)
    if not row:
        raise HTTPException(404, "Project not found")
    integrations = await int_repo.get_by_project(project_id)
    return _row_to_response(row, integrations)


@project_router.post("/", response_model=ProjectResponse, status_code=201)
async def create_project(
    body: ProjectCreateRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ProjectResponse:
    """Create a new project with N bindings of each integration type.

    Multi-binding (ADR 0026): ``github_repos`` / ``linear_bindings`` /
    ``notion_workspaces`` / ``slack_channels`` are lists; every entry is its
    own ``project_integrations`` row with no "primary". Legacy single-value
    fields are folded in as extra bindings via the request's ``all_*``
    helpers so older callers keep working.
    """
    repo = _get_project_repo(request)
    user_id = get_current_user_id(request)

    existing = await repo.get_by_slug(body.project_slug)
    if existing:
        raise HTTPException(409, "Project slug already exists")

    # (integration_type, config_json, label) tuples to insert atomically.
    integrations: list[ProjectIntegrationDraft] = []
    # Legacy mirror columns: keep the FIRST linear binding's ids on the
    # projects row for back-compat (no longer the source of truth).
    legacy_linear_project_id = ""
    legacy_linear_team_id = ""

    # --- Linear bindings (each may hit the Linear API to attach/create) ---
    for lb in body.all_linear_bindings():
        linear_project_name = lb.linear_project_name.strip() or body.project_slug
        # Resolve runs before the DB transaction — if Linear creates a project
        # and the insert later fails, the Linear project is orphaned (V1
        # trade-off; saga/compensation is a V2 concern).
        resolved_project_id, resolved_team_id = await _resolve_linear_binding(
            request,
            binding_mode=lb.binding_mode,
            linear_team_id=lb.linear_team_id,
            linear_project_id=lb.linear_project_id,
            linear_project_name=linear_project_name,
            linear_project_description=lb.linear_project_description,
        )
        try:
            linear_cfg = LinearIntegrationConfig(
                linear_project_id=resolved_project_id,
                linear_team_id=resolved_team_id,
            )
        except Exception as exc:
            raise HTTPException(422, f"Invalid Linear integration config: {exc}") from exc
        integrations.append(("linear", json.dumps(linear_cfg.model_dump()), lb.label or None))
        if not legacy_linear_project_id:
            legacy_linear_project_id = resolved_project_id
            legacy_linear_team_id = resolved_team_id

    # --- GitHub bindings ---
    for gb in body.all_github_bindings():
        try:
            github_cfg = GitHubIntegrationConfig(
                repo_full_name=gb.repo_full_name,
                repo_id=gb.repo_id,
                default_branch=gb.default_branch,
            )
        except Exception as exc:
            raise HTTPException(422, f"Invalid GitHub integration config: {exc}") from exc
        integrations.append(("github", json.dumps(github_cfg.model_dump()), gb.label or None))

    # --- Notion bindings ---
    for nb in body.notion_workspaces:
        try:
            notion_cfg = NotionIntegrationConfig(
                workspace_id=nb.workspace_id,
                workspace_name=nb.workspace_name,
                notion_token=nb.notion_token,
            )
        except Exception as exc:
            raise HTTPException(422, f"Invalid Notion integration config: {exc}") from exc
        notion_config, notion_token_encrypted = _prepare_new_notion_integration(notion_cfg)
        integrations.append(("notion", notion_config, nb.label or None, notion_token_encrypted))

    # --- Slack bindings ---
    for sb in body.slack_channels:
        try:
            slack_cfg = SlackIntegrationConfig(
                channel_id=sb.channel_id,
                channel_name=sb.channel_name,
            )
        except Exception as exc:
            raise HTTPException(422, f"Invalid Slack integration config: {exc}") from exc
        integrations.append(("slack", json.dumps(slack_cfg.model_dump()), sb.label or None))

    # Atomic insert: project + all requested bindings (via repository layer)
    project_id = await repo.create_with_integrations(
        project_slug=body.project_slug,
        name=body.name,
        description=body.description,
        linear_project_id=legacy_linear_project_id,
        linear_team_id=legacy_linear_team_id,
        workspace_root=body.workspace_root,
        branch_name=body.branch_name,
        integrations=integrations,
        owner_user_id=user_id,
    )

    # Re-read from DB to get timestamps
    int_repo = _get_integration_repo(request)
    row = await repo.get(project_id)
    created_integrations = await int_repo.get_by_project(project_id)

    # GitHub-only: auto-backfill PRs + comments for EACH linked repo so the
    # frontend's `/prs` tab has data the first time the user opens it. The
    # backfill helper fans out over every GitHub binding on the project.
    if any(entry[0] == "github" for entry in integrations):
        _schedule_github_backfill(request, background_tasks, project_id)

    logger.info(
        "project.created",
        slug=body.project_slug,
        project_id=project_id,
        linear_binding_count=len(body.all_linear_bindings()),
        github_binding_count=len(body.all_github_bindings()),
        notion_binding_count=len(body.notion_workspaces),
        slack_binding_count=len(body.slack_channels),
        integration_count=len(created_integrations),
    )
    return _row_to_response(row or {"project_id": project_id}, created_integrations)


@project_router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: str,
    body: ProjectUpdateRequest,
    request: Request,
) -> ProjectResponse:
    """Update a project (bind Linear project/team, etc.)."""
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)
    existing = await repo.get(project_id)
    if not existing:
        raise HTTPException(404, "Project not found")

    if body.project_slug is not None and body.project_slug != existing.get("project_slug", ""):
        slug_match = await repo.get_by_slug(body.project_slug)
        if slug_match and slug_match.get("project_id") != project_id:
            raise HTTPException(409, "Project slug already exists")

    current_linear_project_id = existing.get("linear_project_id", "")
    current_linear_team_id = existing.get("linear_team_id", "")

    if (
        current_linear_project_id
        and body.linear_project_id is not None
        and body.linear_project_id != current_linear_project_id
    ):
        raise HTTPException(400, "Linear project binding is immutable after initial bind")
    if (
        current_linear_project_id
        and body.linear_team_id is not None
        and body.linear_team_id != current_linear_team_id
    ):
        raise HTTPException(400, "Linear team binding is immutable after initial bind")

    fields: dict[str, Any] = {}
    if body.project_slug is not None:
        fields["project_slug"] = body.project_slug
    if body.name is not None:
        fields["name"] = body.name
    if body.description is not None:
        fields["description"] = body.description
    if body.workspace_root is not None:
        fields["workspace_root"] = body.workspace_root
    if body.branch_name is not None:
        fields["branch_name"] = body.branch_name

    if body.linear_binding_mode and body.linear_binding_mode != "none":
        if current_linear_project_id:
            raise HTTPException(400, "Linear project binding is immutable after initial bind")

        linear_project_id, linear_team_id = await _resolve_linear_binding(
            request,
            binding_mode=body.linear_binding_mode,
            linear_team_id=body.linear_team_id or "",
            linear_project_id=body.linear_project_id or "",
            linear_project_name=(
                body.linear_project_name or body.project_slug or existing["project_slug"]
            ),
            linear_project_description=body.linear_project_description or "",
        )
        fields["linear_project_id"] = linear_project_id
        fields["linear_team_id"] = linear_team_id
    else:
        if body.linear_project_id is not None:
            fields["linear_project_id"] = body.linear_project_id
        if body.linear_team_id is not None:
            fields["linear_team_id"] = body.linear_team_id

    row = await repo.update(project_id, **fields)
    integrations = await int_repo.get_by_project(project_id)
    logger.info("project.updated", project_id=project_id)
    return _row_to_response(row or existing, integrations)


# ---------------------------------------------------------------------------
# Integration CRUD endpoints (nested under project)
# ---------------------------------------------------------------------------


@project_router.get(
    "/{project_id}/integrations",
    response_model=list[IntegrationResponse],
)
async def list_integrations(
    project_id: str,
    request: Request,
) -> list[IntegrationResponse]:
    """List all integrations for a project."""
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)

    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    rows = await int_repo.get_by_project(project_id)
    return [_integration_row_to_response(r) for r in rows]


@project_router.post(
    "/{project_id}/integrations",
    response_model=IntegrationResponse,
    status_code=201,
)
async def add_integration(
    project_id: str,
    body: AddIntegrationRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> IntegrationResponse:
    """Add a new integration binding to a project.

    The request body must include a ``type`` field (``"linear"``, ``"github"``,
    ``"notion"``, or ``"slack"``) plus the fields that type requires, and an
    optional ``label``. Multi-binding (ADR 0026): adding a second binding of
    the same type is allowed — there is no one-per-type rejection.
    """
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)

    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    # Validate the config through the discriminated union. ``label`` is a
    # binding-level field, not part of the config payload — strip it out.
    config_payload = {k: v for k, v in body.model_dump().items() if k != "label"}
    try:
        parsed = parse_integration_config(config_payload)
    except Exception as exc:
        raise HTTPException(422, f"Invalid integration config: {exc}") from exc

    integration_type = parsed.type

    notion_token_encrypted = None
    if isinstance(parsed, NotionIntegrationConfig):
        config_str, notion_token_encrypted = _prepare_new_notion_integration(parsed)
    else:
        config_str = json.dumps(parsed.model_dump())
    row = await int_repo.create(
        project_id=project_id,
        integration_type=integration_type,
        config=config_str,
        label=body.label or None,
        notion_token_encrypted=notion_token_encrypted,
    )
    logger.info(
        "project.integration_added",
        project_id=project_id,
        integration_type=integration_type,
    )

    # GitHub-only: auto-backfill PRs + comments into the cache so the
    # frontend's `/prs` tab has data the first time the user opens it.
    # No equivalent for Linear (kept manual via the explicit sync
    # endpoint) — see plan §8.
    if integration_type == "github":
        _schedule_github_backfill(request, background_tasks, project_id)

    return _integration_row_to_response(row)


def _schedule_github_backfill(
    request: Request, background_tasks: BackgroundTasks, project_id: str
) -> None:
    """Best-effort schedule of an initial GitHub backfill.

    Resolves the cache repos + a GitHub client lazily from ``app.state.ctx``;
    silently no-ops in setups (tests, preview envs) where the required
    pieces aren't wired so the integration POST still returns 201.
    """
    ctx = getattr(request.app.state, "ctx", None)
    if ctx is None:
        return
    pr_repo = getattr(ctx, "github_pr_repo", None)
    comment_repo = getattr(ctx, "github_pr_comment_repo", None)
    int_repo = getattr(ctx, "project_integration_repo", None)
    if not pr_repo or not comment_repo or not int_repo:
        return

    async def _run() -> None:
        # Resolve a GitHub client via the App-installation lookup the
        # rest of the system already uses (``resolve_github_client_for_repo``).
        # The token stays fresh across long-running backfills because the
        # client re-resolves the installation token on every request.
        #
        # Multi-binding: a project may link N repos. ``sync_project`` walks
        # ALL of them, but each repo's owner may sit behind a different App
        # installation — so we resolve + sync per repo here rather than once.
        from neura.github.app_auth import resolve_github_client_for_repo
        from neura.github.sync import GitHubRepoSync
        from neura.projects.integrations import list_github_integrations

        cfgs = await list_github_integrations(int_repo, project_id)
        if not cfgs:
            return

        for cfg in cfgs:
            owner_login = cfg.repo_full_name.split("/", 1)[0]
            client = await resolve_github_client_for_repo(owner_login)
            if client is None:
                logger.warning(
                    "github.backfill_no_client",
                    project_id=project_id,
                    owner=owner_login,
                )
                continue

            sync = GitHubRepoSync(
                client=client,
                pr_repo=pr_repo,
                comment_repo=comment_repo,
                project_integration_repo=int_repo,
            )
            try:
                stats = await sync.sync_repo(project_id, cfg.repo_full_name)
            finally:
                await client.close()
            logger.info(
                "github.backfill_complete",
                project_id=project_id,
                repo=cfg.repo_full_name,
                prs=stats.prs,
                comments=stats.comments,
                errors=len(stats.errors),
            )

    background_tasks.add_task(_run)


@project_router.patch(
    "/{project_id}/integrations/{integration_id}",
    response_model=IntegrationResponse,
)
async def update_integration(
    project_id: str,
    integration_id: str,
    body: dict[str, Any],
    request: Request,
) -> IntegrationResponse:
    """Update an existing integration's config.

    Merges the provided fields into the existing config using the
    type-specific merge logic (immutability rules are enforced).
    """
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)

    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    existing = await int_repo.get_by_id(integration_id)
    if not existing or existing.get("project_id") != project_id:
        raise HTTPException(404, "Integration not found")

    # Parse existing config
    existing_config = existing.get("config", {})
    if isinstance(existing_config, str):
        try:
            existing_config = json.loads(existing_config)
        except (json.JSONDecodeError, TypeError):
            existing_config = {}

    # Merge and validate. ``label`` is a binding-level field (handled
    # separately below), not part of the typed config — strip it out.
    config_updates = {k: v for k, v in body.items() if k != "label"}
    try:
        merged = merge_integration_config(existing_config, config_updates)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, f"Invalid integration config: {exc}") from exc
    notion_token_encrypted = None
    if existing.get("integration_type") == "notion" or merged.get("type") == "notion":
        merged, notion_token_encrypted = _prepare_existing_notion_integration(
            merged=merged,
            existing=existing,
            token_update_requested="notion_token" in config_updates,
        )

    # ``label`` is a binding-level field; accept it on PATCH out-of-band
    # from the config merge so it can be renamed without re-sending config.
    label_update = body.get("label") if isinstance(body, dict) else None
    config_str = json.dumps(merged)
    row = await int_repo.update(
        integration_id,
        config=config_str,
        label=str(label_update) if label_update is not None else None,
        notion_token_encrypted=notion_token_encrypted,
    )
    if not row:
        raise HTTPException(500, "Failed to update integration")

    logger.info(
        "project.integration_updated",
        project_id=project_id,
        integration_id=integration_id,
    )
    return _integration_row_to_response(row)


@project_router.delete(
    "/{project_id}/integrations/{integration_id}",
    status_code=204,
)
async def delete_integration(
    project_id: str,
    integration_id: str,
    request: Request,
) -> None:
    """Delete a single integration binding from a project.

    Multi-binding (ADR 0026): any binding may be removed, including the last
    one of its type — there is no "cannot delete the last" guard. A project
    may now legitimately have zero bindings of a given type.
    """
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    repo = _get_project_repo(request)
    int_repo = _get_integration_repo(request)

    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    existing = await int_repo.get_by_id(integration_id)
    if not existing or existing.get("project_id") != project_id:
        raise HTTPException(404, "Integration not found")

    integration_type = existing.get("integration_type", "")

    await int_repo.delete(integration_id)
    logger.info(
        "project.integration_deleted",
        project_id=project_id,
        integration_id=integration_id,
        integration_type=integration_type,
    )


# ---------------------------------------------------------------------------
# Project-scoped query endpoints
# ---------------------------------------------------------------------------


@project_router.get("/{project_id}/sessions")
async def list_project_sessions(
    project_id: str,
    request: Request,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    status: str = Query(default=""),
    view: Literal["summary"] | None = Query(default=None),
) -> dict[str, Any]:
    """List agent sessions scoped to a project with pagination."""
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    repo = _get_project_repo(request)
    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    ctx = getattr(request.app.state, "ctx", None)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if not db_pool:
        raise HTTPException(503, "Database not available")

    if cursor is not None and page != 1:
        raise HTTPException(400, "Use either cursor or page, not both")
    if cursor is not None:
        try:
            offset = int(cursor)
        except ValueError as exc:
            raise HTTPException(400, "Invalid cursor") from exc
        if offset < 0:
            raise HTTPException(400, "Invalid cursor")
        response_page = offset // per_page + 1
    else:
        offset = (page - 1) * per_page
        response_page = page

    # Build query with optional status filter
    where_clauses = ["project_id = %s"]
    params: list[Any] = [project_id]
    if status:
        where_clauses.append("status = %s")
        params.append(status)

    where_sql = " AND ".join(where_clauses)

    count_rows = await db_pool.execute(
        f"SELECT COUNT(*) AS total FROM agent_sessions WHERE {where_sql}",
        tuple(params),
    )
    total = count_rows[0]["total"] if count_rows else 0

    select_sql = "*"
    if view == "summary":
        select_sql = (
            "id AS session_id, "
            "tool, "
            "agent_name AS name, "
            "status, "
            "branch_name AS branch, "
            "CAST(EXTRACT(EPOCH FROM created_at) AS BIGINT) AS created_at"
        )

    rows = await db_pool.execute(
        f"SELECT {select_sql} FROM agent_sessions WHERE {where_sql} "
        f"ORDER BY created_at DESC LIMIT %s OFFSET %s",
        (*params, per_page, offset),
    )

    return {
        "items": rows,
        "total": total,
        "page": response_page,
        "per_page": per_page,
        "cursor": cursor,
        "next_cursor": str(offset + per_page) if offset + len(rows) < total else None,
    }


@project_router.get("/{project_id}/tasks", response_model=TaskListResponse)
async def list_project_tasks(
    project_id: str,
    request: Request,
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    status: str = Query(default=""),
    include_canceled: bool = Query(default=False),
    view: Literal["summary"] | None = Query(default=None),
) -> TaskListResponse | JSONResponse:
    """List tasks scoped to a project with pagination.

    ``include_canceled`` defaults to ``False`` so tasks whose Linear
    workflow state mirrored back as ``canceled`` are hidden from the
    default kanban view. The flag is wired through to
    :meth:`TaskRepository.list_by_project` which always returns rows
    where ``linear_workflow_state_type`` is ``NULL`` (purely local
    tasks) regardless of the toggle.
    """
    await require_project_role_for_request(request, project_id, "viewer", not_found_on_denied=True)
    repo = _get_project_repo(request)
    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    if cursor is not None and page != 1:
        raise HTTPException(400, "Use either cursor or page, not both")
    if cursor is not None:
        try:
            offset = int(cursor)
        except ValueError as exc:
            raise HTTPException(400, "Invalid cursor") from exc
        if offset < 0:
            raise HTTPException(400, "Invalid cursor")
        response_page = offset // per_page + 1
    else:
        offset = (page - 1) * per_page
        response_page = page

    task_repo = _get_task_repo(request)
    if view == "summary" and hasattr(task_repo, "list_summaries_by_project"):
        rows, total = await task_repo.list_summaries_by_project(
            project_id,
            status=status or None,
            include_canceled=include_canceled,
            page=response_page,
            per_page=per_page,
            offset=offset if cursor is not None else None,
        )
        return JSONResponse(
            content=jsonable_encoder(
                {
                    "items": rows,
                    "total": total,
                    "page": response_page,
                    "per_page": per_page,
                    "cursor": cursor,
                    "next_cursor": str(offset + per_page) if offset + len(rows) < total else None,
                }
            )
        )

    rows, total = await task_repo.list_by_project(
        project_id,
        status=status or None,
        include_canceled=include_canceled,
        page=response_page,
        per_page=per_page,
        offset=offset if cursor is not None else None,
    )
    return TaskListResponse(
        items=[TaskResponse.model_validate(r) for r in rows],
        total=total,
        page=response_page,
        per_page=per_page,
        cursor=cursor,
        next_cursor=str(offset + per_page) if offset + len(rows) < total else None,
    )


@project_router.post(
    "/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=201,
)
async def create_project_task(
    project_id: str,
    body: TaskCreateRequest,
    request: Request,
) -> TaskResponse:
    """Create a new task under a project.

    The ``project_id`` is always taken from the URL path — a ``project_id``
    field on the body is ignored by the schema (``TaskCreateRequest`` does
    not declare one) so a malicious caller cannot point the new row at a
    project they do not own.

    TODO(PR 4): if the project has a ``LinearIntegrationConfig``, mark
    ``sync_status='syncing'`` and enqueue an arq job to push the task to
    Linear. For PR 2 we just persist locally with the default
    ``sync_status='local'``.
    """
    await require_project_role_for_request(request, project_id, "editor", not_found_on_denied=True)
    repo = _get_project_repo(request)
    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    task_repo = _get_task_repo(request)
    task_id = uuid.uuid4().hex
    await task_repo.create(
        task_id,
        source="api",
        project_id=project_id,
        title=body.title,
        description=body.description,
        status=body.status,
        assignee=body.assignee,
        assignee_email=body.assignee_email,
        priority=body.priority,
        labels_json=json.dumps(body.labels),
    )
    row = await task_repo.get(task_id)
    if not row:
        # Shouldn't happen — we just inserted it — but degrade safely
        # rather than 500 with a confusing traceback if the read fails.
        raise HTTPException(500, "Failed to load task after create")
    logger.info(
        "project.task_created",
        project_id=project_id,
        task_id=task_id,
        title=body.title,
    )
    return TaskResponse.model_validate(row)


@project_router.patch(
    "/{project_id}/tasks/{task_id}",
    response_model=TaskResponse,
)
async def update_project_task(
    project_id: str,
    task_id: str,
    body: TaskUpdateRequest,
    request: Request,
) -> TaskResponse:
    """Patch a task. All body fields are optional.

    The cross-project guard returns 404 (not 403) if the task belongs to
    a different project — this matches the role-denied behaviour
    (``not_found_on_denied=True``) so a caller cannot probe whether a
    task id exists in a project they cannot see.
    """
    await require_project_role_for_request(request, project_id, "editor", not_found_on_denied=True)
    repo = _get_project_repo(request)
    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    task_repo = _get_task_repo(request)
    existing = await task_repo.get(task_id)
    if not existing or existing.get("project_id") != project_id:
        raise HTTPException(404, "Task not found")

    clean: dict[str, Any] = body.model_dump(exclude_unset=True)
    # ``labels`` is exposed as a list[str] on the model; the column is a
    # JSON-encoded string. Translate at the boundary so the repo's
    # whitelist (which only knows about ``labels_json``) is satisfied.
    if "labels" in clean:
        labels = clean.pop("labels")
        clean["labels_json"] = json.dumps(labels if labels is not None else [])

    updated = await task_repo.update(task_id, **clean)
    if not updated:
        # Race: the row vanished between the get() and the update().
        # Treat as not-found rather than 500.
        raise HTTPException(404, "Task not found")
    logger.info(
        "project.task_updated",
        project_id=project_id,
        task_id=task_id,
        fields=sorted(clean.keys()),
    )
    return TaskResponse.model_validate(updated)


@project_router.delete(
    "/{project_id}/tasks/{task_id}",
    status_code=204,
)
async def delete_project_task(
    project_id: str,
    task_id: str,
    request: Request,
) -> Response:
    """Delete a task.

    Owner-only: editors can create/update but only owners can destroy.

    TODO(PR 5): if the task has a ``linear_issue_id``, enqueue an
    ``archive_linear_issue`` arq job before deleting the row.
    """
    await require_project_role_for_request(request, project_id, "owner", not_found_on_denied=True)
    repo = _get_project_repo(request)
    project = await repo.get(project_id)
    if not project:
        raise HTTPException(404, "Project not found")

    task_repo = _get_task_repo(request)
    existing = await task_repo.get(task_id)
    if not existing or existing.get("project_id") != project_id:
        raise HTTPException(404, "Task not found")

    await task_repo.delete(task_id)
    logger.info(
        "project.task_deleted",
        project_id=project_id,
        task_id=task_id,
    )
    return Response(status_code=204)
