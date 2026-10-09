"""Opt-in bounded evidence collection through the existing automation runner/tick."""

from __future__ import annotations

import hashlib
import json
import os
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
from neura.deployment_plane.models import EvidenceTarget, PlaneModel, ServiceBinding, canonical_json
from neura.deployment_plane.provenance import DeploymentProvenanceRepository, EvaluationInput
from neura.deployment_plane.providers import (
    GitHubEvidenceClient,
    PollContext,
    ProviderBatch,
    RailwayEvidenceClient,
    railway_source_id,
    reconcile_release_target,
)
from neura.deployment_plane.settings import (
    CanaryExecutionGrant,
    DeploymentPlaneSettings,
    GitHubExecutionGrant,
    PolicyExecutionGrant,
    RailwayExecutionGrant,
)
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


def integration_config_digest(row: dict) -> str:
    return hashlib.sha256(canonical_json(_config(row)).encode()).hexdigest()


class _GrantedRailwayClient(RailwayEvidenceClient):
    def __init__(self, *, grant: RailwayExecutionGrant, token: str):
        super().__init__(token=token, token_kind=grant.token_kind)
        self._binding = grant.binding

    async def collect(self, binding: ServiceBinding, **kwargs) -> ProviderBatch:
        if binding != self._binding:
            return ProviderBatch(
                "railway",
                railway_source_id(binding),
                (),
                "unavailable",
                0,
                "execution_grant_mismatch",
            )
        return await super().collect(binding, **kwargs)


async def provider_clients(
    db,
    project_id: str,
    target: EvidenceTarget,
    *,
    actor_user_id: str | None = None,
    settings: DeploymentPlaneSettings | None = None,
    bindings: tuple[ServiceBinding, ...] = (),
):
    """Operator-owned process grants authorize credential access, not owner bindings."""
    settings = settings or DeploymentPlaneSettings()
    grants = [
        g
        for g in settings.EXECUTION_GRANTS
        if g.project_id == project_id
        and g.actor_user_id == actor_user_id
        and g.action == "providers"
    ]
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
        row = matches[0]
        approved = [
            g
            for g in grants
            if isinstance(g, GitHubExecutionGrant)
            and g.integration_id == str(row.get("id"))
            and g.config_digest == integration_config_digest(row)
            and g.repository == target.repository
        ]
        if len(approved) == 1:
            grant = approved[0]
            installation = await GitHubAppInstallationsRepo(db).get(grant.installation_id)
            if (
                installation
                and installation.get("installation_id") == grant.installation_id
                and isinstance(installation.get("account_login"), str)
                and installation["account_login"].lower() == grant.account_login.lower()
                and not installation.get("suspended_at")
            ):
                token = await get_installation_token(grant.installation_id)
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
        row = matches[0]
        config = _config(row)
        exact_bindings = [
            b
            for b in bindings
            if b.repository == target.repository
            and b.service == target.service
            and b.environment == target.environment
        ]
        approved = [
            g
            for g in grants
            if isinstance(g, RailwayExecutionGrant)
            and g.integration_id == str(row.get("id"))
            and g.config_digest == integration_config_digest(row)
            and exact_bindings == [g.binding]
            and g.credential_env == config.get("credential_env")
            and g.token_kind == config.get("token_kind")
        ]
        if len(approved) == 1:
            grant = approved[0]
            token = os.environ.get(grant.credential_env, "")
            if token:
                railway = _GrantedRailwayClient(grant=grant, token=token)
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
            approved = [
                g
                for g in settings.EXECUTION_GRANTS
                if isinstance(g, CanaryExecutionGrant)
                and g.project_id == inputs.project_id
                and g.actor_user_id == actor
                and g.registration_id == inputs.registration_id
                and g.definition_digest == definition.digest()
                and g.definition == definition
            ]
            if len(approved) != 1:
                return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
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
            approved = [
                g
                for g in settings.EXECUTION_GRANTS
                if isinstance(g, PolicyExecutionGrant)
                and g.project_id == inputs.project_id
                and g.actor_user_id == actor
                and g.registration_id == inputs.registration_id
            ]
            if len(approved) != 1:
                return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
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
                    ctx.db_pool,
                    inputs.project_id,
                    inputs.target,
                    actor_user_id=actor,
                    settings=settings,
                    bindings=config.services,
                )
                if github is None and railway is None:
                    return Brief(blocks=[DeploymentEvidenceBlock(availability="disabled")])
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
