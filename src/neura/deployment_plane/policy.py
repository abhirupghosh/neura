"""Pure shadow assessment. A would-allow decision never authorizes an external action.

Callers supply authenticated, project-scoped history, a complete bounded input set,
an explicit policy and fixed evaluation/knowledge timestamps. No clocks, I/O or
mutable state are used. Persist the full assessment, including its policy definition
and input digest; the foundation's policy_id-only ShadowPayload loses provenance.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, ValidationError, model_validator

from neura.deployment_plane.models import (
    Digest,
    Environment,
    EvidenceTarget,
    Identifier,
    ObservationRecord,
    PlaneModel,
    ReleaseRecord,
    RepositoryName,
    SafeURL,
    Verdict,
    canonical_json,
    runtime_http_failed,
)

Decision = Literal["would_allow", "would_block", "insufficient_evidence"]
MAX_INPUTS = 10000


class EvidenceSource(PlaneModel):
    source_id: Identifier
    producer_id: Identifier


class CIResourceRule(PlaneModel):
    source: EvidenceSource
    workflows: tuple[Identifier, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_workflows(self) -> CIResourceRule:
        if len(set(self.workflows)) != len(self.workflows):
            raise ValueError("Duplicate required workflow")
        return self


class RuntimeRule(PlaneModel):
    source: EvidenceSource
    endpoints: tuple[SafeURL, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_endpoints(self) -> RuntimeRule:
        if len(set(self.endpoints)) != len(self.endpoints):
            raise ValueError("Duplicate runtime endpoint")
        return self


class CanaryRule(PlaneModel):
    source: EvidenceSource
    definition_version: Identifier
    definition_digest: Digest
    identity_reference: Identifier
    fixture_reference: Identifier
    runtime_services: tuple[Identifier, ...] = Field(min_length=1, max_length=100)
    window_seconds: int = Field(ge=60, le=86400, strict=True)
    freshness_seconds: int = Field(ge=1, le=86400, strict=True)
    bake_seconds: int = Field(ge=0, le=86400, strict=True)
    minimum_runs: int = Field(ge=1, le=100, strict=True)
    minimum_spacing_seconds: int = Field(ge=1, le=86400, strict=True)
    minimum_duration_ms: int = Field(ge=1, le=360000, strict=True)
    consecutive_failure_limit: int = Field(ge=1, le=100, strict=True)

    @model_validator(mode="after")
    def meaningful_window(self) -> CanaryRule:
        if len(set(self.runtime_services)) != len(self.runtime_services):
            raise ValueError("Duplicate canary runtime service")
        if (
            self.bake_seconds > self.window_seconds
            or self.freshness_seconds > self.window_seconds
            or (self.minimum_runs - 1) * self.minimum_spacing_seconds > self.window_seconds
        ):
            raise ValueError("Canary requirements do not fit the evaluation window")
        return self


class DependencyRule(PlaneModel):
    dependency_id: Identifier
    source: EvidenceSource
    trust: Literal["runtime_probe", "provider_authenticated"]
    expected_version: Identifier | None = None
    version_source: Literal["runtime", "provider_reported"] | None = None

    @model_validator(mode="after")
    def explicit_version(self) -> DependencyRule:
        if (self.expected_version is None) != (self.version_source is None):
            raise ValueError("A required version needs an explicit provenance requirement")
        if self.version_source == "runtime" and self.trust != "runtime_probe":
            raise ValueError("Runtime versions need a runtime-authoritative producer")
        return self


class FeatureRule(PlaneModel):
    feature_key: Identifier
    source: EvidenceSource
    expected_enabled: bool = Field(strict=True)


class ApprovalRule(PlaneModel):
    """Gate configuration/effectiveness requirements, not universal human approval."""

    gate_id: Identifier
    tenant_id: UUID
    runtime_cohort: Identifier
    source: EvidenceSource
    trust: Literal["runtime_probe", "provider_authenticated"]
    expected_configured: bool = Field(strict=True)
    expected_effective: bool = Field(strict=True)


class ServicePolicy(PlaneModel):
    service: Identifier
    repository: RepositoryName
    github_checks: CIResourceRule
    github_statuses: CIResourceRule
    railway_source: EvidenceSource
    runtime: RuntimeRule | None = None
    canary: CanaryRule | None = None
    dependencies: tuple[DependencyRule, ...] = Field(default=(), max_length=10)
    features: tuple[FeatureRule, ...] = Field(default=(), max_length=10)
    approval: ApprovalRule | None = None

    @model_validator(mode="after")
    def unique_requirements(self) -> ServicePolicy:
        if self.github_checks.source.source_id == self.github_statuses.source.source_id:
            raise ValueError("GitHub checks/statuses need distinct resource completeness sources")
        for items in (
            tuple(item.dependency_id for item in self.dependencies),
            tuple(item.feature_key for item in self.features),
        ):
            if len(set(items)) != len(items):
                raise ValueError("Duplicate service requirement")
        return self


class PolicyDefinition(PlaneModel):
    schema_version: Literal[1] = 1
    policy_id: Identifier
    version: Identifier
    source_reference: Identifier
    project_id: str = Field(min_length=1, max_length=128)
    environment: Environment
    freshness_seconds: int = Field(ge=1, le=86400, strict=True)
    services: tuple[ServicePolicy, ...] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def explicit_environment_requirements(self) -> PolicyDefinition:
        if len({item.service for item in self.services}) != len(self.services):
            raise ValueError("Duplicate policy service")
        for service in self.services:
            if self.environment == "preview":
                if (
                    service.runtime
                    or service.canary
                    or service.dependencies
                    or service.features
                    or service.approval
                ):
                    raise ValueError("Preview assesses CI and deployment evidence only")
            elif service.runtime is None or service.canary is None:
                raise ValueError("Preprod/production need explicit runtime and canary requirements")
        return self

    def digest(self) -> str:
        value = self.model_dump(mode="json")
        value["services"].sort(key=lambda service: service["service"])
        return _digest(value)


class PolicyProvenance(PlaneModel):
    policy_id: Identifier
    version: Identifier
    source_reference: Identifier
    digest: str
    definition: PolicyDefinition


class AssessedRule(PlaneModel):
    rule_id: Identifier
    verdict: Verdict
    reason_code: Identifier
    explanation: str = Field(max_length=500)
    evidence_ids: tuple[UUID, ...] = Field(default=(), max_length=100)
    sample_count: int | None = Field(default=None, ge=0, le=10000)
    consecutive_failures: int | None = Field(default=None, ge=0, le=10000)


class ApprovalFacts(PlaneModel):
    gate_id: Identifier
    tenant_id: UUID
    runtime_cohort: Identifier
    configured: bool | None = None
    effective: bool | None = None
    used: bool | None = None
    evidence_ids: tuple[UUID, ...] = Field(default=(), max_length=100)


class ServiceAssessment(PlaneModel):
    target: EvidenceTarget
    decision: Decision
    rules: tuple[AssessedRule, ...] = Field(max_length=100)
    approval: ApprovalFacts | None = None


class PolicyAssessment(PlaneModel):
    schema_version: Literal[1] = 1
    engine_version: Literal["1"] = "1"
    posture: Literal["advisory"] = "advisory"
    release_id: UUID
    project_id: str
    manifest_hash: str
    environment: Environment | None = None
    evaluated_at: AwareDatetime
    known_at: AwareDatetime
    policy: PolicyProvenance | None = None
    decision: Decision
    rules: tuple[AssessedRule, ...] = Field(max_length=100)
    services: tuple[ServiceAssessment, ...] = Field(max_length=100)
    input_evidence_ids: tuple[UUID, ...] = Field(max_length=MAX_INPUTS)
    input_digest: str


def _digest(value: object) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def _decision(rules: Sequence[AssessedRule]) -> Decision:
    if any(rule.verdict == "fail" for rule in rules):
        return "would_block"
    if not rules or any(rule.verdict != "pass" for rule in rules):
        return "insufficient_evidence"
    return "would_allow"


def _rule(
    rule_id: str,
    verdict: Verdict,
    reason: str,
    explanation: str,
    records: Sequence[ObservationRecord] = (),
    **counts: int,
) -> AssessedRule:
    ids = tuple(sorted({record.id for record in records}, key=str))
    if verdict == "pass" and len(ids) > 100:
        verdict, reason = "insufficient", "evidence_limit"
        explanation = "Passing rule cannot retain its full bounded evidence provenance."
    return AssessedRule(
        rule_id=rule_id,
        verdict=verdict,
        reason_code=reason,
        explanation=explanation,
        evidence_ids=ids[:100],
        **counts,
    )


def _source_matches(record: ObservationRecord, source: EvidenceSource, trust: str) -> bool:
    return (
        record.receipt.source_id == source.source_id
        and record.producer.producer_id == source.producer_id
        and record.producer.trust == trust
    )


def _select(
    records: Sequence[ObservationRecord],
    source: EvidenceSource,
    trust: str,
    kind: str,
    **fields: object,
) -> list[ObservationRecord]:
    return [
        record
        for record in records
        if record.receipt.payload.kind == kind
        and _source_matches(record, source, trust)
        and all(
            getattr(record.receipt.payload, key, None) == value for key, value in fields.items()
        )
    ]


def _latest(
    rule_id: str,
    records: Sequence[ObservationRecord],
    evaluated_at: datetime,
    freshness: int,
) -> tuple[list[ObservationRecord], AssessedRule | None]:
    if not records:
        return [], _rule(
            rule_id, "insufficient", "evidence_missing", "Required evidence is absent."
        )
    newest = max(record.receipt.observed_at for record in records)
    selected = sorted(
        (record for record in records if record.receipt.observed_at == newest),
        key=lambda r: str(r.id),
    )
    if newest < evaluated_at - timedelta(seconds=freshness):
        return selected, _rule(
            rule_id, "unknown", "evidence_stale", "Latest evidence is stale, not healthy.", selected
        )
    values = {canonical_json(record.receipt.payload.model_dump(mode="json")) for record in selected}
    if len(values) != 1:
        return selected, _rule(
            rule_id,
            "conflicting",
            "evidence_conflicting",
            "Simultaneous authoritative receipts disagree.",
            selected,
        )
    if len(selected) > 100:
        return selected, _rule(
            rule_id,
            "insufficient",
            "evidence_limit",
            "Too many receipts to retain rule provenance.",
        )
    return selected, None


def _provider_rule(
    rule_id: str,
    records: Sequence[ObservationRecord],
    evaluated_at: datetime,
    freshness: int,
    *,
    deployment: bool = False,
) -> AssessedRule:
    selected, problem = _latest(rule_id, records, evaluated_at, freshness)
    if problem:
        return problem
    payload = selected[0].receipt.payload
    if not deployment:
        passed = payload.outcome == "complete"
        return _rule(
            rule_id,
            "pass" if passed else "unknown",
            "provider_sync_complete" if passed else "provider_feed_incomplete",
            "Provider evidence feed is complete."
            if passed
            else "Provider evidence is unavailable or partial.",
            selected,
        )
    target = selected[0].receipt.target
    if payload.reported_commit_sha != target.commit_sha:
        return _rule(
            rule_id,
            "insufficient",
            "reported_sha_missing_or_wrong",
            "Deployment receipt does not identify the exact candidate commit.",
            selected,
        )
    verdict: Verdict = (
        "pass"
        if payload.status == "success"
        else "fail"
        if payload.status == "failed"
        else "insufficient"
    )
    return _rule(
        rule_id,
        verdict,
        "deployment_receipt_" + payload.status,
        "Provider deployment status is only a receipt, never runtime readiness.",
        selected,
    )


def _ci_rule(
    rule_id: str,
    records: Sequence[ObservationRecord],
    evaluated_at: datetime,
    freshness: int,
) -> AssessedRule:
    selected, problem = _latest(rule_id, records, evaluated_at, freshness)
    if problem:
        return problem
    payload = selected[0].receipt.payload
    if payload.reported_commit_sha != selected[0].receipt.target.commit_sha:
        return _rule(
            rule_id,
            "insufficient",
            "reported_sha_missing_or_wrong",
            "CI receipt does not identify the exact candidate commit.",
            selected,
        )
    if payload.status != "completed":
        return _rule(
            rule_id, "insufficient", "ci_unfinished", "Required CI run has not completed.", selected
        )
    verdict: Verdict = (
        "pass"
        if payload.conclusion == "success"
        else "fail"
        if payload.conclusion in ("failure", "timed_out")
        else "insufficient"
    )
    return _rule(
        rule_id,
        verdict,
        "ci_" + payload.conclusion,
        "Only a completed successful required workflow satisfies CI.",
        selected,
    )


def _runtime_rule(
    config: RuntimeRule,
    records: Sequence[ObservationRecord],
    target: EvidenceTarget,
    evaluated_at: datetime,
    freshness: int,
) -> AssessedRule:
    checked: list[ObservationRecord] = []
    fresh: list[ObservationRecord] = []
    problems: list[AssessedRule] = []
    for endpoint in config.endpoints:
        selected, problem = _latest(
            "runtime",
            _select(records, config.source, "runtime_probe", "runtime_version", endpoint=endpoint),
            evaluated_at,
            freshness,
        )
        checked.extend(selected)
        if problem:
            problems.append(problem)
        else:
            fresh.extend(selected)
    payloads = [record.receipt.payload for record in fresh]
    versions = {payload.observed_commit_sha for payload in payloads if payload.observed_commit_sha}
    if len(versions) > 1:
        return _rule(
            "runtime",
            "conflicting",
            "runtime_rollout_disagreement",
            "Runtime responses disagree on the active full commit.",
            checked,
        )
    if any(runtime_http_failed(payload) for payload in payloads):
        return _rule(
            "runtime",
            "fail",
            "runtime_http_failure",
            "Runtime HTTP response is not successful.",
            checked,
        )
    if any(payload.readiness == "not_ready" for payload in payloads):
        return _rule(
            "runtime", "fail", "runtime_not_ready", "Runtime explicitly reports not ready.", checked
        )
    if versions and target.commit_sha not in versions:
        return _rule(
            "runtime",
            "fail",
            "runtime_commit_mismatch",
            "Observed runtime commit is not the exact candidate.",
            checked,
        )
    if problems:
        problem = next((r for r in problems if r.verdict == "conflicting"), problems[0])
        return _rule("runtime", problem.verdict, problem.reason_code, problem.explanation, checked)
    if any(
        payload.readiness != "ready" or payload.observed_commit_sha is None for payload in payloads
    ):
        return _rule(
            "runtime",
            "insufficient",
            "runtime_unproven",
            "Readiness and observed full runtime commit are both required.",
            checked,
        )
    return _rule(
        "runtime",
        "pass",
        "runtime_candidate_ready",
        "Each required runtime endpoint reports ready and the exact candidate commit.",
        checked,
    )


def _dependency_rule(
    rule_id: str,
    config: DependencyRule,
    records: Sequence[ObservationRecord],
    evaluated_at: datetime,
    freshness: int,
) -> AssessedRule:
    selected, problem = _latest(rule_id, records, evaluated_at, freshness)
    if problem:
        return problem
    payload = selected[0].receipt.payload
    if payload.availability == "unavailable":
        return _rule(
            rule_id,
            "fail",
            "dependency_unavailable",
            "Required dependency is unavailable.",
            selected,
        )
    if payload.availability != "available":
        return _rule(
            rule_id,
            "unknown",
            "dependency_unknown",
            "Dependency availability is unknown.",
            selected,
        )
    if config.expected_version is not None:
        if payload.observed_version is None or payload.version_source != config.version_source:
            return _rule(
                rule_id,
                "insufficient",
                "dependency_version_unproven",
                "Required dependency version lacks the specified observed provenance.",
                selected,
            )
        if payload.observed_version != config.expected_version:
            return _rule(
                rule_id,
                "fail",
                "dependency_version_mismatch",
                "Observed dependency version differs from the explicit requirement.",
                selected,
            )
    return _rule(
        rule_id,
        "pass",
        "dependency_requirement_met",
        "This explicit dependency requirement is met; no complete-inventory claim is made.",
        selected,
    )


def _feature_rule(
    rule_id: str,
    config: FeatureRule,
    records: Sequence[ObservationRecord],
    evaluated_at: datetime,
    freshness: int,
) -> AssessedRule:
    selected, problem = _latest(rule_id, records, evaluated_at, freshness)
    if problem:
        return problem
    payload = selected[0].receipt.payload
    if payload.enabled is None:
        return _rule(rule_id, "unknown", "feature_unknown", "Feature fact is unknown.", selected)
    if payload.expected_enabled is not None and payload.expected_enabled != config.expected_enabled:
        return _rule(
            rule_id,
            "conflicting",
            "feature_expectation_conflict",
            "Observed feature expectation conflicts with the versioned policy.",
            selected,
        )
    passed = payload.enabled == config.expected_enabled
    return _rule(
        rule_id,
        "pass" if passed else "fail",
        "feature_requirement_met" if passed else "feature_mismatch",
        "Feature facts are assessed separately from the synthetic read journey.",
        selected,
    )


def _approval_rule(
    config: ApprovalRule,
    records: Sequence[ObservationRecord],
    target: EvidenceTarget,
    evaluated_at: datetime,
    freshness: int,
) -> tuple[list[AssessedRule], ApprovalFacts]:
    rules = []
    values = {}
    used_records = []
    scoped = [
        r
        for r in records
        if (
            getattr(r.receipt.payload, "tenant_id", None) == config.tenant_id
            and getattr(r.receipt.payload, "runtime_cohort", None) == config.runtime_cohort
            and sum(
                getattr(r.receipt.payload, field) is not None
                for field in ("configured", "effective", "used")
            )
            == 1
        )
    ]
    for field in ("configured", "effective", "used"):
        relevant = [r for r in scoped if getattr(r.receipt.payload, field) is not None]
        selected, problem = _latest("approval." + field, relevant, evaluated_at, freshness)
        if (
            not problem
            and field != "configured"
            and any(
                getattr(r.receipt.payload, "observed_commit_sha", None) != target.commit_sha
                for r in selected
            )
        ):
            problem = _rule(
                "approval." + field,
                "insufficient",
                "approval_runtime_unproven",
                "Approval propagation/usage must prove the exact observed runtime commit.",
                selected,
            )
        if problem and not scoped and records:
            problem = _rule(
                "approval." + field,
                "unknown",
                "approval_scope_unproven",
                "Legacy or differently scoped gate facts do not prove this tenant/runtime cohort.",
                records,
            )
        used_records.extend(selected)
        values[field] = None if problem else getattr(selected[0].receipt.payload, field)
        if field == "used":
            continue
        if problem:
            rules.append(problem)
        else:
            passed = values[field] == getattr(config, "expected_" + field)
            rules.append(
                _rule(
                    "approval." + field,
                    "pass" if passed else "fail",
                    "approval_requirement_met" if passed else "approval_gate_mismatch",
                    "Gate configured/effective facts are not universal human approval.",
                    selected,
                )
            )
    return rules, ApprovalFacts(
        gate_id=config.gate_id,
        tenant_id=config.tenant_id,
        runtime_cohort=config.runtime_cohort,
        **values,
        evidence_ids=tuple(sorted({r.id for r in used_records}, key=str))[:100],
    )


def _canary_rule(
    config: CanaryRule,
    records: Sequence[ObservationRecord],
    release: ReleaseRecord,
    targets: dict[str, EvidenceTarget],
    evaluated_at: datetime,
) -> AssessedRule:
    selected = _select(records, config.source, "runtime_probe", "canary")
    selected = [
        r
        for r in selected
        if r.receipt.observed_at
        >= max(release.created_at, evaluated_at - timedelta(seconds=config.window_seconds))
        and r.receipt.payload.identity_reference == config.identity_reference
        and r.receipt.payload.fixture_reference == config.fixture_reference
    ]
    # Legacy receipts have no definition/correlated-runtime proof. Never promote a
    # target tag or a separate service version probe into candidate-run evidence.
    versioned = [
        r
        for r in selected
        if r.receipt.payload.definition_version == config.definition_version
        and r.receipt.payload.definition_digest == config.definition_digest
    ]
    if not versioned:
        return _rule(
            "canary",
            "insufficient",
            "canary_definition_unproven",
            "No candidate runs prove the required immutable journey definition.",
            selected,
        )
    newest = max(r.receipt.observed_at for r in versioned)
    if newest < evaluated_at - timedelta(seconds=config.freshness_seconds):
        latest = [r for r in versioned if r.receipt.observed_at == newest]
        return _rule(
            "canary",
            "unknown",
            "canary_runner_stale",
            "Runner has stopped or is stale; this is not a failed journey or a green result.",
            latest,
        )
    runs = {}
    for record in sorted(versioned, key=lambda r: (r.receipt.observed_at, str(r.id))):
        run_id = record.receipt.payload.run_id
        if run_id in runs:
            previous = runs[run_id]
            if previous.receipt.payload != record.receipt.payload:
                return _rule(
                    "canary",
                    "conflicting",
                    "canary_run_conflict",
                    "One immutable run ID has conflicting journey outcomes.",
                    [previous, record],
                )
            continue
        runs[run_id] = record
    samples = []
    for record in runs.values():
        payload = record.receipt.payload
        proof = getattr(payload, "runtime_versions", ())
        by_service = {getattr(item, "service", None): item for item in proof}
        if len(by_service) != len(proof):
            return _rule(
                "canary",
                "conflicting",
                "canary_runtime_conflict",
                "A journey has duplicate service-version proof.",
                [record],
            )
        if any(
            service not in by_service
            or getattr(by_service[service], "repository", None) != targets[service].repository
            or getattr(by_service[service], "request_correlation", None) != payload.run_id
            or getattr(by_service[service], "observed_commit_sha", None) is None
            for service in config.runtime_services
        ):
            samples.append((record, "unproven"))
            continue
        if any(
            by_service[service].observed_commit_sha != targets[service].commit_sha
            for service in config.runtime_services
        ):
            return _rule(
                "canary",
                "fail",
                "canary_runtime_commit_mismatch",
                "Journey-correlated runtime proof exercised a different commit.",
                [record],
            )
        if payload.verdict == "fail":
            samples.append((record, "fail"))
        elif payload.verdict != "pass":
            samples.append((record, "unknown"))
        elif (
            any(step.duration_ms is None for step in payload.steps)
            or sum(step.duration_ms or 0 for step in payload.steps) < config.minimum_duration_ms
        ):
            samples.append((record, "unproven"))
        else:
            samples.append((record, "pass"))
    failures = 0
    spaced = []
    for record, verdict in samples:
        if verdict == "fail":
            failures += 1
        elif verdict == "pass":
            failures = 0
        if verdict != "pass":
            spaced = []
        if verdict == "pass" and (
            not spaced
            or (record.receipt.observed_at - spaced[-1].receipt.observed_at).total_seconds()
            >= config.minimum_spacing_seconds
        ):
            spaced.append(record)
    evidence = [record for record, _ in samples]
    counts = {"sample_count": len(spaced), "consecutive_failures": failures}
    newest_sample = max(record.receipt.observed_at for record, _ in samples)
    if newest_sample < evaluated_at - timedelta(seconds=config.freshness_seconds):
        return _rule(
            "canary",
            "unknown",
            "canary_runner_stale",
            "Duplicate receipt retries do not establish that the runner is active.",
            evidence,
            **counts,
        )
    simultaneous = {}
    for record, verdict in samples:
        simultaneous.setdefault(record.receipt.observed_at, set()).add(verdict)
    if any(len(verdicts) > 1 for verdicts in simultaneous.values()):
        return _rule(
            "canary",
            "conflicting",
            "canary_sample_order_conflict",
            "Simultaneous runs disagree; consecutive ordering cannot be established.",
            evidence,
            **counts,
        )
    if failures >= config.consecutive_failure_limit:
        return _rule(
            "canary",
            "fail",
            "canary_consecutive_failures",
            "Genuine correlated journey failures meet the configured threshold.",
            evidence,
            **counts,
        )
    latest_verdict = samples[-1][1]
    if latest_verdict != "pass":
        reason = {
            "fail": "canary_failures_below_threshold",
            "unknown": "canary_journey_unknown",
            "unproven": "canary_runtime_correlation_unproven",
        }[latest_verdict]
        return _rule(
            "canary",
            "insufficient",
            reason,
            "Latest journey is not a meaningful correlated pass; absence is not a failed run.",
            evidence,
            **counts,
        )
    if len(evidence) > 100:
        return _rule(
            "canary",
            "insufficient",
            "evidence_limit",
            "Window exceeds the bounded durable rule provenance limit.",
            **counts,
        )
    if len(spaced) < config.minimum_runs:
        return _rule(
            "canary",
            "insufficient",
            "canary_insufficient_samples",
            "Too few independent meaningfully spaced candidate passes.",
            evidence,
            **counts,
        )
    if (
        spaced[-1].receipt.observed_at - spaced[0].receipt.observed_at
    ).total_seconds() < config.bake_seconds:
        return _rule(
            "canary",
            "insufficient",
            "canary_bake_incomplete",
            "Passing candidate samples have not spanned the configured bake window.",
            evidence,
            **counts,
        )
    return _rule(
        "canary",
        "pass",
        "canary_candidate_window_passed",
        "Fresh candidate samples satisfy all configured journey-window requirements.",
        evidence,
        **counts,
    )


def _service_assessment(
    config: ServicePolicy,
    target: EvidenceTarget,
    records: Sequence[ObservationRecord],
    policy: PolicyDefinition,
    release: ReleaseRecord,
    targets: dict[str, EvidenceTarget],
    evaluated_at: datetime,
) -> ServiceAssessment:
    rules = []
    for resource, source in (
        ("github.checks", config.github_checks.source),
        ("github.statuses", config.github_statuses.source),
        ("railway", config.railway_source),
    ):
        provider = resource.split(".")[0]
        rules.append(
            _provider_rule(
                "sync." + resource,
                _select(
                    records, source, "provider_authenticated", "provider_sync", provider=provider
                ),
                evaluated_at,
                policy.freshness_seconds,
            )
        )
    rules.append(
        _provider_rule(
            "deployment",
            _select(records, config.railway_source, "provider_authenticated", "deployment"),
            evaluated_at,
            policy.freshness_seconds,
            deployment=True,
        )
    )
    for resource, requirement in (
        ("checks", config.github_checks),
        ("statuses", config.github_statuses),
    ):
        for index, workflow in enumerate(sorted(requirement.workflows)):
            rules.append(
                _ci_rule(
                    f"ci.{resource}.{index}",
                    _select(
                        records,
                        requirement.source,
                        "provider_authenticated",
                        "ci",
                        workflow=workflow,
                    ),
                    evaluated_at,
                    policy.freshness_seconds,
                )
            )
    if config.runtime:
        rules.append(
            _runtime_rule(config.runtime, records, target, evaluated_at, policy.freshness_seconds)
        )
    if config.canary:
        rules.append(_canary_rule(config.canary, records, release, targets, evaluated_at))
    for index, dependency in enumerate(sorted(config.dependencies, key=lambda d: d.dependency_id)):
        rules.append(
            _dependency_rule(
                f"dependency.{index}",
                dependency,
                [
                    r
                    for r in records
                    if r.receipt.payload.kind == "dependency"
                    and r.receipt.payload.dependency_id == dependency.dependency_id
                    and _source_matches(r, dependency.source, dependency.trust)
                ],
                evaluated_at,
                policy.freshness_seconds,
            )
        )
    for index, feature in enumerate(sorted(config.features, key=lambda f: f.feature_key)):
        rules.append(
            _feature_rule(
                f"feature.{index}",
                feature,
                _select(
                    records,
                    feature.source,
                    "runtime_probe",
                    "feature",
                    feature_key=feature.feature_key,
                ),
                evaluated_at,
                policy.freshness_seconds,
            )
        )
    approval = None
    if config.approval:
        approval_rules, approval = _approval_rule(
            config.approval,
            _select(
                records,
                config.approval.source,
                config.approval.trust,
                "approval",
                gate_id=config.approval.gate_id,
            ),
            target,
            evaluated_at,
            policy.freshness_seconds,
        )
        rules.extend(approval_rules)
    return ServiceAssessment(
        target=target, decision=_decision(rules), rules=tuple(rules), approval=approval
    )


def evaluate_release(
    release: ReleaseRecord,
    observations: Sequence[ObservationRecord],
    policy: object | None,
    *,
    evaluated_at: datetime,
    known_at: datetime | None = None,
    evidence_complete: bool = False,
) -> PolicyAssessment:
    """Assess an exact release without mutations. Missing policy/history never allows.

    `evidence_complete` must be true only after all bounded history pages have been
    read with fixed as_of/known_at boundaries. An incomplete page can prove failure,
    but cannot prove absence of conflicting evidence or justify would_allow.
    """
    if evaluated_at.tzinfo is None or (known_at is not None and known_at.tzinfo is None):
        raise ValueError("Evaluation boundaries must be timezone-aware")
    try:
        evaluated_at = evaluated_at.astimezone(UTC)
        known_at = (known_at or evaluated_at).astimezone(UTC)
        evaluated_at - timedelta(days=1)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Evaluation boundaries exceed the supported UTC/window range") from exc
    rules: list[AssessedRule] = []
    if evidence_complete is not True:
        rules.append(
            _rule(
                "input.history",
                "insufficient",
                "history_incomplete",
                "Complete bounded candidate history is required to allow.",
            )
        )
    if len(observations) > MAX_INPUTS:
        rules.append(
            _rule(
                "input.limit",
                "insufficient",
                "input_limit",
                "Input history exceeds the bounded assessment limit.",
            )
        )
        observations = ()
    scoped = [
        r
        for r in observations
        if r.project_id == release.project_id
        and r.receipt.release_id == release.id
        and r.receipt.target in release.manifest.services
        and r.receipt.observed_at <= evaluated_at
        and r.ingested_at <= known_at
        and r.expires_at > evaluated_at
    ]
    unique = {}
    identity_conflict = False
    for record in scoped:
        if record.id in unique and unique[record.id] != record:
            identity_conflict = True
        unique[record.id] = min(
            (record, unique.get(record.id, record)),
            key=lambda r: r.model_dump_json(serialize_as_any=True),
        )
    scoped = sorted(unique.values(), key=lambda r: str(r.id))
    if identity_conflict:
        rules.append(
            _rule(
                "input.conflict",
                "conflicting",
                "observation_identity_conflict",
                "The same observation ID has conflicting immutable content.",
            )
        )
    release_valid = (
        release.manifest.digest() == release.manifest_hash and release.created_at <= known_at
    )
    if not release_valid:
        rules.append(
            _rule(
                "input.release",
                "insufficient",
                "release_identity_unproven",
                "Manifest identity or release knowledge boundary is invalid.",
            )
        )
    parsed = None
    try:
        if isinstance(policy, PolicyDefinition):
            policy = policy.model_dump(mode="json")
        parsed = PolicyDefinition.model_validate(policy)
    except (ValidationError, TypeError):
        rules.append(
            _rule(
                "policy",
                "insufficient",
                "policy_invalid",
                "An explicit valid versioned environment policy is required.",
            )
        )
    targets = {}
    services = ()
    if parsed:
        targets = {
            t.service: t for t in release.manifest.services if t.environment == parsed.environment
        }
        requirements = {s.service: s for s in parsed.services}
        valid_binding = (
            release.manifest.digest() == release.manifest_hash
            and parsed.project_id == release.project_id
            and targets.keys() == requirements.keys()
            and all(
                requirements[key].repository == target.repository for key, target in targets.items()
            )
            and all(
                s.canary is None
                or (
                    s.service in s.canary.runtime_services
                    and set(s.canary.runtime_services) <= targets.keys()
                )
                for s in parsed.services
            )
        )
        if not valid_binding:
            rules.append(
                _rule(
                    "policy.binding",
                    "insufficient",
                    "policy_manifest_mismatch",
                    "Policy must explicitly cover every service in this manifest environment.",
                )
            )
        else:
            services = tuple(
                _service_assessment(
                    config,
                    targets[config.service],
                    [r for r in scoped if r.receipt.target == targets[config.service]],
                    parsed,
                    release,
                    targets,
                    evaluated_at,
                )
                for config in sorted(parsed.services, key=lambda s: s.service)
            )
    services = tuple(
        service.model_copy(
            update={
                "rules": tuple(rules) + service.rules,
                "decision": _decision(rules + list(service.rules)),
            }
        )
        for service in services
    )
    all_rules = rules + [rule for service in services for rule in service.rules]
    provenance = (
        None
        if parsed is None
        else PolicyProvenance(
            policy_id=parsed.policy_id,
            version=parsed.version,
            source_reference=parsed.source_reference,
            digest=parsed.digest(),
            definition=parsed,
        )
    )
    return PolicyAssessment(
        release_id=release.id,
        project_id=release.project_id,
        manifest_hash=release.manifest_hash,
        environment=None if parsed is None else parsed.environment,
        evaluated_at=evaluated_at,
        known_at=known_at,
        policy=provenance,
        decision=_decision(all_rules),
        rules=tuple(rules),
        services=services,
        input_evidence_ids=tuple(record.id for record in scoped),
        input_digest=_digest(
            [record.model_dump(mode="json", serialize_as_any=True) for record in scoped]
        ),
    )
