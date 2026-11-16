"""Launcher capabilities on ``GET /next`` and in the queue (neura-review LIVE-CONTRACT A5).

Recorded SQL and a fake repository only; the live behaviour needs ``REVIEW_TEST_DATABASE_URL``.
"""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from neura.db.repositories.review_launcher_repo import ReviewLauncherRepository
from neura.server import api_reviews_launcher as api


class _Conn:
    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.row = row

    def is_in_transaction(self) -> bool:
        return True

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchval(self, sql: str, *args: Any) -> None:
        return None

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.calls.append((" ".join(sql.split()), args))
        return self.row


def _repo(row: dict[str, Any] | None = None) -> tuple[ReviewLauncherRepository, _Conn]:
    conn = _Conn(row)

    @asynccontextmanager
    async def acquire():
        yield conn

    return ReviewLauncherRepository(SimpleNamespace(pool=SimpleNamespace(acquire=acquire))), conn


@pytest.mark.parametrize(
    "raw, caps",
    [
        ("", []),
        ("shallow-mirror", ["shallow-mirror"]),
        (" shallow-mirror , x-y,shallow-mirror", ["shallow-mirror", "x-y"]),
        ("Shallow-Mirror,../etc,a b,", []),
    ],
)
def test_parse_caps(raw: str, caps: list[str]) -> None:
    assert api.parse_caps(raw) == caps


async def test_claim_filters_on_requires_and_records_the_caps() -> None:
    repo, conn = _repo()
    assert await repo.claim("launcher:x", caps=["shallow-mirror", "shallow-mirror"]) is None
    [(sql, args)] = conn.calls
    assert "labels = labels || jsonb_build_object('launcher_caps', to_jsonb($3::text[]))" in sql
    assert "(NOT (labels ? 'requires') OR labels->>'requires' = ANY($3::text[]))" in sql
    assert args == ("launcher:x", 900.0, ["shallow-mirror"])


async def test_an_old_launcher_claims_with_no_caps() -> None:
    repo, conn = _repo()
    await repo.claim("launcher:x")
    assert conn.calls[0][1][2] == []


@pytest.mark.parametrize(
    "row, caps",
    [
        (None, None),
        ({"caps": None}, None),
        ({"caps": json.dumps(["shallow-mirror"])}, ["shallow-mirror"]),
        ({"caps": ["shallow-mirror"]}, ["shallow-mirror"]),
        ({"caps": json.dumps([])}, []),
        ({"caps": json.dumps("odd")}, None),
    ],
)
async def test_latest_launcher_caps(row, caps) -> None:
    repo, conn = _repo(row)
    assert await repo.latest_launcher_caps() == caps
    assert "WHERE claimed_by IS NOT NULL ORDER BY updated_at DESC LIMIT 1" in conn.calls[0][0]


async def test_next_passes_the_advertised_caps_to_the_claim() -> None:
    rid, token = str(uuid.uuid4()), str(uuid.uuid4())
    seen: list[Any] = []

    class Repo:
        async def requeue_expired(self):
            return 0

        async def claim(self, launcher, *, lease_seconds, caps):
            seen.append(caps)
            return {
                "id": rid,
                "claim_token": token,
                "job_id": None,
                "kind": "review",
                "repo": "o/r",
                "pr_number": 1,
                "labels": {"requires": "shallow-mirror"},
                "payload": {},
                "attempts": 1,
            }

    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ctx=SimpleNamespace(review_launcher_repo=Repo())))
    )
    out = await api.next_request(request, SimpleNamespace(id="l1"), wait=0, caps="shallow-mirror")
    assert seen == [["shallow-mirror"]] and out["request_id"] == f"{rid}.{token}"
    await api.next_request(request, SimpleNamespace(id="l1"), wait=0, caps="")
    assert seen[-1] == []
