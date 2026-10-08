from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from neura.automations.kinds import deployment_evidence as kind
from neura.automations.registry import resolve
from neura.deployment_plane.canary import CanaryDefinition
from neura.deployment_plane.models import (
    CanaryConfig,
    DeploymentPlaneConfig,
    EvidenceTarget,
    ServiceBinding,
)
from neura.deployment_plane.settings import (
    CanaryExecutionGrant,
    DeploymentPlaneSettings,
    GitHubExecutionGrant,
    PolicyExecutionGrant,
    RailwayExecutionGrant,
)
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
    assert DeploymentPlaneSettings(_env_file=None).EXECUTION_GRANTS == ()


async def test_owner_canary_opt_ins_do_not_authorize_execution(monkeypatch, repositories):
    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    monkeypatch.setenv("DEPLOYMENT_PLANE_CANARY_ENABLED", "true")
    repositories.get_config.return_value = SimpleNamespace(
        config=DeploymentPlaneConfig(
            collection_enabled=True,
            canary=CanaryConfig(
                schedule_enabled=True,
                identity_reference="isolated-reader",
                fixture_reference="fixture-42",
                cadence_seconds=60,
            ),
        )
    )
    repositories.get_registration.return_value = SimpleNamespace(
        registration=SimpleNamespace(definition=CanaryDefinition.model_validate(definition_data()))
    )
    ctx = context("canary", operator_enabled=True, registration_id=uuid4())
    conn = AsyncMock()
    conn.fetchval.side_effect = [True, None, True]
    ctx.db_pool.pool.acquire.return_value.__aenter__.return_value = conn
    collect = AsyncMock(return_value=SimpleNamespace(availability="available"))
    monkeypatch.setattr(kind, "collect_canary", collect)
    result = await kind.DeploymentEvidence().run(ctx)
    assert result.blocks[0].availability == "disabled"
    collect.assert_not_awaited()
    conn.fetchval.assert_not_awaited()


async def test_owner_github_binding_does_not_authorize_installation_mint(monkeypatch):
    integrations = MagicMock(
        list_by_type=AsyncMock(
            side_effect=[
                [
                    {
                        "id": "binding-1",
                        "project_id": "project-1",
                        "config": {"repo_full_name": TARGET.repository},
                    },
                ],
                [],
            ]
        )
    )
    installations = MagicMock(find_by_account_login=AsyncMock(return_value={"installation_id": 42}))
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    monkeypatch.setattr(kind, "GitHubAppInstallationsRepo", lambda db: installations)
    mint = AsyncMock(return_value="controlled-test-token")
    monkeypatch.setattr(kind, "get_installation_token", mint)
    monkeypatch.setattr(kind, "GitHubEvidenceClient", MagicMock())
    assert (await kind.provider_clients(MagicMock(), "project-1", TARGET))[1:] == (None, None)
    mint.assert_not_awaited()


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
    ctx = context("policy", operator_enabled=True, registration_id=identity)
    grant = PolicyExecutionGrant(
        project_id="project-1", actor_user_id=ctx.owner_user_id, registration_id=identity
    )
    settings = DeploymentPlaneSettings(COLLECTION_ENABLED=True, EXECUTION_GRANTS=(grant,))
    monkeypatch.setattr(kind, "DeploymentPlaneSettings", lambda: settings)
    result = await kind.DeploymentEvidence().run(ctx)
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
    row = {"id": "binding-1", "project_id": "project-1", "config": config}
    integrations = MagicMock(list_by_type=AsyncMock(side_effect=[[], [row]]))
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    monkeypatch.setenv("PROJECT_RAILWAY", "controlled-test-token")
    factory = MagicMock()
    monkeypatch.setattr(kind, "_GrantedRailwayClient", factory)
    binding = railway_binding()
    grant = RailwayExecutionGrant(
        project_id="project-1",
        actor_user_id="actor",
        integration_id="binding-1",
        config_digest=kind.integration_config_digest(row),
        binding=binding,
        credential_env="PROJECT_RAILWAY",
        token_kind="project",
    )
    await kind.provider_clients(
        MagicMock(),
        "project-1",
        TARGET,
        actor_user_id="actor",
        settings=DeploymentPlaneSettings(EXECUTION_GRANTS=(grant,)),
        bindings=(binding,),
    )
    factory.assert_called_once_with(token="controlled-test-token", grant=grant)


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
    grant = CanaryExecutionGrant(
        project_id="project-1",
        actor_user_id=ctx.owner_user_id,
        registration_id=ctx.inputs.registration_id,
        definition_digest=definition.digest(),
        definition=definition,
    )
    settings = DeploymentPlaneSettings(
        COLLECTION_ENABLED=True, CANARY_ENABLED=True, EXECUTION_GRANTS=(grant,)
    )
    monkeypatch.setattr(kind, "DeploymentPlaneSettings", lambda: settings)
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


def railway_binding():
    return ServiceBinding(
        repository=TARGET.repository,
        service=TARGET.service,
        environment=TARGET.environment,
        railway_project_id=uuid4(),
        railway_environment_id=uuid4(),
        railway_service_id=uuid4(),
    )


@pytest.mark.parametrize(
    "mismatch",
    [
        "none",
        "project",
        "actor",
        "registration",
        "username_env",
        "password_env",
        "identity_reference",
        "fixture_reference",
        "allowed_origins",
        "feed_selector",
        "duplicate",
    ],
)
async def test_canary_grant_binds_immutable_definition_before_collection(
    monkeypatch, repositories, mismatch
):
    definition = CanaryDefinition.model_validate(definition_data())
    ctx = context("canary", operator_enabled=True, registration_id=uuid4())
    grant_data = dict(
        project_id="project-1",
        actor_user_id=ctx.owner_user_id,
        registration_id=ctx.inputs.registration_id,
        definition_digest=definition.digest(),
        definition=definition,
    )
    if mismatch in ("project", "actor", "registration"):
        field = {
            "project": "project_id",
            "actor": "actor_user_id",
            "registration": "registration_id",
        }[mismatch]
        grant_data[field] = uuid4() if mismatch == "registration" else "other"
    grant = CanaryExecutionGrant(**grant_data)
    changed = definition
    if mismatch in ("username_env", "password_env"):
        changed = definition.model_copy(update={mismatch: "OTHER_CREDENTIAL"})
    elif mismatch in ("identity_reference", "fixture_reference"):
        changed = definition.model_copy(update={mismatch: "other-isolated-reference"})
    elif mismatch == "allowed_origins":
        changed = definition.model_copy(
            update={mismatch: (*definition.allowed_origins, "https://other.example")}
        )
    elif mismatch == "feed_selector":
        changed = definition.model_copy(update={mismatch: "[data-other-feed]"})
    settings = DeploymentPlaneSettings(
        COLLECTION_ENABLED=True,
        CANARY_ENABLED=True,
        EXECUTION_GRANTS=(grant, grant) if mismatch == "duplicate" else (grant,),
    )
    monkeypatch.setattr(kind, "DeploymentPlaneSettings", lambda: settings)
    repositories.get_config.return_value = SimpleNamespace(
        config=DeploymentPlaneConfig(
            collection_enabled=True,
            canary=CanaryConfig(
                schedule_enabled=True,
                identity_reference=definition.identity_reference,
                fixture_reference=definition.fixture_reference,
                cadence_seconds=60,
            ),
        )
    )
    repositories.get_registration.return_value = SimpleNamespace(
        registration=SimpleNamespace(definition=changed)
    )
    collect = AsyncMock(return_value=SimpleNamespace(availability="available"))
    monkeypatch.setattr(kind, "collect_canary", collect)
    conn = AsyncMock()
    conn.fetchval.side_effect = [True, None, True]
    ctx.db_pool.pool.acquire.return_value.__aenter__.return_value = conn
    result = await kind.DeploymentEvidence().run(ctx)
    if mismatch == "none":
        assert result.blocks[0].availability == "collected"
        collect.assert_awaited_once()
    else:
        assert result.blocks[0].availability == "disabled"
        collect.assert_not_awaited()
        conn.fetchval.assert_not_awaited()


@pytest.mark.parametrize(
    "mismatch",
    [
        "none",
        "no_grant",
        "project",
        "actor",
        "integration",
        "config",
        "repository",
        "installation",
        "account",
        "suspended",
        "duplicate",
    ],
)
async def test_github_grant_before_installation_mint(monkeypatch, mismatch):
    row = {
        "id": "binding-1",
        "project_id": "project-1",
        "config": {"repo_full_name": TARGET.repository},
    }
    grant = GitHubExecutionGrant(
        project_id="project-1",
        actor_user_id="actor",
        integration_id="binding-1",
        config_digest=kind.integration_config_digest(row),
        repository=TARGET.repository,
        account_login="acme",
        installation_id=42,
    )
    if mismatch in ("project", "actor", "integration", "config", "repository"):
        updates = {
            "project": {"project_id": "other"},
            "actor": {"actor_user_id": "other"},
            "integration": {"integration_id": "other"},
            "config": {"config_digest": "b" * 64},
            "repository": {"repository": "acme/private"},
        }
        grant = GitHubExecutionGrant.model_validate(grant.model_dump() | updates[mismatch])
    settings = DeploymentPlaneSettings(
        EXECUTION_GRANTS=()
        if mismatch == "no_grant"
        else (grant, grant)
        if mismatch == "duplicate"
        else (grant,)
    )
    integrations = MagicMock(list_by_type=AsyncMock(side_effect=[[row], []]))
    installation = {
        "installation_id": 43 if mismatch == "installation" else 42,
        "account_login": "other" if mismatch == "account" else "acme",
        "suspended_at": datetime.now(UTC) if mismatch == "suspended" else None,
    }
    installations = MagicMock(get=AsyncMock(return_value=installation))
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    monkeypatch.setattr(kind, "GitHubAppInstallationsRepo", lambda db: installations)
    mint = AsyncMock(return_value="controlled-test-token")
    factory = MagicMock()
    monkeypatch.setattr(kind, "get_installation_token", mint)
    monkeypatch.setattr(kind, "GitHubEvidenceClient", factory)
    _, github, railway = await kind.provider_clients(
        MagicMock(), "project-1", TARGET, actor_user_id="actor", settings=settings
    )
    assert railway is None
    if mismatch == "none":
        mint.assert_awaited_once_with(42)
        factory.assert_called_once_with(token="controlled-test-token")
        assert github is factory.return_value
    else:
        assert github is None
        mint.assert_not_awaited()
        factory.assert_not_called()
    installations.find_by_account_login.assert_not_called()


@pytest.mark.parametrize("grant_login", ["acme", "Acme", "ACME"])
@pytest.mark.parametrize("stored_login", ["acme", "Acme", "ACME", "other", None])
async def test_github_account_identity_is_case_insensitive_without_rebinding(
    monkeypatch, grant_login, stored_login
):
    row = {
        "id": "binding-1",
        "project_id": "project-1",
        "config": {"repo_full_name": "Acme/API"},
    }
    grant = GitHubExecutionGrant(
        project_id="project-1",
        actor_user_id="actor",
        integration_id="binding-1",
        config_digest=kind.integration_config_digest(row),
        repository=TARGET.repository,
        account_login=grant_login,
        installation_id=42,
    )
    integrations = MagicMock(list_by_type=AsyncMock(side_effect=[[row], []]))
    installations = MagicMock(
        get=AsyncMock(
            return_value={
                "installation_id": 42,
                "account_login": stored_login,
                "suspended_at": None,
            }
        )
    )
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    monkeypatch.setattr(kind, "GitHubAppInstallationsRepo", lambda db: installations)
    mint = AsyncMock(return_value="controlled-test-token")
    factory = MagicMock()
    monkeypatch.setattr(kind, "get_installation_token", mint)
    monkeypatch.setattr(kind, "GitHubEvidenceClient", factory)
    _, github, _ = await kind.provider_clients(
        MagicMock(),
        "project-1",
        TARGET,
        actor_user_id="actor",
        settings=DeploymentPlaneSettings(EXECUTION_GRANTS=(grant,)),
    )
    if stored_login and stored_login.lower() == "acme":
        mint.assert_awaited_once_with(42)
        assert github is factory.return_value
    else:
        mint.assert_not_awaited()
        assert github is None


@pytest.mark.parametrize(
    "mismatch",
    [
        "none",
        "no_grant",
        "project",
        "actor",
        "integration",
        "config",
        "partition",
        "reference",
        "kind",
        "duplicate",
    ],
)
async def test_railway_grant_before_credential_read(monkeypatch, mismatch):
    binding = railway_binding()
    row = {
        "id": "binding-1",
        "project_id": "project-1",
        "config": {
            "repository": TARGET.repository,
            "service": TARGET.service,
            "environment": TARGET.environment,
            "credential_env": "CONTROLLED_RAILWAY",
            "token_kind": "account",
        },
    }
    grant = RailwayExecutionGrant(
        project_id="project-1",
        actor_user_id="actor",
        integration_id="binding-1",
        config_digest=kind.integration_config_digest(row),
        binding=binding,
        credential_env="CONTROLLED_RAILWAY",
        token_kind="account",
    )
    updates = {
        "project": {"project_id": "other"},
        "actor": {"actor_user_id": "other"},
        "integration": {"integration_id": "other"},
        "config": {"config_digest": "b" * 64},
        "partition": {"binding": binding.model_copy(update={"railway_service_id": uuid4()})},
        "reference": {"credential_env": "OTHER_RAILWAY"},
        "kind": {"token_kind": "project"},
    }
    if mismatch in updates:
        grant = RailwayExecutionGrant.model_validate(grant.model_dump() | updates[mismatch])
    settings = DeploymentPlaneSettings(
        EXECUTION_GRANTS=()
        if mismatch == "no_grant"
        else (grant, grant)
        if mismatch == "duplicate"
        else (grant,)
    )
    integrations = MagicMock(list_by_type=AsyncMock(side_effect=[[], [row]]))
    monkeypatch.setattr(kind, "ProjectIntegrationRepository", lambda db: integrations)
    read = MagicMock(return_value="controlled-test-token")
    original_get = kind.os.environ.get

    def get(key, default=None):
        if key in ("CONTROLLED_RAILWAY", "OTHER_RAILWAY"):
            return read(key, default)
        return original_get(key, default)

    monkeypatch.setattr(kind.os.environ, "get", get)
    factory = MagicMock()
    monkeypatch.setattr(kind, "_GrantedRailwayClient", factory)
    _, github, railway = await kind.provider_clients(
        MagicMock(),
        "project-1",
        TARGET,
        actor_user_id="actor",
        settings=settings,
        bindings=(binding,),
    )
    assert github is None
    if mismatch == "none":
        read.assert_called_once_with("CONTROLLED_RAILWAY", "")
        factory.assert_called_once_with(grant=grant, token="controlled-test-token")
        assert railway is factory.return_value
    else:
        read.assert_not_called()
        factory.assert_not_called()
        assert railway is None


async def test_railway_rechecks_partition_before_network(monkeypatch):
    binding = railway_binding()
    grant = RailwayExecutionGrant(
        project_id="project-1",
        actor_user_id="actor",
        integration_id="binding-1",
        config_digest="a" * 64,
        binding=binding,
        credential_env="CONTROLLED_RAILWAY",
        token_kind="account",
    )
    network = AsyncMock()
    monkeypatch.setattr(kind.RailwayEvidenceClient, "collect", network)
    client = kind._GrantedRailwayClient(grant=grant, token="controlled-test-token")
    try:
        result = await client.collect(binding.model_copy(update={"railway_project_id": uuid4()}))
        assert result.outcome == "unavailable"
        network.assert_not_awaited()
        await client.collect(binding)
        network.assert_awaited_once_with(binding)
    finally:
        await client.aclose()


def test_process_grants_are_typed_and_not_automation_inputs(monkeypatch):
    from pydantic import ValidationError

    monkeypatch.setenv("DEPLOYMENT_PLANE_EXECUTION_GRANTS", '[{"kind":"github"}]')
    with pytest.raises(ValidationError):
        DeploymentPlaneSettings(_env_file=None)
    with pytest.raises(ValidationError):
        kind.DeploymentEvidenceInputs(
            project_id="p", release_id=uuid4(), action="providers", execution_grants=[]
        )
    definition = CanaryDefinition.model_validate(definition_data())
    with pytest.raises(ValidationError, match="exact canary definition"):
        CanaryExecutionGrant(
            project_id="p",
            actor_user_id="actor",
            registration_id=uuid4(),
            definition_digest="b" * 64,
            definition=definition,
        )


async def test_automation_requires_stored_actor_authorization_before_credentials(
    monkeypatch, repositories
):
    from neura.db.repositories.deployment_plane_repo import PlaneAccessDeniedError

    monkeypatch.setenv("DEPLOYMENT_PLANE_COLLECTION_ENABLED", "true")
    repositories.authorize.side_effect = PlaneAccessDeniedError
    clients = AsyncMock()
    monkeypatch.setattr(kind, "provider_clients", clients)
    with pytest.raises(PlaneAccessDeniedError):
        await kind.DeploymentEvidence().run(context(operator_enabled=True))
    clients.assert_not_awaited()
    repositories.get_config.assert_not_awaited()
