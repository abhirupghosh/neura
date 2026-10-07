"""Advisory, project-scoped prerequisites; no network calls, gate changes or jobs.

Registrations are trusted server inputs, not claims accepted from HTTP receipts.
The integrator must retain immutable registrations with their original known time.
Approval normalization fails closed until the shared payload supports inspectable
tenant/cohort/runtime identity; legacy approval receipts never prove propagation.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from neura.db.repositories.deployment_plane_repo import DeploymentPlaneRepository
from neura.deployment_plane.models import (
    ApprovalPayload,
    CommitSHA,
    ConfigRecord,
    DependencyPayload,
    DependencyRequirement,
    EvidenceTarget,
    Identifier,
    ObservationInput,
    ObservationPayload,
    ObservationRecord,
    PlaneModel,
    ProducerIdentity,
    ReleaseRecord,
    RuntimeVersionPayload,
    SafeURL,
    canonical_json,
)

ProjectID = Annotated[str, Field(min_length=1, max_length=36)]
StrictBool = Annotated[bool, Field(strict=True)]
AssessmentVerdict = Literal["pass", "fail", "unknown"]


class RuntimeIdentity(PlaneModel):
    target: EvidenceTarget
    cohort: Identifier
    tenant_id: UUID | None = None


class RegisteredSource(PlaneModel):
    project_id: ProjectID
    source_id: Identifier
    producer_id: Identifier
    trust: Literal["operator_reported", "provider_authenticated", "runtime_probe"]
    identity: RuntimeIdentity
    registered_at: AwareDatetime


def _validate_sources(sources: tuple[RegisteredSource, ...], identity: RuntimeIdentity) -> None:
    if len({s.source_id for s in sources}) != len(sources):
        raise ValueError("Duplicate registered source")
    if len({s.project_id for s in sources}) > 1:
        raise ValueError("Sources must belong to one project")
    if any(
        s.identity.target != identity.target or s.identity.tenant_id != identity.tenant_id
        for s in sources
    ):
        raise ValueError("Source identity binding does not match requirement")


class DependencySpec(PlaneModel):
    requirement: DependencyRequirement
    kind: Literal[
        "schema_revision", "configuration_revision", "service_readiness", "saas_integration"
    ]
    identity: RuntimeIdentity
    sources: tuple[RegisteredSource, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def explicit_inventory(self) -> DependencySpec:
        _validate_sources(self.sources, self.identity)
        if (
            self.kind in {"schema_revision", "configuration_revision"}
            and self.requirement.expected_version is None
        ):
            raise ValueError("Revision checks require an explicit expected revision")
        if self.kind == "schema_revision" and self.requirement.category != "database":
            raise ValueError("Schema revision must be a database dependency")
        if self.kind == "saas_integration" and self.requirement.category != "saas":
            raise ValueError("SaaS checks require explicit SaaS inventory")
        if self.kind == "service_readiness" and (
            self.requirement.category != "runtime"
            or self.requirement.endpoint is None
            or self.requirement.expected_version is not None
        ):
            raise ValueError(
                "Service readiness needs a runtime endpoint; target SHA is its version"
            )
        return self


class ApprovalRequirement(PlaneModel):
    gate_id: Identifier
    identity: RuntimeIdentity
    sources: tuple[RegisteredSource, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def tenant_scope(self) -> ApprovalRequirement:
        if self.identity.tenant_id is None:
            raise ValueError("Approval gate requires an explicit tenant")
        _validate_sources(self.sources, self.identity)
        return self


class ReceiptScope(PlaneModel):
    project_id: ProjectID
    release_id: UUID
    identity: RuntimeIdentity
    source_id: Identifier
    source_event_id: Identifier
    observed_at: AwareDatetime


class DependencyReceipt(ReceiptScope):
    availability: Literal["available", "unavailable", "unknown"] = "unknown"
    observed_version: Identifier | None = None
    version_source: Literal["runtime", "provider_reported", "unknown"] = "unknown"
    endpoint: SafeURL | None = None

    @model_validator(mode="after")
    def explicit_version(self) -> DependencyReceipt:
        if self.observed_version is not None and self.version_source == "unknown":
            raise ValueError("Observed revision requires provenance")
        return self


class ServiceReadinessReceipt(ReceiptScope):
    endpoint: SafeURL
    readiness: Literal["ready", "not_ready", "unknown"] = "unknown"
    observed_commit_sha: CommitSHA | None = None
    http_status: int | None = Field(default=None, ge=100, le=599)
    duration_ms: int | None = Field(default=None, ge=0, le=120000)


class ApprovalConfiguredReceipt(ReceiptScope):
    phase: Literal["configured"] = "configured"
    configured: StrictBool


class ApprovalEffectiveReceipt(ReceiptScope):
    phase: Literal["effective"] = "effective"
    effective: StrictBool
    observed_commit_sha: CommitSHA


class ApprovalUsedReceipt(ReceiptScope):
    phase: Literal["used"] = "used"
    used: StrictBool
    run_id: Identifier
    observed_commit_sha: CommitSHA


ApprovalReceipt = ApprovalConfiguredReceipt | ApprovalEffectiveReceipt | ApprovalUsedReceipt


class NormalizedReceipt(PlaneModel):
    receipt: ObservationInput
    producer: ProducerIdentity


class ApprovalContractUnavailableError(ValueError):
    """Shared payload cannot yet retain approval identity without information loss."""


def approval_gate_configured(raw: str | None, tenant_id: UUID) -> bool:
    """Interpret only APPROVAL_GATE_ENABLED_ORG_IDS; never read/change the environment."""
    if not isinstance(tenant_id, UUID):
        raise ValueError("Tenant must be a UUID")
    if raw is None:
        return False
    if len(raw) > 8192:
        raise ValueError("Approval configuration exceeds bound")
    tokens = tuple(token.strip() for token in raw.split(",") if token.strip())
    if len(tokens) > 100:
        raise ValueError("Approval configuration exceeds tenant bound")
    try:
        tenants = {UUID(token) for token in tokens if token != "*"}
    except ValueError:
        raise ValueError("Approval configuration contains invalid tenant identifiers") from None
    return "*" in tokens or tenant_id in tenants


def _validate_binding(
    requirement: DependencySpec | ApprovalRequirement,
    source: RegisteredSource,
    receipt: ReceiptScope,
) -> None:
    if (
        source not in requirement.sources
        or receipt.project_id != source.project_id
        or receipt.source_id != source.source_id
        or receipt.identity != source.identity
        or receipt.observed_at < source.registered_at
    ):
        raise ValueError("Receipt source/project/runtime identity binding is invalid")


def _normalized(
    receipt: ReceiptScope,
    source: RegisteredSource,
    payload: ObservationPayload,
    actor_user_id: str,
    domain: str,
) -> NormalizedReceipt:
    event = hashlib.sha256(
        canonical_json(
            [domain, receipt.source_event_id, receipt.identity.model_dump(mode="json")]
        ).encode()
    ).hexdigest()
    return NormalizedReceipt(
        receipt=ObservationInput(
            release_id=receipt.release_id,
            target=receipt.identity.target,
            source_id=source.source_id,
            source_event_id=event,
            observed_at=receipt.observed_at,
            payload=payload,
        ),
        producer=ProducerIdentity(
            producer_id=source.producer_id, trust=source.trust, actor_user_id=actor_user_id
        ),
    )


def normalize_dependency(
    spec: DependencySpec,
    source: RegisteredSource,
    receipt: DependencyReceipt | ServiceReadinessReceipt,
    *,
    actor_user_id: str,
) -> NormalizedReceipt:
    _validate_binding(spec, source, receipt)
    if isinstance(receipt, ServiceReadinessReceipt):
        if spec.kind != "service_readiness" or receipt.endpoint != spec.requirement.endpoint:
            raise ValueError("Readiness receipt does not match registered endpoint/check")
        if source.trust != "runtime_probe":
            raise ValueError("Service readiness requires runtime-observed provenance")
        payload: ObservationPayload = RuntimeVersionPayload(
            endpoint=receipt.endpoint,
            readiness=receipt.readiness,
            observed_commit_sha=receipt.observed_commit_sha,
            http_status=receipt.http_status,
            duration_ms=receipt.duration_ms,
        )
    else:
        if spec.kind == "service_readiness":
            raise ValueError("Deployment or dependency availability is not service readiness")
        if receipt.endpoint != spec.requirement.endpoint:
            raise ValueError("Dependency endpoint binding is invalid")
        if source.trust == "operator_reported" and receipt.observed_version is not None:
            raise ValueError("Manual declarations cannot assert observed revisions")
        if receipt.version_source == "runtime" and source.trust != "runtime_probe":
            raise ValueError("Runtime revision requires runtime-observed provenance")
        if (
            receipt.version_source == "provider_reported"
            and source.trust != "provider_authenticated"
        ):
            raise ValueError("Provider revision requires authenticated provider provenance")
        payload = DependencyPayload(
            dependency_id=spec.requirement.dependency_id,
            availability=receipt.availability,
            observed_version=receipt.observed_version,
            version_source=receipt.version_source,
            endpoint=receipt.endpoint,
        )
    return _normalized(
        receipt, source, payload, actor_user_id, f"dependency:{spec.requirement.dependency_id}"
    )


def normalize_approval(
    requirement: ApprovalRequirement,
    source: RegisteredSource,
    receipt: ApprovalReceipt,
    *,
    actor_user_id: str,
) -> NormalizedReceipt:
    _validate_binding(requirement, source, receipt)
    if not isinstance(receipt, ApprovalConfiguredReceipt) and (
        source.trust != "runtime_probe"
        or receipt.observed_commit_sha != receipt.identity.target.commit_sha
    ):
        raise ValueError("Approval effectiveness/usage requires exact observed runtime identity")
    if (
        not {"tenant_id", "runtime_cohort", "observed_commit_sha"}
        <= ApprovalPayload.model_fields.keys()
    ):
        raise ApprovalContractUnavailableError(
            "ApprovalPayload needs explicit tenant/cohort/runtime SHA fields"
        )
    values = {
        "gate_id": requirement.gate_id,
        "tenant_id": receipt.identity.tenant_id,
        "runtime_cohort": receipt.identity.cohort,
        receipt.phase: getattr(receipt, receipt.phase),
        "observed_commit_sha": getattr(receipt, "observed_commit_sha", None),
        "run_id": getattr(receipt, "run_id", None),
    }
    payload = ApprovalPayload(**values)
    return _normalized(
        receipt, source, payload, actor_user_id, f"approval:{requirement.gate_id}:{receipt.phase}"
    )


class EvidenceState(PlaneModel):
    verdict: AssessmentVerdict = "unknown"
    reason_code: Identifier = "missing"
    value: bool | None = None
    evidence_ids: tuple[UUID, ...] = Field(default=(), max_length=1000)


class DependencyAssessment(PlaneModel):
    dependency_id: Identifier
    required: bool
    verdict: AssessmentVerdict
    reason_code: Identifier
    evidence_ids: tuple[UUID, ...] = Field(default=(), max_length=1000)


class DependencyView(PlaneModel):
    project_id: ProjectID
    release_id: UUID
    verdict: AssessmentVerdict
    reason_code: Identifier
    items: tuple[DependencyAssessment, ...] = Field(max_length=100)
    as_of: AwareDatetime
    known_at: AwareDatetime
    posture: Literal["advisory"] = "advisory"


class ApprovalCohortView(PlaneModel):
    identity: RuntimeIdentity
    source_id: Identifier
    configured: EvidenceState
    effective: EvidenceState
    used: EvidenceState


class ApprovalView(PlaneModel):
    project_id: ProjectID
    release_id: UUID
    gate_id: Identifier
    tenant_id: UUID
    configured: EvidenceState
    effective: EvidenceState
    used: EvidenceState
    propagation: EvidenceState
    cohorts: tuple[ApprovalCohortView, ...] = Field(max_length=100)
    policy_participation: bool | None = None
    off_semantics: Literal["bypass_approval_not_writeback"] = "bypass_approval_not_writeback"
    as_of: AwareDatetime
    known_at: AwareDatetime
    posture: Literal["advisory"] = "advisory"


def _boundaries(as_of: datetime | None, known_at: datetime | None) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    observed, known = as_of or now, known_at or now
    if observed.tzinfo is None or known.tzinfo is None:
        raise ValueError("Temporal boundaries require timezone-aware timestamps")
    return observed, known


def _scoped_records(
    project_id: str,
    release: ReleaseRecord,
    source: RegisteredSource,
    observations: Sequence[ObservationRecord],
    as_of: datetime,
    known_at: datetime,
) -> list[ObservationRecord]:
    now = datetime.now(UTC)
    if (
        release.project_id != project_id
        or source.project_id != project_id
        or release.created_at > known_at
        or source.registered_at > known_at
        or source.identity.target not in release.manifest.services
    ):
        return []
    return [
        row
        for row in observations
        if (
            row.project_id == project_id
            and row.receipt.release_id == release.id
            and row.receipt.target == source.identity.target
            and row.receipt.source_id == source.source_id
            and row.producer.producer_id == source.producer_id
            and row.producer.trust == source.trust
            and source.registered_at <= row.receipt.observed_at <= as_of
            and row.ingested_at <= known_at
            and row.expires_at > now
        )
    ]


def _latest(
    rows: Sequence[ObservationRecord],
    source: RegisteredSource,
    as_of: datetime,
    freshness_seconds: int,
    signature: Callable[[ObservationRecord], object],
) -> tuple[list[ObservationRecord], str | None]:
    if not rows:
        return [], "missing"
    latest_time = max(row.receipt.observed_at for row in rows)
    latest = [row for row in rows if row.receipt.observed_at == latest_time]
    if len({canonical_json(signature(row)) for row in latest}) > 1:
        return latest, "conflicting"
    if as_of - latest_time > timedelta(seconds=freshness_seconds):
        return latest, "stale"
    if source.trust == "operator_reported":
        return latest, "manual_declared"
    return latest, None


def _combine(states: Sequence[EvidenceState]) -> EvidenceState:
    evidence = tuple(dict.fromkeys(eid for state in states for eid in state.evidence_ids))
    if not states:
        return EvidenceState(reason_code="unregistered", evidence_ids=evidence)
    if any(s.reason_code == "conflicting" for s in states):
        return EvidenceState(reason_code="conflicting", evidence_ids=evidence)
    if any(s.verdict == "unknown" for s in states):
        return EvidenceState(
            reason_code=next(s.reason_code for s in states if s.verdict == "unknown"),
            evidence_ids=evidence,
        )
    if len({s.value for s in states}) > 1 or len({s.verdict for s in states}) > 1:
        return EvidenceState(reason_code="conflicting", evidence_ids=evidence)
    state = states[0]
    return EvidenceState(
        verdict=state.verdict,
        reason_code=state.reason_code,
        value=state.value,
        evidence_ids=evidence,
    )


def _dependency_signature(row: ObservationRecord) -> object:
    payload = row.receipt.payload
    if isinstance(payload, RuntimeVersionPayload):
        http_ready = payload.http_status is not None and 200 <= payload.http_status < 300
        return [payload.readiness, payload.observed_commit_sha, http_ready]
    assert isinstance(payload, DependencyPayload)
    return [payload.availability, payload.observed_version, payload.version_source]


def _dependency_source_state(
    spec: DependencySpec,
    source: RegisteredSource,
    rows: Sequence[ObservationRecord],
    as_of: datetime,
    freshness_seconds: int,
) -> EvidenceState:
    relevant = [
        r
        for r in rows
        if (
            isinstance(r.receipt.payload, RuntimeVersionPayload)
            and spec.kind == "service_readiness"
            and r.receipt.payload.endpoint == spec.requirement.endpoint
        )
        or (
            isinstance(r.receipt.payload, DependencyPayload)
            and spec.kind != "service_readiness"
            and r.receipt.payload.dependency_id == spec.requirement.dependency_id
            and r.receipt.payload.endpoint == spec.requirement.endpoint
        )
    ]
    latest, reason = _latest(relevant, source, as_of, freshness_seconds, _dependency_signature)
    ids = tuple(r.id for r in latest)
    if reason:
        return EvidenceState(reason_code=reason, evidence_ids=ids)
    payload = latest[0].receipt.payload
    if isinstance(payload, RuntimeVersionPayload):
        if source.trust != "runtime_probe":
            return EvidenceState(reason_code="unproven_runtime", evidence_ids=ids)
        if (
            payload.readiness == "unknown"
            or payload.observed_commit_sha is None
            or payload.http_status is None
        ):
            return EvidenceState(reason_code="unproven_runtime", evidence_ids=ids)
        passed = (
            payload.readiness == "ready"
            and payload.observed_commit_sha == spec.identity.target.commit_sha
            and 200 <= payload.http_status < 300
        )
        return EvidenceState(
            verdict="pass" if passed else "fail",
            value=passed,
            reason_code="observed_ready" if passed else "runtime_mismatch_or_not_ready",
            evidence_ids=ids,
        )
    assert isinstance(payload, DependencyPayload)
    if payload.availability == "unknown":
        return EvidenceState(reason_code="unobserved", evidence_ids=ids)
    if spec.kind in {"schema_revision", "configuration_revision"} and (
        source.trust != "runtime_probe" or payload.version_source != "runtime"
    ):
        return EvidenceState(reason_code="unproven_revision", evidence_ids=ids)
    if payload.observed_version is not None and (
        (payload.version_source == "runtime" and source.trust != "runtime_probe")
        or (
            payload.version_source == "provider_reported"
            and source.trust != "provider_authenticated"
        )
    ):
        return EvidenceState(reason_code="unproven_revision", evidence_ids=ids)
    expected = spec.requirement.expected_version
    if expected is not None and payload.observed_version is None:
        return EvidenceState(reason_code="unproven_revision", evidence_ids=ids)
    passed = payload.availability == "available" and (
        expected is None or payload.observed_version == expected
    )
    return EvidenceState(
        verdict="pass" if passed else "fail",
        value=passed,
        reason_code="observed_available" if passed else "unavailable_or_revision_mismatch",
        evidence_ids=ids,
    )


def evaluate_dependencies(
    project_id: str,
    release: ReleaseRecord,
    config: ConfigRecord,
    specs: Sequence[DependencySpec],
    observations: Sequence[ObservationRecord],
    *,
    as_of: datetime | None = None,
    known_at: datetime | None = None,
    history_complete: bool = True,
) -> DependencyView:
    observed, known = _boundaries(as_of, known_at)
    if len(specs) > 100 or len(observations) > 10000:
        raise ValueError("Dependency view exceeds bounded inventory/history")
    if len({s.requirement.dependency_id for s in specs}) != len(specs):
        raise ValueError("Duplicate dependency spec")
    inventory = {r.dependency_id: r for r in config.config.dependencies}
    config_visible = (
        config.project_id == project_id
        and config.ingested_at is not None
        and config.ingested_at <= known
    )
    items = []
    for spec in specs:
        stored_requirement = inventory.get(spec.requirement.dependency_id)
        registered = config_visible and stored_requirement == spec.requirement
        scoped = [
            _scoped_records(project_id, release, source, observations, observed, known)
            for source in spec.sources
        ]
        states = (
            [
                _dependency_source_state(
                    spec,
                    source,
                    rows,
                    observed,
                    config.config.freshness_seconds,
                )
                for source, rows in zip(spec.sources, scoped, strict=True)
            ]
            if registered
            else []
        )
        state = (
            _combine(states)
            if history_complete
            else EvidenceState(reason_code="history_incomplete")
        )
        if state.verdict != "unknown":
            evidence_ids = set(state.evidence_ids)
            facts = {
                canonical_json(_dependency_signature(row))
                for rows in scoped
                for row in rows
                if row.id in evidence_ids
            }
            if len(facts) > 1:
                state = EvidenceState(reason_code="conflicting", evidence_ids=state.evidence_ids)
        items.append(
            DependencyAssessment(
                dependency_id=spec.requirement.dependency_id,
                required=(
                    stored_requirement.required if stored_requirement else spec.requirement.required
                ),
                verdict=state.verdict,
                reason_code=state.reason_code,
                evidence_ids=state.evidence_ids,
            )
        )
    covered = {s.requirement.dependency_id for s in specs}
    for requirement in config.config.dependencies:
        if requirement.dependency_id not in covered:
            items.append(
                DependencyAssessment(
                    dependency_id=requirement.dependency_id,
                    required=requirement.required,
                    verdict="unknown",
                    reason_code="unregistered",
                )
            )
    required = [item for item in items if item.required]
    verdict: AssessmentVerdict = "unknown"
    reason = "missing_inventory"
    if required:
        if (
            not history_complete
            or not config_visible
            or any(r.verdict == "unknown" for r in required)
        ):
            reason = "incomplete_required_evidence"
        elif any(r.verdict == "fail" for r in required):
            verdict, reason = "fail", "required_dependency_failed"
        else:
            verdict, reason = "pass", "required_dependencies_observed"
    return DependencyView(
        project_id=project_id,
        release_id=release.id,
        verdict=verdict,
        reason_code=reason,
        items=tuple(items),
        as_of=observed,
        known_at=known,
    )


def _approval_source_state(
    requirement: ApprovalRequirement,
    source: RegisteredSource,
    rows: Sequence[ObservationRecord],
    phase: Literal["configured", "effective", "used"],
    as_of: datetime,
    freshness_seconds: int,
    run_id: str | None,
) -> EvidenceState:
    relevant = []
    for row in rows:
        payload = row.receipt.payload
        if not isinstance(payload, ApprovalPayload) or payload.gate_id != requirement.gate_id:
            continue
        if (
            getattr(payload, "tenant_id", None) != source.identity.tenant_id
            or getattr(payload, "runtime_cohort", None) != source.identity.cohort
            or sum(
                getattr(payload, field) is not None for field in ("configured", "effective", "used")
            )
            != 1
            or getattr(payload, phase) is None
        ):
            continue
        if phase == "used" and (run_id is None or payload.run_id != run_id):
            continue
        relevant.append(row)
    latest, reason = _latest(
        relevant,
        source,
        as_of,
        freshness_seconds,
        lambda r: [
            getattr(r.receipt.payload, phase),
            getattr(r.receipt.payload, "observed_commit_sha", None),
        ],
    )
    ids = tuple(r.id for r in latest)
    if reason:
        return EvidenceState(reason_code=reason, evidence_ids=ids)
    payload = latest[0].receipt.payload
    if phase != "configured" and (
        source.trust != "runtime_probe"
        or getattr(payload, "observed_commit_sha", None) != source.identity.target.commit_sha
    ):
        return EvidenceState(reason_code="unproven_runtime", evidence_ids=ids)
    return EvidenceState(
        verdict="pass", reason_code="observed", value=getattr(payload, phase), evidence_ids=ids
    )


def evaluate_approval(
    project_id: str,
    release: ReleaseRecord,
    requirement: ApprovalRequirement,
    observations: Sequence[ObservationRecord],
    *,
    run_id: Identifier | None = None,
    as_of: datetime | None = None,
    known_at: datetime | None = None,
    freshness_seconds: int = 900,
    history_complete: bool = True,
) -> ApprovalView:
    observed, known = _boundaries(as_of, known_at)
    if not 60 <= freshness_seconds <= 86400 or len(observations) > 10000:
        raise ValueError("Approval view exceeds freshness/history bound")
    cohorts = []
    for source in requirement.sources:
        rows = _scoped_records(project_id, release, source, observations, observed, known)
        states = {
            phase: _approval_source_state(
                requirement, source, rows, phase, observed, freshness_seconds, run_id
            )
            for phase in ("configured", "effective", "used")
        }
        if not history_complete:
            states = {phase: EvidenceState(reason_code="history_incomplete") for phase in states}
        cohorts.append(
            ApprovalCohortView(identity=source.identity, source_id=source.source_id, **states)
        )
    configured, effective, used = (
        _combine([getattr(c, phase) for c in cohorts])
        for phase in ("configured", "effective", "used")
    )
    assert requirement.identity.tenant_id is not None
    return ApprovalView(
        project_id=project_id,
        release_id=release.id,
        gate_id=requirement.gate_id,
        tenant_id=requirement.identity.tenant_id,
        configured=configured,
        effective=effective,
        used=used,
        propagation=_combine((configured, effective)),
        cohorts=tuple(cohorts),
        policy_participation=effective.value,
        as_of=observed,
        known_at=known,
    )


class DependencyLedger:
    """Use authenticated foundation authorization/storage; no remote trust upgrades."""

    def __init__(self, repository: DeploymentPlaneRepository) -> None:
        self.repository = repository

    async def append_dependency(
        self,
        project_id: str,
        actor_user_id: str,
        spec: DependencySpec,
        source: RegisteredSource,
        receipt: DependencyReceipt | ServiceReadinessReceipt,
    ) -> ObservationRecord:
        if project_id != receipt.project_id:
            raise ValueError("Receipt project binding is invalid")
        await self.repository.authorize(project_id, actor_user_id, write=True)
        config = await self.repository.get_config(project_id, actor_user_id)
        if spec.requirement not in config.config.dependencies:
            raise ValueError("Dependency is not in the explicit project inventory")
        normalized = normalize_dependency(spec, source, receipt, actor_user_id=actor_user_id)
        return await self.repository.append_observation(
            project_id, actor_user_id, normalized.receipt, producer=normalized.producer
        )

    async def append_approval(
        self,
        project_id: str,
        actor_user_id: str,
        requirement: ApprovalRequirement,
        source: RegisteredSource,
        receipt: ApprovalReceipt,
    ) -> ObservationRecord:
        if project_id != receipt.project_id:
            raise ValueError("Receipt project binding is invalid")
        await self.repository.authorize(project_id, actor_user_id, write=True)
        normalized = normalize_approval(requirement, source, receipt, actor_user_id=actor_user_id)
        return await self.repository.append_observation(
            project_id, actor_user_id, normalized.receipt, producer=normalized.producer
        )

    async def history(
        self,
        project_id: str,
        actor_user_id: str,
        release_id: UUID,
        *,
        limit: int = 100,
        before: int | None = None,
        as_of: datetime | None = None,
        known_at: datetime | None = None,
    ):
        return await self.repository.list_observations(
            project_id,
            actor_user_id,
            release_id=release_id,
            limit=limit,
            before=before,
            as_of=as_of,
            known_at=known_at,
        )

    async def dependency_view(
        self,
        project_id: str,
        actor_user_id: str,
        release_id: UUID,
        specs: Sequence[DependencySpec],
        *,
        as_of: datetime | None = None,
        known_at: datetime | None = None,
        max_pages: int = 10,
    ) -> DependencyView:
        observed, known = _boundaries(as_of, known_at)
        release = await self.repository.get_release(
            project_id, actor_user_id, release_id, known_at=known
        )
        config = await self.repository.get_config(project_id, actor_user_id, known_at=known)
        rows, complete = await self._bounded_history(
            project_id, actor_user_id, release_id, observed, known, max_pages
        )
        return evaluate_dependencies(
            project_id,
            release,
            config,
            specs,
            rows,
            as_of=observed,
            known_at=known,
            history_complete=complete,
        )

    async def approval_view(
        self,
        project_id: str,
        actor_user_id: str,
        release_id: UUID,
        requirement: ApprovalRequirement,
        *,
        run_id: Identifier | None = None,
        as_of: datetime | None = None,
        known_at: datetime | None = None,
        max_pages: int = 10,
    ) -> ApprovalView:
        observed, known = _boundaries(as_of, known_at)
        release = await self.repository.get_release(
            project_id, actor_user_id, release_id, known_at=known
        )
        config = await self.repository.get_config(project_id, actor_user_id, known_at=known)
        rows, complete = await self._bounded_history(
            project_id, actor_user_id, release_id, observed, known, max_pages
        )
        return evaluate_approval(
            project_id,
            release,
            requirement,
            rows,
            run_id=run_id,
            as_of=observed,
            known_at=known,
            freshness_seconds=config.config.freshness_seconds,
            history_complete=complete,
        )

    async def _bounded_history(
        self,
        project_id: str,
        actor_user_id: str,
        release_id: UUID,
        as_of: datetime,
        known_at: datetime,
        max_pages: int,
    ) -> tuple[tuple[ObservationRecord, ...], bool]:
        if not 1 <= max_pages <= 100:
            raise ValueError("History pages must be bounded to 1..100")
        records = []
        before = None
        for _ in range(max_pages):
            page = await self.history(
                project_id, actor_user_id, release_id, before=before, as_of=as_of, known_at=known_at
            )
            records.extend(page.items)
            if page.next_before is None:
                return tuple(records), True
            before = page.next_before
        return tuple(records), False
