"""Opt-in bounded evidence collection through the existing automation runner/tick."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from typing import ClassVar, Literal
from uuid import UUID

from pydantic import Field

from neura.automations.base import AutomationKind, BriefBlock, ToolGrants
from neura.automations.registry import register
from neura.automations.types import Brief, RunContext
from neura.db.repositories.automation_run_repo import AutomationRunRepository
from neura.db.repositories.github_app_installations_repo import GitHubAppInstallationsRepo
from neura.db.repositories.project_integration_repo import ProjectIntegrationRepository
from neura.deployment_plane.canary import CanaryDefinition, collect_canary
from neura.deployment_plane.models import EvidenceTarget, PlaneModel
from neura.deployment_plane.provenance import DeploymentProvenanceRepository, EvaluationInput
from neura.deployment_plane.providers import (
    GitHubEvidenceClient,
    PollContext,
    RailwayEvidenceClient,
    reconcile_release_target,
)
from neura.deployment_plane.settings import DeploymentPlaneSettings
from neura.github.app_auth import get_installation_token


class DeploymentEvidenceInputs(PlaneModel):
    project_id: str = Field(min_length=1, max_length=36)
    release_id: UUID
    action: Literal["providers", "canary", "policy"]
    target: EvidenceTarget | None = None
    registration_id: UUID | None = None
    operator_enabled: bool = False


class DeploymentEvidenceBlock(BriefBlock):
    type: Literal["deployment_evidence.result"] = "deployment_evidence.result"
    posture: Literal["advisory"] = "advisory"
    availability: Literal["disabled", "unavailable", "collected"]


def _config(row: dict) -> dict:
    value = row.get("config", {})
    return json.loads(value) if isinstance(value, str) else value


async def provider_clients(db, project_id: str, target: EvidenceTarget):
    """Only project-bound injected credentials; never a global-token fallback."""
    integrations = ProjectIntegrationRepository(db)
    github = railway = None
    rows = await integrations.list_by_type(project_id, "github")
    matches = [
        row
        for row in rows
        if row.get("project_id") == project_id
        and _config(row).get("repo_full_name", "").lower() == target.repository
    ]
    if len(matches) == 1:
        installations = GitHubAppInstallationsRepo(db)
        installation = await installations.find_by_account_login(target.repository.split("/")[0])
        if installation:
            # Minting installation credentials reuses the existing App auth boundary,
            # not an arbitrary global personal token.
            token = await get_installation_token(int(installation["installation_id"]))
            github = GitHubEvidenceClient(token=token)
    rows = await integrations.list_by_type(project_id, "railway")
    matches = [
        row
        for row in rows
        if row.get("project_id") == project_id
        and _config(row).get("service") == target.service
        and _config(row).get("environment") == target.environment
        and _config(row).get("repository") == target.repository
    ]
    if len(matches) == 1:
        config = _config(matches[0])
        env_name = config.get("credential_env", "")
        # Injected by Infisical. The DB holds only an operator-owned reference.
        if isinstance(env_name, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", env_name):
            token = os.environ.get(env_name, "")
            kind = config.get("token_kind")
            if token and kind in ("account", "workspace", "project"):
                railway = RailwayEvidenceClient(token=token, token_kind=kind)
    return integrations, github, railway


@register
class DeploymentEvidence(AutomationKind):
    name: ClassVar[str] = "deployment_evidence"
    version: ClassVar[int] = 1
    inputs_schema: ClassVar = DeploymentEvidenceInputs
    block_types: ClassVar = [DeploymentEvidenceBlock]
    default_tool_grants: ClassVar = ToolGrants(dollar_cap=0)

    async def run(self, ctx: RunContext) -> Brief:
        inputs = DeploymentEvidenceInputs.model_validate(ctx.inputs.model_dump())
        settings = DeploymentPlaneSettings()
        if not (settings.COLLECTION_ENABLED and inputs.operator_enabled):
            return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
        if not ctx.db_pool or not ctx.owner_user_id:
            return Brief(blocks=[DeploymentEvidenceBlock(availability="unavailable")])
        repo = DeploymentProvenanceRepository(ctx.db_pool)
        actor = ctx.owner_user_id
        await repo.authorize(inputs.project_id, actor, write=True)
        config = (await repo.get_config(inputs.project_id, actor)).config
        if not config.collection_enabled:
            return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
        release = await repo.get_release(inputs.project_id, actor, inputs.release_id)
        run = await AutomationRunRepository(ctx.db_pool).get(ctx.automation_run_id)
        if run is None:
            return Brief(blocks=[DeploymentEvidenceBlock(availability="unavailable")])
        started = run["created_at"]
        availability = "collected"
        if inputs.action == "canary":
            if not (settings.CANARY_ENABLED and config.canary.schedule_enabled):
                return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
            if inputs.registration_id is None:
                raise ValueError("Immutable canary registration required")
            registration = await repo.get_registration(
                inputs.project_id, actor, inputs.registration_id
            )
            definition = registration.registration.definition
            if not isinstance(definition, CanaryDefinition):
                raise ValueError("Canary definition required")
            cadence = config.canary.cadence_seconds
            if cadence is None:
                raise ValueError("Approved cadence required")
            lock = (
                f"deployment-canary:{inputs.project_id}:"
                f"{definition.target.environment}:{definition.target.service}"
            )
            async with ctx.db_pool.pool.acquire() as conn:
                acquired = await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtextextended($1,0))", lock
                )
                if not acquired:
                    return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
                try:
                    last = await conn.fetchval(
                        "SELECT max(ingested_at) FROM deployment_plane_observations "
                        "WHERE project_id=$1 AND kind='canary' "
                        "AND payload->>'definition_digest'=$2",
                        inputs.project_id,
                        definition.digest(),
                    )
                    if last and (datetime.now(UTC) - last).total_seconds() < cadence:
                        return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
                    result = await collect_canary(
                        repo,
                        inputs.project_id,
                        actor,
                        release.id,
                        definition,
                        run_id=UUID(ctx.automation_run_id),
                        process_enabled=True,
                    )
                finally:
                    await conn.fetchval("SELECT pg_advisory_unlock(hashtextextended($1,0))", lock)
            availability = (
                "collected" if result.availability == "available" else result.availability
            )
        elif inputs.action == "policy":
            if inputs.registration_id is None:
                raise ValueError("Immutable policy registration required")
            await repo.assess_release(
                inputs.project_id,
                actor,
                release.id,
                EvaluationInput(
                    registration_id=inputs.registration_id, evaluated_at=started, known_at=started
                ),
            )
        else:
            if inputs.target not in release.manifest.services:
                raise ValueError("Exact release target required")
            github = railway = None
            try:
                integrations, github, railway = await provider_clients(
                    ctx.db_pool, inputs.project_id, inputs.target
                )
                await reconcile_release_target(
                    repo,
                    integrations,
                    PollContext(
                        project_id=inputs.project_id,
                        actor_user_id=actor,
                        release_id=release.id,
                        target=inputs.target,
                        run_id=ctx.automation_run_id,
                        started_at=started,
                    ),
                    collection_enabled=True,
                    github=github,
                    railway=railway,
                )
            finally:
                if github:
                    await github.aclose()
                if railway:
                    await railway.aclose()
        return Brief(blocks=[DeploymentEvidenceBlock(availability=availability)])
