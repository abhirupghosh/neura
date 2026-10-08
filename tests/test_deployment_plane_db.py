"""Isolated schemas on an explicitly selected local Postgres; never a remote DSN."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import importlib
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine

from neura.config import Settings
from neura.db.connection import DatabasePool
from neura.db.repositories.deployment_plane_repo import (
    DeploymentPlaneRepository,
    PlaneAccessDeniedError,
    PlaneNotFoundError,
    ReceiptConflictError,
)
from neura.deployment_plane.api import deployment_plane_router
from neura.deployment_plane.models import (
    ApprovalPayload,
    CanaryPayload,
    CanaryRuntimeVersion,
    CanaryStep,
    DeploymentPlaneConfig,
    ObservationInput,
    ProducerIdentity,
    ReleaseInput,
    ReleaseManifest,
)
from neura.deployment_plane.policy import PolicyDefinition
from neura.deployment_plane.provenance import (
    DeploymentProvenanceRepository,
    EvaluationInput,
    RegistrationInput,
)
from neura.server.api_auth import get_rate_limiter

DSN = os.environ.get("DEPLOYMENT_PLANE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="Set DEPLOYMENT_PLANE_TEST_DSN to local Postgres")
OWNER = "owner"
PROJECT = "project-a"


def release_input(sha: str = "a" * 40) -> ReleaseInput:
    return ReleaseInput(
        name="candidate",
        manifest=ReleaseManifest.model_validate(
            {
                "repositories": [{"repository": "acme/api", "commit_sha": sha}],
                "services": [
                    {
                        "repository": "acme/api",
                        "commit_sha": sha,
                        "service": "api",
                        "environment": "preprod",
                    }
                ],
            }
        ),
    )


def producer(actor: str = OWNER) -> ProducerIdentity:
    return ProducerIdentity(
        producer_id=f"operator:{actor}", trust="operator_reported", actor_user_id=actor
    )


def receipt(release, *, status="building", observed_at=None) -> ObservationInput:
    return ObservationInput(
        release_id=release.id,
        target=release.manifest.services[0],
        source_id="railway",
        source_event_id="deploy-1",
        observed_at=observed_at or datetime.now(UTC) - timedelta(seconds=2),
        payload={
            "kind": "deployment",
            "deployment_id": "deploy-1",
            "status": status,
            "reported_commit_sha": "a" * 40,
        },
    )


@pytest_asyncio.fixture
async def db() -> AsyncIterator[DatabasePool]:
    assert DSN
    parsed = urlsplit(DSN)
    if parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("Deployment-plane tests refuse remote databases")
    schema = "plane_test_" + uuid4().hex
    plain = DSN.replace("postgresql+asyncpg://", "postgresql://", 1)
    admin = await asyncpg.connect(plain)
    await admin.execute(f'CREATE SCHEMA "{schema}"')
    engine = create_async_engine(
        plain.replace("postgresql://", "postgresql+asyncpg://", 1),
        connect_args={"server_settings": {"search_path": schema}},
    )
    pool = DatabasePool()
    try:
        await admin.execute(f'SET search_path TO "{schema}"')
        await admin.execute("""
            CREATE TABLE projects (project_id varchar(36) PRIMARY KEY);
            CREATE TABLE users (
                id varchar(36) PRIMARY KEY, email text UNIQUE, name text DEFAULT 'Test',
                password_hash text DEFAULT 'unused', api_token text UNIQUE,
                role text DEFAULT 'viewer', agent_slot text, is_active boolean DEFAULT true,
                auth_user_id text, created_at timestamp DEFAULT now(),
                updated_at timestamp DEFAULT now());
            CREATE TABLE user_api_tokens (
                id UUID PRIMARY KEY, user_id varchar(36) REFERENCES users(id),
                token_hash text UNIQUE, revoked_at timestamptz, last_used_at timestamptz);
            CREATE TABLE project_members (
                project_id varchar(36) REFERENCES projects(project_id),
                user_id varchar(36) REFERENCES users(id), role text,
                PRIMARY KEY(project_id,user_id));
            INSERT INTO projects VALUES ('project-a'),('project-b');
            INSERT INTO users (id,email,api_token,role) VALUES
                ('owner','owner@example.test','owner-token','viewer'),
                ('viewer','viewer@example.test','viewer-token','viewer'),
                ('editor','editor@example.test','editor-token','viewer'),
                ('admin','admin@example.test','admin-token','admin'),
                ('outsider','outsider@example.test','outsider-token','admin');
            INSERT INTO project_members VALUES
                ('project-a','owner','owner'),('project-a','viewer','viewer'),
                ('project-a','editor','editor'),('project-a','admin','viewer'),
                ('project-b','owner','owner');
        """)
        migration = importlib.import_module("neura.db.migrations.versions.080_deployment_plane")

        def upgrade(conn):
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
                importlib.import_module(
                    "neura.db.migrations.versions.081_deployment_provenance"
                ).upgrade()

        async with engine.begin() as conn:
            await conn.run_sync(upgrade)
        pool._pool = await asyncpg.create_pool(
            plain, min_size=1, max_size=5, server_settings={"search_path": schema}
        )
        yield pool
    finally:
        await pool.disconnect()
        await engine.dispose()
        await admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        await admin.close()


async def test_sql_identity_duplicates_conflicts_and_append_only(db):
    repo = DeploymentPlaneRepository(db)
    release = await repo.create_release(PROJECT, OWNER, release_input())
    copies = await asyncio.gather(
        *(repo.create_release(PROJECT, OWNER, release_input()) for _ in range(3))
    )
    assert all(item.id == release.id for item in copies)
    obs = receipt(release)
    copies = await asyncio.gather(
        *(repo.append_observation(PROJECT, OWNER, obs, producer=producer()) for _ in range(3))
    )
    assert len({item.id for item in copies}) == 1
    with pytest.raises(ReceiptConflictError):
        await repo.append_observation(
            PROJECT,
            OWNER,
            receipt(release, status="success", observed_at=obs.observed_at),
            producer=producer(),
        )
    later = await repo.append_observation(
        PROJECT,
        OWNER,
        receipt(release, status="success", observed_at=obs.observed_at + timedelta(seconds=1)),
        producer=producer(),
    )
    assert later.id != copies[0].id
    assert len((await repo.list_observations(PROJECT, OWNER)).items) == 2
    for table in ("observations", "releases", "configs", "targets"):
        if table == "configs":
            await repo.append_config(PROJECT, OWNER, DeploymentPlaneConfig())
        with pytest.raises(asyncpg.RaiseError, match="immutable"):
            await db.execute(f"DELETE FROM deployment_plane_{table}")
    with pytest.raises(asyncpg.RaiseError, match="immutable"):
        await db.execute("UPDATE deployment_plane_observations SET trust = 'derived'")
    assert await repo.prune_expired(PROJECT, OWNER) == 0


async def test_sql_idor_membership_admin_and_exact_target(db):
    repo = DeploymentPlaneRepository(db)
    release = await repo.create_release(PROJECT, OWNER, release_input())
    for actor in ("viewer", "editor", "outsider"):
        with pytest.raises(PlaneAccessDeniedError):
            await repo.create_release(PROJECT, actor, release_input("b" * 40))
    await repo.append_config(PROJECT, "admin", DeploymentPlaneConfig())
    assert (await repo.get_release(PROJECT, "viewer", release.id)).id == release.id
    with pytest.raises(PlaneAccessDeniedError):
        await repo.list_releases(PROJECT, "outsider")
    with pytest.raises(PlaneNotFoundError):
        await repo.get_release("project-b", OWNER, release.id)
    with pytest.raises(PlaneNotFoundError):
        await repo.append_observation("project-b", OWNER, receipt(release), producer=producer())
    altered = receipt(release).model_dump()
    altered["target"]["service"] = "other"
    with pytest.raises(ValueError, match="exact release"):
        await repo.append_observation(
            PROJECT, OWNER, ObservationInput.model_validate(altered), producer=producer()
        )
    with pytest.raises(PlaneAccessDeniedError):
        await repo.append_observation(PROJECT, OWNER, receipt(release), producer=producer("admin"))
    await db.execute("UPDATE users SET is_active = FALSE WHERE id = 'owner'")
    with pytest.raises(PlaneAccessDeniedError):
        await repo.list_releases(PROJECT, OWNER)


async def test_sql_temporal_reads_keyset_and_config_history(db):
    repo = DeploymentPlaneRepository(db)
    release = await repo.create_release(PROJECT, OWNER, release_input())
    observed = datetime.now(UTC) - timedelta(days=2)
    before_ingest = datetime.now(UTC) - timedelta(seconds=1)
    one = await repo.append_observation(
        PROJECT, OWNER, receipt(release, observed_at=observed), producer=producer()
    )
    two = await repo.append_observation(
        PROJECT,
        OWNER,
        receipt(release, status="success", observed_at=observed + timedelta(days=1)),
        producer=producer(),
    )
    assert not (await repo.list_observations(PROJECT, OWNER, known_at=before_ingest)).items
    page = await repo.list_observations(PROJECT, OWNER, as_of=observed)
    assert [o.id for o in page.items] == [one.id]
    page = await repo.list_observations(PROJECT, OWNER, limit=1)
    assert page.items[0].id == two.id and page.next_before
    page = await repo.list_observations(PROJECT, OWNER, limit=1, before=page.next_before)
    assert page.items[0].id == one.id and page.next_before is None
    first = await repo.append_config(PROJECT, OWNER, DeploymentPlaneConfig(freshness_seconds=600))
    await repo.append_config(PROJECT, OWNER, DeploymentPlaneConfig(freshness_seconds=1200))
    assert (await repo.get_config(PROJECT, OWNER, known_at=first.ingested_at)).id == first.id
    assert (await repo.get_config("project-b", OWNER)).config.collection_enabled is False
    assert not (await repo.list_releases("project-b", OWNER)).items
    assert one.receipt.observed_at == observed


@pytest_asyncio.fixture
async def client(db, monkeypatch):
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test",
        API_AUTH_TOKEN="shared-token",
        PROXY_IDENTITY_SIGNING_KEY="dedicated-key",
    )
    monkeypatch.setattr("neura.deployment_plane.api.get_settings", lambda: settings)
    get_rate_limiter().reset()
    app = FastAPI()
    app.state.ctx = SimpleNamespace(db_pool=db)
    app.include_router(deployment_plane_router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


def auth(actor="owner"):
    return {"Authorization": f"Bearer {actor}-token"}


def path(project=PROJECT):
    return f"/api/projects/{project}/deployment-plane"


async def test_api_auth_idor_and_untrusted_receipts(client):
    for headers in ({}, {"Authorization": "Bearer shared-token"}, auth("outsider")):
        res = await client.get(path() + "/releases", headers=headers)
        assert res.status_code in (401, 404)
    signed = {
        "Authorization": "Bearer shared-token",
        "x-user-id": "owner",
        "x-user-id-signature": hmac.new(b"dedicated-key", b"owner", "sha256").hexdigest(),
    }
    assert (await client.get(path() + "/config", headers=signed)).status_code == 200
    signed["x-user-id-signature"] = hmac.new(b"shared-token", b"owner", "sha256").hexdigest()
    assert (await client.get(path() + "/config", headers=signed)).status_code == 401
    res = await client.post(
        path() + "/releases", headers=auth(), json=release_input().model_dump(mode="json")
    )
    assert res.status_code == 201, res.text
    release = res.json()
    assert (
        await client.get(path("project-b") + "/releases/" + release["id"], headers=auth())
    ).status_code == 404
    assert (
        await client.post(
            path() + "/releases",
            headers=auth("editor"),
            json=release_input("b" * 40).model_dump(mode="json"),
        )
    ).status_code == 404
    body = {
        "release_id": release["id"],
        "target": release["manifest"]["services"][0],
        "source_id": "railway",
        "source_event_id": "deploy-1",
        "observed_at": datetime.now(UTC).isoformat(),
        "payload": {"kind": "deployment", "deployment_id": "deploy-1", "status": "success"},
    }
    res = await client.post(path() + "/observations", headers=auth(), json=body)
    assert res.status_code == 201, res.text
    assert res.json()["producer"]["trust"] == "operator_reported"
    assert (
        await client.post(
            path() + "/observations",
            headers=auth(),
            json=body | {"trust": "provider_authenticated"},
        )
    ).status_code == 422
    res = await client.get(path() + "/releases/" + release["id"], headers=auth())
    assert res.json()["readiness"] == "unknown"
    assert (await client.get(path() + "/observations?limit=101", headers=auth())).status_code == 422
    assert (
        await client.put(path() + "/config", headers=auth(), content=b"x" * 65537)
    ).status_code == 413


async def test_api_revoked_tokens_and_role_headers_cannot_elevate(client, db):
    await db.execute(
        "INSERT INTO user_api_tokens (id,user_id,token_hash,revoked_at) "
        "VALUES (%s,'owner',%s,now())",
        (uuid4(), hashlib.sha256(b"owner-token").hexdigest()),
    )
    assert (await client.get(path() + "/config", headers=auth())).status_code == 401
    assert (
        await client.put(
            path() + "/config", headers=auth("viewer") | {"x-user-role": "admin"}, json={}
        )
    ).status_code == 404


async def test_empty_snapshot_is_unknown_and_shared_key_fallback_is_rejected(client, monkeypatch):
    res = await client.get(path("project-b") + "/snapshot", headers=auth())
    assert res.status_code == 200, res.text
    assert res.json()["releases"]["items"] == []
    assert res.json()["observations"]["items"] == []
    assert res.json()["readiness"] == "unknown"
    assert res.json()["dependency_coverage"] == "unknown"
    settings = Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test",
        API_AUTH_TOKEN="shared-token",
        PROXY_IDENTITY_SIGNING_KEY="shared-token",
    )
    monkeypatch.setattr("neura.deployment_plane.api.get_settings", lambda: settings)
    headers = {
        "Authorization": "Bearer shared-token",
        "x-user-id": "owner",
        "x-user-id-signature": hmac.new(b"shared-token", b"owner", "sha256").hexdigest(),
    }
    assert (await client.get(path() + "/config", headers=headers)).status_code == 401


async def test_shadow_references_and_sql_fk_are_exactly_project_bound(db):
    repo = DeploymentPlaneRepository(db)
    release_a = await repo.create_release(PROJECT, OWNER, release_input())
    release_b = await repo.create_release("project-b", OWNER, release_input())
    other = await repo.append_observation(
        "project-b", OWNER, receipt(release_b), producer=producer()
    )
    shadow = ObservationInput(
        release_id=release_a.id,
        target=release_a.manifest.services[0],
        source_id="policy",
        source_event_id="rule-1",
        observed_at=datetime.now(UTC),
        payload={
            "kind": "shadow",
            "policy_id": "candidate",
            "verdict": "insufficient",
            "rules": [
                {
                    "rule_id": "ci",
                    "verdict": "insufficient",
                    "reason_code": "missing",
                    "evidence_ids": [other.id],
                }
            ],
        },
    )
    with pytest.raises(ValueError, match="exact release target"):
        await repo.append_observation(PROJECT, OWNER, shadow, producer=producer())
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await db.execute(
            "INSERT INTO deployment_plane_targets "
            "(project_id,release_id,repository,commit_sha,environment,service) "
            "VALUES ('project-b',%s,'acme/api',%s,'preprod','api')",
            (release_a.id, "a" * 40),
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await db.execute(
            "INSERT INTO deployment_plane_targets "
            "(project_id,release_id,repository,commit_sha,environment,service) "
            "VALUES ('project-a',%s,'acme/api','abc123','preprod','other')",
            (release_a.id,),
        )


async def test_migration_downgrade_reupgrade_and_expired_only_retention(db):
    repo = DeploymentPlaneRepository(db)
    release = await repo.create_release(PROJECT, OWNER, release_input())
    original = await repo.append_observation(PROJECT, OWNER, receipt(release), producer=producer())
    await db.execute(
        "INSERT INTO deployment_plane_observations "
        "(id,project_id,release_id,repository,commit_sha,environment,service,kind,source_id,"
        "source_event_id,producer_id,trust,actor_user_id,observed_at,ingested_at,expires_at,"
        "payload,idempotency_key,content_hash) "
        "SELECT %s,project_id,release_id,repository,commit_sha,"
        "environment,service,kind,source_id,source_event_id,producer_id,trust,actor_user_id,"
        "now()-interval '100 days',now()-interval '100 days',now()-interval '10 days',"
        "payload,%s,content_hash FROM deployment_plane_observations WHERE id = %s",
        (uuid4(), "f" * 64, original.id),
    )
    assert len((await repo.list_observations(PROJECT, OWNER)).items) == 1
    assert await repo.prune_expired(PROJECT, OWNER) == 1
    assert len((await repo.list_observations(PROJECT, OWNER)).items) == 1
    migration = importlib.import_module("neura.db.migrations.versions.080_deployment_plane")
    async with db.pool.acquire() as conn:

        class Recorder:
            @staticmethod
            def execute(query):
                statements.append(str(query))

        statements = []
        from unittest.mock import patch

        with patch.object(migration, "op", Recorder):
            provenance = importlib.import_module(
                "neura.db.migrations.versions.081_deployment_provenance"
            )
            with patch.object(provenance, "op", Recorder):
                provenance.downgrade()
            migration.downgrade()
        async with conn.transaction():
            for statement in statements:
                await conn.execute(statement)
        assert await conn.fetchval("SELECT to_regclass('deployment_plane_releases')") is None
        statements.clear()
        with patch.object(migration, "op", Recorder):
            migration.upgrade()
            with patch.object(provenance, "op", Recorder):
                provenance.upgrade()
        async with conn.transaction():
            for statement in statements:
                await conn.execute(statement)
        assert await conn.fetchval("SELECT to_regclass('deployment_plane_releases')") is not None


def policy_input(project=PROJECT):
    return RegistrationInput(
        kind="policy",
        key="safety",
        version="v1",
        name="Release safety",
        definition=PolicyDefinition.model_validate(
            {
                "policy_id": "safety",
                "version": "v1",
                "source_reference": "operator-policy-v1",
                "project_id": project,
                "environment": "preview",
                "freshness_seconds": 300,
                "services": [
                    {
                        "service": service,
                        "repository": "acme/api",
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
                        "railway_source": {
                            "source_id": "railway",
                            "producer_id": "collector-railway",
                        },
                    }
                    for service in ("api", "worker")
                ],
            }
        ),
    )


async def test_durable_aggregate_and_separate_target_shadows(db):
    repo = DeploymentProvenanceRepository(db)
    value = release_input().model_dump(mode="json")
    value["manifest"]["services"][0]["environment"] = "preview"
    value["manifest"]["services"].append({**value["manifest"]["services"][0], "service": "worker"})
    release = await repo.create_release(PROJECT, OWNER, ReleaseInput.model_validate(value))
    registration = await repo.register_definition(PROJECT, OWNER, policy_input())
    assert registration == await repo.register_definition(PROJECT, OWNER, policy_input())
    with pytest.raises(ReceiptConflictError):
        await repo.register_definition(
            PROJECT, OWNER, policy_input().model_copy(update={"name": "Changed"})
        )
    # Persist actual authenticated provider receipts, not subclasses or model mocks.
    from tests.test_deployment_policy import preview_evidence

    now = datetime.now(UTC)
    for target in release.manifest.services:
        for record in preview_evidence(release):
            await repo.append_observation(
                PROJECT,
                OWNER,
                record.receipt.model_copy(
                    update={
                        "target": target,
                        "observed_at": now,
                        "payload": record.receipt.payload.model_copy(
                            update={"reported_commit_sha": target.commit_sha}
                        )
                        if record.receipt.payload.kind in ("ci", "deployment")
                        else record.receipt.payload,
                    }
                ),
                producer=record.producer.model_copy(update={"actor_user_id": OWNER}),
            )
    evaluated = datetime.now(UTC)
    request = EvaluationInput(
        registration_id=registration.id, evaluated_at=evaluated, known_at=evaluated
    )
    stored = await repo.assess_release(PROJECT, OWNER, release.id, request)
    assert stored.assessment.decision == "would_allow"
    assert len(stored.assessment.services) == 2
    assert stored == await repo.assess_release(PROJECT, OWNER, release.id, request)
    assert (await repo.list_assessments(PROJECT, OWNER)).items == (stored,)
    assert not (await repo.list_assessments(PROJECT, OWNER, as_of=now)).items
    history = (await repo.list_observations(PROJECT, OWNER, release_id=release.id)).items
    shadows = [r for r in history if r.receipt.payload.kind == "shadow"]
    assert len(shadows) == 2
    for shadow in shadows:
        assert shadow.receipt.payload.assessment_id == stored.id
        assert shadow.receipt.payload.policy_digest == registration.registration.definition.digest()
        assert shadow.receipt.payload.verdict == "pass"
        assert all(
            any(r.id == eid and r.receipt.target == shadow.receipt.target for r in history)
            for rule in shadow.receipt.payload.rules
            for eid in rule.evidence_ids
        )
    with pytest.raises(PlaneNotFoundError):
        await repo.get_registration("project-b", OWNER, registration.id)
    with pytest.raises(PlaneAccessDeniedError):
        await repo.register_definition(PROJECT, "member", policy_input())
    with pytest.raises(Exception, match="immutable"):
        await db.execute(
            "UPDATE deployment_plane_registrations SET digest=%s WHERE id=%s",
            ("f" * 64, registration.id),
        )
    with pytest.raises(Exception, match="immutable"):
        await db.execute("DELETE FROM deployment_plane_assessments WHERE id=%s", (stored.id,))


async def test_registration_assessment_api_auth_and_pagination(client):
    body = policy_input().model_dump(mode="json")
    assert (
        await client.post(path() + "/registrations", headers=auth("viewer"), json=body)
    ).status_code == 404
    response = await client.post(path() + "/registrations", headers=auth(), json=body)
    assert response.status_code == 200, response.text
    identity = response.json()["id"]
    assert (
        await client.get(path() + "/registrations", headers=auth("outsider"))
    ).status_code == 404
    assert (
        await client.get(path() + "/registrations?limit=201", headers=auth())
    ).status_code == 422
    release = (
        await client.post(
            path() + "/releases", headers=auth(), json=release_input().model_dump(mode="json")
        )
    ).json()
    response = await client.post(
        path() + f"/releases/{release['id']}/assessments",
        headers=auth(),
        json={"registration_id": identity},
    )
    assert response.status_code == 200, response.text
    assert response.json()["assessment"]["decision"] == "insufficient_evidence"
    page = await client.get(path() + "/assessments", headers=auth("viewer"))
    assert page.status_code == 200 and len(page.json()["items"]) == 1
    wrong = policy_input("project-b").model_dump(mode="json")
    assert (
        await client.post(path() + "/registrations", headers=auth(), json=wrong)
    ).status_code == 422


@pytest.mark.parametrize("status", [200, 503, None])
async def test_persisted_runtime_http_failure_cannot_allow_shadow(db, status):
    from neura.deployment_plane.dependencies import (
        DependencySpec,
        RegisteredSource,
        RuntimeIdentity,
        ServiceReadinessReceipt,
        normalize_dependency,
    )
    from neura.deployment_plane.models import DependencyRequirement
    from tests.test_deployment_policy import NOW, proposed_evidence, runtime_case

    repo = DeploymentProvenanceRepository(db)
    release_value = release_input().model_dump(mode="json")
    release_value["manifest"]["services"][0]["environment"] = "preprod"
    release = await repo.create_release(PROJECT, OWNER, ReleaseInput.model_validate(release_value))
    _, definition = runtime_case.__wrapped__(
        release, policy_input().definition.model_dump(mode="json")
    )
    definition["project_id"] = PROJECT
    definition["services"][0]["repository"] = release.manifest.services[0].repository
    definition["services"] = definition["services"][:1]
    definition["services"][0]["canary"].update(bake_seconds=0, minimum_runs=1)
    registration = await repo.register_definition(
        PROJECT,
        OWNER,
        RegistrationInput(
            kind="policy",
            key=definition["policy_id"],
            version="v1",
            name="Runtime HTTP safety",
            definition=PolicyDefinition.model_validate(definition),
        ),
    )
    # Preserve normalized runtime status through SQL persistence and policy evaluation.
    now = datetime.now(UTC)
    target = release.manifest.services[0]
    source = RegisteredSource(
        project_id=PROJECT,
        source_id="runtime",
        producer_id="collector-runtime",
        trust="runtime_probe",
        identity=RuntimeIdentity(target=target, cohort="blue"),
        registered_at=release.created_at,
    )
    spec = DependencySpec(
        kind="service_readiness",
        identity=source.identity,
        sources=(source,),
        requirement=DependencyRequirement(
            dependency_id="runtime-http",
            category="runtime",
            endpoint="https://api.example.com/version",
        ),
    )
    normalized = normalize_dependency(
        spec,
        source,
        ServiceReadinessReceipt(
            project_id=PROJECT,
            release_id=release.id,
            source_id="runtime",
            source_event_id="runtime-http",
            observed_at=now,
            identity=source.identity,
            endpoint="https://api.example.com/version",
            readiness="ready",
            observed_commit_sha=target.commit_sha,
            http_status=status,
        ),
        actor_user_id=OWNER,
    )
    for evidence in proposed_evidence(release):
        if evidence.receipt.payload.kind == "runtime_version":
            receipt, producer = normalized.receipt, normalized.producer
        else:
            payload = evidence.receipt.payload
            if payload.kind in ("ci", "deployment"):
                payload = payload.model_copy(update={"reported_commit_sha": target.commit_sha})
            if payload.kind == "canary":
                payload = payload.model_copy(
                    update={
                        "runtime_versions": tuple(
                            v.model_copy(
                                update={
                                    "repository": target.repository,
                                    "observed_commit_sha": target.commit_sha,
                                }
                            )
                            for v in payload.runtime_versions
                        )
                    }
                )
            receipt = evidence.receipt.model_copy(
                update={
                    "target": target,
                    "observed_at": now - (NOW - evidence.receipt.observed_at),
                    "payload": payload,
                }
            )
            producer = evidence.producer.model_copy(update={"actor_user_id": OWNER})
        await repo.append_observation(PROJECT, OWNER, receipt, producer=producer)
    evaluated = datetime.now(UTC)
    stored = await repo.assess_release(
        PROJECT,
        OWNER,
        release.id,
        EvaluationInput(
            registration_id=registration.id,
            evaluated_at=evaluated,
            known_at=evaluated,
        ),
    )
    passing = status != 503
    assert stored.assessment.decision == ("would_allow" if passing else "would_block")
    runtime_rule = next(r for r in stored.assessment.services[0].rules if r.rule_id == "runtime")
    assert runtime_rule.verdict == ("pass" if passing else "fail")
    history = (await repo.list_observations(PROJECT, OWNER, release_id=release.id)).items
    shadow = next(r.receipt.payload for r in history if r.receipt.payload.kind == "shadow")
    assert shadow.verdict == ("pass" if passing else "fail")
    assert (
        next(
            r for r in history if r.receipt.payload.kind == "runtime_version"
        ).receipt.payload.http_status
        == status
    )


async def assessment_case(db):
    repo = DeploymentProvenanceRepository(db)
    value = release_input().model_dump(mode="json")
    value["manifest"]["services"][0]["environment"] = "preview"
    value["manifest"]["services"].append({**value["manifest"]["services"][0], "service": "worker"})
    release = await repo.create_release(PROJECT, OWNER, ReleaseInput.model_validate(value))
    registration = await repo.register_definition(PROJECT, OWNER, policy_input())
    evaluated = datetime.now(UTC)
    request = EvaluationInput(
        registration_id=registration.id, evaluated_at=evaluated, known_at=evaluated
    )
    return repo, release, registration, request


async def test_assessment_rejects_temporal_order_before_any_write(client, db):
    repo, release, registration, request = await assessment_case(db)
    response = await client.post(
        path() + f"/releases/{release.id}/assessments",
        headers=auth(),
        json={
            "registration_id": str(registration.id),
            "evaluated_at": (request.evaluated_at - timedelta(seconds=1)).isoformat(),
            "known_at": request.known_at.isoformat(),
        },
    )
    assert response.status_code == 422, response.text
    assert (await db.execute("SELECT count(*) AS n FROM deployment_plane_assessments"))[0]["n"] == 0
    assert (await db.execute("SELECT count(*) AS n FROM deployment_plane_observations"))[0][
        "n"
    ] == 0
    with pytest.raises(ValueError, match="Knowledge boundary"):
        await repo.assess_release(
            PROJECT,
            OWNER,
            release.id,
            request.model_copy(
                update={"evaluated_at": request.evaluated_at - timedelta(seconds=1)}
            ),
        )
    assert (await db.execute("SELECT count(*) AS n FROM deployment_plane_assessments"))[0]["n"] == 0


@pytest.mark.parametrize("preexisting", [False, True])
async def test_assessment_and_shadows_are_atomic_even_on_dedup(db, preexisting, monkeypatch):
    import hashlib

    from neura.deployment_plane.models import canonical_json
    from neura.deployment_plane.policy import evaluate_release

    repo, release, registration, request = await assessment_case(db)
    appended = []
    original_append = DeploymentProvenanceRepository.append_observation

    async def append(self, *args, **kwargs):
        record = await original_append(self, *args, **kwargs)
        appended.append(record.receipt.target.service)
        return record

    monkeypatch.setattr(DeploymentProvenanceRepository, "append_observation", append)
    existing_id = uuid4()
    if preexisting:
        result = evaluate_release(
            release,
            (),
            registration.registration.definition,
            evaluated_at=request.evaluated_at,
            known_at=request.known_at,
            evidence_complete=True,
        )
        content = canonical_json(
            {"registration_id": str(registration.id), "assessment": result.model_dump(mode="json")}
        )
        await db.execute(
            "INSERT INTO deployment_plane_assessments "
            "(id,project_id,release_id,registration_id,assessment,digest,created_by) "
            "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s)",
            (
                existing_id,
                PROJECT,
                release.id,
                registration.id,
                result.model_dump_json(),
                hashlib.sha256(content.encode()).hexdigest(),
                OWNER,
            ),
        )
    await db.execute(
        "CREATE FUNCTION reject_worker_shadow() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN IF NEW.kind='shadow' AND NEW.service='worker' THEN "
        "RAISE EXCEPTION 'controlled shadow failure'; END IF; RETURN NEW; END; $$"
    )
    await db.execute(
        "CREATE TRIGGER reject_worker_shadow BEFORE INSERT ON deployment_plane_observations "
        "FOR EACH ROW EXECUTE FUNCTION reject_worker_shadow()"
    )
    with pytest.raises(Exception, match="controlled shadow failure"):
        await repo.assess_release(PROJECT, OWNER, release.id, request)
    assert appended == ["api"]
    assert (await db.execute("SELECT count(*) AS n FROM deployment_plane_assessments"))[0][
        "n"
    ] == int(preexisting)
    assert (
        await db.execute(
            "SELECT count(*) AS n FROM deployment_plane_observations WHERE kind='shadow'"
        )
    )[0]["n"] == 0
    await db.execute("DROP TRIGGER reject_worker_shadow ON deployment_plane_observations")
    stored = await repo.assess_release(PROJECT, OWNER, release.id, request)
    if preexisting:
        assert stored.id == existing_id
    assert await repo.assess_release(PROJECT, OWNER, release.id, request) == stored
    assert (await db.execute("SELECT count(*) AS n FROM deployment_plane_assessments"))[0]["n"] == 1
    assert (
        await db.execute(
            "SELECT count(*) AS n FROM deployment_plane_observations WHERE kind='shadow'"
        )
    )[0]["n"] == 2


async def test_saturated_history_never_persists_passing_target_shadow(db, monkeypatch):
    from neura.deployment_plane.models import ObservationPage
    from tests.test_deployment_policy import preview_evidence

    repo, release, registration, request = await assessment_case(db)
    now = datetime.now(UTC)
    for target in release.manifest.services:
        for record in preview_evidence(release):
            await repo.append_observation(
                PROJECT,
                OWNER,
                record.receipt.model_copy(update={"target": target, "observed_at": now}),
                producer=record.producer.model_copy(update={"actor_user_id": OWNER}),
            )
    evaluated = datetime.now(UTC)
    request = EvaluationInput(
        registration_id=registration.id, evaluated_at=evaluated, known_at=evaluated
    )
    history = (await repo.list_observations(PROJECT, OWNER, release_id=release.id)).items
    calls = 0

    async def saturated(*args, **kwargs):
        nonlocal calls
        calls += 1
        return ObservationPage(items=history if calls == 1 else (), next_before=1000 - calls)

    monkeypatch.setattr(repo, "list_observations", saturated)
    stored = await repo.assess_release(PROJECT, OWNER, release.id, request)
    assert calls == 100
    assert stored.assessment.decision == "insufficient_evidence"
    assert all(s.decision != "would_allow" for s in stored.assessment.services)
    shadows = await db.execute(
        "SELECT payload FROM deployment_plane_observations WHERE kind='shadow'"
    )
    assert len(shadows) == 2
    for row in shadows:
        payload = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
        assert payload["verdict"] == "insufficient"
        assert any(rule["reason_code"] == "history_incomplete" for rule in payload["rules"])


async def test_real_canary_approval_api_sql_roundtrip(client):
    release = (
        await client.post(
            path() + "/releases", headers=auth(), json=release_input().model_dump(mode="json")
        )
    ).json()
    run = str(uuid4())
    payloads = [
        CanaryPayload(
            run_id=run,
            verdict="pass",
            definition_version="v1",
            definition_digest="d" * 64,
            identity_reference="isolated",
            fixture_reference="fixture",
            steps=tuple(
                CanaryStep(step=s, verdict="pass")
                for s in ("sign_in", "feed_tickets", "fixture_ticket")
            ),
            runtime_versions=(
                CanaryRuntimeVersion(
                    repository="acme/api",
                    service="api",
                    observed_commit_sha="a" * 40,
                    request_correlation=run,
                ),
            ),
        ),
        ApprovalPayload(
            gate_id="approval",
            tenant_id=uuid4(),
            runtime_cohort="preprod-api",
            observed_commit_sha="a" * 40,
            effective=True,
            tenant_name="Flow Testing",
            runtime_cohort_name="Preprod API",
        ),
    ]
    for payload in payloads:
        receipt_body = {
            "release_id": release["id"],
            "target": release["manifest"]["services"][0],
            "source_id": "operator",
            "source_event_id": str(uuid4()),
            "observed_at": datetime.now(UTC).isoformat(),
            "payload": payload.model_dump(mode="json"),
        }
        response = await client.post(path() + "/observations", headers=auth(), json=receipt_body)
        assert response.status_code == 201, response.text
        assert response.json()["receipt"]["payload"] == payload.model_dump(mode="json")
        assert response.json()["producer"]["trust"] == "operator_reported"
    history = (await client.get(path() + "/observations", headers=auth())).json()["items"]
    assert {r["receipt"]["payload"]["kind"] for r in history} == {"approval", "canary"}
