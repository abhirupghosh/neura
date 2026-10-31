"""Review-bot credential (LIVE-CONTRACT 3.2): mint format, ingest gate, ingested_by."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.db.models.user_api_token import hash_api_token
from neura.server.api_reviews import reviews_router
from neura.server.review_bot_auth import (
    ReviewActor,
    looks_like_review_bot_token,
    mint_token,
)
from tests.reviews.helpers import golden_review
from tests.test_api_reviews import _ADMIN, _VIEWER, _auth, _FakeReviewRepo  # noqa: F401

pytestmark = pytest.mark.usefixtures("_auth")


class _FakeTokens:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def add(self, token: str, *, scopes=("reviews:ingest", "reviews:jobs"), revoked=False) -> str:
        tid = f"tok-{len(self.rows) + 1}"
        self.rows[hash_api_token(token)] = {
            "id": tid,
            "scopes": list(scopes),
            "revoked_at": "x" if revoked else None,
        }
        return tid

    async def lookup(self, token: str):
        row = self.rows.get(hash_api_token(token))
        return None if row is None or row["revoked_at"] else row


def _client(tokens: _FakeTokens, token: str | None) -> tuple[TestClient, _FakeReviewRepo]:
    store = _FakeReviewRepo()
    app = FastAPI()
    app.include_router(reviews_router)
    app.state.ctx = SimpleNamespace(
        review_repo=store, db_pool=object(), review_bot_token_repo=tokens
    )
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(app, headers=headers), store


def _post(client: TestClient) -> Any:
    return client.post(
        "/api/reviews/runs",
        content=json.dumps(golden_review()),
        headers={"Content-Type": "application/json"},
    )


def test_mint_format_and_entropy() -> None:
    a, b = mint_token("daytona-e2e"), mint_token("daytona-e2e")
    assert a != b and a.startswith("srb_daytona-e2e_")
    assert looks_like_review_bot_token(a)
    with pytest.raises(ValueError):
        mint_token("Bad_Env")


def test_review_bot_token_ingests_and_is_recorded() -> None:
    tokens = _FakeTokens()
    token = mint_token("daytona-e2e")
    tid = tokens.add(token)
    client, store = _client(tokens, token)
    resp = _post(client)
    assert resp.status_code == 201, resp.text
    assert store.ingest_calls[0]["run"].ingested_by == f"review_bot:{tid}"


@pytest.mark.parametrize("variant", ["unknown", "revoked", "malformed"])
def test_bad_review_bot_tokens_are_401(variant: str) -> None:
    tokens = _FakeTokens()
    token = mint_token("e2e")
    if variant == "revoked":
        tokens.add(token, revoked=True)
    if variant == "malformed":
        tokens.add("srb_short")
        token = "srb_short"
    client, store = _client(tokens, token)
    assert _post(client).status_code == 401
    assert store.ingest_calls == []


def test_review_bot_without_ingest_scope_is_403() -> None:
    tokens = _FakeTokens()
    token = mint_token("e2e")
    tokens.add(token, scopes=("reviews:jobs",))
    client, store = _client(tokens, token)
    assert _post(client).status_code == 403
    assert store.ingest_calls == []


def test_admin_still_ingests_and_viewer_is_403() -> None:
    client, store = _client(_FakeTokens(), _ADMIN)
    assert _post(client).status_code == 201
    assert store.ingest_calls[0]["run"].ingested_by == "admin-1"
    client, _ = _client(_FakeTokens(), _VIEWER)
    assert _post(client).status_code == 403


def test_review_bot_cannot_read() -> None:
    tokens = _FakeTokens()
    token = mint_token("e2e")
    tokens.add(token)
    client, _ = _client(tokens, token)
    assert client.get("/api/prs/abhirupghosh/platform/195/review").status_code == 401


def test_actor_ingested_by() -> None:
    assert ReviewActor("review_bot", "t1").ingested_by == "review_bot:t1"
    assert ReviewActor("user", "u1").ingested_by == "u1"
