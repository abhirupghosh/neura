"""Tests for the review shadow-seam routes (``neura.server.api_reviews``).

Auth runs for real: the router carries ``api_auth_dependency`` through its rate
limit dependencies, and only ``UserRepository.get_by_api_token`` is stubbed, so
a personal token resolves to an admin, a viewer or nobody. Storage is an
in-memory stand-in for :class:`ReviewRepository`.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.db.repositories.review_repo import IngestResult, ReviewRunConflictError
from neura.server.api_auth import get_rate_limiter, get_read_rate_limiter
from neura.server.api_reviews import MAX_REVIEW_BYTES, reviews_router
from tests.reviews.helpers import golden_review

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


def test_admin_gate_carries_the_review_bot_todo() -> None:
    from neura.server import api_reviews

    assert "TODO(review-bot auth, DESIGN 4.1)" in (api_reviews._require_review_access.__doc__ or "")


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
