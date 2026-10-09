from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from neura.deployment_plane.canary import CanaryDefinition, EnvName
from neura.deployment_plane.models import (
    Digest,
    Identifier,
    PlaneModel,
    RepositoryName,
    ServiceBinding,
)


class ExecutionGrant(PlaneModel):
    project_id: str = Field(min_length=1, max_length=36)
    actor_user_id: str = Field(min_length=1, max_length=36)


class CanaryExecutionGrant(ExecutionGrant):
    kind: Literal["canary"] = "canary"
    action: Literal["canary"] = "canary"
    registration_id: UUID
    definition_digest: Digest
    definition: CanaryDefinition

    @model_validator(mode="after")
    def exact_definition(self) -> CanaryExecutionGrant:
        if self.definition_digest != self.definition.digest():
            raise ValueError("Grant must bind the exact canary definition")
        return self


class GitHubExecutionGrant(ExecutionGrant):
    kind: Literal["github"] = "github"
    action: Literal["providers"] = "providers"
    integration_id: Identifier
    config_digest: Digest
    repository: RepositoryName
    account_login: Identifier
    installation_id: int = Field(gt=0)

    @model_validator(mode="after")
    def exact_account(self) -> GitHubExecutionGrant:
        if self.repository.split("/")[0] != self.account_login.lower():
            raise ValueError("Grant account must own the exact repository")
        return self


class RailwayExecutionGrant(ExecutionGrant):
    kind: Literal["railway"] = "railway"
    action: Literal["providers"] = "providers"
    integration_id: Identifier
    config_digest: Digest
    binding: ServiceBinding
    credential_env: EnvName
    token_kind: Literal["account", "workspace", "project"]

    @model_validator(mode="after")
    def exact_partition(self) -> RailwayExecutionGrant:
        if not all(
            (
                self.binding.railway_project_id,
                self.binding.railway_environment_id,
                self.binding.railway_service_id,
            )
        ):
            raise ValueError("Grant needs an exact Railway partition")
        return self


class PolicyExecutionGrant(ExecutionGrant):
    kind: Literal["policy"] = "policy"
    action: Literal["policy"] = "policy"
    registration_id: UUID


ProcessExecutionGrant = Annotated[
    CanaryExecutionGrant | GitHubExecutionGrant | RailwayExecutionGrant | PolicyExecutionGrant,
    Field(discriminator="kind"),
]


class DeploymentPlaneSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DEPLOYMENT_PLANE_", extra="ignore")
    COLLECTION_ENABLED: bool = False
    CANARY_ENABLED: bool = False
    EXECUTION_GRANTS: tuple[ProcessExecutionGrant, ...] = Field(default=(), max_length=200)
