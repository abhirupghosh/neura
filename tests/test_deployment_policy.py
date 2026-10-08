from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import permutations
from uuid import uuid4

import pytest

from neura.deployment_plane.models import (
    ApprovalPayload,
    CanaryPayload,
    CanaryRuntimeVersion,
    CanaryStep,
    CIPayload,
    DependencyPayload,
    DeploymentPayload,
    EvidenceTarget,
    FeaturePayload,
    ObservationInput,
    ObservationRecord,
    ProducerIdentity,
    ProviderSyncPayload,
    ReleaseManifest,
    ReleaseRecord,
    RepositoryCommit,
    RuntimeVersionPayload,
)
from neura.deployment_plane.policy import PolicyAssessment, PolicyDefinition, evaluate_release

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
TARGET = EvidenceTarget(
    repository="example/backend", commit_sha="a" * 40, service="api", environment="preview"
)


def test_incomplete_history_cannot_allow_any_target(release, policy):
    result = evaluate_release(
        release, preview_evidence(release), policy, evaluated_at=NOW, evidence_complete=False
    )
    assert result.decision == "insufficient_evidence"
    assert result.services
    assert all(service.decision != "would_allow" for service in result.services)
    assert all(
        any(rule.reason_code == "history_incomplete" for rule in service.rules)
        for service in result.services
    )


@pytest.mark.parametrize("global_failure", ["limit", "conflict", "manifest", "release_knowledge"])
def test_global_input_rules_propagate_to_every_target(release, policy, global_failure):
    records = preview_evidence(release)
    if global_failure == "limit":
        records *= 2501
    elif global_failure == "conflict":
        records.append(records[0].model_copy(update={"content_hash": "different"}))
    elif global_failure == "manifest":
        release = release.model_copy(update={"manifest_hash": "b" * 64})
    else:
        release = release.model_copy(update={"created_at": NOW + timedelta(seconds=1)})
    result = evaluate_release(release, records, policy, evaluated_at=NOW, evidence_complete=True)
    assert result.decision == "insufficient_evidence"
    assert result.rules
    if global_failure == "manifest":
        assert result.services == ()
    else:
        assert result.services
    assert all(service.decision != "would_allow" for service in result.services)
    assert all(set(result.rules).issubset(service.rules) for service in result.services)


@pytest.fixture
def release():
    manifest = ReleaseManifest(
        repositories=(
            RepositoryCommit(repository=TARGET.repository, commit_sha=TARGET.commit_sha),
        ),
        services=(TARGET,),
    )
    return ReleaseRecord(
        id=uuid4(),
        project_id="project",
        name="candidate",
        manifest_hash=manifest.digest(),
        manifest=manifest,
        created_by="actor",
        created_at=NOW - timedelta(hours=1),
    )


@pytest.fixture
def policy():
    return {
        "policy_id": "release-safety",
        "version": "v1",
        "source_reference": "approved-config-v1",
        "project_id": "project",
        "environment": "preview",
        "freshness_seconds": 300,
        "services": [
            {
                "service": "api",
                "repository": "example/backend",
                "github_checks": {
                    "source": {"source_id": "github", "producer_id": "collector-github"},
                    "workflows": ["tests"],
                },
                "github_statuses": {
                    "source": {
                        "source_id": "github-statuses",
                        "producer_id": "collector-github-statuses",
                    },
                    "workflows": ["github.combined-status"],
                },
                "railway_source": {"source_id": "railway", "producer_id": "collector-railway"},
            }
        ],
    }


def record(release, payload, *, observed_at=NOW, target=None, source=None, trust=None, **extra):
    provider = getattr(payload, "provider", None)
    source = source or provider or payload.kind
    return ObservationRecord(
        id=uuid4(),
        project_id=release.project_id,
        receipt=ObservationInput(
            release_id=release.id,
            target=target or release.manifest.services[0],
            source_id=source,
            source_event_id=str(uuid4()),
            observed_at=observed_at,
            payload=payload,
        ),
        producer=ProducerIdentity(
            producer_id=f"collector-{source}",
            trust=trust or "provider_authenticated",
            actor_user_id="actor",
        ),
        idempotency_key=str(uuid4()),
        content_hash=str(uuid4()),
        ingested_at=observed_at,
        expires_at=NOW + timedelta(days=1),
        **extra,
    )


def preview_evidence(release):
    return [
        record(release, ProviderSyncPayload(provider="github", outcome="complete")),
        record(release, ProviderSyncPayload(provider="railway", outcome="complete")),
        record(
            release,
            CIPayload(
                run_id="run-1",
                workflow="tests",
                status="completed",
                conclusion="success",
                reported_commit_sha=TARGET.commit_sha,
            ),
        ),
        record(
            release,
            DeploymentPayload(
                deployment_id="deploy-1",
                status="success",
                reported_commit_sha=TARGET.commit_sha,
            ),
        ),
        record(
            release,
            ProviderSyncPayload(provider="github", outcome="complete"),
            source="github-statuses",
        ),
        record(
            release,
            CIPayload(
                run_id="status",
                workflow="github.combined-status",
                status="completed",
                conclusion="success",
                reported_commit_sha=TARGET.commit_sha,
            ),
            source="github-statuses",
        ),
    ]


def assess(release, observations, policy, **kwargs):
    return evaluate_release(
        release,
        observations,
        policy,
        evaluated_at=NOW,
        evidence_complete=True,
        **kwargs,
    )


def test_explicit_preview_policy_allows_only_ci_and_deployment_evidence(release, policy):
    result = assess(release, preview_evidence(release), policy)
    assert result.decision == "would_allow"
    assert result.posture == "advisory"
    assert result.policy.version == "v1"
    assert result.evaluated_at == NOW
    assert result.manifest_hash == release.manifest_hash


@pytest.mark.parametrize("policy", [None, {}, {"services": []}])
def test_absent_or_invalid_policy_is_insufficient(release, policy):
    assert assess(release, preview_evidence(release), policy).decision == "insufficient_evidence"


def test_missing_feed_is_absence_not_a_genuine_failure(release, policy):
    observations = preview_evidence(release)[1:]
    result = assess(release, observations, policy)
    assert result.decision == "insufficient_evidence"
    assert any(rule.reason_code == "evidence_missing" for rule in result.services[0].rules)


def test_known_ci_failure_blocks_even_with_unavailable_provider_feed(release, policy):
    observations = preview_evidence(release)
    observations[0] = record(release, ProviderSyncPayload(provider="github", outcome="unavailable"))
    observations[2] = record(
        release,
        CIPayload(
            run_id="run-1",
            workflow="tests",
            status="completed",
            conclusion="failure",
            reported_commit_sha=TARGET.commit_sha,
        ),
    )
    assert assess(release, observations, policy).decision == "would_block"


def test_incomplete_history_cannot_allow(release, policy):
    result = evaluate_release(release, preview_evidence(release), policy, evaluated_at=NOW)
    assert result.decision == "insufficient_evidence"


def test_other_release_receipts_do_not_count(release, policy):
    other = release.model_copy(update={"id": uuid4()})
    assert assess(release, preview_evidence(other), policy).decision == "insufficient_evidence"


@pytest.fixture
def runtime_case(release, policy):
    target = TARGET.model_copy(update={"environment": "preprod"})
    manifest = release.manifest.model_copy(update={"services": (target,)})
    release = release.model_copy(update={"manifest": manifest, "manifest_hash": manifest.digest()})
    policy["environment"] = "preprod"
    service = policy["services"][0]
    service["runtime"] = {
        "source": {"source_id": "runtime", "producer_id": "collector-runtime"},
        "endpoints": ["https://api.example.com/version"],
    }
    service["canary"] = {
        "source": {"source_id": "canary", "producer_id": "collector-canary"},
        "definition_version": "v1",
        "definition_digest": "d" * 64,
        "identity_reference": "synthetic-identity",
        "fixture_reference": "isolated-ticket",
        "runtime_services": ["api"],
        "window_seconds": 900,
        "freshness_seconds": 90,
        "bake_seconds": 60,
        "minimum_runs": 2,
        "minimum_spacing_seconds": 60,
        "minimum_duration_ms": 3,
        "consecutive_failure_limit": 1,
    }
    return release, policy


def runtime_record(release, *, sha=TARGET.commit_sha, readiness="ready", **kwargs):
    endpoint = kwargs.pop("endpoint", "https://api.example.com/version")
    return record(
        release,
        RuntimeVersionPayload(endpoint=endpoint, readiness=readiness, observed_commit_sha=sha),
        source="runtime",
        trust="runtime_probe",
        **kwargs,
    )


def legacy_canary(release, *, verdict="pass", **kwargs):
    steps = tuple(
        CanaryStep(step=step, verdict=verdict, duration_ms=10)
        for step in ("sign_in", "feed_tickets", "fixture_ticket")
    )
    return record(
        release,
        CanaryPayload(
            run_id="legacy",
            verdict=verdict,
            steps=steps,
            identity_reference="synthetic-identity",
            fixture_reference="isolated-ticket",
        ),
        source="canary",
        trust="runtime_probe",
        **kwargs,
    )


def rule(result, rule_id):
    return next(item for item in result.services[0].rules if item.rule_id == rule_id)


def test_tagged_passing_canary_and_separate_probe_never_prove_runtime(runtime_case):
    release, policy = runtime_case
    observations = preview_evidence(release) + [runtime_record(release), legacy_canary(release)]
    result = assess(release, observations, policy)
    assert result.decision == "insufficient_evidence"
    assert rule(result, "runtime").verdict == "pass"
    assert rule(result, "canary").reason_code == "canary_definition_unproven"
    assert PolicyAssessment.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize(
    "sha,readiness,expected",
    [
        ("b" * 40, "ready", "fail"),
        (TARGET.commit_sha, "not_ready", "fail"),
        (None, "ready", "insufficient"),
        (TARGET.commit_sha, "unknown", "insufficient"),
    ],
)
def test_runtime_observation_not_provider_success_determines_acceptance(
    runtime_case,
    sha,
    readiness,
    expected,
):
    release, policy = runtime_case
    result = assess(
        release,
        preview_evidence(release)
        + [
            runtime_record(
                release,
                sha=sha,
                readiness=readiness,
            )
        ],
        policy,
    )
    assert rule(result, "runtime").verdict == expected
    assert result.decision == ("would_block" if expected == "fail" else "insufficient_evidence")


def test_missing_other_runtime_endpoint_does_not_hide_known_failure(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["runtime"]["endpoints"].append("https://worker.example.com/version")
    result = assess(release, [runtime_record(release, readiness="not_ready")], policy)
    assert result.decision == "would_block"
    assert rule(result, "runtime").reason_code == "runtime_not_ready"


def test_rollout_disagreement_is_conflicting_not_arbitrary_latest(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["runtime"]["endpoints"].append("https://worker.example.com/version")
    records = [
        runtime_record(release),
        runtime_record(
            release,
            sha="b" * 40,
            endpoint="https://worker.example.com/version",
        ),
    ]
    result = assess(release, records, policy)
    assert result.decision == "insufficient_evidence"
    assert rule(result, "runtime").reason_code == "runtime_rollout_disagreement"


@pytest.mark.parametrize("change", ["project", "service", "repo", "environment", "sha"])
def test_exact_candidate_scope(release, policy, change):
    observations = preview_evidence(release)
    for index, item in enumerate(observations):
        if change == "project":
            observations[index] = item.model_copy(update={"project_id": "elsewhere"})
        else:
            fields = {
                "service": {"service": "other"},
                "repo": {"repository": "elsewhere/backend"},
                "environment": {"environment": "production"},
                "sha": {"commit_sha": "b" * 40},
            }[change]
            receipt = item.receipt.model_copy(update={"target": TARGET.model_copy(update=fields)})
            observations[index] = item.model_copy(update={"receipt": receipt})
    result = assess(release, observations, policy)
    assert result.decision == "insufficient_evidence"
    assert result.input_evidence_ids == ()


@pytest.mark.parametrize("change", ["operator", "producer", "source"])
def test_source_producer_and_authority_are_not_caller_claims(release, policy, change):
    observations = preview_evidence(release)
    for index, item in enumerate(observations):
        if change == "source":
            item = item.model_copy(
                update={"receipt": item.receipt.model_copy(update={"source_id": "other"})}
            )
        else:
            field = (
                {"trust": "operator_reported"} if change == "operator" else {"producer_id": "other"}
            )
            item = item.model_copy(update={"producer": item.producer.model_copy(update=field)})
        observations[index] = item
    assert assess(release, observations, policy).decision == "insufficient_evidence"


@pytest.mark.parametrize("outcome", ["partial", "unavailable", "unauthorized", "rate_limited"])
def test_noncomplete_provider_sync_is_not_green(release, policy, outcome):
    observations = preview_evidence(release)
    observations[0] = record(release, ProviderSyncPayload(provider="github", outcome=outcome))
    result = assess(release, observations, policy)
    assert result.decision == "insufficient_evidence"
    assert rule(result, "sync.github.checks").verdict == "unknown"


@pytest.mark.parametrize(
    "conclusion", ["cancelled", "skipped", "neutral", "action_required", "unknown"]
)
def test_complete_ci_without_success_is_not_green(release, policy, conclusion):
    observations = preview_evidence(release)
    observations[2] = record(
        release,
        CIPayload(
            run_id="run",
            workflow="tests",
            status="completed",
            conclusion=conclusion,
            reported_commit_sha=TARGET.commit_sha,
        ),
    )
    assert assess(release, observations, policy).decision == "insufficient_evidence"


@pytest.mark.parametrize("conclusion", ["failure", "timed_out"])
def test_known_ci_failures_block(release, policy, conclusion):
    observations = preview_evidence(release)
    observations[2] = record(
        release,
        CIPayload(
            run_id="run",
            workflow="tests",
            status="completed",
            conclusion=conclusion,
            reported_commit_sha=TARGET.commit_sha,
        ),
    )
    assert assess(release, observations, policy).decision == "would_block"


def test_stale_provider_success_is_unknown(release, policy):
    observations = preview_evidence(release)
    observations[0] = record(
        release,
        ProviderSyncPayload(provider="github", outcome="complete"),
        observed_at=NOW - timedelta(seconds=301),
    )
    assert rule(assess(release, observations, policy), "sync.github.checks").verdict == "unknown"


def test_historical_knowledge_boundary_and_expiry(release, policy):
    records = preview_evidence(release)
    records[0] = records[0].model_copy(update={"ingested_at": NOW + timedelta(seconds=1)})
    assert assess(release, records, policy).decision == "insufficient_evidence"
    assert (
        assess(release, records, policy, known_at=NOW + timedelta(seconds=1)).decision
        == "would_allow"
    )
    records[0] = records[0].model_copy(update={"expires_at": NOW})
    assert (
        assess(release, records, policy, known_at=NOW + timedelta(seconds=1)).decision
        == "insufficient_evidence"
    )


def test_observation_and_policy_provenance_is_order_independent(release, policy):
    observations = preview_evidence(release)
    expected = assess(release, observations, policy)
    for ordering in permutations(observations):
        assert assess(release, ordering, policy) == expected
    duplicate = assess(release, observations + [observations[0]], policy)
    assert duplicate == expected
    changed = deepcopy(policy)
    changed["version"] = "v2"
    assert assess(release, observations, changed).policy.digest != expected.policy.digest


def test_same_id_conflicting_content_never_allows(release, policy):
    observations = preview_evidence(release)
    conflict = observations[0].model_copy(update={"content_hash": "different"})
    result = assess(release, observations + [conflict] * 101, policy)
    assert result.decision == "insufficient_evidence"
    assert len(result.rules) == 1
    assert result.rules[0].reason_code == "observation_identity_conflict"


def test_explicit_bounded_history_required(release, policy):
    observations = preview_evidence(release)
    assert assess(release, observations * 2501, policy).decision == "insufficient_evidence"


def test_policy_instances_revalidate_instead_of_model_copy_bypass(release, policy):
    typed = PolicyDefinition.model_validate(policy).model_copy(update={"services": ()})
    assert assess(release, preview_evidence(release), typed).decision == "insufficient_evidence"


def test_policy_must_explicitly_cover_every_manifest_service(release, policy):
    second = TARGET.model_copy(update={"service": "worker"})
    manifest = release.manifest.model_copy(update={"services": (TARGET, second)})
    release = release.model_copy(update={"manifest": manifest, "manifest_hash": manifest.digest()})
    assert assess(release, preview_evidence(release), policy).decision == "insufficient_evidence"
    worker_policy = deepcopy(policy["services"][0])
    worker_policy["service"] = "worker"
    policy["services"].append(worker_policy)
    result = assess(release, preview_evidence(release), policy)
    assert result.services[0].decision == "would_allow"
    assert result.services[1].decision == "insufficient_evidence"
    assert result.decision == "insufficient_evidence"


@pytest.mark.parametrize(
    "field,value",
    [
        ("environment", "production"),
        ("freshness_seconds", True),
        ("freshness_seconds", 0),
        ("project_id", "other"),
        ("version", ""),
        ("arbitrary", "metadata"),
    ],
)
def test_invalid_or_mismatched_policy_fails_closed(release, policy, field, value):
    policy[field] = value
    assert assess(release, preview_evidence(release), policy).decision == "insufficient_evidence"


def test_approval_used_absence_is_not_failure_or_universal_approval(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["approval"] = {
        "gate_id": "tenant-cohort-gate",
        "tenant_id": str(uuid4()),
        "runtime_cohort": "cohort",
        "trust": "runtime_probe",
        "source": {"source_id": "approval", "producer_id": "collector-approval"},
        "expected_configured": True,
        "expected_effective": True,
    }
    observations = [
        record(
            release,
            ApprovalPayload(gate_id="tenant-cohort-gate", configured=True),
            trust="runtime_probe",
        ),
        record(
            release,
            ApprovalPayload(gate_id="tenant-cohort-gate", effective=True),
            trust="runtime_probe",
        ),
    ]
    result = assess(release, observations, policy)
    assert result.services[0].approval.used is None
    assert rule(result, "approval.configured").reason_code == "approval_scope_unproven"
    assert rule(result, "approval.effective").reason_code == "approval_scope_unproven"
    assert not any(item.verdict == "fail" for item in result.services[0].rules)


def test_gate_on_without_effective_fact_is_insufficient(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["approval"] = {
        "gate_id": "gate",
        "tenant_id": str(uuid4()),
        "runtime_cohort": "cohort",
        "trust": "runtime_probe",
        "source": {"source_id": "approval", "producer_id": "collector-approval"},
        "expected_configured": True,
        "expected_effective": True,
    }
    result = assess(
        release,
        [record(release, ApprovalPayload(gate_id="gate", configured=True), trust="runtime_probe")],
        policy,
    )
    assert rule(result, "approval.configured").verdict == "unknown"
    assert rule(result, "approval.effective").verdict == "unknown"


@pytest.mark.parametrize(
    "availability,version,provenance,expected",
    [
        ("unavailable", None, "unknown", "fail"),
        ("unknown", None, "unknown", "unknown"),
        ("available", None, "unknown", "insufficient"),
        ("available", "v2", "runtime", "fail"),
        ("available", "v1", "provider_reported", "insufficient"),
        ("available", "v1", "runtime", "pass"),
    ],
)
def test_explicit_dependency_inventory_and_versions(
    runtime_case, availability, version, provenance, expected
):
    release, policy = runtime_case
    policy["services"][0]["dependencies"] = [
        {
            "dependency_id": "schema",
            "trust": "runtime_probe",
            "source": {"source_id": "dependency", "producer_id": "collector-dependency"},
            "expected_version": "v1",
            "version_source": "runtime",
        }
    ]
    observations = [
        record(
            release,
            DependencyPayload(
                dependency_id="schema",
                availability=availability,
                observed_version=version,
                version_source=provenance,
            ),
            trust="runtime_probe",
        )
    ]
    assert rule(assess(release, observations, policy), "dependency.0").verdict == expected


def test_feature_pass_does_not_prove_read_journey(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["features"] = [
        {
            "feature_key": "feed",
            "source": {"source_id": "feature", "producer_id": "collector-feature"},
            "expected_enabled": True,
        }
    ]
    observations = [
        record(release, FeaturePayload(feature_key="feed", enabled=True), trust="runtime_probe")
    ]
    result = assess(release, observations, policy)
    assert rule(result, "feature.0").verdict == "pass"
    assert rule(result, "canary").verdict == "insufficient"


def proposed_canary(
    release,
    *,
    seconds=0,
    verdict="pass",
    run_id=None,
    definition="v1",
    sha=None,
    correlation=None,
    proof=True,
    duration=10,
    identity="synthetic-identity",
):
    run_id = run_id or f"run-{seconds}"
    target = release.manifest.services[0]
    payload = CanaryPayload(
        run_id=run_id,
        definition_version=definition,
        definition_digest="d" * 64 if definition else None,
        verdict=verdict,
        identity_reference=identity,
        fixture_reference="isolated-ticket",
        steps=tuple(
            CanaryStep(step=step, verdict=verdict, duration_ms=duration)
            for step in ("sign_in", "feed_tickets", "fixture_ticket")
        ),
        runtime_versions=(
            CanaryRuntimeVersion(
                repository=target.repository,
                service=target.service,
                observed_commit_sha=sha or target.commit_sha,
                request_correlation=correlation or run_id,
            ),
        )
        if proof
        else (),
    )
    return record(
        release, payload, observed_at=NOW - timedelta(seconds=seconds), trust="runtime_probe"
    )


def proposed_evidence(release):
    return preview_evidence(release) + [
        runtime_record(release),
        proposed_canary(release, seconds=60),
        proposed_canary(release),
    ]


def test_proposed_candidate_window_meets_all_explicit_requirements(runtime_case):
    release, policy = runtime_case
    observations = proposed_evidence(release)
    original = tuple(item.model_dump_json() for item in observations)
    result = assess(release, observations, policy)
    assert result.decision == "would_allow"
    assert rule(result, "canary").sample_count == 2
    assert rule(result, "canary").consecutive_failures == 0
    assert tuple(item.model_dump_json() for item in observations) == original


@pytest.mark.parametrize("status", [100, 199, 200, 204, 299, 300, 401, 503, 599, None])
def test_explicit_runtime_http_failure_cannot_allow_candidate(runtime_case, status):
    release, policy = runtime_case
    observations = proposed_evidence(release)
    index = next(
        i for i, r in enumerate(observations) if r.receipt.payload.kind == "runtime_version"
    )
    observations[index] = observations[index].model_copy(
        update={
            "receipt": observations[index].receipt.model_copy(
                update={
                    "payload": observations[index].receipt.payload.model_copy(
                        update={"http_status": status}
                    )
                }
            )
        }
    )
    result = assess(release, observations, policy)
    passing = status is None or 200 <= status < 300
    assert rule(result, "runtime").verdict == ("pass" if passing else "fail")
    assert result.decision == ("would_allow" if passing else "would_block")
    if not passing:
        assert rule(result, "runtime").reason_code == "runtime_http_failure"


def test_proposed_deployment_success_but_feed_journey_fails(runtime_case):
    release, policy = runtime_case
    observations = proposed_evidence(release)
    observations[-1] = proposed_canary(release, verdict="fail")
    result = assess(release, observations, policy)
    assert result.decision == "would_block"
    assert rule(result, "deployment").verdict == "pass"
    assert rule(result, "canary").reason_code == "canary_consecutive_failures"


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"definition": "v2"}, "canary_definition_unproven"),
        ({"identity": "other"}, "canary_definition_unproven"),
        ({"proof": False}, "canary_runtime_correlation_unproven"),
        ({"correlation": "a-separate-version-probe"}, "canary_runtime_correlation_unproven"),
        ({"duration": 0}, "canary_runtime_correlation_unproven"),
        ({"sha": "b" * 40}, "canary_runtime_commit_mismatch"),
        ({"seconds": 91}, "canary_runner_stale"),
        ({}, "canary_insufficient_samples"),
    ],
)
def test_proposed_canary_matrix(runtime_case, kwargs, reason):
    release, policy = runtime_case
    if "correlation" in kwargs:
        with pytest.raises(ValueError, match="same authenticated run"):
            proposed_canary(release, **kwargs)
        return
    result = assess(
        release,
        preview_evidence(release) + [runtime_record(release), proposed_canary(release, **kwargs)],
        policy,
    )
    assert rule(result, "canary").reason_code == reason
    assert result.decision != "would_allow"


def test_proposed_canary_bake_window_uses_actual_samples(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["canary"]["bake_seconds"] = 120
    assert (
        rule(assess(release, proposed_evidence(release), policy), "canary").reason_code
        == "canary_bake_incomplete"
    )


def test_proposed_out_of_order_runs_and_thresholds_are_deterministic(runtime_case):
    release, policy = runtime_case
    policy["services"][0]["canary"]["consecutive_failure_limit"] = 2
    failed = proposed_canary(release, verdict="fail")
    earlier = proposed_canary(release, seconds=60, verdict="fail")
    observations = preview_evidence(release) + [runtime_record(release), failed, earlier]
    expected = assess(release, observations, policy)
    assert expected.decision == "would_block"
    assert rule(expected, "canary").consecutive_failures == 2
    assert assess(release, tuple(reversed(observations)), policy) == expected
    observations.remove(earlier)
    result = assess(release, observations, policy)
    assert result.decision == "insufficient_evidence"
    assert rule(result, "canary").reason_code == "canary_failures_below_threshold"


def test_proposed_old_release_runs_never_fill_candidate_counts(runtime_case):
    release, policy = runtime_case
    other = release.model_copy(update={"id": uuid4()})
    observations = preview_evidence(release) + [
        runtime_record(release),
        proposed_canary(release),
        proposed_canary(other, seconds=60),
    ]
    assert rule(assess(release, observations, policy), "canary").sample_count == 1


def test_proposed_duplicate_run_does_not_fill_counts_or_refresh_runner(runtime_case):
    release, policy = runtime_case
    old = proposed_canary(release, seconds=180, run_id="same")
    retry = proposed_canary(release, run_id="same")
    result = assess(release, [old, retry], policy)
    assert rule(result, "canary").reason_code == "canary_runner_stale"
    assert rule(result, "canary").sample_count == 1


def test_proposed_same_run_conflicting_outcomes_are_not_arbitrarily_chosen(runtime_case):
    release, policy = runtime_case
    first = proposed_canary(release, seconds=60, run_id="same")
    conflicting = proposed_canary(release, run_id="same", verdict="fail")
    result = assess(release, [first, conflicting], policy)
    assert rule(result, "canary").reason_code == "canary_run_conflict"
    assert result.decision == "insufficient_evidence"


def test_proposed_unknown_run_is_not_counted_as_passing_or_failed(runtime_case):
    release, policy = runtime_case
    observations = [
        proposed_canary(release, seconds=60),
        proposed_canary(release, verdict="unknown"),
    ]
    result = assess(release, observations, policy)
    assert rule(result, "canary").reason_code == "canary_journey_unknown"
    assert rule(result, "canary").consecutive_failures == 0


def test_proposed_recovery_restarts_meaningful_sample_and_bake_counts(runtime_case):
    release, policy = runtime_case
    observations = [
        proposed_canary(release, seconds=180),
        proposed_canary(release, seconds=120),
        proposed_canary(release, seconds=60, verdict="fail"),
        proposed_canary(release),
    ]
    result = assess(release, observations, policy)
    assert rule(result, "canary").sample_count == 1
    assert rule(result, "canary").reason_code == "canary_insufficient_samples"


@pytest.mark.parametrize("index,rule_id", [(0, "sync.github.checks"), (4, "sync.github.statuses")])
def test_each_git_hub_resource_completeness_is_mandatory(release, policy, index, rule_id):
    observations = preview_evidence(release)
    observations.pop(index)
    result = assess(release, observations, policy)
    assert result.decision == "insufficient_evidence"
    assert rule(result, rule_id).reason_code == "evidence_missing"


def test_combined_status_failure_cannot_be_hidden_by_passing_checks(release, policy):
    observations = preview_evidence(release)
    observations[-1] = record(
        release,
        CIPayload(
            run_id="status",
            workflow="github.combined-status",
            status="completed",
            conclusion="failure",
            reported_commit_sha=TARGET.commit_sha,
        ),
        source="github-statuses",
    )
    result = assess(release, observations, policy)
    assert result.decision == "would_block"
    assert rule(result, "ci.checks.0").verdict == "pass"
    assert rule(result, "ci.statuses.0").verdict == "fail"


def test_both_ci_resource_sources_cannot_alias_one_sync_feed(release, policy):
    policy["services"][0]["github_statuses"]["source"] = policy["services"][0]["github_checks"][
        "source"
    ]
    assert assess(release, preview_evidence(release), policy).decision == "insufficient_evidence"


def scoped_gate_policy(policy):
    tenant = uuid4()
    policy["services"][0]["approval"] = {
        "gate_id": "gate",
        "tenant_id": str(tenant),
        "runtime_cohort": "cohort",
        "source": {"source_id": "approval", "producer_id": "collector-approval"},
        "trust": "runtime_probe",
        "expected_configured": True,
        "expected_effective": True,
    }
    return tenant


def test_proposed_approval_identity_separate_phases_and_optional_usage(runtime_case):
    release, policy = runtime_case
    tenant = scoped_gate_policy(policy)
    observations = proposed_evidence(release) + [
        record(
            release,
            ApprovalPayload(
                gate_id="gate",
                tenant_id=tenant,
                runtime_cohort="cohort",
                configured=True,
            ),
            trust="runtime_probe",
        ),
        record(
            release,
            ApprovalPayload(
                gate_id="gate",
                tenant_id=tenant,
                runtime_cohort="cohort",
                effective=True,
                observed_commit_sha=TARGET.commit_sha,
            ),
            trust="runtime_probe",
        ),
    ]
    result = assess(release, observations, policy)
    assert result.decision == "would_allow"
    assert result.services[0].approval.used is None
    assert result.services[0].approval.configured is True
    assert result.services[0].approval.effective is True


@pytest.mark.parametrize("change", ["tenant", "cohort", "sha", "multi_phase", "legacy"])
def test_proposed_approval_does_not_cross_identity_or_phase_boundaries(runtime_case, change):
    release, policy = runtime_case
    tenant = scoped_gate_policy(policy)
    payload = ApprovalPayload(
        gate_id="gate",
        tenant_id=tenant,
        runtime_cohort="cohort",
        effective=True,
        observed_commit_sha=TARGET.commit_sha,
    )
    updates = {
        "tenant": {"tenant_id": uuid4()},
        "cohort": {"runtime_cohort": "other"},
        "sha": {"observed_commit_sha": "b" * 40},
        "multi_phase": {"configured": True},
        "legacy": {"tenant_id": None, "runtime_cohort": None},
    }[change]
    if change == "multi_phase":
        with pytest.raises(ValueError, match="one approval phase"):
            record(release, payload.model_copy(update=updates), trust="runtime_probe")
        return
    receipt = record(release, payload.model_copy(update=updates), trust="runtime_probe")
    result = assess(release, [receipt], policy)
    assert rule(result, "approval.effective").verdict != "pass"
    assert result.services[0].approval.effective is None


def test_proposed_unknown_journey_does_not_clear_known_failure_threshold(runtime_case):
    release, policy = runtime_case
    observations = [
        proposed_canary(release, seconds=60, verdict="fail"),
        proposed_canary(release, verdict="unknown"),
    ]
    result = assess(release, observations, policy)
    assert rule(result, "canary").consecutive_failures == 1
    assert result.decision == "would_block"


def test_proposed_simultaneous_runs_at_any_time_are_not_arbitrarily_ordered(runtime_case):
    release, policy = runtime_case
    observations = [
        proposed_canary(release, seconds=120, verdict="pass", run_id="pass"),
        proposed_canary(release, seconds=120, verdict="fail", run_id="fail"),
        proposed_canary(release),
    ]
    result = assess(release, observations, policy)
    assert rule(result, "canary").reason_code == "canary_sample_order_conflict"
    assert assess(release, observations[::-1], policy) == result


def test_proposed_each_journey_runtime_service_must_be_proven(runtime_case):
    release, policy = runtime_case
    worker = release.manifest.services[0].model_copy(update={"service": "worker"})
    manifest = release.manifest.model_copy(
        update={"services": release.manifest.services + (worker,)}
    )
    release = release.model_copy(update={"manifest": manifest, "manifest_hash": manifest.digest()})
    second = deepcopy(policy["services"][0])
    second["service"] = "worker"
    second["canary"]["runtime_services"] = ["worker"]
    policy["services"].append(second)
    policy["services"][0]["canary"]["runtime_services"].append("worker")
    result = assess(release, [proposed_canary(release)], policy)
    assert rule(result, "canary").reason_code == "canary_runtime_correlation_unproven"


def test_proposed_full_payload_is_included_in_input_fingerprint(runtime_case):
    release, policy = runtime_case
    first = proposed_canary(release)
    second = first.model_copy(
        update={
            "receipt": first.receipt.model_copy(
                update={
                    "payload": first.receipt.payload.model_copy(update={"runtime_versions": ()})
                }
            )
        }
    )
    assert (
        assess(release, [first], policy).input_digest
        != assess(release, [second], policy).input_digest
    )


def test_duplicate_runtime_endpoint_policy_is_invalid(runtime_case):
    release, policy = runtime_case
    endpoints = policy["services"][0]["runtime"]["endpoints"]
    endpoints.append(endpoints[0])
    assert assess(release, [], policy).policy is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("runtime_services", ["api", "api"]),
        ("bake_seconds", 901),
        ("freshness_seconds", 901),
        ("minimum_runs", 100),
        ("minimum_runs", 0),
        ("consecutive_failure_limit", True),
    ],
)
def test_unachievable_or_invalid_canary_policy_is_insufficient(runtime_case, field, value):
    release, policy = runtime_case
    policy["services"][0]["canary"][field] = value
    assert assess(release, [], policy).policy is None


def test_preview_cannot_become_production_by_attaching_runtime_policy(runtime_case):
    release, policy = runtime_case
    policy["environment"] = "preview"
    assert assess(release, [], policy).policy is None


def test_duplicate_workflow_is_invalid(release, policy):
    policy["services"][0]["github_checks"]["workflows"].append("tests")
    assert assess(release, preview_evidence(release), policy).policy is None


def test_duplicate_service_is_invalid(release, policy):
    policy["services"].append(deepcopy(policy["services"][0]))
    assert assess(release, preview_evidence(release), policy).policy is None


@pytest.mark.parametrize("sha,status", [(None, "success"), (TARGET.commit_sha, "deploying")])
def test_deployment_receipt_needs_exact_sha_and_success(release, policy, sha, status):
    observations = preview_evidence(release)
    observations[3] = record(
        release,
        DeploymentPayload(deployment_id="deployment", status=status, reported_commit_sha=sha),
    )
    assert assess(release, observations, policy).decision == "insufficient_evidence"


def test_incomplete_ci_and_missing_reported_sha_do_not_allow(release, policy):
    observations = preview_evidence(release)
    observations[2] = record(
        release,
        CIPayload(
            run_id="run",
            workflow="tests",
            status="in_progress",
            reported_commit_sha=TARGET.commit_sha,
        ),
    )
    assert rule(assess(release, observations, policy), "ci.checks.0").reason_code == "ci_unfinished"
    observations[2] = record(
        release, CIPayload(run_id="run", workflow="tests", status="completed", conclusion="success")
    )
    assert (
        rule(assess(release, observations, policy), "ci.checks.0").reason_code
        == "reported_sha_missing_or_wrong"
    )


def test_simultaneous_provider_disagreement_is_insufficient(release, policy):
    observations = preview_evidence(release) + [
        record(release, ProviderSyncPayload(provider="github", outcome="unavailable"))
    ]
    result = assess(release, observations, policy)
    assert rule(result, "sync.github.checks").verdict == "conflicting"


def test_manifest_identity_is_checked(release, policy):
    release = release.model_copy(update={"manifest_hash": "incorrect"})
    result = assess(release, preview_evidence(release), policy)
    assert result.decision == "insufficient_evidence"
    assert result.services == ()


def test_naive_evaluation_boundary_is_rejected(release, policy):
    with pytest.raises(ValueError, match="timezone-aware"):
        evaluate_release(release, [], policy, evaluated_at=NOW.replace(tzinfo=None))


def test_utc_boundary_cannot_overflow_policy_window_arithmetic(release, policy):
    with pytest.raises(ValueError, match="supported UTC/window range"):
        evaluate_release(release, [], policy, evaluated_at=datetime.min.replace(tzinfo=UTC))


def test_proposed_conflicting_future_receipts_are_order_independent(runtime_case):
    release, policy = runtime_case
    first = proposed_canary(release)
    second = first.model_copy(
        update={
            "receipt": first.receipt.model_copy(
                update={
                    "payload": first.receipt.payload.model_copy(update={"runtime_versions": ()})
                }
            )
        }
    )
    assert assess(release, [first, second], policy) == assess(release, [second, first], policy)
