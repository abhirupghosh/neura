from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from neura.deployment_plane.models import (
    CanaryConfig,
    CIPayload,
    DeploymentPlaneConfig,
    ObservationInput,
    ReleaseManifest,
    RuntimeVersionPayload,
    ShadowPayload,
)


def manifest_data(sha: str = "a" * 40) -> dict:
    return {
        "repositories": [{"repository": "acme/api", "commit_sha": sha}],
        "services": [
            {
                "service": "api",
                "environment": "preprod",
                "repository": "acme/api",
                "commit_sha": sha,
            }
        ],
    }


def test_manifest_rejects_short_sha_and_service_commit_mismatch():
    with pytest.raises(ValidationError):
        ReleaseManifest.model_validate(manifest_data("abc1234"))
    data = manifest_data()
    data["services"][0]["commit_sha"] = "b" * 40
    with pytest.raises(ValidationError):
        ReleaseManifest.model_validate(data)


def test_manifest_identity_is_canonical_and_rejects_duplicates():
    data = manifest_data()
    data["repositories"].append({"repository": "acme/web", "commit_sha": "b" * 40})
    one = ReleaseManifest.model_validate(data)
    data["repositories"].reverse()
    assert one.digest() == ReleaseManifest.model_validate(data).digest()
    data["repositories"].append(data["repositories"][0])
    with pytest.raises(ValidationError):
        ReleaseManifest.model_validate(data)


def test_receipt_is_typed_and_does_not_promote_provider_sha_to_runtime():
    receipt = ObservationInput.model_validate(
        {
            "source_id": "railway",
            "source_event_id": "deploy-1",
            "observed_at": datetime.now(UTC),
            "payload": {
                "kind": "deployment",
                "provider": "railway",
                "deployment_id": "deploy-1",
                "status": "success",
                "reported_commit_sha": "a" * 40,
            },
        }
    )
    assert receipt.payload.kind == "deployment"
    assert not hasattr(receipt.payload, "observed_commit_sha")
    with pytest.raises(ValidationError):
        ObservationInput.model_validate(
            receipt.model_dump()
            | {"payload": receipt.payload.model_dump() | {"meta": {"secret": "unsafe"}}}
        )


def test_config_defaults_off_and_rejects_secrets_and_enabled_canaries():
    config = DeploymentPlaneConfig()
    assert not config.collection_enabled
    assert not config.canary.schedule_enabled
    for data in ({"token": "unsafe"}, {"canary": {"schedule_enabled": True}}):
        with pytest.raises(ValidationError):
            DeploymentPlaneConfig.model_validate(data)


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com/version",
        "https://localhost/version",
        "https://127.0.0.1/version",
        "https://user:pass@api.example.com/version",
        "https://api.example.com/version?token=secret",
        "https://api.example.com/#secret",
        "https://api.internal/version",
    ],
)
def test_urls_do_not_accept_auth_or_private_addresses(url):
    with pytest.raises(ValidationError):
        RuntimeVersionPayload(endpoint=url)


def test_runtime_version_is_distinct_and_timestamp_and_release_scope_are_required():
    observed = RuntimeVersionPayload(
        endpoint="https://api.example.com/version", observed_commit_sha="b" * 40
    )
    assert observed.readiness == "unknown"
    for extra in (
        {"observed_at": "2026-01-01T00:00:00"},
        {"release_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"},
    ):
        with pytest.raises(ValidationError):
            ObservationInput.model_validate(
                {
                    "source_id": "runtime",
                    "source_event_id": "run-1",
                    "observed_at": datetime.now(UTC),
                    "payload": observed.model_dump(),
                    **extra,
                }
            )


def test_missing_evidence_cannot_form_a_passing_shadow_or_unfinished_ci():
    with pytest.raises(ValidationError):
        CIPayload(run_id="run-1", workflow="checks", status="in_progress", conclusion="success")
    with pytest.raises(ValidationError):
        ShadowPayload(policy_id="candidate", verdict="pass", rules=())


def test_opt_in_canary_config_serializes_but_defaults_off():
    config = CanaryConfig(
        schedule_enabled=True,
        identity_reference="isolated",
        fixture_reference="fixture",
        cadence_seconds=60,
    )
    assert CanaryConfig.model_validate_json(config.model_dump_json()).schedule_enabled
    assert not CanaryConfig().schedule_enabled


def test_shadow_provenance_is_all_or_none_and_temporally_consistent():
    value = dict(
        policy_id="safety",
        verdict="insufficient",
        rules=(),
        policy_version="v1",
        policy_digest="a" * 64,
        policy_registration_id=uuid4(),
        assessment_id=uuid4(),
        input_digest="b" * 64,
        evaluated_at=datetime.now(UTC),
        known_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    model = ShadowPayload.model_validate(value)
    assert ShadowPayload.model_validate_json(model.model_dump_json()) == model
    for key in (
        "policy_version",
        "policy_digest",
        "policy_registration_id",
        "assessment_id",
        "input_digest",
        "evaluated_at",
        "known_at",
    ):
        with pytest.raises(ValidationError):
            ShadowPayload.model_validate({k: v for k, v in value.items() if k != key})
    with pytest.raises(ValidationError):
        ShadowPayload.model_validate(
            value | {"known_at": value["evaluated_at"] + timedelta(seconds=1)}
        )
