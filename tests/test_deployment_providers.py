from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest

from neura.deployment_plane.models import ServiceBinding
from neura.deployment_plane.providers import CollectionLimits, RailwayEvidenceClient

PROJECT = UUID(int=1)
ENVIRONMENT = UUID(int=2)
SERVICE = UUID(int=3)
SHA = "a" * 40
TIME = datetime(2026, 9, 1, tzinfo=UTC)
BINDING = ServiceBinding(
    repository="acme/api",
    service="api",
    environment="preprod",
    railway_project_id=PROJECT,
    railway_environment_id=ENVIRONMENT,
    railway_service_id=SERVICE,
)


def deployment(status="SUCCESS", sha=SHA, **extra):
    return {
        "id": "deploy-1",
        "status": status,
        "createdAt": "2026-08-01T00:00:00Z",
        "updatedAt": TIME.isoformat(),
        "statusUpdatedAt": TIME.isoformat(),
        "projectId": str(PROJECT),
        "environmentId": str(ENVIRONMENT),
        "serviceId": str(SERVICE),
        "url": None,
        "meta": {
            "commitHash": sha,
            "repo": "Acme/api",
            "branch": "main",
            "plans": {"secret": "do-not-retain"},
        },
        **extra,
    }


def railway_page(nodes, *, more=False, cursor=None):
    return {
        "data": {
            "deployments": {
                "edges": [{"node": node} for node in nodes],
                "pageInfo": {"hasNextPage": more, "endCursor": cursor},
            }
        }
    }


async def test_railway_paginates_old_creation_and_discards_raw_metadata():
    requests = []

    def handle(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.headers["User-Agent"] == "Neura-read-only-verification"
        assert "creator" not in body["query"] and "variable" not in body["query"]
        if body["variables"]["after"] is None:
            return httpx.Response(200, json=railway_page([], more=True, cursor="next"))
        return httpx.Response(200, json=railway_page([deployment()]))

    client = RailwayEvidenceClient(
        token="controlled-test-token", transport=httpx.MockTransport(handle)
    )
    try:
        batch = await client.collect(BINDING, limits=CollectionLimits(page_size=1, max_pages=3))
        assert batch.outcome == "complete"
        assert len(batch.receipts) == 1
        receipt = batch.receipts[0]
        assert receipt.observed_at == TIME
        assert receipt.payload.status == "success"
        assert receipt.repository == "acme/api" and receipt.payload.reported_commit_sha == SHA
        assert receipt.payload.reported_repository == "acme/api"
        assert receipt.payload.reported_ref == "main"
        assert receipt.payload.provider_created_at == datetime(2026, 8, 1, tzinfo=UTC)
        assert receipt.payload.provider_updated_at == TIME
        assert receipt.payload.provider_status_updated_at == TIME
        assert "do-not-retain" not in repr(batch) and "plans" not in repr(batch)
        assert len(requests) == 2
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "state,expected",
    [
        ("success", "success"),
        ("failure", "failure"),
        ("error", "failure"),
        ("pending", "unknown"),
        ("provider-new-state", "unknown"),
    ],
)
async def test_github_status_semantics(state, expected):
    from neura.deployment_plane.providers import GitHubEvidenceClient

    def handle(request):
        if request.url.path.endswith("check-runs"):
            return httpx.Response(200, json={"total_count": 0, "check_runs": []})
        return httpx.Response(200, json=combined([status_record(state=state)]))

    client = GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        checks, statuses = await client.collect("acme/api", SHA)
        assert not checks.receipts
        summary = statuses.receipts[-1].payload
        assert summary.conclusion == expected
        assert statuses.receipts[0].payload.url is None
        if state == "pending":
            assert summary.status == "in_progress"
    finally:
        await client.aclose()


async def test_github_paginated_checks_and_statuses_and_partial_summary():
    from neura.deployment_plane.providers import GitHubEvidenceClient

    pages = []

    def handle(request):
        page = int(request.url.params["page"])
        pages.append((request.url.path, page))
        if request.url.path.endswith("check-runs"):
            assert request.url.params["filter"] == "latest"
            data = {"total_count": 2, "check_runs": [check_run(page)]}
        else:
            node = status_record(page)
            node["context"] = f"context-{page}"
            data = {**combined([node]), "total_count": 2}
        headers = {"Link": '<https://evil.example/secret>; rel="next"'} if page == 1 else {}
        return httpx.Response(200, json=data, headers=headers)

    client = GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        checks, statuses = await client.collect(
            "acme/api", SHA, limits=CollectionLimits(page_size=1)
        )
        assert checks.outcome == statuses.outcome == "complete"
        assert len(checks.receipts) == 2 and len(statuses.receipts) == 3
        assert len(pages) == 4
        checks, statuses = await client.collect(
            "acme/api", SHA, limits=CollectionLimits(page_size=1, max_pages=1)
        )
        assert checks.outcome == statuses.outcome == "partial"
        assert statuses.receipts[-1].payload.conclusion == "unknown"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "field,value", [("head_sha", "b" * 40), ("app", None), ("completed_at", None)]
)
async def test_github_missing_or_mismatched_source_is_not_candidate(field, value):
    from neura.deployment_plane.providers import GitHubEvidenceClient

    node = {**check_run(), field: value}

    client = GitHubEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(200, json={"total_count": 1, "check_runs": [node]})
                if request.url.path.endswith("check-runs")
                else httpx.Response(200, json=combined([]))
            )
        ),
    )
    try:
        checks, _ = await client.collect("acme/api", SHA)
        assert checks.outcome == "partial" and not checks.receipts
    finally:
        await client.aclose()


async def test_github_in_progress_never_accepts_success_conclusion():
    from neura.deployment_plane.providers import GitHubEvidenceClient

    client = GitHubEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda request: (
                httpx.Response(
                    200, json={"total_count": 1, "check_runs": [check_run(status="in_progress")]}
                )
                if request.url.path.endswith("check-runs")
                else httpx.Response(200, json=combined([]))
            )
        ),
    )
    try:
        checks, _ = await client.collect("acme/api", SHA)
        assert checks.receipts[0].payload.status == "in_progress"
        assert checks.receipts[0].payload.conclusion == "unknown"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "status,headers,outcome",
    [
        (403, {}, "unauthorized"),
        (429, {}, "rate_limited"),
        (403, {"Retry-After": "60"}, "rate_limited"),
        (503, {}, "unavailable"),
    ],
)
async def test_github_errors_are_unavailable(status, headers, outcome):
    from neura.deployment_plane.providers import GitHubEvidenceClient

    client = GitHubEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(status, headers=headers, json={"secret": "never-stored"})
        ),
    )
    try:
        batches = await client.collect("acme/api", SHA)
        assert all(b.outcome == outcome and not b.receipts for b in batches)
        assert "never-stored" not in repr(batches)
    finally:
        await client.aclose()


async def test_reconciliation_checks_authority_before_network():
    from unittest.mock import AsyncMock

    from neura.deployment_plane.models import EvidenceTarget
    from neura.deployment_plane.providers import PollContext, reconcile_release_target

    plane, integrations, github = AsyncMock(), AsyncMock(), AsyncMock()
    plane.authorize.side_effect = PermissionError("denied")
    context = PollContext(
        project_id="project",
        actor_user_id="actor",
        release_id=UUID(int=11),
        target=EvidenceTarget(
            repository="acme/api", commit_sha=SHA, service="api", environment="preprod"
        ),
        run_id="poll-1",
        started_at=TIME,
    )
    with pytest.raises(PermissionError):
        await reconcile_release_target(
            plane, integrations, context, collection_enabled=True, github=github
        )
    plane.get_config.assert_not_called()
    integrations.list_by_type.assert_not_called()
    github.collect.assert_not_called()


@pytest.mark.parametrize(
    "status,headers,outcome",
    [
        (403, {}, "unauthorized"),
        (429, {}, "rate_limited"),
        (403, {"X-RateLimit-Remaining": "0"}, "rate_limited"),
        (500, {}, "unavailable"),
        (302, {"Location": "https://evil.example"}, "unavailable"),
    ],
)
async def test_railway_http_errors_are_not_healthy(status, headers, outcome):
    client = RailwayEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(status, headers=headers, json={"secret": "never-retained"})
        ),
    )
    try:
        batch = await client.collect(BINDING)
        assert batch.outcome == outcome and not batch.receipts
        assert "never-retained" not in repr(batch)
    finally:
        await client.aclose()


async def test_railway_transition_and_retry_identities():
    node = deployment("DEPLOYING")
    client = RailwayEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=railway_page([node]))),
    )
    try:
        first = await client.collect(BINDING)
        retry = await client.collect(BINDING)
        assert first == retry
        node["status"] = "SUCCESS"
        node["updatedAt"] = "2026-09-02T00:00:00Z"
        changed = await client.collect(BINDING)
        assert changed.receipts[0].source_event_id != first.receipts[0].source_event_id
        assert changed.receipts[0].observed_at > first.receipts[0].observed_at
        assert first.receipts[0].payload.status == "deploying"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "node,receipt_count",
    [
        (deployment(serviceId=str(UUID(int=4))), 0),
        (deployment(projectId=None), 0),
        (deployment(id=None), 0),
        (deployment(updatedAt=None, statusUpdatedAt=None), 0),
        (deployment(sha="a" * 7), 1),
        (deployment(meta={"repo": "other/api", "commitHash": SHA}), 1),
        (deployment(meta={}), 1),
    ],
)
async def test_railway_ambiguous_source_is_partial(node, receipt_count):
    client = RailwayEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=railway_page([node]))),
    )
    try:
        batch = await client.collect(BINDING)
        assert batch.outcome == "partial" and len(batch.receipts) == receipt_count
    finally:
        await client.aclose()


async def test_railway_page_cap_and_no_cursor_loop():
    client = RailwayEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, json=railway_page([deployment()], more=True, cursor="same")
            )
        ),
    )
    try:
        batch = await client.collect(BINDING, limits=CollectionLimits(max_pages=1))
        assert batch.outcome == "partial" and batch.error_code == "page_limit"
        loop = await client.collect(BINDING)
        assert loop.outcome == "partial" and loop.error_code == "invalid_pagination"
    finally:
        await client.aclose()


def check_run(number=1, *, sha=SHA, status="completed", conclusion="success"):
    return {
        "id": number,
        "name": "unbounded raw / secret label",
        "app": {"id": 22},
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "started_at": TIME.isoformat(),
        "completed_at": TIME.isoformat(),
        "html_url": "https://github.com/acme/api/runs/1",
    }


def status_record(number=1, state="success"):
    return {
        "id": number,
        "context": "raw status / secret label",
        "state": state,
        "created_at": TIME.isoformat(),
        "updated_at": TIME.isoformat(),
        "target_url": "https://user:secret@example.com/leak",
    }


def combined(statuses):
    state = (
        "failure"
        if any(s["state"] in ("failure", "error") for s in statuses)
        else (
            "success" if statuses and all(s["state"] == "success" for s in statuses) else "pending"
        )
    )
    return {
        "sha": SHA,
        "repository": {"full_name": "acme/api"},
        "total_count": len(statuses),
        "statuses": statuses,
        "state": state,
    }


async def test_github_exact_sha_checks_and_combined_status():
    from neura.deployment_plane.providers import GitHubEvidenceClient

    paths = []

    def handle(request):
        paths.append(request.url.path)
        assert SHA in request.url.path and request.method == "GET"
        if request.url.path.endswith("check-runs"):
            return httpx.Response(200, json={"total_count": 1, "check_runs": [check_run()]})
        return httpx.Response(200, json=combined([status_record()]))

    client = GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        checks, statuses = await client.collect("acme/api", SHA)
        assert checks.outcome == statuses.outcome == "complete"
        assert checks.receipts[0].payload.conclusion == "success"
        aggregate = next(
            r for r in statuses.receipts if r.payload.workflow == "github.combined-status"
        )
        assert aggregate.payload.conclusion == "success"
        assert "raw status" not in repr(statuses) and "secret label" not in repr(checks)
        assert len(paths) == 2
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "payload,outcome,error",
    [
        (
            {"errors": [{"extensions": {"code": "FORBIDDEN"}, "message": "secret"}]},
            "unauthorized",
            "access_denied",
        ),
        ({"errors": [{"extensions": {"code": "RATE_LIMITED"}}]}, "rate_limited", "rate_limited"),
        (
            {"errors": [{"message": "secret"}], "data": railway_page([deployment()])["data"]},
            "unavailable",
            "graphql_error",
        ),
        ({"errors": {"secret": "never"}}, "unavailable", "graphql_error"),
        ({"data": None}, "unavailable", "invalid_response"),
        (
            {"data": {"deployments": {"edges": [], "pageInfo": {"hasNextPage": "false"}}}},
            "unavailable",
            "invalid_pagination",
        ),
        ([], "unavailable", "invalid_response"),
    ],
)
async def test_railway_graphql_errors_and_malformed_response(payload, outcome, error):
    client = RailwayEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
    )
    try:
        batch = await client.collect(BINDING)
        assert batch.outcome == outcome and batch.error_code == error and not batch.receipts
        assert "secret" not in repr(batch)
    finally:
        await client.aclose()


async def test_railway_partial_history_survives_failed_later_page_and_project_token():
    def handle(request):
        assert request.headers["Project-Access-Token"] == "controlled"
        assert "Authorization" not in request.headers
        if json.loads(request.content)["variables"]["after"] is None:
            return httpx.Response(200, json=railway_page([deployment()], more=True, cursor="next"))
        return httpx.Response(500, json={})

    client = RailwayEvidenceClient(
        token="controlled", token_kind="project", transport=httpx.MockTransport(handle)
    )
    try:
        batch = await client.collect(BINDING)
        assert (
            batch.outcome == "unavailable" and len(batch.receipts) == 1 and batch.records_seen == 1
        )
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "response,error",
    [
        (httpx.Response(200, content=b"not json"), "invalid_response"),
        (httpx.Response(200, content=b"[" * 1100), "response_too_large"),
    ],
)
async def test_response_bytes_and_json_are_bounded(response, error):
    client = RailwayEvidenceClient(
        token="controlled", transport=httpx.MockTransport(lambda _: response)
    )
    try:
        batch = await client.collect(BINDING, limits=CollectionLimits(max_response_bytes=1024))
        assert batch.outcome == "unavailable" and batch.error_code == error
    finally:
        await client.aclose()


async def test_network_timeout_is_unavailable_not_exception():
    from neura.deployment_plane.providers import GitHubEvidenceClient

    def handle(request):
        raise httpx.ReadTimeout("never-log-private-provider-details", request=request)

    clients = [
        RailwayEvidenceClient(token="controlled", transport=httpx.MockTransport(handle)),
        GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(handle)),
    ]
    try:
        batch = await clients[0].collect(BINDING)
        batches = await clients[1].collect("acme/api", SHA)
        assert batch.outcome == "unavailable" and batch.error_code == "network_error"
        assert all(b.outcome == "unavailable" for b in batches)
        assert "private-provider" not in repr([batch, batches])
    finally:
        for client in clients:
            await client.aclose()


async def test_collection_total_timeout_is_bounded():
    import asyncio

    async def handle(_):
        await asyncio.sleep(2)
        return httpx.Response(200, json=railway_page([]))

    client = RailwayEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        batch = await client.collect(BINDING, limits=CollectionLimits(total_timeout_seconds=1))
        assert batch.outcome == "unavailable" and batch.error_code == "collection_timeout"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://example.com/?secret=1",
        "https://127.0.0.1",
        "https://localhost",
        "https://x.internal",
        "https://user:password@example.com",
    ],
)
async def test_provider_urls_are_discarded_never_fetched(url):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(200, json=railway_page([deployment(url=url)]))

    client = RailwayEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        batch = await client.collect(BINDING)
        assert batch.receipts[0].payload.url is None and len(calls) == 1
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "repository,sha",
    [("acme/api", "short"), ("Acme/api", SHA), ("../api", SHA), ("acme/api", "A" * 40)],
)
async def test_github_rejects_non_exact_query_identity_before_network(repository, sha):
    from neura.deployment_plane.providers import GitHubEvidenceClient

    def handle(_):
        pytest.fail("No request allowed")

    client = GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(ValueError):
            await client.collect(repository, sha)
    finally:
        await client.aclose()


async def test_github_duplicate_status_contexts_and_moving_count_are_partial():
    from neura.deployment_plane.providers import GitHubEvidenceClient

    def handle(request):
        if request.url.path.endswith("check-runs"):
            return httpx.Response(200, json={"total_count": 0, "check_runs": []})
        page = int(request.url.params["page"])
        return httpx.Response(200, json={**combined([status_record(page)]), "total_count": 2})

    client = GitHubEvidenceClient(token="controlled", transport=httpx.MockTransport(handle))
    try:
        _, batch = await client.collect("acme/api", SHA, limits=CollectionLimits(page_size=1))
        assert batch.outcome == "partial" and batch.error_code == "duplicate_status_context"
        assert batch.receipts[-1].payload.conclusion == "unknown"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "data",
    [
        {"check_runs": [], "total_count": None},
        {"check_runs": {}, "total_count": 1},
        {"check_runs": [], "total_count": 1},
    ],
)
async def test_github_bad_count_or_missing_page_is_never_complete(data):
    from neura.deployment_plane.providers import GitHubEvidenceClient

    client = GitHubEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json=data if request.url.path.endswith("check-runs") else combined([])
            )
        ),
    )
    try:
        checks, _ = await client.collect("acme/api", SHA)
        assert checks.outcome != "complete" and not checks.receipts
    finally:
        await client.aclose()


def test_policy_inventory_helpers_match_emitted_labels_and_sources():
    from neura.deployment_plane.providers import (
        github_check_workflow,
        github_source_ids,
        railway_source_id,
    )

    assert (
        github_check_workflow(22, "unbounded raw / secret label")
        == "check:" + hashlib.sha256(b'[22,"unbounded raw / secret label"]').hexdigest()
    )
    checks, statuses = github_source_ids("acme/api", SHA)
    assert checks.startswith("github:checks:") and statuses.startswith("github:statuses:")
    assert len(railway_source_id(BINDING)) < 128
    with pytest.raises(ValueError):
        github_check_workflow(0, "name")
    with pytest.raises(ValueError):
        github_source_ids("acme/api", "short")


async def test_combined_provider_state_disagreement_cannot_establish_success():
    from neura.deployment_plane.providers import GitHubEvidenceClient

    client = GitHubEvidenceClient(
        token="controlled",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json=(
                    {"total_count": 0, "check_runs": []}
                    if request.url.path.endswith("check-runs")
                    else {**combined([status_record()]), "state": "failure"}
                ),
            )
        ),
    )
    try:
        _, batch = await client.collect("acme/api", SHA)
        assert batch.outcome == "partial" and batch.error_code == "combined_state_conflict"
        assert batch.receipts[-1].payload.conclusion == "unknown"
    finally:
        await client.aclose()
