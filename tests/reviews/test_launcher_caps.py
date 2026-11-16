"""Launcher capabilities on ``GET /next`` and in the queue (neura-review LIVE-CONTRACT A5).

Recorded SQL and a fake repository only; the live behaviour needs ``REVIEW_TEST_DATABASE_URL``.
"""

from __future__ import annotations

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
        ({"launchers": 0, "caps": []}, None),
        ({"launchers": 1, "caps": ["shallow-mirror"]}, ["shallow-mirror"]),
        ({"launchers": 2, "caps": []}, []),
    ],
)
async def test_latest_launcher_caps_reads_fresh_presence(row, caps) -> None:
    repo, conn = _repo(row)
    assert await repo.latest_launcher_caps() == caps
    sql, args = conn.calls[0]
    assert "FROM review_launcher_presence p" in sql
    assert "WHERE p.last_seen_at > now() - make_interval(secs => $1)" in sql
    assert args == (120.0,)


async def test_record_and_touch_presence() -> None:
    repo, conn = _repo()
    executed: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(sql: str, *args: Any) -> str:
        executed.append((" ".join(sql.split()), args))
        return "OK"

    conn.execute = execute  # type: ignore[method-assign]
    await repo.record_presence("launcher:l1", ["shallow-mirror", "b", "shallow-mirror"])
    await repo.touch_presence("launcher:l1")
    (ins, ins_args), (upd, upd_args) = executed
    assert ins.startswith(
        "INSERT INTO review_launcher_presence (tenant_id, launcher, caps, last_seen_at)"
    )
    assert "DO UPDATE SET caps = EXCLUDED.caps, last_seen_at = EXCLUDED.last_seen_at" in ins
    assert ins_args[1:] == ("launcher:l1", ["b", "shallow-mirror"])
    assert upd.startswith("UPDATE review_launcher_presence SET last_seen_at = now()")
    assert upd_args[1:] == ("launcher:l1",)


async def test_a_heartbeat_refreshes_presence_and_a_failed_refresh_still_answers() -> None:
    touched: list[str] = []

    class Repo:
        def __init__(self, fail: bool) -> None:
            self.fail = fail

        async def heartbeat(self, row_id, claim, *, lease_seconds):
            return {"cancel_requested": False}

        async def touch_presence(self, launcher):
            if self.fail:
                raise RuntimeError("table missing")
            touched.append(launcher)

    for fail in (False, True):
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(ctx=SimpleNamespace(review_launcher_repo=Repo(fail)))
            )
        )
        rid = f"{uuid.uuid4()}.{uuid.uuid4()}"
        assert await api.heartbeat(rid, request, SimpleNamespace(id="l3")) == {"cancel": False}
    assert touched == ["launcher:l3"]


async def test_next_passes_the_advertised_caps_to_the_claim() -> None:
    rid, token = str(uuid.uuid4()), str(uuid.uuid4())
    seen: list[Any] = []

    presence: list[tuple[str, list[str]]] = []

    class Repo:
        async def record_presence(self, launcher, caps):
            presence.append((launcher, caps))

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
    assert presence == [("launcher:l1", ["shallow-mirror"]), ("launcher:l1", [])]


async def test_an_idle_poll_still_records_presence_and_a_failed_record_still_claims() -> None:
    presence: list[Any] = []
    claims: list[Any] = []

    class Repo:
        def __init__(self, fail: bool) -> None:
            self.fail = fail

        async def record_presence(self, launcher, caps):
            if self.fail:
                raise RuntimeError("table missing")
            presence.append((launcher, caps))

        async def requeue_expired(self):
            return 0

        async def claim(self, launcher, *, lease_seconds, caps):
            claims.append(caps)
            return None

    for fail in (False, True):
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(ctx=SimpleNamespace(review_launcher_repo=Repo(fail)))
            )
        )
        out = await api.next_request(request, SimpleNamespace(id="l2"), wait=0, caps="")
        assert out.status_code == 204
    assert presence == [("launcher:l2", [])] and claims == [[], []]
