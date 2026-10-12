"""Employee native-session routes spend their own rate-limit bucket, never the shared one.

Production 2026-10-11: a backfill (each object-transport upload is 2N + 3 calls or more)
emptied the shared 100/60 s per-token bucket that the same personal token also spends on
telemetry uploads, so about 40% of sessions reported upload_failed. Synthetic identities
only; no database, object store or network.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from neura.config import Settings
from neura.server import api_auth
from neura.server import api_employee_sessions as api
from neura.server.api_auth import (
    RateLimiter,
    employee_sessions_rate_limit_dependency,
    get_employee_sessions_rate_limiter,
    get_rate_limiter,
    get_read_rate_limiter,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.sessions.wire import WIRE_HEADER

ACTOR = "11111111-1111-4111-8111-111111111111"
BASE = "/api/employee/sessions"


class FakeClock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def monotonic(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def _fresh_limiters(monkeypatch: pytest.MonkeyPatch):
    get_rate_limiter().reset()
    get_read_rate_limiter().reset()
    monkeypatch.setattr(api_auth, "_employee_sessions_rate_limiter", None)
    monkeypatch.setattr(api_auth, "_employee_sessions_route_limiters", {})
    yield
    get_rate_limiter().reset()
    get_read_rate_limiter().reset()


def _request(user_id: str = ACTOR) -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(user={"id": user_id}),
        client=SimpleNamespace(host="203.0.113.10"),
    )


# ---------------------------------------------------------------------------
# RateLimiter.retry_after
# ---------------------------------------------------------------------------


def test_retry_after_is_whole_seconds_until_the_oldest_hit_leaves_the_window(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(api_auth.time, "monotonic", clock.monotonic)
    limiter = RateLimiter(max_requests=2, window_seconds=60)
    assert limiter.retry_after("k") == 0  # unknown key: free now, and not inserted
    assert "k" not in limiter._hits
    assert limiter.is_allowed("k")
    clock.now += 10.5
    assert limiter.is_allowed("k")
    assert limiter.retry_after("k") == 50  # 60 - 10.5 = 49.5, rounded up
    assert not limiter.is_allowed("k")
    clock.now += 49.4
    assert limiter.retry_after("k") == 1  # never 0 while still limited
    assert not limiter.is_allowed("k")
    clock.now += 0.2
    assert limiter.is_allowed("k")  # waiting exactly Retry-After is enough


# ---------------------------------------------------------------------------
# Bucket separation (dependency level)
# ---------------------------------------------------------------------------


def test_session_limiter_is_sized_from_settings(monkeypatch):
    monkeypatch.setattr(
        "neura.config.get_settings",
        lambda: SimpleNamespace(EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE=7),
    )
    limiter = get_employee_sessions_rate_limiter()
    assert (limiter.max_requests, limiter.window_seconds) == (7, 60)
    assert get_employee_sessions_rate_limiter() is limiter
    assert limiter is not get_rate_limiter()


def test_settings_default_is_sized_for_backfill(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.delenv("EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE", raising=False)
    assert Settings(_env_file=None).EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE == 1200
    monkeypatch.setenv("EMPLOYEE_SESSIONS_RATE_LIMIT_PER_MINUTE", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_route_sub_limit_defaults_and_floor(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    for name in (
        "EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE",
        "EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)
    assert settings.EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE == 120
    assert settings.EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE == 600
    for name in (
        "EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE",
        "EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE",
    ):
        monkeypatch.setenv(name, "0")
        with pytest.raises(ValueError):
            Settings(_env_file=None)
        monkeypatch.delenv(name)


def test_route_sub_limiters_are_sized_from_settings_and_only_for_costly_routes(monkeypatch):
    monkeypatch.setattr(
        "neura.config.get_settings",
        lambda: SimpleNamespace(
            EMPLOYEE_SESSIONS_BEGIN_RATE_LIMIT_PER_MINUTE=3,
            EMPLOYEE_SESSIONS_COMPLETE_RATE_LIMIT_PER_MINUTE=5,
        ),
    )
    begin = api_auth.get_employee_sessions_route_limiter("begin_object_upload")
    complete = api_auth.get_employee_sessions_route_limiter("complete_object_upload")
    assert (begin.max_requests, complete.max_requests) == (3, 5)
    assert api_auth.get_employee_sessions_route_limiter("begin_object_upload") is begin
    for other in ("presign_object_upload", "finalize_object_status", "list_sessions", ""):
        assert api_auth.get_employee_sessions_route_limiter(other) is None


async def test_session_calls_never_spend_the_shared_bucket_and_vice_versa(monkeypatch):
    monkeypatch.setattr(api_auth, "_employee_sessions_rate_limiter", RateLimiter(max_requests=150))
    request = _request()
    # 150 session calls (more than the whole shared bucket) leave it untouched.
    for _ in range(150):
        assert await employee_sessions_rate_limit_dependency(request, token=ACTOR) == ACTOR
    assert get_rate_limiter()._hits.get(f"user:{ACTOR}", []) == []
    for _ in range(100):
        await rate_limit_dependency(request, token=ACTOR)
    with pytest.raises(HTTPException) as shared:
        await rate_limit_dependency(request, token=ACTOR)
    assert shared.value.status_code == 429
    # ...and the exhausted session bucket is its own: another session call is refused,
    # while a fresh session bucket would not care about the exhausted shared one.
    with pytest.raises(HTTPException) as sessions:
        await employee_sessions_rate_limit_dependency(request, token=ACTOR)
    assert sessions.value.status_code == 429
    get_employee_sessions_rate_limiter().reset()
    assert await employee_sessions_rate_limit_dependency(request, token=ACTOR) == ACTOR
    # The telemetry read bucket is untouched by either.
    assert get_read_rate_limiter()._hits.get(f"user:{ACTOR}", []) == []


async def test_session_limiter_is_per_employee(monkeypatch):
    monkeypatch.setattr(api_auth, "_employee_sessions_rate_limiter", RateLimiter(max_requests=1))
    await employee_sessions_rate_limit_dependency(_request("user-a"), token="user-a")
    with pytest.raises(HTTPException):
        await employee_sessions_rate_limit_dependency(_request("user-a"), token="user-a")
    assert await employee_sessions_rate_limit_dependency(_request("user-b"), token="user-b")


async def test_every_shared_limiter_429_carries_retry_after_with_its_old_detail():
    request = _request()
    for _ in range(100):
        await rate_limit_dependency(request, token="t")
    with pytest.raises(HTTPException) as strict:
        await rate_limit_dependency(request, token="t")
    for _ in range(500):
        await read_rate_limit_dependency(request, token="t")
    with pytest.raises(HTTPException) as relaxed:
        await read_rate_limit_dependency(request, token="t")
    for caught in (strict.value, relaxed.value):
        assert (caught.status_code, caught.detail) == (429, "Rate limit exceeded")
        assert 1 <= int(caught.headers["Retry-After"]) <= 60


# ---------------------------------------------------------------------------
# Router level: the real employee_sessions_router, personal-token auth stubbed
# ---------------------------------------------------------------------------


def _client(monkeypatch) -> tuple[TestClient, AsyncMock]:
    service = AsyncMock()
    service.list_sessions.return_value = {"sessions": [], "next_cursor": None}
    service.finalize_status.return_value = {"status": "pending", "upload_id": "u"}
    service.begin_upload.return_value = {"status": "pending", "upload_id": "u"}
    service.presign_artifact_upload.return_value = {"url": "https://objects.example.test/u"}
    service.complete_artifact.return_value = {"index": 0, "verified": True}
    app = FastAPI()
    app.include_router(api.employee_sessions_router)
    app.state.ctx = SimpleNamespace(employee_sessions_service=service)

    async def auth(request: Request):
        request.state.user = SimpleNamespace(id=ACTOR, is_active=True, auth_user_id=None)
        request.state.identity_link_unverified = False
        return ACTOR

    app.dependency_overrides[api_auth.api_auth_dependency] = auth
    monkeypatch.setattr(api, "verify_api_token", lambda value: False)
    return TestClient(app), service


def test_session_routes_429_with_retry_after_code_and_wire_header(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(api_auth.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(api_auth, "_employee_sessions_rate_limiter", RateLimiter(max_requests=2))
    http, service = _client(monkeypatch)
    # v1 list and v2 finalize poll share the one per-employee session bucket.
    assert http.get(BASE).status_code == 200
    clock.now += 20
    assert http.get(BASE + "/v2/uploads/" + "1" * 8 + "/finalize").status_code == 200
    limited = http.get(BASE)
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "40"
    assert limited.headers[WIRE_HEADER] == "2"
    assert limited.json()["detail"] == {"code": "rate_limited", "message": "Rate limit exceeded"}
    assert service.list_sessions.await_count == 1  # refused before the handler ran
    # The shared bucket saw none of it.
    assert get_rate_limiter()._hits.get(f"user:{ACTOR}", []) == []


def test_exhausted_shared_bucket_does_not_throttle_session_routes(monkeypatch):
    http, _ = _client(monkeypatch)
    shared = get_rate_limiter()
    for _ in range(shared.max_requests):
        assert shared.is_allowed(f"user:{ACTOR}")
    assert not shared.is_allowed(f"user:{ACTOR}")
    for _ in range(5):
        assert http.get(BASE).status_code == 200


def test_the_router_no_longer_depends_on_the_shared_limiter():
    dependencies = [
        dependency.dependency for dependency in api.employee_sessions_router.dependencies
    ]
    assert dependencies == [employee_sessions_rate_limit_dependency]
    assert rate_limit_dependency not in dependencies


def test_begin_and_complete_also_spend_their_own_smaller_bucket(monkeypatch):
    """Adversarial review P2b: begin (a manifest of up to 2048 refs) and complete (a
    whole object streamed and verified) get per-employee sub-limits inside the bucket."""
    clock = FakeClock()
    monkeypatch.setattr(api_auth.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(
        api_auth,
        "_employee_sessions_route_limiters",
        {"begin_object_upload": RateLimiter(2), "complete_object_upload": RateLimiter(3)},
    )
    http, service = _client(monkeypatch)
    upload = BASE + "/v2/uploads"
    artifact = upload + "/" + "1" * 8 + "/artifacts/0"
    for _ in range(2):
        assert http.post(upload, json={}).status_code == 200
    for _ in range(3):
        assert http.post(artifact + "/complete").status_code == 200
    clock.now += 15
    begin = http.post(upload, json={})
    complete = http.post(artifact + "/complete")
    for limited in (begin, complete):
        assert limited.status_code == 429
        assert limited.json()["detail"] == {
            "code": "rate_limited",
            "message": "Rate limit exceeded",
        }
        assert limited.headers["Retry-After"] == "45"
        assert limited.headers[WIRE_HEADER] == "2"
    assert service.begin_upload.await_count == 2  # refused before the handler ran
    assert service.complete_artifact.await_count == 3
    # Routes without a sub-limit only spend the main session bucket.
    for _ in range(5):
        assert http.post(artifact + "/presign").status_code == 200
        assert http.get(BASE).status_code == 200
    # Both refusals also spent the main bucket: 2 + 3 + 2 + 10 admitted or refused hits.
    assert len(get_employee_sessions_rate_limiter()._hits[f"user:{ACTOR}"]) == 17


def test_begin_manifest_json_is_parsed_off_the_event_loop(monkeypatch):
    import asyncio

    parsed_on_loop: list[bool] = []
    decode = api._decode_snapshot_body

    def recording(body):
        try:
            asyncio.get_running_loop()
            parsed_on_loop.append(True)
        except RuntimeError:
            parsed_on_loop.append(False)
        return decode(body)

    monkeypatch.setattr(api, "_decode_snapshot_body", recording)
    http, service = _client(monkeypatch)
    assert http.post(BASE + "/v2/uploads", json={"artifacts": []}).status_code == 200
    assert parsed_on_loop == [False]
    assert service.begin_upload.await_args.args[1] == {"artifacts": []}
