"""Typed dataclass mirrors of deployment-plane SQL rows (not ORM mappings)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from neura.deployment_plane.models import (
    DeploymentPlaneConfig,
    Environment,
    ObservationKind,
    ObservationPayload,
    ReleaseManifest,
    TrustLevel,
)

if TYPE_CHECKING:
    from neura.deployment_plane.policy import PolicyAssessment
    from neura.deployment_plane.provenance import RegistrationInput


@dataclass(frozen=True)
class DeploymentRegistration:
    seq: int
    id: UUID
    project_id: str
    kind: str
    registration_key: str
    version: str
    registration: RegistrationInput
    digest: str
    created_by: str
    ingested_at: datetime


@dataclass(frozen=True)
class DeploymentAssessment:
    seq: int
    id: UUID
    project_id: str
    release_id: UUID
    registration_id: UUID
    assessment: PolicyAssessment
    digest: str
    created_by: str
    ingested_at: datetime


@dataclass(frozen=True)
class DeploymentRelease:
    seq: int
    id: UUID
    project_id: str
    name: str
    manifest_hash: str
    manifest: ReleaseManifest
    created_by: str
    created_at: datetime


@dataclass(frozen=True)
class DeploymentTarget:
    project_id: str
    release_id: UUID
    repository: str
    commit_sha: str
    environment: Environment
    service: str


@dataclass(frozen=True)
class DeploymentObservation:
    seq: int
    id: UUID
    project_id: str
    release_id: UUID | None
    repository: str | None
    commit_sha: str | None
    environment: Environment | None
    service: str | None
    kind: ObservationKind
    source_id: str
    source_event_id: str
    producer_id: str
    trust: TrustLevel
    actor_user_id: str
    observed_at: datetime
    ingested_at: datetime
    expires_at: datetime
    payload: ObservationPayload
    idempotency_key: str
    content_hash: str


@dataclass(frozen=True)
class DeploymentConfig:
    seq: int
    id: UUID
    project_id: str
    config: DeploymentPlaneConfig
    created_by: str
    ingested_at: datetime
