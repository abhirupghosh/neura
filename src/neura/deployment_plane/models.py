"""Versioned, allowlisted inputs shared by collectors, policy and the dashboard."""

from __future__ import annotations

import hashlib
import ipaddress
import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]
RepositoryName = Annotated[str, Field(max_length=201, pattern=r"^[a-z0-9_.-]+/[a-z0-9_.-]+$")]
CommitSHA = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Environment = Literal["preview", "preprod", "production"]
Verdict = Literal["pass", "fail", "unknown", "insufficient", "conflicting"]
ObservationKind = Literal[
    "provider_sync",
    "deployment",
    "ci",
    "runtime_version",
    "canary",
    "feature",
    "dependency",
    "approval",
    "shadow",
]
TrustLevel = Literal["operator_reported", "provider_authenticated", "runtime_probe", "derived"]


def _safe_url(value: str) -> str:
    parts = urlsplit(value)
    host = parts.hostname or ""
    if (
        parts.scheme != "https"
        or not host
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.port not in (None, 443)
        or host == "localhost"
        or "." not in host
        or host.endswith((".local", ".internal"))
    ):
        raise ValueError("URL must be public HTTPS without credentials, query or fragment")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return value
    raise ValueError("IP-literal URLs are not allowed")


SafeURL = Annotated[str, Field(max_length=2048), AfterValidator(_safe_url)]


class PlaneModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RepositoryCommit(PlaneModel):
    repository: RepositoryName
    commit_sha: CommitSHA


class EvidenceTarget(RepositoryCommit):
    service: Identifier
    environment: Environment


class ReleaseManifest(PlaneModel):
    schema_version: Literal[1] = 1
    repositories: tuple[RepositoryCommit, ...] = Field(min_length=1, max_length=50)
    services: tuple[EvidenceTarget, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def consistent_commits(self) -> ReleaseManifest:
        commits = {item.repository: item.commit_sha for item in self.repositories}
        if len(commits) != len(self.repositories):
            raise ValueError("Duplicate repository in manifest")
        targets = {(item.service, item.environment) for item in self.services}
        if len(targets) != len(self.services):
            raise ValueError("Duplicate service/environment in manifest")
        if any(commits.get(item.repository) != item.commit_sha for item in self.services):
            raise ValueError("Every service commit must match a manifest repository commit")
        return self

    def canonical_json(self) -> str:
        value = self.model_dump(mode="json")
        value["repositories"].sort(key=lambda item: item["repository"])
        value["services"].sort(key=lambda item: (item["service"], item["environment"]))
        return canonical_json(value)

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode()).hexdigest()


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class ReleaseInput(PlaneModel):
    name: Identifier
    manifest: ReleaseManifest


class ProviderSyncPayload(PlaneModel):
    kind: Literal["provider_sync"] = "provider_sync"
    provider: Literal["github", "railway"]
    outcome: Literal["complete", "partial", "unavailable", "unauthorized", "rate_limited"]
    records_seen: int = Field(default=0, ge=0, le=10000)
    error_code: Identifier | None = None


class DeploymentPayload(PlaneModel):
    kind: Literal["deployment"] = "deployment"
    provider: Literal["railway"] = "railway"
    deployment_id: Identifier
    provider_project_id: UUID | None = None
    provider_environment_id: UUID | None = None
    provider_service_id: UUID | None = None
    status: Literal["queued", "building", "deploying", "success", "failed", "removed", "unknown"]
    reported_commit_sha: CommitSHA | None = None
    reported_repository: RepositoryName | None = None
    reported_ref: Identifier | None = None
    provider_created_at: AwareDatetime | None = None
    provider_updated_at: AwareDatetime | None = None
    provider_status_updated_at: AwareDatetime | None = None
    url: SafeURL | None = None


class CIPayload(PlaneModel):
    kind: Literal["ci"] = "ci"
    provider: Literal["github"] = "github"
    run_id: Identifier
    attempt: int = Field(default=1, ge=1, le=1000)
    workflow: Identifier
    status: Literal["queued", "in_progress", "completed", "unknown"]
    conclusion: Literal[
        "success",
        "failure",
        "cancelled",
        "skipped",
        "neutral",
        "timed_out",
        "action_required",
        "stale",
        "unknown",
    ] = "unknown"
    reported_commit_sha: CommitSHA | None = None
    url: SafeURL | None = None

    @model_validator(mode="after")
    def completed_conclusion(self) -> CIPayload:
        if self.conclusion != "unknown" and self.status != "completed":
            raise ValueError("Only a completed CI run can have a conclusion")
        return self


class RuntimeVersionPayload(PlaneModel):
    kind: Literal["runtime_version"] = "runtime_version"
    endpoint: SafeURL
    readiness: Literal["ready", "not_ready", "unknown"] = "unknown"
    observed_commit_sha: CommitSHA | None = None
    http_status: int | None = Field(default=None, ge=100, le=599)
    duration_ms: int | None = Field(default=None, ge=0, le=120000)


def runtime_http_failed(payload: RuntimeVersionPayload) -> bool:
    return payload.http_status is not None and not 200 <= payload.http_status < 300


class CanaryStep(PlaneModel):
    step: Literal["sign_in", "feed_tickets", "fixture_ticket"]
    verdict: Verdict
    duration_ms: int | None = Field(default=None, ge=0, le=120000)
    error_code: Identifier | None = None


class CanaryRuntimeVersion(PlaneModel):
    repository: RepositoryName
    service: Identifier
    observed_commit_sha: CommitSHA
    request_correlation: Identifier


class CanaryPayload(PlaneModel):
    kind: Literal["canary"] = "canary"
    journey: Literal["sign_in_feed_fixture_read"] = "sign_in_feed_fixture_read"
    run_id: Identifier
    definition_version: Identifier | None = None
    definition_digest: Digest | None = None
    runtime_versions: tuple[CanaryRuntimeVersion, ...] = Field(default=(), max_length=100)
    verdict: Verdict
    steps: tuple[CanaryStep, ...] = Field(max_length=3)
    fixture_reference: Identifier
    identity_reference: Identifier
    read_only: Literal[True] = True

    @model_validator(mode="after")
    def unique_steps(self) -> CanaryPayload:
        if (self.definition_version is None) != (self.definition_digest is None):
            raise ValueError("Definition version and digest must appear together")
        if len({item.service for item in self.runtime_versions}) != len(self.runtime_versions):
            raise ValueError("Duplicate runtime service")
        if any(item.request_correlation != self.run_id for item in self.runtime_versions):
            raise ValueError("Runtime proof must come from the same authenticated run")
        if len({step.step for step in self.steps}) != len(self.steps):
            raise ValueError("Duplicate canary step")
        if self.verdict == "pass" and (
            len(self.steps) != 3 or any(step.verdict != "pass" for step in self.steps)
        ):
            raise ValueError("Passing canary requires all three passing steps")
        return self


class FeaturePayload(PlaneModel):
    kind: Literal["feature"] = "feature"
    feature_key: Identifier
    enabled: bool | None = None
    expected_enabled: bool | None = None


class DependencyPayload(PlaneModel):
    kind: Literal["dependency"] = "dependency"
    dependency_id: Identifier
    availability: Literal["available", "unavailable", "unknown"] = "unknown"
    observed_version: Identifier | None = None
    version_source: Literal["runtime", "provider_reported", "unknown"] = "unknown"
    endpoint: SafeURL | None = None

    @model_validator(mode="after")
    def version_provenance(self) -> DependencyPayload:
        if self.observed_version is not None and self.version_source == "unknown":
            raise ValueError("A version needs explicit observed provenance")
        return self


class ApprovalPayload(PlaneModel):
    kind: Literal["approval"] = "approval"
    gate_id: Identifier
    configured: bool | None = None
    effective: bool | None = None
    used: bool | None = None
    run_id: Identifier | None = None
    tenant_id: UUID | None = None
    runtime_cohort: Identifier | None = None
    observed_commit_sha: CommitSHA | None = None
    tenant_name: str | None = Field(default=None, min_length=1, max_length=128)
    runtime_cohort_name: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def single_phase(self) -> ApprovalPayload:
        phases = (self.configured, self.effective, self.used)
        if sum(value is not None for value in phases) != 1:
            raise ValueError("Exactly one approval phase per receipt")
        if (self.tenant_id is None) != (self.runtime_cohort is None):
            raise ValueError("Tenant and cohort must appear together")
        if (
            self.tenant_id is not None
            and (self.effective is not None or self.used is not None)
            and self.observed_commit_sha is None
        ):
            raise ValueError("Scoped effective/used facts need observed runtime SHA")
        if (self.used is None) != (self.run_id is None):
            raise ValueError("Only usage facts bind an actual run")
        return self


class RuleResult(PlaneModel):
    rule_id: Identifier
    verdict: Verdict
    reason_code: Identifier
    evidence_ids: tuple[UUID, ...] = Field(default=(), max_length=100)


class ShadowPayload(PlaneModel):
    kind: Literal["shadow"] = "shadow"
    policy_id: Identifier
    policy_version: Identifier | None = None
    policy_digest: Digest | None = None
    policy_registration_id: UUID | None = None
    assessment_id: UUID | None = None
    input_digest: Digest | None = None
    evaluated_at: AwareDatetime | None = None
    known_at: AwareDatetime | None = None
    verdict: Verdict
    rules: tuple[RuleResult, ...] = Field(max_length=100)
    shadow_only: Literal[True] = True

    @model_validator(mode="after")
    def supported_pass(self) -> ShadowPayload:
        provenance = (
            self.policy_version,
            self.policy_digest,
            self.policy_registration_id,
            self.assessment_id,
            self.input_digest,
            self.evaluated_at,
            self.known_at,
        )
        if any(value is not None for value in provenance) and any(
            value is None for value in provenance
        ):
            raise ValueError("Policy provenance must be complete")
        if self.evaluated_at and self.known_at and self.known_at > self.evaluated_at:
            raise ValueError("Knowledge boundary cannot follow evaluation")
        if self.verdict == "pass" and (
            not self.rules or any(r.verdict != "pass" or not r.evidence_ids for r in self.rules)
        ):
            raise ValueError("A passing shadow verdict requires passing rules with evidence")
        return self


ObservationPayload = Annotated[
    ProviderSyncPayload
    | DeploymentPayload
    | CIPayload
    | RuntimeVersionPayload
    | CanaryPayload
    | FeaturePayload
    | DependencyPayload
    | ApprovalPayload
    | ShadowPayload,
    Field(discriminator="kind"),
]


class ObservationInput(PlaneModel):
    schema_version: Literal[1] = 1
    release_id: UUID | None = None
    target: EvidenceTarget | None = None
    source_id: Identifier
    source_event_id: Identifier
    observed_at: AwareDatetime
    payload: ObservationPayload

    @model_validator(mode="after")
    def bounded_and_scoped(self) -> ObservationInput:
        if (self.release_id is None) != (self.target is None):
            raise ValueError("Release and exact target must be supplied together")
        if self.observed_at > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Observation timestamp is in the future")
        if len(self.model_dump_json().encode()) > 32768:
            raise ValueError("Observation exceeds 32 KiB")
        reported = getattr(self.payload, "reported_commit_sha", None)
        if reported and self.target and reported != self.target.commit_sha:
            raise ValueError("Provider receipt commit does not match candidate target")
        reported_repository = getattr(self.payload, "reported_repository", None)
        if reported_repository and self.target and reported_repository != self.target.repository:
            raise ValueError("Provider receipt repository does not match candidate target")
        return self


class ProducerIdentity(PlaneModel):
    producer_id: Identifier
    trust: TrustLevel
    actor_user_id: str = Field(min_length=1, max_length=36)


class ServiceBinding(PlaneModel):
    service: Identifier
    environment: Environment
    repository: RepositoryName
    railway_project_id: UUID | None = None
    railway_environment_id: UUID | None = None
    railway_service_id: UUID | None = None
    readiness_url: SafeURL | None = None
    version_url: SafeURL | None = None


class DependencyRequirement(PlaneModel):
    dependency_id: Identifier
    category: Literal["database", "saas", "runtime", "infrastructure"]
    required: bool = True
    expected_version: Identifier | None = None
    endpoint: SafeURL | None = None


class CanaryConfig(PlaneModel):
    schedule_enabled: bool = False
    identity_reference: Identifier | None = None
    fixture_reference: Identifier | None = None
    cadence_seconds: int | None = Field(default=None, ge=60, le=86400)

    @model_validator(mode="after")
    def activation_configuration(self) -> CanaryConfig:
        if self.schedule_enabled and not all(
            (self.identity_reference, self.fixture_reference, self.cadence_seconds)
        ):
            raise ValueError("Scheduling needs explicit identity, fixture and cadence")
        return self


class DeploymentPlaneConfig(PlaneModel):
    schema_version: Literal[1] = 1
    collection_enabled: bool = False
    services: tuple[ServiceBinding, ...] = Field(default=(), max_length=100)
    dependencies: tuple[DependencyRequirement, ...] = Field(default=(), max_length=100)
    canary: CanaryConfig = Field(default_factory=CanaryConfig)
    observation_retention_days: int = Field(default=90, ge=30, le=3650)
    freshness_seconds: int = Field(default=900, ge=60, le=86400)
    network_timeout_seconds: int = Field(default=10, ge=1, le=30)

    @model_validator(mode="after")
    def unique_inventory(self) -> DeploymentPlaneConfig:
        if len({(s.service, s.environment) for s in self.services}) != len(self.services):
            raise ValueError("Duplicate service binding")
        if len({d.dependency_id for d in self.dependencies}) != len(self.dependencies):
            raise ValueError("Duplicate dependency requirement")
        return self


class ReleaseRecord(PlaneModel):
    id: UUID
    project_id: str
    name: Identifier
    manifest_hash: str
    manifest: ReleaseManifest
    created_by: str
    created_at: AwareDatetime


class ObservationRecord(PlaneModel):
    id: UUID
    project_id: str
    receipt: ObservationInput
    producer: ProducerIdentity
    idempotency_key: str
    content_hash: str
    ingested_at: AwareDatetime
    expires_at: AwareDatetime


class ConfigRecord(PlaneModel):
    id: UUID | None = None
    project_id: str
    config: DeploymentPlaneConfig
    created_by: str | None = None
    ingested_at: AwareDatetime | None = None


class ReleasePage(PlaneModel):
    items: tuple[ReleaseRecord, ...]
    next_before: int | None = None


class ObservationPage(PlaneModel):
    items: tuple[ObservationRecord, ...]
    next_before: int | None = None


class ReleaseDetail(PlaneModel):
    release: ReleaseRecord
    observations: ObservationPage
    posture: Literal["advisory"] = "advisory"
    readiness: Literal["unknown"] = "unknown"


class PlaneSnapshot(PlaneModel):
    schema_version: Literal[1] = 1
    config: ConfigRecord
    releases: ReleasePage
    observations: ObservationPage
    posture: Literal["advisory"] = "advisory"
    readiness: Literal["unknown"] = "unknown"
    dependency_coverage: Literal["unknown"] = "unknown"
