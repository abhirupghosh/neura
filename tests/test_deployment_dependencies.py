from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError, model_validator

import neura.deployment_plane.dependencies as dependencies
from neura.db.repositories.deployment_plane_repo import (
    DeploymentPlaneRepository,
    PlaneAccessDeniedError,
    ReceiptConflictError,
)
from neura.deployment_plane.dependencies import (
    ApprovalConfiguredReceipt,
    ApprovalContractUnavailableError,
    ApprovalEffectiveReceipt,
    ApprovalRequirement,
    ApprovalUsedReceipt,
    DependencyLedger,
    DependencyReceipt,
    DependencySpec,
    RegisteredSource,
    RuntimeIdentity,
    ServiceReadinessReceipt,
    approval_gate_configured,
    evaluate_approval,
    evaluate_dependencies,
    normalize_approval,
    normalize_dependency,
)
from neura.deployment_plane.models import (
    ApprovalPayload,
    CommitSHA,
    ConfigRecord,
    DependencyRequirement,
    DeploymentPayload,
    DeploymentPlaneConfig,
    EvidenceTarget,
    Identifier,
    ObservationInput,
    ObservationPage,
    ObservationRecord,
    ProducerIdentity,
    ReleaseManifest,
    ReleaseRecord,
    RepositoryCommit,
)
from tests.test_deployment_plane_db import release_input

pytest_plugins = ("tests.test_deployment_plane_db",)

NOW = datetime.now(UTC) - timedelta(seconds=10)
PROJECT = "dependency-project"
TENANT = UUID("aaaaaaaa-1111-4444-8888-aaaaaaaaaaaa")
TARGET = EvidenceTarget(
    repository="acme/api", commit_sha="a" * 40, service="api", environment="preprod"
)
RELEASE = ReleaseRecord(
    id=uuid4(),
    project_id=PROJECT,
    name="candidate",
    manifest_hash="manifest",
    manifest=ReleaseManifest(
        repositories=(
            RepositoryCommit(repository=TARGET.repository, commit_sha=TARGET.commit_sha),
        ),
        services=(TARGET,),
    ),
    created_by="actor",
    created_at=NOW - timedelta(hours=1),
)
IDENTITY = RuntimeIdentity(target=TARGET, cohort="blue", tenant_id=TENANT)
SOURCE = RegisteredSource(
    project_id=PROJECT,
    source_id="runtime-api",
    producer_id="runtime-collector",
    trust="runtime_probe",
    identity=IDENTITY,
    registered_at=NOW - timedelta(hours=1),
)
SCHEMA = DependencySpec(
    requirement=DependencyRequirement(
        dependency_id="schema", category="database", expected_version="080"
    ),
    kind="schema_revision",
    identity=IDENTITY,
    sources=(SOURCE,),
)
GATE = ApprovalRequirement(gate_id="ticket-approval", identity=IDENTITY, sources=(SOURCE,))


class ProposedApprovalPayload(ApprovalPayload):
    """Test-only proposed shared schema; not persisted or substituted in production."""

    tenant_id: UUID | None = None
    runtime_cohort: Identifier | None = None
    observed_commit_sha: CommitSHA | None = None

    @model_validator(mode="after")
    def one_phase(self):
        fields = (self.configured, self.effective, self.used)
        if sum(value is not None for value in fields) > 1:
            raise ValueError("Only one approval phase per observation")
        if (self.tenant_id is None) != (self.runtime_cohort is None):
            raise ValueError("Tenant and cohort must appear together")
        if self.tenant_id is not None:
            if sum(value is not None for value in fields) != 1:
                raise ValueError("Scoped approval must have one phase")
            if (
                self.effective is not None or self.used is not None
            ) and self.observed_commit_sha is None:
                raise ValueError("Effective and used phases need observed runtime SHA")
        if (self.used is None) != (self.run_id is None):
            raise ValueError("Usage must bind an actual run")
        return self


@pytest.fixture(autouse=True)
def proposed_contract(monkeypatch):
    monkeypatch.setattr(dependencies, "ApprovalPayload", ProposedApprovalPayload)


def test_actual_foundation_contract_fails_closed_and_legacy_receipts_stay_unknown(monkeypatch):
    monkeypatch.setattr(dependencies, "ApprovalPayload", ApprovalPayload)
    receipt = ApprovalConfiguredReceipt(**envelope(), configured=True)
    with pytest.raises(ApprovalContractUnavailableError):
        normalize_approval(GATE, SOURCE, receipt, actor_user_id="actor")
    legacy = record(
        type(
            "Normalized",
            (),
            dict(
                receipt=ObservationInput(
                    release_id=RELEASE.id,
                    target=TARGET,
                    source_id=SOURCE.source_id,
                    source_event_id="legacy",
                    observed_at=NOW,
                    payload=ApprovalPayload(gate_id=GATE.gate_id, configured=True, effective=True),
                ),
                producer=ProducerIdentity(
                    producer_id=SOURCE.producer_id, trust=SOURCE.trust, actor_user_id="actor"
                ),
            ),
        )
    )
    result = evaluate_approval(PROJECT, RELEASE, GATE, (legacy,), as_of=NOW, known_at=NOW)
    assert result.configured.value is None
    assert result.effective.value is None


def test_inspectable_proposed_identity_and_runtime_cohorts_are_not_encoded_in_ids():
    normalized = normalize_approval(
        GATE,
        SOURCE,
        ApprovalConfiguredReceipt(**envelope(), configured=True),
        actor_user_id="actor",
    )
    assert normalized.receipt.source_id == SOURCE.source_id
    assert normalized.receipt.payload.gate_id == GATE.gate_id
    assert normalized.receipt.payload.tenant_id == TENANT
    assert normalized.receipt.payload.runtime_cohort == IDENTITY.cohort


def test_proposed_shared_schema_rejects_ambiguous_phases_and_unbound_usage():
    for changes in [
        dict(configured=True, effective=True),
        dict(tenant_id=TENANT, configured=True),
        dict(tenant_id=TENANT, runtime_cohort="blue"),
        dict(tenant_id=TENANT, runtime_cohort="blue", effective=True),
        dict(used=True),
    ]:
        with pytest.raises(ValidationError):
            ProposedApprovalPayload(gate_id=GATE.gate_id, **changes)


def config(*specs):
    return ConfigRecord(
        id=uuid4(),
        project_id=PROJECT,
        config=DeploymentPlaneConfig(dependencies=tuple(s.requirement for s in specs)),
        created_by="actor",
        ingested_at=NOW - timedelta(hours=1),
    )


def envelope(source=SOURCE, **changes):
    return (
        dict(
            project_id=PROJECT,
            release_id=RELEASE.id,
            identity=source.identity,
            source_id=source.source_id,
            source_event_id="sample-1",
            observed_at=NOW - timedelta(seconds=1),
        )
        | changes
    )


def record(normalized, **changes):
    return ObservationRecord(
        id=uuid4(),
        project_id=PROJECT,
        receipt=normalized.receipt,
        producer=normalized.producer,
        idempotency_key="key",
        content_hash="content",
        ingested_at=NOW,
        expires_at=NOW + timedelta(days=90),
    ).model_copy(update=changes)


def dependency_record(spec=SCHEMA, source=SOURCE, **changes):
    receipt = DependencyReceipt(
        **envelope(source),
        availability="available",
        observed_version="080",
        version_source="runtime",
    ).model_copy(update=changes)
    return record(normalize_dependency(spec, source, receipt, actor_user_id="actor"))


def assess(specs=(SCHEMA,), observations=(), **changes):
    return evaluate_dependencies(
        PROJECT, RELEASE, config(*specs), specs, observations, as_of=NOW, known_at=NOW, **changes
    )


@pytest.mark.parametrize(
    ("raw", "enabled"),
    [
        (None, False),
        ("", False),
        ("  ", False),
        ("*", True),
        (str(TENANT), True),
        (str(uuid4()), False),
        (f"{uuid4()}, {TENANT}", True),
        (f"{uuid4()},*", True),
    ],
)
def test_allowlist_is_only_configuration_not_effectiveness_or_usage(raw, enabled):
    assert approval_gate_configured(raw, TENANT) is enabled
    observation = record(
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalConfiguredReceipt(**envelope(), configured=enabled),
            actor_user_id="actor",
        )
    )
    result = evaluate_approval(PROJECT, RELEASE, GATE, (observation,), as_of=NOW, known_at=NOW)
    assert result.configured.value is enabled
    assert result.effective.value is None
    assert result.used.value is None
    assert result.policy_participation is None
    assert result.off_semantics == "bypass_approval_not_writeback"


@pytest.mark.parametrize("raw", ["not-a-uuid", "x" * 8193])
def test_invalid_allowlist_does_not_return_healthy_or_echo_input(raw):
    with pytest.raises(ValueError) as error:
        approval_gate_configured(raw, TENANT)
    assert raw not in str(error.value)


def test_three_approval_receipts_are_distinct_and_usage_requires_a_run():
    for receipt, field in [
        (ApprovalConfiguredReceipt(**envelope(), configured=True), "configured"),
        (
            ApprovalEffectiveReceipt(
                **envelope(), effective=True, observed_commit_sha=TARGET.commit_sha
            ),
            "effective",
        ),
        (
            ApprovalUsedReceipt(
                **envelope(), used=True, run_id="actual-run", observed_commit_sha=TARGET.commit_sha
            ),
            "used",
        ),
    ]:
        normalized = normalize_approval(GATE, SOURCE, receipt, actor_user_id="actor")
        payload = normalized.receipt.payload
        assert getattr(payload, field) is True
        assert (
            sum(getattr(payload, f) is not None for f in ("configured", "effective", "used")) == 1
        )
        assert payload.gate_id == GATE.gate_id
        assert normalized.receipt.observed_at == receipt.observed_at
    with pytest.raises(ValidationError):
        ApprovalUsedReceipt(**envelope(), used=True, observed_commit_sha=TARGET.commit_sha)
    with pytest.raises(ValidationError):
        ApprovalConfiguredReceipt(**envelope(), configured=True, effective=True)


def test_effective_off_bypasses_policy_but_does_not_claim_writeback_disabled():
    effective = record(
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalEffectiveReceipt(
                **envelope(), effective=False, observed_commit_sha=TARGET.commit_sha
            ),
            actor_user_id="actor",
        )
    )
    result = evaluate_approval(PROJECT, RELEASE, GATE, (effective,), as_of=NOW, known_at=NOW)
    assert result.policy_participation is False
    assert result.used.value is None


def test_usage_is_not_reused_for_another_run():
    used = record(
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalUsedReceipt(
                **envelope(), used=True, run_id="actual-run", observed_commit_sha=TARGET.commit_sha
            ),
            actor_user_id="actor",
        )
    )
    assert (
        evaluate_approval(
            PROJECT, RELEASE, GATE, (used,), run_id="actual-run", as_of=NOW, known_at=NOW
        ).used.value
        is True
    )
    assert (
        evaluate_approval(
            PROJECT, RELEASE, GATE, (used,), run_id="other-run", as_of=NOW, known_at=NOW
        ).used.value
        is None
    )
    assert (
        evaluate_approval(PROJECT, RELEASE, GATE, (used,), as_of=NOW, known_at=NOW).used.value
        is None
    )


def test_required_missing_and_optional_green_do_not_make_inventory_green():
    optional = SCHEMA.model_copy(
        update={
            "requirement": SCHEMA.requirement.model_copy(
                update={"dependency_id": "optional", "required": False}
            )
        }
    )
    result = assess((SCHEMA, optional), (dependency_record(optional),))
    assert result.verdict == "unknown"
    assert result.items[0].reason_code == "missing"
    assert result.items[1].verdict == "pass"
    assert assess((), ()).verdict == "unknown"


def test_revisions_and_explicit_saas_checks_without_inventing_versions():
    conf = SCHEMA.model_copy(
        update={
            "kind": "configuration_revision",
            "requirement": DependencyRequirement(
                dependency_id="configuration", category="runtime", expected_version="cfg-2"
            ),
        }
    )
    saas = DependencySpec(
        requirement=DependencyRequirement(dependency_id="mail", category="saas"),
        kind="saas_integration",
        identity=IDENTITY,
        sources=(SOURCE,),
    )
    obs = dependency_record(conf, observed_version="cfg-2")
    saas_obs = dependency_record(saas, observed_version=None, version_source="unknown")
    assert assess((conf, saas), (obs, saas_obs)).verdict == "pass"
    assert saas_obs.receipt.payload.observed_version is None
    assert assess((conf,), (dependency_record(conf, observed_version="cfg-1"),)).verdict == "fail"
    assert (
        assess(
            (conf,), (dependency_record(conf, observed_version=None, version_source="unknown"),)
        ).verdict
        == "unknown"
    )
    unregistered_config = config()
    result = evaluate_dependencies(
        PROJECT, RELEASE, unregistered_config, (conf,), (obs,), as_of=NOW, known_at=NOW
    )
    assert result.verdict == "unknown"


def test_deployment_success_is_not_service_readiness_or_runtime_acceptance():
    ready = DependencySpec(
        requirement=DependencyRequirement(
            dependency_id="api", category="runtime", endpoint="https://api.example.com/ready"
        ),
        kind="service_readiness",
        identity=IDENTITY,
        sources=(SOURCE,),
    )
    deployment = record(
        type(
            "Normalized",
            (),
            dict(
                receipt=ObservationInput(
                    release_id=RELEASE.id,
                    target=TARGET,
                    source_id=SOURCE.source_id,
                    source_event_id="deployment",
                    observed_at=NOW,
                    payload=DeploymentPayload(
                        deployment_id="deploy",
                        status="success",
                        reported_commit_sha=TARGET.commit_sha,
                    ),
                ),
                producer=ProducerIdentity(
                    producer_id=SOURCE.producer_id, trust=SOURCE.trust, actor_user_id="actor"
                ),
            ),
        )
    )
    assert assess((ready,), (deployment,)).verdict == "unknown"
    for sha, verdict in [(TARGET.commit_sha, "pass"), (None, "unknown"), ("b" * 40, "fail")]:
        receipt = ServiceReadinessReceipt(
            **envelope(),
            endpoint=ready.requirement.endpoint,
            readiness="ready",
            observed_commit_sha=sha,
            http_status=200,
        )
        observation = record(normalize_dependency(ready, SOURCE, receipt, actor_user_id="actor"))
        assert assess((ready,), (observation,)).verdict == verdict


def test_manual_provenance_stays_unknown_and_cannot_assert_observed_revision():
    manual = SOURCE.model_copy(update={"trust": "operator_reported"})
    spec = SCHEMA.model_copy(update={"sources": (manual,)})
    receipt = DependencyReceipt(**envelope(manual), availability="available")
    observation = record(normalize_dependency(spec, manual, receipt, actor_user_id="actor"))
    assert assess((spec,), (observation,)).verdict == "unknown"
    assert observation.producer.trust == "operator_reported"
    with pytest.raises(ValueError, match="Manual"):
        normalize_dependency(
            spec,
            manual,
            receipt.model_copy(update={"observed_version": "080", "version_source": "runtime"}),
            actor_user_id="actor",
        )


def test_fresh_conflicting_sources_and_staged_propagation_stay_unknown():
    second = SOURCE.model_copy(update={"source_id": "runtime-api-2"})
    spec = SCHEMA.model_copy(update={"sources": (SOURCE, second)})
    good = dependency_record(spec)
    bad = dependency_record(spec, second, observed_version="079")
    assert assess((spec,), (good,)).verdict == "unknown"
    result = assess((spec,), (good, bad))
    assert result.verdict == "unknown"
    assert result.items[0].reason_code == "conflicting"
    gate = GATE.model_copy(update={"sources": (SOURCE, second)})
    observations = tuple(
        record(
            normalize_approval(
                gate,
                source,
                ApprovalEffectiveReceipt(
                    **envelope(source), effective=enabled, observed_commit_sha=TARGET.commit_sha
                ),
                actor_user_id="actor",
            )
        )
        for source, enabled in [(SOURCE, True), (second, False)]
    )
    result = evaluate_approval(PROJECT, RELEASE, gate, observations, as_of=NOW, known_at=NOW)
    assert result.effective.reason_code == "conflicting"
    assert result.policy_participation is None


@pytest.mark.parametrize(
    "change",
    [
        {"project_id": "other-project"},
        {"receipt": None},
        {"producer": SOURCE},
    ],
)
def test_nonmatching_observation_scope_is_never_evidence(change):
    obs = dependency_record()
    if change.get("receipt", "not-none") is None:
        change = {"receipt": obs.receipt.model_copy(update={"release_id": uuid4()})}
    if "producer" in change:
        change = {"producer": obs.producer.model_copy(update={"producer_id": "wrong-producer"})}
    assert assess(observations=(obs.model_copy(update=change),)).verdict == "unknown"


@pytest.mark.parametrize(
    "target",
    [
        TARGET.model_copy(update={"environment": "production"}),
        TARGET.model_copy(update={"repository": "acme/other"}),
        TARGET.model_copy(update={"commit_sha": "b" * 40}),
        TARGET.model_copy(update={"service": "other"}),
    ],
)
def test_exact_target_and_normalized_source_binding(target):
    obs = dependency_record()
    assert (
        assess(
            observations=(
                obs.model_copy(
                    update={"receipt": obs.receipt.model_copy(update={"target": target})}
                ),
            )
        ).verdict
        == "unknown"
    )
    receipt = DependencyReceipt(
        **envelope(identity=IDENTITY.model_copy(update={"target": target})),
        availability="available",
    )
    with pytest.raises(ValueError, match="binding"):
        normalize_dependency(SCHEMA, SOURCE, receipt, actor_user_id="actor")
    other = SOURCE.model_copy(update={"identity": IDENTITY.model_copy(update={"target": target})})
    assert other.identity != SOURCE.identity


def test_as_of_known_at_expiry_and_latest_per_source_transitions():
    old = dependency_record(observed_version="079", observed_at=NOW - timedelta(minutes=2))
    later = dependency_record(observed_at=NOW - timedelta(minutes=1), source_event_id="sample-2")
    assert assess(observations=(old, later)).verdict == "pass"
    historical = evaluate_dependencies(
        PROJECT,
        RELEASE,
        config(SCHEMA),
        (SCHEMA,),
        (old, later),
        as_of=NOW - timedelta(seconds=90),
        known_at=NOW,
    )
    assert historical.verdict == "fail"
    assert (
        assess(
            observations=(later.model_copy(update={"ingested_at": NOW + timedelta(seconds=1)}),)
        ).verdict
        == "unknown"
    )
    assert (
        assess(
            observations=(
                later.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}),
            )
        ).verdict
        == "unknown"
    )
    assert (
        assess(observations=(dependency_record(observed_at=NOW - timedelta(hours=1)),))
        .items[0]
        .reason_code
        == "stale"
    )
    tied = dependency_record(observed_version="079", source_event_id="different-event")
    assert assess(observations=(dependency_record(), tied)).items[0].reason_code == "conflicting"


def test_unknown_transition_masks_an_earlier_pass():
    previous = dependency_record(observed_at=NOW - timedelta(minutes=2))
    unknown = dependency_record(
        observed_at=NOW - timedelta(minutes=1),
        source_event_id="sample-2",
        availability="unknown",
        observed_version=None,
        version_source="unknown",
    )
    assert assess(observations=(previous, unknown)).verdict == "unknown"


def test_wrong_source_and_runtime_sha_cannot_be_approval_evidence():
    with pytest.raises(ValueError, match="runtime"):
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalEffectiveReceipt(**envelope(), effective=True, observed_commit_sha="b" * 40),
            actor_user_id="actor",
        )
    with pytest.raises(ValueError, match="binding"):
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalConfiguredReceipt(**envelope(source_id="other"), configured=True),
            actor_user_id="actor",
        )
    with pytest.raises(ValidationError):
        ApprovalRequirement(
            gate_id="approval",
            identity=RuntimeIdentity(target=TARGET, cohort="blue"),
            sources=(SOURCE,),
        )


def test_bounds_and_inventory_validation():
    with pytest.raises(ValidationError):
        DependencySpec(
            requirement=DependencyRequirement(dependency_id="schema", category="database"),
            kind="schema_revision",
            identity=IDENTITY,
            sources=(SOURCE,),
        )
    with pytest.raises(ValidationError):
        DependencySpec(
            requirement=SCHEMA.requirement,
            kind="saas_integration",
            identity=IDENTITY,
            sources=(SOURCE,),
        )
    with pytest.raises(ValidationError):
        DependencyReceipt(**envelope(), availability="available", raw_payload={"meta": "forbidden"})
    with pytest.raises(ValueError, match="timezone"):
        evaluate_dependencies(
            PROJECT, RELEASE, config(SCHEMA), (SCHEMA,), (), as_of=datetime.now(), known_at=NOW
        )


async def test_history_pagination_uses_fixed_boundaries_and_never_passes_truncated_history():
    observation = dependency_record()
    repo = AsyncMock(spec=DeploymentPlaneRepository)
    repo.get_release.return_value = RELEASE
    repo.get_config.return_value = config(SCHEMA)
    repo.list_observations.side_effect = [
        ObservationPage(items=(observation,), next_before=3),
        ObservationPage(items=(), next_before=None),
    ]
    ledger = DependencyLedger(repo)
    result = await ledger.dependency_view(
        PROJECT, "actor", RELEASE.id, (SCHEMA,), as_of=NOW, known_at=NOW
    )
    assert result.verdict == "pass"
    calls = repo.list_observations.call_args_list
    assert calls[0].kwargs == dict(
        release_id=RELEASE.id, limit=100, before=None, as_of=NOW, known_at=NOW
    )
    assert calls[1].kwargs == dict(
        release_id=RELEASE.id, limit=100, before=3, as_of=NOW, known_at=NOW
    )
    repo.list_observations.side_effect = None
    repo.list_observations.return_value = ObservationPage(items=(observation,), next_before=3)
    result = await ledger.dependency_view(
        PROJECT, "actor", RELEASE.id, (SCHEMA,), as_of=NOW, known_at=NOW, max_pages=1
    )
    assert result.verdict == "unknown"
    assert result.items[0].reason_code == "history_incomplete"
    for pages in (0, 101):
        with pytest.raises(ValueError, match="bounded"):
            await ledger.dependency_view(PROJECT, "actor", RELEASE.id, (SCHEMA,), max_pages=pages)


async def test_authenticated_append_does_not_accept_an_unregistered_dependency():
    repo = AsyncMock(spec=DeploymentPlaneRepository)
    repo.get_config.return_value = config()
    ledger = DependencyLedger(repo)
    receipt = DependencyReceipt(**envelope(), availability="available")
    with pytest.raises(ValueError, match="inventory"):
        await ledger.append_dependency(PROJECT, "actor", SCHEMA, SOURCE, receipt)
    repo.authorize.assert_awaited_once_with(PROJECT, "actor", write=True)
    repo.append_observation.assert_not_called()
    with pytest.raises(ValueError, match="project"):
        await ledger.append_dependency("other-project", "actor", SCHEMA, SOURCE, receipt)


async def test_approval_ledger_calls_are_scoped_and_truncated_views_stay_unknown():
    repo = AsyncMock(spec=DeploymentPlaneRepository)
    ledger = DependencyLedger(repo)
    receipt = ApprovalConfiguredReceipt(**envelope(), configured=True)
    await ledger.append_approval(PROJECT, "actor", GATE, SOURCE, receipt)
    repo.authorize.assert_awaited_once_with(PROJECT, "actor", write=True)
    call = repo.append_observation.call_args
    assert call.args[:2] == (PROJECT, "actor")
    assert call.kwargs["producer"].actor_user_id == "actor"
    assert call.args[2].target == TARGET
    observation = record(normalize_approval(GATE, SOURCE, receipt, actor_user_id="actor"))
    repo.get_release.return_value = RELEASE
    repo.get_config.return_value = config()
    repo.list_observations.return_value = ObservationPage(items=(observation,), next_before=10)
    result = await ledger.approval_view(
        PROJECT, "actor", RELEASE.id, GATE, as_of=NOW, known_at=NOW, max_pages=1
    )
    assert result.configured.value is None
    assert result.effective.value is None
    assert result.configured.reason_code == "history_incomplete"


@pytest.mark.skipif(
    not os.getenv("DEPLOYMENT_PLANE_TEST_DSN"), reason="Requires explicit local DSN"
)
async def test_real_ledger_immutable_dependency_history_and_scoped_authorization(db):
    project, actor = "project-a", "owner"
    repo = DeploymentPlaneRepository(db)
    ledger = DependencyLedger(repo)
    release = await repo.create_release(project, actor, release_input())
    source = SOURCE.model_copy(update={"project_id": project})
    spec = SCHEMA.model_copy(update={"sources": (source,)})
    await repo.append_config(
        project, actor, DeploymentPlaneConfig(dependencies=(spec.requirement,))
    )
    now = datetime.now(UTC)
    first = DependencyReceipt(
        **envelope(
            source,
            project_id=project,
            release_id=release.id,
            observed_at=now - timedelta(seconds=20),
        ),
        availability="available",
        observed_version="079",
        version_source="runtime",
    )
    stored = await ledger.append_dependency(project, actor, spec, source, first)
    retry = await ledger.append_dependency(project, actor, spec, source, first)
    assert stored.id == retry.id
    assert stored.ingested_at == retry.ingested_at
    with pytest.raises(ReceiptConflictError):
        await ledger.append_dependency(
            project, actor, spec, source, first.model_copy(update={"observed_version": "080"})
        )
    second = first.model_copy(
        update={
            "source_event_id": "next-event",
            "observed_version": "080",
            "observed_at": now - timedelta(seconds=10),
        }
    )
    later = await ledger.append_dependency(project, actor, spec, source, second)
    assert later.id != stored.id
    assert (await ledger.dependency_view(project, actor, release.id, (spec,))).verdict == "pass"
    assert (
        await ledger.dependency_view(
            project, actor, release.id, (spec,), as_of=now - timedelta(seconds=15)
        )
    ).verdict == "fail"
    assert (
        await ledger.dependency_view(
            project, actor, release.id, (spec,), known_at=stored.ingested_at
        )
    ).verdict == "fail"
    page = await ledger.history(project, actor, release.id, limit=1)
    assert page.items[0].id == later.id
    assert page.next_before is not None
    next_page = await ledger.history(project, actor, release.id, limit=1, before=page.next_before)
    assert next_page.items[0].id == stored.id
    for reader in ("outsider",):
        with pytest.raises(PlaneAccessDeniedError):
            await ledger.history(project, reader, release.id)
    for writer in ("viewer", "editor", "outsider"):
        with pytest.raises(PlaneAccessDeniedError):
            await ledger.append_dependency(project, writer, spec, source, second)
    with pytest.raises(ValueError):
        await ledger.append_dependency(
            project,
            actor,
            spec,
            source,
            second.model_copy(
                update={
                    "identity": IDENTITY.model_copy(
                        update={"target": TARGET.model_copy(update={"environment": "production"})}
                    )
                }
            ),
        )


def test_distinct_cohort_partial_propagation_and_known_time_are_inspectable():
    green = SOURCE.model_copy(
        update={
            "source_id": "runtime-green",
            "identity": IDENTITY.model_copy(update={"cohort": "green"}),
        }
    )
    requirement = GATE.model_copy(update={"sources": (SOURCE, green)})
    observations = tuple(
        record(
            normalize_approval(
                requirement,
                source,
                ApprovalEffectiveReceipt(
                    **envelope(source), effective=True, observed_commit_sha=TARGET.commit_sha
                ),
                actor_user_id="actor",
            )
        )
        for source in (SOURCE, green)
    )
    result = evaluate_approval(
        PROJECT, RELEASE, requirement, observations[:1], as_of=NOW, known_at=NOW
    )
    assert result.effective.value is None
    assert result.cohorts[0].effective.value is True
    assert result.cohorts[1].identity.cohort == "green"
    assert result.cohorts[1].effective.value is None
    assert (
        evaluate_approval(
            PROJECT, RELEASE, requirement, observations, as_of=NOW, known_at=NOW
        ).effective.value
        is True
    )
    delayed = green.model_copy(update={"registered_at": NOW + timedelta(seconds=1)})
    late_requirement = requirement.model_copy(update={"sources": (SOURCE, delayed)})
    assert (
        evaluate_approval(
            PROJECT, RELEASE, late_requirement, observations, as_of=NOW, known_at=NOW
        ).effective.value
        is None
    )


def test_optional_spec_cannot_downgrade_a_required_stored_prerequisite():
    optional = SCHEMA.model_copy(
        update={"requirement": SCHEMA.requirement.model_copy(update={"required": False})}
    )
    good = DependencySpec(
        requirement=DependencyRequirement(dependency_id="mail", category="saas"),
        kind="saas_integration",
        identity=IDENTITY,
        sources=(SOURCE,),
    )
    stored = config(SCHEMA, good)
    result = evaluate_dependencies(
        PROJECT,
        RELEASE,
        stored,
        (optional, good),
        (dependency_record(good, observed_version=None, version_source="unknown"),),
        as_of=NOW,
        known_at=NOW,
    )
    assert result.verdict == "unknown"
    assert result.items[0].required is True


def test_conflicting_observed_revisions_do_not_collapse_into_the_same_failed_verdict():
    second = SOURCE.model_copy(update={"source_id": "runtime-other"})
    spec = SCHEMA.model_copy(update={"sources": (SOURCE, second)})
    result = assess(
        (spec,),
        (
            dependency_record(spec, observed_version="079"),
            dependency_record(spec, second, observed_version="081"),
        ),
    )
    assert result.verdict == "unknown"
    assert result.items[0].reason_code == "conflicting"


def test_configured_effective_disagreement_reports_propagation_unknown():
    observations = tuple(
        record(normalize_approval(GATE, SOURCE, receipt, actor_user_id="actor"))
        for receipt in (
            ApprovalConfiguredReceipt(**envelope(), configured=True),
            ApprovalEffectiveReceipt(
                **envelope(), effective=False, observed_commit_sha=TARGET.commit_sha
            ),
        )
    )
    result = evaluate_approval(PROJECT, RELEASE, GATE, observations, as_of=NOW, known_at=NOW)
    assert result.configured.value is True
    assert result.effective.value is False
    assert result.propagation.verdict == "unknown"
    assert result.propagation.reason_code == "conflicting"
    assert result.used.value is None


def test_approval_historical_and_delayed_ingestion_transitions_are_original_time_scoped():
    old = record(
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalEffectiveReceipt(
                **envelope(observed_at=NOW - timedelta(minutes=2)),
                effective=False,
                observed_commit_sha=TARGET.commit_sha,
            ),
            actor_user_id="actor",
        )
    )
    later = record(
        normalize_approval(
            GATE,
            SOURCE,
            ApprovalEffectiveReceipt(
                **envelope(observed_at=NOW - timedelta(minutes=1), source_event_id="later"),
                effective=True,
                observed_commit_sha=TARGET.commit_sha,
            ),
            actor_user_id="actor",
        )
    )
    assert (
        evaluate_approval(
            PROJECT, RELEASE, GATE, (old, later), as_of=NOW, known_at=NOW
        ).effective.value
        is True
    )
    assert (
        evaluate_approval(
            PROJECT, RELEASE, GATE, (old, later), as_of=NOW - timedelta(seconds=90), known_at=NOW
        ).effective.value
        is False
    )
    late_ingestion = later.model_copy(update={"ingested_at": NOW + timedelta(seconds=1)})
    assert (
        evaluate_approval(
            PROJECT, RELEASE, GATE, (old, late_ingestion), as_of=NOW, known_at=NOW
        ).effective.value
        is False
    )
    assert (
        evaluate_approval(
            PROJECT, RELEASE, GATE, (old, later), as_of=NOW + timedelta(hours=1), known_at=NOW
        ).effective.value
        is None
    )


def test_freshness_boundary_and_wrong_source_trust_or_project_are_unknown():
    observation = dependency_record(observed_at=NOW - timedelta(seconds=900))
    assert assess(observations=(observation,)).verdict == "pass"
    assert (
        assess(observations=(dependency_record(observed_at=NOW - timedelta(seconds=901)),)).verdict
        == "unknown"
    )
    for changes in ({"source_id": "other-source"}, {"release_id": None, "target": None}):
        wrong = observation.model_copy(
            update={"receipt": observation.receipt.model_copy(update=changes)}
        )
        assert assess(observations=(wrong,)).verdict == "unknown"
    wrong_trust = observation.model_copy(
        update={"producer": observation.producer.model_copy(update={"trust": "derived"})}
    )
    assert assess(observations=(wrong_trust,)).verdict == "unknown"
    assert (
        evaluate_dependencies(
            "different", RELEASE, config(SCHEMA), (SCHEMA,), (observation,), as_of=NOW, known_at=NOW
        ).verdict
        == "unknown"
    )
