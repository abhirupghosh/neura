"""``ReviewLauncherRepository`` drops the payload on every terminal transition.

Recorded SQL only; the live behaviour is in ``test_launcher_api_integration.py``
(needs ``REVIEW_TEST_DATABASE_URL``).
"""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
import structlog

from neura.db.repositories import review_launcher_repo as mod
from neura.db.repositories.review_launcher_repo import (
    PRUNED_PAYLOAD,
    ReviewLauncherRepository,
)

RID = str(uuid.uuid4())
TOKEN = str(uuid.uuid4())


class _Conn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def is_in_transaction(self) -> bool:
        return True

    @asynccontextmanager
    async def transaction(self):
        yield

    async def fetchval(self, sql: str, *args: Any) -> None:
        return None

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any]:
        self.calls.append((" ".join(sql.split()), args))
        return {"id": RID}

    async def execute(self, sql: str, *args: Any) -> str:
        self.calls.append((" ".join(sql.split()), args))
        return "UPDATE 1"


def _repo() -> tuple[ReviewLauncherRepository, _Conn]:
    conn = _Conn()

    @asynccontextmanager
    async def acquire():
        yield conn

    return ReviewLauncherRepository(SimpleNamespace(pool=SimpleNamespace(acquire=acquire))), conn


def test_marker_is_the_documented_json() -> None:
    assert json.loads(PRUNED_PAYLOAD) == {"pruned": True}
    assert PRUNED_PAYLOAD == '{"pruned": true}'


@pytest.mark.parametrize("status", ["succeeded", "failed", "cancelled"])
async def test_complete_prunes_in_the_same_update(status: str) -> None:
    repo, conn = _repo()
    ok = await repo.complete(RID, TOKEN, status=status, result={"r": 1}, error={"reason": "x"})
    assert ok
    [(sql, args)] = conn.calls
    assert sql.startswith("UPDATE review_launcher_requests SET status = $3")
    assert "payload = $7" in sql
    assert args[6] == PRUNED_PAYLOAD
    assert args[3] == json.dumps({"r": 1})  # the result is kept


async def test_cancel_prunes_only_a_pending_request() -> None:
    repo, conn = _repo()
    await repo.request_cancel(RID)
    [(sql, args)] = conn.calls
    assert "payload = CASE WHEN status = 'pending' THEN $2 ELSE payload END" in sql
    assert args[1] == PRUNED_PAYLOAD


async def test_lease_expiry_prunes_only_when_it_fails_the_request() -> None:
    repo, conn = _repo()
    assert await repo.requeue_expired() == 1
    [(sql, args)] = conn.calls
    assert (
        "payload = CASE WHEN attempts < max_attempts AND NOT cancel_requested "
        "THEN payload ELSE $1 END"
    ) in sql
    # the same condition picks 'failed' and the pruned payload
    assert (
        "status = CASE WHEN attempts < max_attempts AND NOT cancel_requested "
        "THEN 'pending' ELSE 'failed' END"
    ) in sql
    assert args == (PRUNED_PAYLOAD,)


async def test_release_of_a_cancel_requested_claim_cancels_and_prunes() -> None:
    repo, conn = _repo()
    assert await repo.release(RID, TOKEN, "quota")
    [(sql, args)] = conn.calls
    assert "status = CASE WHEN cancel_requested THEN 'cancelled' ELSE 'pending' END" in sql
    assert "payload = CASE WHEN cancel_requested THEN $4 ELSE payload END" in sql
    assert args[2:] == ("quota", PRUNED_PAYLOAD)


async def test_only_claim_reads_the_payload() -> None:
    assert "payload" not in mod._PUBLIC.replace(" ", "").split(",")
    repo, conn = _repo()
    await repo.get(RID)
    await repo.heartbeat(RID, TOKEN)
    for sql, _ in conn.calls:
        assert "payload" not in sql


async def test_create_logs_the_encoded_size(monkeypatch: pytest.MonkeyPatch) -> None:
    repo, conn = _repo()
    payload = {"blob": "x" * 100}
    with structlog.testing.capture_logs() as logs:
        await repo.create(kind="review", repo="O/R", pr_number=7, payload=payload, labels={})
    [entry] = [e for e in logs if e["event"] == "reviews.launcher_payload_size"]
    assert entry["bytes"] == len(json.dumps(payload))
    assert (entry["log_level"], entry["repo"], entry["pr"]) == ("info", "o/r", 7)
    [(_, args)] = conn.calls
    assert args[6] == json.dumps(payload)

    monkeypatch.setattr(mod, "PAYLOAD_WARN_BYTES", 10)
    with structlog.testing.capture_logs() as logs:
        await repo.create(kind="review", repo="o/r", pr_number=7, payload=payload, labels={})
    [entry] = [e for e in logs if e["event"] == "reviews.launcher_payload_size"]
    assert entry["log_level"] == "warning"
