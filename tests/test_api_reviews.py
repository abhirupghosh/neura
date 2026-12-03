"""Tests for the review shadow-seam routes (``neura.server.api_reviews``).

Auth runs for real: the router carries ``api_auth_dependency`` through its rate
limit dependencies, and only ``UserRepository.get_by_api_token`` is stubbed, so
a personal token resolves to an admin, a viewer or nobody. Storage is an
in-memory stand-in for :class:`ReviewRepository`, except for the last test,
which runs the routes against a real database when ``REVIEW_TEST_DATABASE_URL``
is set (see ``tests/test_review_repo_integration.py``).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.parse import unquote, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.db.repositories.review_repo import IngestResult, ReviewRunConflictError
from neura.server.api_auth import get_rate_limiter, get_read_rate_limiter
from neura.server.api_reviews import MAX_REVIEW_BYTES, reviews_router
from tests.reviews.helpers import golden_review, review_doc

_SHARED = "shared-api-token"
_ADMIN = "admin-personal-token"
_VIEWER = "viewer-personal-token"
_NOW = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)


def _user(role: str) -> SimpleNamespace:
    return SimpleNamespace(id=f"{role}-1", role=role, is_active=True, email=f"{role}@x")


class _FakeReviewRepo:
    """Keeps runs keyed like the real unique constraint; records calls."""

    def __init__(self) -> None:
        self.runs: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.ingest_calls: list[dict[str, Any]] = []
        self.findings: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.list_calls: list[dict[str, Any]] = []

    async def ingest_run(self, run, findings, *, tenant_id):
        self.ingest_calls.append({"run": run, "findings": findings, "tenant_id": tenant_id})
        key = (tenant_id, run.repo, run.pr_number, run.head_sha, run.runner, run.attempt)
        existing = self.runs.get(key)
        if existing is not None:
            if existing["review_sha256"] != run.review_sha256:
                raise ReviewRunConflictError(existing["id"])
            return IngestResult(run=existing, created=False)
        row = {
            **run.__dict__,
            "id": str(uuid.uuid4()),
            "created_at": _NOW,
            "updated_at": _NOW,
        }
        self.runs[key] = row
        counts = {"created": len(findings), "reseen": 0, "moved": 0, "reopened": 0}
        return IngestResult(run=row, created=True, finding_counts=counts)

    async def list_runs(self, *, repo, pr_number, tenant_id, limit=100):
        self.list_calls.append({"repo": repo, "pr_number": pr_number, "tenant_id": tenant_id})
        return [r for r in self.runs.values() if (r["repo"], r["pr_number"]) == (repo, pr_number)]

    async def list_findings(self, *, repo, pr_number, tenant_id):
        return list(self.findings)

    async def list_finding_events(self, finding_ids, *, tenant_id):
        return [e for e in self.events if e["finding_id"] in finding_ids]


def _client(repo: Any | None = None, *, token: str | None = _ADMIN) -> tuple[TestClient, Any]:
    store = repo if repo is not None else _FakeReviewRepo()
    app = FastAPI()
    app.include_router(reviews_router)
    app.state.ctx = SimpleNamespace(review_repo=store, db_pool=object())
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(app, headers=headers), store


@pytest.fixture(autouse=True)
def _auth():
    get_rate_limiter().reset()
    get_read_rate_limiter().reset()
    users = {_ADMIN: _user("admin"), _VIEWER: _user("viewer")}

    async def _by_token(self, token: str):
        return users.get(token)

    with (
        patch("neura.server.api_auth._get_api_auth_token", return_value=_SHARED),
        patch(
            "neura.db.repositories.user_repo.UserRepository.get_by_api_token",
            _by_token,
        ),
    ):
        yield


def _post(client: TestClient, doc: Any, query: str = "") -> Any:
    return client.post(
        f"/api/reviews/runs{query}",
        content=json.dumps(doc),
        headers={"Content-Type": "application/json"},
    )


# ----------------------------------------------------------------------- auth


@pytest.mark.parametrize(
    ("token", "status"),
    [(None, 401), ("wrong-token", 401), (_SHARED, 401), (_VIEWER, 403)],
)
def test_ingest_requires_an_admin(token: str | None, status: int) -> None:
    client, store = _client(token=token)
    assert _post(client, golden_review()).status_code == status
    assert store.ingest_calls == []


@pytest.mark.parametrize(
    ("token", "status"),
    [(None, 401), (_SHARED, 401), (_VIEWER, 403)],
)
def test_read_requires_an_admin(token: str | None, status: int) -> None:
    client, store = _client(token=token)
    assert client.get("/api/prs/abhirupghosh/platform/195/review").status_code == status
    assert store.list_calls == []


def test_ingest_is_gated_by_the_review_bot_dependency() -> None:
    from neura.server import api_reviews
    from neura.server.review_bot_auth import require_review_ingest

    route = next(r for r in api_reviews.reviews_router.routes if r.path == "/api/reviews/runs")
    assert any(d.call is require_review_ingest for d in route.dependant.dependencies)


# --------------------------------------------------------------------- ingest


def test_ingest_records_a_new_run() -> None:
    client, store = _client()
    resp = _post(client, golden_review(), "?attempt=1&trigger=manual")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["created"] is True
    assert (body["repo"], body["pr_number"], body["runner"], body["attempt"]) == (
        "abhirupghosh/platform",
        195,
        "codex",
        1,
    )
    assert body["external_run_id"] == "run-20261026-1"
    assert body["finding_counts"] == {"created": 2, "reseen": 0, "moved": 0, "reopened": 0}
    call = store.ingest_calls[0]
    assert call["tenant_id"] == "platform"
    assert call["run"].trigger == "manual" and call["run"].ingested_by == "admin-1"
    assert [f.fingerprint for f in call["findings"]] == [
        f["fingerprint"] for f in golden_review()["findings"]
    ]


def test_replay_answers_200_and_a_changed_document_409() -> None:
    client, _store = _client()
    first = _post(client, golden_review())
    replay = _post(client, golden_review())
    assert replay.status_code == 200
    assert replay.json()["run_id"] == first.json()["run_id"]
    assert replay.json()["created"] is False and replay.json()["finding_counts"] is None

    changed = golden_review()
    changed["summary"] = "changed"
    conflict = _post(client, changed)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["run_id"] == first.json()["run_id"]
    assert _post(client, changed, "?attempt=2").status_code == 201


def test_invalid_document_is_422_with_located_errors() -> None:
    client, store = _client()
    doc = golden_review()
    doc["findings"][0]["fingerprint"] = "0" * 16
    doc["reviewer"]["agent"] = "devin"
    resp = _post(client, doc)
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["error_count"] == len(detail["errors"]) >= 2
    assert any(e.startswith("reviewer/agent:") for e in detail["errors"])
    assert any("findings/0/fingerprint" in e for e in detail["errors"])
    assert store.ingest_calls == []


def test_integers_the_database_cannot_hold_are_422_not_500() -> None:
    client, store = _client()
    doc = golden_review()
    doc["pr"]["number"] = 2**31
    resp = _post(client, doc)
    assert resp.status_code == 422
    assert any(e.startswith("pr/number:") for e in resp.json()["detail"]["errors"])
    assert store.ingest_calls == []


def test_repo_the_read_route_cannot_address_is_422() -> None:
    client, store = _client()
    resp = _post(client, review_doc(repo="probe/x?y"))
    assert resp.status_code == 422
    assert any(e.startswith("pr/repo:") for e in resp.json()["detail"]["errors"])
    assert store.ingest_calls == []


def test_error_messages_that_echo_unencodable_input_still_render() -> None:
    client, _store = _client()
    doc = golden_review()
    doc["mode"] = "bad\ud800mode"
    resp = _post(client, doc)
    assert resp.status_code == 422
    assert any(e.startswith("mode:") for e in resp.json()["detail"]["errors"])


@pytest.mark.parametrize(
    ("body", "status"),
    [(b"{not json", 400), (b"\xff\xfe", 400), (b"[]", 422), (b'"x"', 422)],
)
def test_malformed_bodies_are_rejected(body: bytes, status: int) -> None:
    client, store = _client()
    resp = client.post(
        "/api/reviews/runs", content=body, headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == status
    assert store.ingest_calls == []


def test_oversized_body_is_413() -> None:
    client, store = _client()
    resp = client.post(
        "/api/reviews/runs",
        content=b" " * (MAX_REVIEW_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    assert store.ingest_calls == []


def test_oversized_chunked_body_is_413() -> None:
    """No Content-Length: the stream is cut off at the cap, not buffered whole."""
    client, store = _client()

    def chunks():  # noqa: ANN202
        piece = b" " * (1024 * 1024)
        for _ in range(MAX_REVIEW_BYTES // len(piece) + 2):
            yield piece

    resp = client.post(
        "/api/reviews/runs", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert resp.status_code == 413
    assert store.ingest_calls == []


@pytest.mark.parametrize("query", ["?attempt=0", "?attempt=1001", "?trigger=cron"])
def test_bad_query_parameters_are_422(query: str) -> None:
    client, store = _client()
    assert _post(client, golden_review(), query).status_code == 422
    assert store.ingest_calls == []


def test_missing_storage_is_503() -> None:
    app = FastAPI()
    app.include_router(reviews_router)
    app.state.ctx = SimpleNamespace(review_repo=None, db_pool=None)
    with patch(
        "neura.server.api_auth._get_db_pool", return_value=object()
    ):  # auth still resolves the admin
        client = TestClient(app, headers={"Authorization": f"Bearer {_ADMIN}"})
        assert _post(client, golden_review()).status_code == 503


# ----------------------------------------------------------------------- read


def _finding_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "platform",
        "repo": "abhirupghosh/platform",
        "pr_number": 195,
        "fingerprint": "595804f895514f90",
        "first_run_id": "22222222-2222-2222-2222-222222222222",
        "last_run_id": "22222222-2222-2222-2222-222222222222",
        "last_seen_head_sha": "a" * 40,
        "external_finding_id": "f-run-20261026-1-1",
        "path": "apps/api/worker.py",
        "start_line": 41,
        "end_line": 41,
        "side": "RIGHT",
        "existing_code": "x",
        "taxonomy_class": "wrong-config-source",
        "mechanism_key": "config-key-unset-in-runtime",
        "category": "config",
        "severity": "P1",
        "confidence": 75,
        "blocking": True,
        "title": "t",
        "body": "b",
        "suggestion": None,
        "fix_prompt": "f",
        "evidence": [],
        "claims_to_check": [],
        "prompt_versions": None,
        "verification": None,
        "github_comment_id": None,
        "github_thread_id": None,
        "status": "open",
        "status_source": None,
        "status_actor": None,
        "status_reason": None,
        "status_at": None,
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    row.update(overrides)
    return row


def test_read_returns_runs_and_findings_for_the_pr() -> None:
    client, store = _client()
    _post(client, golden_review())
    store.findings = [_finding_row()]
    resp = client.get("/api/prs/abhirupghosh/Platform/195/review")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["repo"], body["pr_number"], body["shadow"]) == ("abhirupghosh/platform", 195, True)
    assert [r["external_run_id"] for r in body["runs"]] == ["run-20261026-1"]
    assert "review_doc" not in body["runs"][0]
    assert body["findings"][0]["fingerprint"] == "595804f895514f90"
    assert body["findings"][0]["events"] is None
    assert store.list_calls[-1] == {
        "repo": "abhirupghosh/platform",
        "pr_number": 195,
        "tenant_id": "platform",
    }


def test_read_can_include_event_history() -> None:
    client, store = _client()
    store.findings = [_finding_row()]
    store.events = [
        {
            "finding_id": "11111111-1111-1111-1111-111111111111",
            "seq": seq,
            "event": kind,
            "run_id": None,
            "payload": {"head_sha": "a" * 40},
            "actor": None,
            "created_at": _NOW,
        }
        for seq, kind in enumerate(["created", "moved"])
    ]
    resp = client.get("/api/prs/abhirupghosh/platform/195/review?include_events=true")
    assert resp.status_code == 200
    assert [(e["seq"], e["event"]) for e in resp.json()["findings"][0]["events"]] == [
        (0, "created"),
        (1, "moved"),
    ]


@pytest.mark.parametrize(
    "path",
    [
        "/api/prs/abhirupghosh/platform/0/review",
        "/api/prs/abhirupghosh/platform/abc/review",
        "/api/prs/Sain%20apse/platform/1/review",
    ],
)
def test_read_rejects_bad_path_parameters(path: str) -> None:
    client, store = _client()
    assert client.get(path).status_code == 422
    assert store.list_calls == []


# ------------------------------------------------------------ live round trip

_DSN = os.environ.get("REVIEW_TEST_DATABASE_URL") or None


@pytest.mark.skipif(_DSN is None, reason="set REVIEW_TEST_DATABASE_URL for the live round trip")
def test_round_trip_against_postgres() -> None:
    import asyncio

    import asyncpg

    from neura.db.connection import DatabasePool

    parsed = urlparse((_DSN or "").replace("postgresql+asyncpg://", "postgresql://"))
    pool = DatabasePool(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        db=(parsed.path or "/postgres").lstrip("/"),
    )
    name = f"abhirupghosh/api-{uuid.uuid4().hex[:10]}"
    app = FastAPI()
    app.include_router(reviews_router)

    async def _cleanup() -> None:
        conn = await asyncpg.connect(_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await conn.execute("DELETE FROM review_findings WHERE repo = $1", name.lower())
            await conn.execute("DELETE FROM review_runs WHERE repo = $1", name.lower())
        finally:
            await conn.close()

    with TestClient(app, headers={"Authorization": f"Bearer {_ADMIN}"}) as client:
        client.portal.call(pool.connect)
        app.state.ctx = SimpleNamespace(review_repo=None, db_pool=pool)
        try:
            assert _post(client, review_doc(repo=name)).status_code == 201
            assert _post(client, review_doc(repo=name)).status_code == 200
            second = review_doc(repo=name, run_id="run-2", head_sha="f" * 40, agent="claude")
            resp = _post(client, second, "?trigger=synchronize")
            assert resp.status_code == 201
            assert resp.json()["finding_counts"]["reseen"] == 2

            owner, short = name.split("/")
            read = client.get(f"/api/prs/{owner}/{short}/195/review?include_events=true")
            assert read.status_code == 200, read.text
            body = read.json()
            assert [r["runner"] for r in body["runs"]] == ["claude", "codex"]
            assert [f["severity"] for f in body["findings"]] == ["P1", "P2"]
            for f in body["findings"]:
                assert [(e["seq"], e["event"]) for e in f["events"]] == [
                    (0, "created"),
                    (1, "reseen"),
                ]
        finally:
            client.portal.call(pool.disconnect)
            asyncio.run(_cleanup())


def test_routes_are_mounted_and_gated_in_the_assembled_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("NEURA_SKIP_DB_LIFESPAN", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # create_app() configures structlog with cache_logger_on_first_use=True,
    # which would freeze every logger touched afterwards and break later
    # tests that rely on structlog.testing.capture_logs.
    monkeypatch.setattr("neura.logging_config.setup_logging", lambda *_a, **_k: None)
    get_settings.cache_clear()
    try:
        from neura.main import create_app

        app = create_app()
        paths = {getattr(r, "path", "") for r in app.routes}
        assert {"/api/reviews/runs", "/api/prs/{owner}/{repo}/{number}/review"} <= paths
        # Not a context manager: the lifespan would try to connect real pools.
        client = TestClient(app)
        assert _post(client, golden_review()).status_code == 401
        assert client.get("/api/prs/abhirupghosh/platform/195/review").status_code == 401
    finally:
        get_settings.cache_clear()
