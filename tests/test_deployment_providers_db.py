"""Real ledger/provider integration in foundation's disposable loopback schemas."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import httpx
import pytest

import tests.test_deployment_plane_db as foundation
import tests.test_deployment_providers as fixtures
from neura.db.repositories.deployment_plane_repo import (
    DeploymentPlaneRepository,
    PlaneAccessDeniedError,
    ReceiptConflictError,
)
from neura.db.repositories.project_integration_repo import ProjectIntegrationRepository
from neura.deployment_plane.models import DeploymentPlaneConfig
from neura.deployment_plane.providers import (
    GitHubEvidenceClient,
    PollContext,
    RailwayEvidenceClient,
    reconcile_release_target,
)

pytestmark = pytest.mark.skipif(not foundation.DSN, reason="Explicit local test DSN required")
db = foundation.db


async def scope(db):
    plane = DeploymentPlaneRepository(db)
    release = await plane.create_release(
        foundation.PROJECT, foundation.OWNER, foundation.release_input()
    )
    await plane.append_config(
        foundation.PROJECT,
        foundation.OWNER,
        DeploymentPlaneConfig(
            collection_enabled=True,
            services=(fixtures.BINDING,),
        ),
    )
    await db.execute("""
        CREATE TABLE project_integrations (
            id text PRIMARY KEY, project_id text, integration_type text,
            config jsonb, created_at timestamptz DEFAULT now());
        INSERT INTO project_integrations VALUES
            ('binding','project-a','github','{"repo_full_name":"acme/api"}',now()),
            ('other','project-b','github','{"repo_full_name":"other/repo"}',now());
    """)
    context = PollContext(
        project_id=foundation.PROJECT,
        actor_user_id=foundation.OWNER,
        release_id=release.id,
        target=release.manifest.services[0],
        run_id="poll-1",
        started_at=fixtures.TIME,
    )
    return plane, ProjectIntegrationRepository(db), context


def clients(node, *, status=200):
    requests = []

    def railway(request):
        requests.append(request)
        return httpx.Response(status, json=fixtures.railway_page([node]))

    def github(request):
        requests.append(request)
        if request.url.path.endswith("check-runs"):
            return httpx.Response(
                status, json={"total_count": 1, "check_runs": [fixtures.check_run()]}
            )
        return httpx.Response(status, json=fixtures.combined([fixtures.status_record()]))

    return (
        RailwayEvidenceClient(token="controlled", transport=httpx.MockTransport(railway)),
        GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(github)),
        requests,
    )


async def test_ledger_overlap_replay_status_transition_and_outage(db):
    plane, integrations, context = await scope(db)
    node = fixtures.deployment("DEPLOYING")
    railway, github, requests = clients(node)
    try:

        async def run(ctx):
            return await reconcile_release_target(
                plane, integrations, ctx, collection_enabled=True, railway=railway, github=github
            )

        first, overlap = await asyncio.gather(run(context), run(context))
        assert first.observation_ids == overlap.observation_ids
        history = await plane.list_observations(context.project_id, context.actor_user_id)
        assert len(history.items) == 7
        assert all(o.producer.trust == "provider_authenticated" for o in history.items)
        assert all(o.receipt.target == context.target for o in history.items)
        assert "secret label" not in repr(history) and "do-not-retain" not in repr(history)
        poll2 = context.model_copy(
            update={"run_id": "poll-2", "started_at": context.started_at + timedelta(seconds=1)}
        )
        second = await run(poll2)
        assert first.observation_ids[0] == second.observation_ids[0]
        assert (
            len((await plane.list_observations(context.project_id, context.actor_user_id)).items)
            == 10
        )
        node["status"] = "SUCCESS"
        node["updatedAt"] = "2026-09-02T00:00:00Z"
        poll3 = context.model_copy(
            update={"run_id": "poll-3", "started_at": context.started_at + timedelta(days=1)}
        )
        await run(poll3)
        history = await plane.list_observations(context.project_id, context.actor_user_id)
        deployments = [o for o in history.items if o.receipt.payload.kind == "deployment"]
        assert {o.receipt.payload.status for o in deployments} == {"deploying", "success"}
        assert len(deployments) == 2 and len(history.items) == 14
        assert all(
            request.url.host in {"api.github.com", "backboard.railway.com"} for request in requests
        )
        failed_railway, failed_github, _ = clients(node, status=503)
        try:
            await reconcile_release_target(
                plane,
                integrations,
                context.model_copy(update={"run_id": "poll-outage"}),
                collection_enabled=True,
                railway=failed_railway,
                github=failed_github,
            )
            history = await plane.list_observations(context.project_id, context.actor_user_id)
            assert len(history.items) == 17
            assert (
                sum(
                    o.receipt.payload.kind == "provider_sync"
                    and o.receipt.payload.outcome == "unavailable"
                    for o in history.items
                )
                == 3
            )
            assert len([o for o in history.items if o.receipt.payload.kind == "deployment"]) == 2
        finally:
            await failed_railway.aclose()
            await failed_github.aclose()
    finally:
        await railway.aclose()
        await github.aclose()


@pytest.mark.parametrize(
    "actor,project",
    [
        ("viewer", "project-a"),
        ("editor", "project-a"),
        ("outsider", "project-a"),
        ("viewer", "project-b"),
    ],
)
async def test_actual_ledger_membership_before_provider_access(db, actor, project):
    plane, integrations, context = await scope(db)
    railway, github, requests = clients(fixtures.deployment())
    try:
        with pytest.raises(PlaneAccessDeniedError):
            await reconcile_release_target(
                plane,
                integrations,
                context.model_copy(
                    update={
                        "actor_user_id": actor,
                        "project_id": project,
                    }
                ),
                collection_enabled=True,
                railway=railway,
                github=github,
            )
        assert not requests
        assert not (await plane.list_observations(context.project_id, context.actor_user_id)).items
    finally:
        await railway.aclose()
        await github.aclose()


async def test_actual_ledger_disabled_flags_and_manifest_before_network(db):
    plane, integrations, context = await scope(db)
    railway, github, requests = clients(fixtures.deployment())
    try:
        disabled = await reconcile_release_target(
            plane, integrations, context, railway=railway, github=github
        )
        assert not disabled.enabled and not requests
        bad_target = context.target.model_copy(update={"commit_sha": "b" * 40})
        with pytest.raises(ValueError, match="manifest"):
            await reconcile_release_target(
                plane,
                integrations,
                context.model_copy(update={"target": bad_target}),
                collection_enabled=True,
                railway=railway,
                github=github,
            )
        assert not requests
        await plane.append_config(
            context.project_id, context.actor_user_id, DeploymentPlaneConfig()
        )
        disabled = await reconcile_release_target(
            plane, integrations, context, collection_enabled=True, railway=railway, github=github
        )
        assert not disabled.enabled and not requests
    finally:
        await railway.aclose()
        await github.aclose()


async def test_actual_ledger_different_source_sha_is_operational_and_poll_conflicts(db):
    plane, integrations, context = await scope(db)
    node = fixtures.deployment(sha="b" * 40)
    railway, github, _ = clients(node)
    try:
        await reconcile_release_target(
            plane, integrations, context, collection_enabled=True, railway=railway, github=github
        )
        observations = (
            await plane.list_observations(context.project_id, context.actor_user_id)
        ).items
        operational = next(o for o in observations if o.receipt.payload.kind == "deployment")
        assert operational.receipt.target is None and operational.receipt.release_id is None
        assert operational.receipt.payload.reported_commit_sha == "b" * 40
        bound = (
            await plane.list_observations(
                context.project_id, context.actor_user_id, release_id=context.release_id
            )
        ).items
        assert operational.id not in {o.id for o in bound}
        node["meta"]["repo"] = "other/repo"
        with pytest.raises(ReceiptConflictError):
            await reconcile_release_target(
                plane,
                integrations,
                context,
                collection_enabled=True,
                railway=railway,
                github=github,
            )
    finally:
        await railway.aclose()
        await github.aclose()


@pytest.mark.parametrize(
    "variant", ["duplicate", "cross_project", "invalid_json", "missing_service"]
)
async def test_explicit_binding_failures_never_make_github_requests(db, variant):
    plane, integrations, context = await scope(db)
    if variant == "duplicate":
        await db.execute(
            "INSERT INTO project_integrations VALUES "
            "('duplicate','project-a','github','{\"repo_full_name\":\"acme/api\"}',now())"
        )
    elif variant == "cross_project":
        await db.execute(
            "UPDATE project_integrations SET project_id='project-b' WHERE id='binding'"
        )
    elif variant == "invalid_json":
        await db.execute(
            "UPDATE project_integrations SET config='\"invalid json encoded config\"' "
            "WHERE id='binding'"
        )
    else:
        await plane.append_config(
            context.project_id,
            context.actor_user_id,
            DeploymentPlaneConfig(collection_enabled=True),
        )
    railway, github, requests = clients(fixtures.deployment())
    try:
        result = await reconcile_release_target(
            plane, integrations, context, collection_enabled=True, railway=railway, github=github
        )
        assert result.batches[-1].provider == "github" and result.batches[-1].outcome == "partial"
        assert all(request.url.host == "backboard.railway.com" for request in requests)
        if variant == "missing_service":
            assert not requests
    finally:
        await railway.aclose()
        await github.aclose()


async def test_missing_clients_are_unavailable_and_no_receipts_are_invented(db):
    plane, integrations, context = await scope(db)
    result = await reconcile_release_target(plane, integrations, context, collection_enabled=True)
    assert len(result.batches) == 3 and all(b.outcome == "unavailable" for b in result.batches)
    observations = (await plane.list_observations(context.project_id, context.actor_user_id)).items
    assert len(observations) == 3 and all(
        o.receipt.payload.kind == "provider_sync" for o in observations
    )


async def test_lost_clients_overwrite_neither_history_nor_source_identity(db):
    plane, integrations, context = await scope(db)
    railway, github, _ = clients(fixtures.deployment())
    try:
        first = await reconcile_release_target(
            plane, integrations, context, collection_enabled=True, railway=railway, github=github
        )
        outage = await reconcile_release_target(
            plane,
            integrations,
            context.model_copy(
                update={
                    "run_id": "missing-clients",
                    "started_at": context.started_at + timedelta(seconds=1),
                }
            ),
            collection_enabled=True,
        )
        assert [b.resource for b in first.batches] == [b.resource for b in outage.batches]
        history = (
            await plane.list_observations(context.project_id, context.actor_user_id, limit=100)
        ).items
        assert len(history) == 10 and all(
            o.receipt.payload.outcome == "unavailable" for o in history[:3]
        )
        assert len({o.id for o in history}) == 10
    finally:
        await railway.aclose()
        await github.aclose()
