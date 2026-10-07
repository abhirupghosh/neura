from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from neura.automations.kinds import deployment_evidence as kind
from neura.automations.registry import resolve
from neura.deployment_plane.canary import CanaryDefinition
from neura.deployment_plane.models import CanaryConfig, DeploymentPlaneConfig, EvidenceTarget
from neura.deployment_plane.settings import DeploymentPlaneSettings
from tests.test_deployment_canary import definition_data
from tests.test_todo_daily_brief import _make_ctx

TARGET = EvidenceTarget(
    repository="acme/api", commit_sha="a" * 40, service="api", environment="preprod"
)


def context(action="providers", **kwargs):
    return _make_ctx(
        kind.DeploymentEvidenceInputs(
            project_id="project-1", release_id=uuid4(), target=TARGET, action=action, **kwargs
        ),
        db_pool=MagicMock(),
    ).model_copy(update={"automation_run_id": str(uuid4())})


@pytest.fixture
def repositories(monkeypatch):
    repo = MagicMock()
    repo.authorize = AsyncMock()
    repo.get_config = AsyncMock(
        return_value=SimpleNamespace(config=DeploymentPlaneConfig(collection_enabled=True))
    )
    repo.get_release = AsyncMock(
        return_value=SimpleNamespace(id=uuid4(), manifest=SimpleNamespace(services=(TARGET,)))
    )
    repo.get_registration = AsyncMock()
    repo.assess_release = AsyncMock()
    monkeypatch.setattr(kind, "DeploymentProvenanceRepository", lambda db: repo)
    runs = MagicMock(get=AsyncMock(return_value={"created_at": datetime.now(UTC)}))
    monkeypatch.setattr(kind, "AutomationRunRepository", lambda db: runs)
    return repo


def test_registered_default_disabled_kind():
    assert resolve("deployment_evidence", 1) is kind.DeploymentEvidence
    assert not DeploymentPlaneSettings(_env_file=None).COLLECTION_ENABLED
    assert not DeploymentPlaneSettings(_env_file=None).CANARY_ENABLED
    assert not CanaryConfig().schedule_enabled


@pytest.mark.parametrize(
    "process,operator,project", [(False, True, True), (True, False, True), (True, True, False)]
)
async def test_independent_activation_gates(monkeypatch, repositories, process, operator, project):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", str(process))
    repositories.get_config.return_value = SimpleNamespace(
        config=DeploymentPlaneConfig(collection_enabled=project)
    )
    clients = AsyncMock()
    monkeypatch.setattr(kind, "provider_clients", clients)
    result = await kind.DeploymentEvidence().run(context(operator_enabled=operator))
    assert result.blocks[0].availability == "disabled"
    clients.assert_not_awaited()
    repositories.get_release.assert_not_awaited()


async def test_canary_requires_separate_process_and_schedule_gates(monkeypatch, repositories):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    monkeypatch.setenv("DEPLOYMENT_PLANE_CANARY_ENABLED", "false")
    collect = AsyncMock()
    monkeypatch.setattr(kind, "collect_canary", collect)
    assert (await kind.DeploymentEvidence().run(context("canary", operator_enabled=True))).blocks[
        0
    ].availability == "disabled"
    monkeypatch.setenv("DEPLOYMENT_PLANE_CANARY_ENABLED", "true")
    assert (await kind.DeploymentEvidence().run(context("canary", operator_enabled=True))).blocks[
        0
    ].availability == "disabled"
    collect.assert_not_awaited()


async def test_provider_exact_target_and_resource_cleanup(monkeypatch, repositories):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    github, railway = SimpleNamespace(aclose=AsyncMock()), SimpleNamespace(aclose=AsyncMock())
    integrations = MagicMock()
    clients = AsyncMock(return_value=(integrations, github, railway))
    monkeypatch.setattr(kind, "provider_clients", clients)
    reconcile = AsyncMock(side_effect=ValueError("controlled failure"))
    monkeypatch.setattr(kind, "reconcile_release_target", reconcile)
    ctx = context(operator_enabled=True)
    with pytest.raises(ValueError, match="controlled failure"):
        await kind.DeploymentEvidence().run(ctx)
    github.aclose.assert_awaited_once()
    railway.aclose.assert_awaited_once()
    assert reconcile.call_args.args[2].target == TARGET
    assert reconcile.call_args.args[2].actor_user_id == ctx.owner_user_id
    repositories.get_release.return_value.manifest.services = ()
    clients.reset_mock()
    with pytest.raises(ValueError, match="Exact release target"):
        await kind.DeploymentEvidence().run(ctx)
    clients.assert_not_awaited()


async def test_policy_requires_durable_registration(monkeypatch, repositories):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    with pytest.raises(ValueError, match="Immutable policy registration"):
        await kind.DeploymentEvidence().run(context("policy", operator_enabled=True))
    identity = uuid4()
    result = await kind.DeploymentEvidence().run(
        context("policy", operator_enabled=True, registration_id=identity)
    )
    assert result.blocks[0].availability == "collected"
    assert repositories.assess_release.call_args.args[3].registration_id == identity
    value = repositories.assess_release.call_args.args[3]
    assert value.known_at == value.evaluated_at


async def test_credentials_only_resolve_exact_project_binding(monkeypatch):
    integrations = MagicMock(list_by_type=AsyncMock(return_value=[]))
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    mint = AsyncMock()
    monkeypatch.setattr(kind, "get_installation_token", mint)
    monkeypatch.setenv("GITHUB_TOKEN", "not-eligible")
    monkeypatch.setenv("RAILWAY_TOKEN", "not-eligible")
    _, github, railway = await kind.provider_clients(MagicMock(), "project-1", TARGET)
    assert github is None and railway is None
    mint.assert_not_awaited()
    integrations.list_by_type.return_value = [
        {
            "project_id": "other-project",
            "config": {
                "repository": TARGET.repository,
                "service": TARGET.service,
                "environment": TARGET.environment,
                "credential_env": "RAILWAY_TOKEN",
                "token_kind": "account",
            },
        }
    ]
    assert (await kind.provider_clients(MagicMock(), "project-1", TARGET))[1:] == (None, None)
    mint.assert_not_awaited()


async def test_bound_injected_railway_reference(monkeypatch):
    config = {
        "repository": TARGET.repository,
        "service": TARGET.service,
        "environment": TARGET.environment,
        "credential_env": "PROJECT_RAILWAY",
        "token_kind": "project",
    }
    integrations = MagicMock(
        list_by_type=AsyncMock(side_effect=[[], [{"project_id": "project-1", "config": config}]])
    )
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    monkeypatch.setenv("PROJECT_RAILWAY", "controlled-test-token")
    factory = MagicMock()
    monkeypatch.setattr(kind, "RailwayEvidenceClient", factory)
    await kind.provider_clients(MagicMock(), "project-1", TARGET)
    factory.assert_called_once_with(token="controlled-test-token", token_kind="project")


@pytest.mark.parametrize("locked,recent", [(False, False), (True, True), (True, False)])
async def test_canary_overlap_cadence_and_unlock_on_failure(
    monkeypatch, repositories, locked, recent
):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    monkeypatch.setenv("DEPLOYMENT_PLANE_CANARY_ENABLED", "true")
    config = DeploymentPlaneConfig(
        collection_enabled=True,
        canary=CanaryConfig(
            schedule_enabled=True,
            identity_reference="isolated-reader",
            fixture_reference="fixture-42",
            cadence_seconds=60,
        ),
    )
    repositories.get_config.return_value = SimpleNamespace(config=config)
    definition = CanaryDefinition.model_validate(definition_data())
    repositories.get_registration.return_value = SimpleNamespace(
        registration=SimpleNamespace(definition=definition)
    )
    ctx = context("canary", operator_enabled=True, registration_id=uuid4())
    conn = AsyncMock()
    conn.fetchval.side_effect = [locked, datetime.now(UTC) if recent else None, True]
    ctx.db_pool.pool.acquire.return_value.__aenter__.return_value = conn
    collect = AsyncMock(side_effect=ValueError("controlled unavailable"))
    monkeypatch.setattr(kind, "collect_canary", collect)
    if locked and not recent:
        with pytest.raises(ValueError, match="controlled unavailable"):
            await kind.DeploymentEvidence().run(ctx)
        collect.assert_awaited_once()
    else:
        assert (await kind.DeploymentEvidence().run(ctx)).blocks[0].availability == "disabled"
        collect.assert_not_awaited()
    calls = [call.args[0] for call in conn.fetchval.call_args_list]
    assert ("SELECT pg_advisory_unlock(hashtextextended($1,0))" in calls) == locked
    assert conn.fetchval.call_args_list[0].args[1] == "deployment-canary:project-1:preprod:web"
