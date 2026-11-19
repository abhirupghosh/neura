"""Route tests for ``/api/github-user`` (connect flow, PR actions, audit, secrecy).

Harness mirrors :mod:`tests.test_api_identities`: a small FastAPI app per test,
``api_auth_dependency`` + ``rate_limit_dependency`` overridden, a middleware that
pins ``request.state.user``, in-memory repos on ``app.state.ctx``, Redis replaced
by a dict, and GitHub mocked with respx. Nothing touches the network.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
import structlog
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.github import user_auth
from neura.github.user_tokens import GitHubUserTokenService
from neura.server import api_github_user
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_github_user import github_user_public_router, github_user_router
from tests.github_user.conftest import CLIENT_ID, SHARED_TOKEN
from tests.github_user.fakes import FakeAuditRepo, FakeRedis, FakeTokenRepo

API = "https://api.github.com"
HEAD = "a" * 40
OTHER_HEAD = "b" * 40
ACCESS = "ghu_route_access_token_value"
REFRESH = "ghr_route_refresh_token_value"
PR = "/api/github-user/prs/abhirupghosh/neura/7"


@dataclass
class _U:
    id: str = "user-1"
    email: str | None = "dev@abhirupghosh.com"
    role: str = "member"
    is_active: bool = True


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(api_github_user, "_redis_setex", fake.setex)
    monkeypatch.setattr(api_github_user, "_redis_read", fake.read)
    monkeypatch.setattr(api_github_user, "_redis_claim", fake.claim)
    monkeypatch.setattr(api_github_user, "_redis_now", fake.time)
    monkeypatch.setattr(api_github_user, "_redis_mark_disconnect", fake.mark_disconnect)
    return fake


@pytest.fixture
def repo() -> FakeTokenRepo:
    return FakeTokenRepo()


@pytest.fixture
def audit() -> FakeAuditRepo:
    return FakeAuditRepo()


def _client(
    repo: FakeTokenRepo | None,
    audit: FakeAuditRepo,
    *,
    user: _U | None = None,
    auth_value: str = SHARED_TOKEN,
    unverified: bool = False,
) -> TestClient:
    app = FastAPI()
    app.include_router(github_user_router)
    app.include_router(github_user_public_router)
    app.dependency_overrides[api_auth_dependency] = lambda: auth_value
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    effective = user if user is not None else _U()

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if not request.url.path.endswith(("/launch", "/callback")):
                request.state.user = effective
                request.state.identity_link_unverified = unverified
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        user_github_token_repo=repo, github_user_action_audit_repo=audit
    )
    return TestClient(app)


async def _connect(
    repo: FakeTokenRepo,
    *,
    access_in: timedelta = timedelta(hours=8),
    user_id: str = "user-1",
) -> None:
    now = datetime.now(UTC)
    await GitHubUserTokenService(repo).store(
        user_id=user_id,
        client_id=CLIENT_ID,
        identity=user_auth.GitHubUserIdentity(id=42, login="octocat"),
        tokens=user_auth.UserTokenSet(
            access_token=ACCESS,
            access_token_expires_at=now + access_in,
            refresh_token=REFRESH,
            refresh_token_expires_at=now + timedelta(days=180),
        ),
    )


def _pull(head: str = HEAD, **extra) -> httpx.Response:
    body = {
        "number": 7,
        "state": "open",
        "merged": False,
        "node_id": "PR_node7",
        "head": {"sha": head},
    }
    body.update(extra)
    return httpx.Response(200, json=body)


def _assert_no_secrets(*texts: str) -> None:
    for text in texts:
        assert ACCESS not in text
        assert REFRESH not in text
        assert "ghu_" not in text
        assert "ghr_" not in text


# ---------------------------------------------------------------------------
# Connection status
# ---------------------------------------------------------------------------


def test_status_not_connected(repo, audit) -> None:
    with _client(repo, audit) as client:
        response = client.get("/api/github-user/connection")
    assert response.status_code == 200
    assert response.json()["state"] == "not_connected"
    assert response.json()["connected"] is False


async def test_status_connected_never_serializes_tokens(repo, audit) -> None:
    await _connect(repo)
    with _client(repo, audit) as client:
        response = client.get("/api/github-user/connection")
    body = response.json()
    assert body["connected"] is True
    assert body["github_login"] == "octocat"
    _assert_no_secrets(response.text)
    assert not any("token" in key and "expires" not in key for key in body)


def test_status_503_without_storage(audit) -> None:
    with _client(None, audit) as client:
        response = client.get("/api/github-user/connection")
    assert response.status_code == 503


# ---------------------------------------------------------------------------
# Connect flow
# ---------------------------------------------------------------------------


@respx.mock
def test_full_connect_flow_binds_pending_connection(repo, audit, redis) -> None:
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": ACCESS,
                "expires_in": 28800,
                "refresh_token": REFRESH,
                "refresh_token_expires_in": 15897600,
            },
        )
    )
    respx.get(f"{API}/user").mock(
        return_value=httpx.Response(200, json={"login": "octocat", "id": 42})
    )
    with structlog.testing.capture_logs() as logs, _client(repo, audit) as client:
        started = client.post("/api/github-user/connect")
        assert started.status_code == 200
        launch = urlparse(started.json()["launch_url"])
        assert f"{launch.scheme}://{launch.netloc}" == "https://api.neura.test"
        state = parse_qs(launch.query)["state"][0]
        stored_state = next(iter(redis.store.values()))
        assert "verifier" in json.loads(stored_state)

        hop = client.get(f"/api/github-user/connect/launch?state={state}", follow_redirects=False)
        assert hop.status_code == 302
        github = urlparse(hop.headers["location"])
        assert github.netloc == "github.com"
        query = parse_qs(github.query)
        verifier = json.loads(stored_state)["verifier"]
        assert query["code_challenge"] == [user_auth.pkce_challenge(verifier)]
        assert query["client_id"] == [CLIENT_ID]
        cookie = hop.headers["set-cookie"]
        assert "neura_gh_user_oauth=" in cookie
        assert "HttpOnly" in cookie
        assert "Secure" in cookie
        assert "Path=/api/github-user/connect" in cookie

        client.cookies.set("neura_gh_user_oauth", state)
        callback = client.get(
            f"/api/github-user/connect/callback?code=abc123&state={state}",
            follow_redirects=False,
        )
        assert callback.status_code == 302
        landing = callback.headers["location"]
        assert landing.startswith("https://neura.test/settings#github_user_pending=")
        handle = landing.split("=", 1)[1]
        # Pending tokens sit in Redis encrypted, never in plaintext.
        _assert_no_secrets(*redis.store.values())
        assert repo.rows == {}

        done = client.post("/api/github-user/connect/complete", json={"token": handle})
        assert done.status_code == 200
        assert done.json()["github_login"] == "octocat"
        _assert_no_secrets(done.text)

        status = client.get("/api/github-user/connection")
    assert status.json()["state"] == "active"
    assert repo.rows["user-1"]["github_user_id"] == 42
    assert audit.rows[-1]["action"] == "connect"
    assert audit.rows[-1]["outcome"] == "ok"
    # State and pending handles are single use.
    assert redis.store == {}
    _assert_no_secrets(repr(logs), json.dumps(audit.rows, default=str))


def test_connect_requires_web_session_not_personal_token(repo, audit, redis) -> None:
    with _client(repo, audit, auth_value="user-1") as client:
        response = client.post("/api/github-user/connect")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "web_session_required"


@pytest.mark.parametrize("signing_key", ["", SHARED_TOKEN])
def test_act_as_user_needs_dedicated_identity_signing_key(
    repo, audit, redis, monkeypatch, signing_key
) -> None:
    """Shared-bearer-signed identities must not reach GitHub writes (any MCP client has it)."""
    from neura.config import get_settings

    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", signing_key)
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        connect = client.post("/api/github-user/connect")
        complete = client.post("/api/github-user/connect/complete", json={"token": "h1"})
        action = client.post(f"{PR}/comments", json={"body": "hi"})
    for response in (connect, complete, action):
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "dedicated_identity_key_required"


def test_connect_requires_company_email(repo, audit, redis) -> None:
    with _client(repo, audit, user=_U(email="someone@gmail.com")) as client:
        response = client.post("/api/github-user/connect")
    assert response.status_code == 403


def test_connect_requires_verified_identity(repo, audit, redis) -> None:
    with _client(repo, audit, unverified=True) as client:
        response = client.post("/api/github-user/connect")
    assert response.status_code == 403


def test_connect_503_when_app_not_configured(repo, audit, redis, monkeypatch) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_APP_CLIENT_SECRET", "")
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "app_not_configured"


def test_launch_with_unknown_state_lands_on_settings_error(repo, audit, redis) -> None:
    with _client(repo, audit) as client:
        response = client.get("/api/github-user/connect/launch?state=nope", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "https://neura.test/settings#github_user_error=expired"


def test_callback_rejects_other_browser(repo, audit, redis) -> None:
    redis.store["github:user:oauth:state:s1"] = json.dumps(
        {"user_id": "user-1", "client_id": CLIENT_ID, "verifier": "v"}
    )
    with _client(repo, audit) as client:
        client.cookies.set("neura_gh_user_oauth", "different")
        response = client.get(
            "/api/github-user/connect/callback?code=c&state=s1", follow_redirects=False
        )
    assert response.headers["location"].endswith("#github_user_error=browser_mismatch")
    assert "github:user:oauth:state:s1" in redis.store  # not consumed by a mismatched browser


def test_callback_error_param_is_not_echoed(repo, audit, redis) -> None:
    with _client(repo, audit) as client:
        response = client.get(
            "/api/github-user/connect/callback?error=<script>&state=s1", follow_redirects=False
        )
    assert response.headers["location"].endswith("#github_user_error=denied")
    assert "script" not in response.headers["location"]


@respx.mock
def test_callback_exchange_failure(repo, audit, redis) -> None:
    redis.store["github:user:oauth:state:s1"] = json.dumps(
        {"user_id": "user-1", "client_id": CLIENT_ID, "verifier": "v"}
    )
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"error": "bad_verification_code"})
    )
    with _client(repo, audit) as client:
        client.cookies.set("neura_gh_user_oauth", "s1")
        response = client.get(
            "/api/github-user/connect/callback?code=c&state=s1", follow_redirects=False
        )
    assert response.headers["location"].endswith("#github_user_error=exchange_failed")


def test_complete_by_different_user_is_forbidden(repo, audit, redis) -> None:
    redis.store["github:user:oauth:pending:h1"] = json.dumps({"user_id": "attacker"})
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "wrong_user"
    assert "github:user:oauth:pending:h1" in redis.store
    assert repo.rows == {}


def test_complete_expired(repo, audit, redis) -> None:
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "gone"})
    assert response.status_code == 400


async def test_complete_refuses_github_account_of_another_user(repo, audit, redis) -> None:
    await _connect(repo, user_id="someone-else")
    from neura.github.crypto import encrypt_token

    redis.store["github:user:oauth:pending:h1"] = json.dumps(
        {
            "user_id": "user-1",
            "client_id": CLIENT_ID,
            "github_user_id": 42,
            "github_login": "octocat",
            "access_token_enc": encrypt_token("ghu_x"),
            "refresh_token_enc": None,
        }
    )
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "github_account_in_use"
    assert audit.rows[-1]["outcome"] == "rejected"


# ---------------------------------------------------------------------------
# Disconnect
# ---------------------------------------------------------------------------


@respx.mock
async def test_disconnect_revokes_on_github_and_deletes(repo, audit, redis) -> None:
    await _connect(repo)
    route = respx.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(
        return_value=httpx.Response(204)
    )
    with _client(repo, audit) as client:
        response = client.delete("/api/github-user/connection")
        status = client.get("/api/github-user/connection")
    assert response.json() == {"disconnected": True, "revoked_on_github": True}
    assert ACCESS.encode() in route.calls.last.request.content
    assert repo.rows == {}
    assert status.json()["state"] == "not_connected"
    assert audit.rows[-1]["action"] == "disconnect"


@pytest.mark.parametrize("signing_key", ["", SHARED_TOKEN])
async def test_shared_bearer_disconnect_needs_dedicated_identity_key(
    repo, audit, redis, monkeypatch, signing_key
) -> None:
    """Without a dedicated key any shared-bearer holder could name a victim and revoke them."""
    from neura.config import get_settings

    await _connect(repo)
    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", signing_key)
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        response = client.delete("/api/github-user/connection")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "dedicated_identity_key_required"
    assert "user-1" in repo.rows


@respx.mock
async def test_personal_token_disconnect_works_without_dedicated_key(
    repo, audit, redis, monkeypatch
) -> None:
    from neura.config import get_settings

    await _connect(repo)
    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", "")
    get_settings.cache_clear()
    respx.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(return_value=httpx.Response(204))
    with _client(repo, audit, auth_value="user-1") as client:
        response = client.delete("/api/github-user/connection")
    assert response.status_code == 200
    assert response.json()["disconnected"] is True
    assert repo.rows == {}


async def test_disconnect_refuses_an_unverified_adopted_identity(repo, audit, redis) -> None:
    """An X-User-Email adoption must not revoke the adopted row's GitHub grant."""
    await _connect(repo)
    with respx.mock(assert_all_mocked=True), _client(repo, audit, unverified=True) as client:
        response = client.delete("/api/github-user/connection")
    assert response.status_code == 403
    assert "user-1" in repo.rows


@pytest.mark.parametrize("signing_key", ["", SHARED_TOKEN])
async def test_shared_bearer_status_needs_dedicated_identity_key(
    repo, audit, monkeypatch, signing_key
) -> None:
    from neura.config import get_settings

    await _connect(repo)
    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", signing_key)
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        response = client.get("/api/github-user/connection")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "dedicated_identity_key_required"
    assert "octocat" not in response.text


async def test_personal_token_can_read_its_own_status_without_dedicated_key(
    repo, audit, monkeypatch
) -> None:
    from neura.config import get_settings

    await _connect(repo)
    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", "")
    get_settings.cache_clear()
    with _client(repo, audit, auth_value="user-1") as client:
        response = client.get("/api/github-user/connection")
    assert response.status_code == 200
    assert response.json()["github_login"] == "octocat"


def test_disconnect_when_not_connected(repo, audit, redis) -> None:
    with _client(repo, audit) as client:
        response = client.delete("/api/github-user/connection")
    assert response.json() == {"disconnected": False, "revoked_on_github": False}
    assert audit.rows == []


# ---------------------------------------------------------------------------
# PR actions
# ---------------------------------------------------------------------------


def test_action_when_not_connected_is_409_with_reason(repo, audit) -> None:
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "github_not_connected"
    assert "Connect it to comment, reply, resolve and approve as yourself" in detail["message"]
    assert audit.rows[-1]["outcome"] == "rejected"
    assert audit.rows[-1]["action"] == "comment"


async def test_action_requires_web_session(repo, audit) -> None:
    await _connect(repo)
    with _client(repo, audit, auth_value="user-1") as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 403


async def test_action_requires_verified_identity(repo, audit) -> None:
    await _connect(repo)
    with _client(repo, audit, unverified=True) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 403


@pytest.mark.parametrize("path", ["/api/github-user/prs/../x/7/close", f"{PR}/threads/a b/resolve"])
def test_path_validation(repo, audit, path) -> None:
    with _client(repo, audit) as client:
        response = client.post(path)
    assert response.status_code in (404, 422)


@respx.mock
async def test_merge_head_sha_mismatch_never_calls_merge(repo, audit) -> None:
    await _connect(repo)
    respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(
        return_value=_pull(head=OTHER_HEAD)
    )
    merge = respx.put(f"{API}/repos/abhirupghosh/neura/pulls/7/merge")
    with _client(repo, audit) as client:
        response = client.post(
            f"{PR}/merge", json={"merge_method": "squash", "expected_head_sha": HEAD}
        )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "head_sha_mismatch"
    assert detail["expected_head_sha"] == HEAD
    assert detail["actual_head_sha"] == OTHER_HEAD
    assert merge.call_count == 0
    assert audit.rows[-1]["outcome"] == "rejected"
    assert audit.rows[-1]["detail"]["code"] == "head_sha_mismatch"


@respx.mock
async def test_merge_race_after_precheck_maps_github_409(repo, audit) -> None:
    await _connect(repo)
    respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(return_value=_pull())
    respx.put(f"{API}/repos/abhirupghosh/neura/pulls/7/merge").mock(
        return_value=httpx.Response(409, json={"message": "Head branch was modified."})
    )
    with _client(repo, audit) as client:
        response = client.post(
            f"{PR}/merge", json={"merge_method": "merge", "expected_head_sha": HEAD}
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "head_sha_mismatch"


@respx.mock
async def test_merge_success_pins_sha_and_audits(repo, audit) -> None:
    await _connect(repo)
    respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(return_value=_pull())
    merge = respx.put(f"{API}/repos/abhirupghosh/neura/pulls/7/merge").mock(
        return_value=httpx.Response(200, json={"merged": True, "sha": "c" * 40, "message": "ok"})
    )
    with structlog.testing.capture_logs() as logs, _client(repo, audit) as client:
        response = client.post(
            f"{PR}/merge",
            json={"merge_method": "rebase", "expected_head_sha": HEAD.upper()},
        )
    assert response.status_code == 200
    assert response.json() == {"merged": True, "sha": "c" * 40, "message": "ok", "dry_run": False}
    sent = json.loads(merge.calls.last.request.content)
    assert sent == {"merge_method": "rebase", "sha": HEAD}
    assert merge.calls.last.request.headers["Authorization"] == f"Bearer {ACCESS}"
    row = audit.rows[-1]
    assert row["action"] == "merge"
    assert row["outcome"] == "ok"
    assert row["repo"] == "abhirupghosh/neura"
    assert row["pr_number"] == 7
    assert row["github_login"] == "octocat"
    assert row["detail"]["merge_sha"] == "c" * 40
    _assert_no_secrets(response.text, repr(logs), json.dumps(audit.rows, default=str))


@respx.mock
async def test_merge_not_mergeable_and_closed(repo, audit) -> None:
    await _connect(repo)
    pulls = respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(return_value=_pull())
    respx.put(f"{API}/repos/abhirupghosh/neura/pulls/7/merge").mock(
        return_value=httpx.Response(405, json={"message": "Pull Request is not mergeable"})
    )
    body = {"merge_method": "merge", "expected_head_sha": HEAD}
    with _client(repo, audit) as client:
        not_mergeable = client.post(f"{PR}/merge", json=body)
        pulls.mock(return_value=_pull(state="closed"))
        closed = client.post(f"{PR}/merge", json=body)
    assert not_mergeable.status_code == 409
    assert not_mergeable.json()["detail"]["code"] == "not_mergeable"
    assert closed.json()["detail"]["code"] == "pr_not_open"


def test_merge_validates_body(repo, audit) -> None:
    with _client(repo, audit) as client:
        bad_sha = client.post(
            f"{PR}/merge", json={"merge_method": "merge", "expected_head_sha": "x"}
        )
        bad_method = client.post(
            f"{PR}/merge", json={"merge_method": "octopus", "expected_head_sha": HEAD}
        )
        missing = client.post(f"{PR}/merge", json={"merge_method": "merge"})
    assert bad_sha.status_code == bad_method.status_code == missing.status_code == 422


@respx.mock
async def test_approve_pins_commit_and_rejects_moved_head(repo, audit) -> None:
    await _connect(repo)
    pulls = respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(return_value=_pull())
    review = respx.post(f"{API}/repos/abhirupghosh/neura/pulls/7/reviews").mock(
        return_value=httpx.Response(
            200, json={"id": 11, "state": "APPROVED", "commit_id": HEAD, "html_url": "u"}
        )
    )
    with _client(repo, audit) as client:
        ok = client.post(f"{PR}/approve", json={"expected_head_sha": HEAD})
        pulls.mock(return_value=_pull(head=OTHER_HEAD))
        moved = client.post(f"{PR}/approve", json={"expected_head_sha": HEAD})
    assert ok.status_code == 200
    assert ok.json()["state"] == "APPROVED"
    assert json.loads(review.calls.last.request.content) == {
        "event": "APPROVE",
        "commit_id": HEAD,
    }
    assert moved.status_code == 409
    assert review.call_count == 1


@respx.mock
async def test_request_changes_requires_body_and_sends_it(repo, audit) -> None:
    await _connect(repo)
    respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(return_value=_pull())
    review = respx.post(f"{API}/repos/abhirupghosh/neura/pulls/7/reviews").mock(
        return_value=httpx.Response(200, json={"id": 12, "state": "CHANGES_REQUESTED"})
    )
    with _client(repo, audit) as client:
        empty = client.post(f"{PR}/request-changes", json={"body": ""})
        ok = client.post(f"{PR}/request-changes", json={"body": "Please add tests"})
    assert empty.status_code == 422
    assert ok.status_code == 200
    assert json.loads(review.calls.last.request.content) == {
        "event": "REQUEST_CHANGES",
        "body": "Please add tests",
    }
    assert audit.rows[-1]["detail"]["body_chars"] == len("Please add tests")
    assert "Please add tests" not in json.dumps(audit.rows, default=str)


@respx.mock
async def test_github_forbidden_is_403_with_reason(repo, audit) -> None:
    await _connect(repo)
    respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        return_value=httpx.Response(403, json={"message": "Resource not accessible by integration"})
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail["code"] == "github_forbidden"
    assert "Resource not accessible by integration" in detail["message"]


@respx.mock
async def test_comment_success(repo, audit) -> None:
    await _connect(repo)
    respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        return_value=httpx.Response(201, json={"id": 5, "node_id": "IC_5", "html_url": "u"})
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "LGTM"})
    assert response.json() == {
        "comment_id": 5,
        "node_id": "IC_5",
        "html_url": "u",
        "dry_run": False,
    }


def _thread_node(number: int = 7, repo_name: str = "abhirupghosh/neura") -> dict:
    return {
        "data": {
            "node": {
                "id": "PRRT_1",
                "isResolved": False,
                "pullRequest": {"number": number, "repository": {"nameWithOwner": repo_name}},
            }
        }
    }


@respx.mock
async def test_reply_to_thread(repo, audit) -> None:
    await _connect(repo)
    responses = iter(
        [
            _thread_node(),
            {
                "data": {
                    "addPullRequestReviewThreadReply": {
                        "comment": {"id": "PRRC_3", "databaseId": 3, "url": "u"}
                    }
                }
            },
        ]
    )
    respx.post(f"{API}/graphql").mock(
        side_effect=lambda r: httpx.Response(200, json=next(responses))
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/threads/PRRT_1/replies", json={"body": "done"})
    assert response.status_code == 200
    assert response.json()["comment_id"] == 3
    assert audit.rows[-1]["target"] == "PRRT_1"


@respx.mock
async def test_thread_from_another_pr_is_refused(repo, audit) -> None:
    await _connect(repo)
    route = respx.post(f"{API}/graphql").mock(
        return_value=httpx.Response(200, json=_thread_node(number=8))
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/threads/PRRT_1/resolve")
        other_repo = client.post(f"{PR}/threads/PRRT_1/unresolve")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "thread_not_found"
    assert other_repo.status_code == 404
    assert route.call_count == 2  # lookups only, no mutation


@respx.mock
async def test_resolve_and_unresolve(repo, audit) -> None:
    await _connect(repo)
    responses = iter(
        [
            _thread_node(),
            {"data": {"resolveReviewThread": {"thread": {"isResolved": True}}}},
            _thread_node(),
            {"data": {"unresolveReviewThread": {"thread": {"isResolved": False}}}},
        ]
    )
    respx.post(f"{API}/graphql").mock(
        side_effect=lambda r: httpx.Response(200, json=next(responses))
    )
    with _client(repo, audit) as client:
        resolved = client.post(f"{PR}/threads/PRRT_1/resolve")
        unresolved = client.post(f"{PR}/threads/PRRT_1/unresolve")
    assert resolved.json() == {"thread_id": "PRRT_1", "is_resolved": True, "dry_run": False}
    assert unresolved.json() == {"thread_id": "PRRT_1", "is_resolved": False, "dry_run": False}
    assert [r["action"] for r in audit.rows[-2:]] == ["resolve_thread", "unresolve_thread"]


@respx.mock
async def test_request_reviewers(repo, audit) -> None:
    await _connect(repo)
    route = respx.post(f"{API}/repos/abhirupghosh/neura/pulls/7/requested_reviewers").mock(
        return_value=httpx.Response(
            201,
            json={
                "requested_reviewers": [{"login": "alice"}],
                "requested_teams": [{"slug": "core"}],
            },
        )
    )
    with _client(repo, audit) as client:
        none = client.post(f"{PR}/reviewers", json={})
        bad = client.post(f"{PR}/reviewers", json={"reviewers": ["not a login"]})
        ok = client.post(
            f"{PR}/reviewers", json={"reviewers": ["alice"], "team_reviewers": ["core"]}
        )
    assert none.status_code == 422
    assert bad.status_code == 422
    assert ok.json() == {
        "requested_reviewers": ["alice"],
        "requested_teams": ["core"],
        "dry_run": False,
    }
    assert json.loads(route.calls.last.request.content) == {
        "reviewers": ["alice"],
        "team_reviewers": ["core"],
    }


@respx.mock
async def test_draft_and_ready_for_review(repo, audit) -> None:
    await _connect(repo)
    respx.get(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(return_value=_pull())
    responses = iter(
        [
            {"data": {"convertPullRequestToDraft": {"pullRequest": {"isDraft": True}}}},
            {"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}},
        ]
    )
    gql = respx.post(f"{API}/graphql").mock(
        side_effect=lambda r: httpx.Response(200, json=next(responses))
    )
    with _client(repo, audit) as client:
        draft = client.post(f"{PR}/draft")
        ready = client.post(f"{PR}/ready-for-review")
    assert draft.json() == {"is_draft": True, "dry_run": False}
    assert ready.json() == {"is_draft": False, "dry_run": False}
    assert json.loads(gql.calls[0].request.content)["variables"] == {"id": "PR_node7"}


@respx.mock
async def test_close_and_reopen(repo, audit) -> None:
    await _connect(repo)
    states = iter(["closed", "open"])
    route = respx.patch(f"{API}/repos/abhirupghosh/neura/pulls/7").mock(
        side_effect=lambda r: httpx.Response(200, json={"state": next(states)})
    )
    with _client(repo, audit) as client:
        closed = client.post(f"{PR}/close")
        reopened = client.post(f"{PR}/reopen")
    assert closed.json() == {"state": "closed", "dry_run": False}
    assert reopened.json() == {"state": "open", "dry_run": False}
    assert [json.loads(c.request.content) for c in route.calls] == [
        {"state": "closed"},
        {"state": "open"},
    ]


# ---------------------------------------------------------------------------
# Refresh + revocation during actions
# ---------------------------------------------------------------------------


@respx.mock
async def test_expired_token_is_refreshed_before_the_action(repo, audit) -> None:
    await _connect(repo, access_in=timedelta(minutes=-5))
    refresh = respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "ghu_rotated", "expires_in": 28800, "refresh_token": "ghr_new"},
        )
    )
    comment = respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        return_value=httpx.Response(201, json={"id": 1})
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 200
    assert refresh.call_count == 1
    assert comment.calls.last.request.headers["Authorization"] == "Bearer ghu_rotated"
    _assert_no_secrets(response.text)


@respx.mock
async def test_401_retries_once_with_refreshed_token(repo, audit) -> None:
    await _connect(repo)
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "ghu_rotated", "expires_in": 28800, "refresh_token": "ghr_new"},
        )
    )
    calls = iter([httpx.Response(401, json={"message": "Bad credentials"})])
    comment = respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        side_effect=lambda r: next(calls, httpx.Response(201, json={"id": 1}))
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 200
    assert comment.call_count == 2
    assert comment.calls.last.request.headers["Authorization"] == "Bearer ghu_rotated"


@respx.mock
async def test_repeated_401_marks_reconnect_required(repo, audit) -> None:
    await _connect(repo)
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "ghu_rotated", "expires_in": 28800, "refresh_token": "ghr_new"},
        )
    )
    respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        return_value=httpx.Response(401, json={"message": "Bad credentials"})
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
        status = client.get("/api/github-user/connection")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "github_reconnect_required"
    assert status.json()["state"] == "reconnect_required"
    assert status.json()["reason"] == "token_rejected"


@respx.mock
async def test_late_401_after_a_reconnect_does_not_mark_the_new_token(repo, audit) -> None:
    """The user reconnects while an action's retry is in flight with the old token."""
    await _connect(repo)
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200,
            json={"access_token": "ghu_rotated", "expires_in": 28800, "refresh_token": "ghr_new"},
        )
    )
    reconnected = False

    async def reply(request):
        nonlocal reconnected
        if request.headers["Authorization"] == "Bearer ghu_rotated" and not reconnected:
            reconnected = True
            await _connect(repo)  # a fresh connection saved mid-request
        return httpx.Response(401, json={"message": "Bad credentials"})

    respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(side_effect=reply)
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
        status = client.get("/api/github-user/connection")
    assert response.status_code == 409
    assert status.json()["state"] == "active"


@respx.mock
async def test_dead_refresh_token_is_409_reconnect(repo, audit) -> None:
    await _connect(repo, access_in=timedelta(minutes=-5))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"error": "bad_refresh_token"})
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "github_reconnect_required"


@respx.mock
async def test_no_token_in_std_logs_across_actions(repo, audit, caplog) -> None:
    await _connect(repo, access_in=timedelta(minutes=-5))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(
            200, json={"access_token": ACCESS, "expires_in": 28800, "refresh_token": REFRESH}
        )
    )
    respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        return_value=httpx.Response(500, text=f"echo {ACCESS}")
    )
    caplog.set_level(logging.DEBUG)
    with structlog.testing.capture_logs() as logs, _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 502
    _assert_no_secrets(response.text, caplog.text, repr(logs), json.dumps(audit.rows, default=str))


async def test_audit_failure_does_not_fail_the_action(repo) -> None:
    await _connect(repo)

    class Broken:
        async def record(self, **kwargs):
            raise RuntimeError("db down")

    with respx.mock:
        respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
            return_value=httpx.Response(201, json={"id": 1})
        )
        with _client(repo, Broken()) as client:  # type: ignore[arg-type]
            response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Connect-flow failure branches
# ---------------------------------------------------------------------------


def _park_state(redis: FakeRedis, state: str = "s1", client_id: str = CLIENT_ID) -> None:
    redis.store[f"github:user:oauth:state:{state}"] = json.dumps(
        {"user_id": "user-1", "client_id": client_id, "verifier": "v"}
    )


def _callback(client: TestClient, state: str = "s1"):
    client.cookies.set("neura_gh_user_oauth", state)
    return client.get(
        f"/api/github-user/connect/callback?code=c&state={state}", follow_redirects=False
    )


def test_callback_state_from_a_different_app_is_expired(repo, audit, redis) -> None:
    _park_state(redis, client_id="Iv1.oldapp")
    with _client(repo, audit) as client:
        response = _callback(client)
    assert response.headers["location"].endswith("#github_user_error=expired")


def test_callback_app_not_configured(repo, audit, redis, monkeypatch) -> None:
    from neura.config import get_settings

    _park_state(redis)
    monkeypatch.setenv("GITHUB_APP_CLIENT_SECRET", "")
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        response = _callback(client)
    assert response.headers["location"].endswith("#github_user_error=not_configured")


@respx.mock
def test_callback_without_encryption_key_is_not_configured(repo, audit, redis, monkeypatch) -> None:
    from neura.config import get_settings

    _park_state(redis)
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": ACCESS})
    )
    respx.get(f"{API}/user").mock(
        return_value=httpx.Response(200, json={"login": "octocat", "id": 42})
    )
    monkeypatch.setenv("GITHUB_TOKEN_ENCRYPTION_KEY", "")
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        response = _callback(client)
    assert response.headers["location"].endswith("#github_user_error=not_configured")
    _assert_no_secrets(*redis.store.values())


@respx.mock
def test_callback_pending_store_failure(repo, audit, redis, monkeypatch) -> None:
    _park_state(redis)
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": ACCESS})
    )
    respx.get(f"{API}/user").mock(
        return_value=httpx.Response(200, json={"login": "octocat", "id": 42})
    )

    async def broken_setex(key, payload):
        raise ConnectionError("redis down")

    monkeypatch.setattr(api_github_user, "_redis_setex", broken_setex)
    with _client(repo, audit) as client:
        response = _callback(client)
    assert response.headers["location"].endswith("#github_user_error=exchange_failed")


def test_connect_state_store_failure_is_503(repo, audit, redis, monkeypatch) -> None:
    async def broken_setex(key, payload):
        raise ConnectionError("redis down")

    monkeypatch.setattr(api_github_user, "_redis_setex", broken_setex)
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "unavailable"


def test_redis_read_failures_land_on_fixed_errors(repo, audit, redis, monkeypatch) -> None:
    async def broken_read(key, *, delete):
        raise ConnectionError("redis down")

    monkeypatch.setattr(api_github_user, "_redis_read", broken_read)
    with _client(repo, audit) as client:
        launch = client.get("/api/github-user/connect/launch?state=s1", follow_redirects=False)
        callback = _callback(client)
        complete = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert launch.headers["location"].endswith("#github_user_error=exchange_failed")
    assert callback.headers["location"].endswith("#github_user_error=exchange_failed")
    assert complete.status_code == 503


async def test_complete_keeps_pending_when_store_fails(repo, audit, redis) -> None:
    from neura.github.crypto import encrypt_token

    redis.store["github:user:oauth:pending:h1"] = json.dumps(
        {
            "user_id": "user-1",
            "client_id": CLIENT_ID,
            "github_user_id": 42,
            "github_login": "octocat",
            "access_token_enc": encrypt_token("ghu_x"),
            "refresh_token_enc": None,
        }
    )

    async def broken_upsert(**kwargs):
        raise ConnectionError("db down")

    repo.upsert = broken_upsert  # type: ignore[method-assign]
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "unavailable"
    # The handle is put back so the user can retry without re-authorizing on GitHub.
    assert "github:user:oauth:pending:h1" in redis.store
    del repo.upsert  # back to the working fake
    with _client(repo, audit) as client:
        retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert retry.status_code == 200
    assert "github:user:oauth:pending:h1" not in redis.store


async def test_complete_that_lost_the_claim_race_writes_nothing(
    repo, audit, redis, monkeypatch
) -> None:
    """Two completions read the same handle; only the one that claims it may store."""
    from neura.github.crypto import encrypt_token

    redis.store["github:user:oauth:pending:h1"] = json.dumps(
        {
            "user_id": "user-1",
            "client_id": CLIENT_ID,
            "github_user_id": 42,
            "github_login": "octocat",
            "access_token_enc": encrypt_token("ghu_x"),
            "refresh_token_enc": None,
        }
    )
    real_claim = redis.claim

    async def racing_claim(key: str):
        # The other request claimed the handle between our peek and our claim.
        redis.store.pop(key, None)
        return await real_claim(key)

    monkeypatch.setattr(api_github_user, "_redis_claim", racing_claim)
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "expired"
    assert repo.rows == {}
    assert "upsert" not in repo.calls


def _pending(redis: FakeRedis, *, ttl: int = 600, **extra) -> None:
    from neura.github.crypto import encrypt_token

    redis.store["github:user:oauth:pending:h1"] = json.dumps(
        {
            "user_id": "user-1",
            "client_id": CLIENT_ID,
            "github_user_id": 42,
            "github_login": "octocat",
            "access_token_enc": encrypt_token("ghu_x"),
            "refresh_token_enc": None,
            **extra,
        }
    )
    redis.ttls["github:user:oauth:pending:h1"] = ttl


async def test_restore_keeps_the_remaining_ttl_and_is_capped(repo, audit, redis) -> None:
    _pending(redis, ttl=123)

    async def broken_upsert(**kwargs):
        raise ConnectionError("db down")

    repo.upsert = broken_upsert  # type: ignore[method-assign]
    key = "github:user:oauth:pending:h1"
    with _client(repo, audit) as client:
        first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
        assert first.status_code == 503
        assert redis.ttls[key] == 123
        assert json.loads(redis.store[key])["restores"] == 1
        for _ in range(2):
            assert (
                client.post("/api/github-user/connect/complete", json={"token": "h1"}).status_code
                == 503
            )
        assert json.loads(redis.store[key])["restores"] == 3
        # The cap is reached: this failure does not put the handle back.
        assert (
            client.post("/api/github-user/connect/complete", json={"token": "h1"}).status_code
            == 503
        )
        assert key not in redis.store
        assert (
            client.post("/api/github-user/connect/complete", json={"token": "h1"}).json()["detail"][
                "code"
            ]
            == "expired"
        )


async def test_permanent_db_error_is_final_not_retryable(repo, audit, redis) -> None:
    _pending(redis)

    class FkViolationError(Exception):
        sqlstate = "23503"

    async def broken_upsert(**kwargs):
        raise FkViolationError("insert or update violates foreign key constraint")

    repo.upsert = broken_upsert  # type: ignore[method-assign]
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "connect_failed"
    assert "github:user:oauth:pending:h1" not in redis.store
    assert audit.rows[-1]["outcome"] == "error"


def test_malformed_encryption_key_is_not_configured(repo, audit, redis, monkeypatch) -> None:
    from neura.config import get_settings

    _pending(redis)
    monkeypatch.setenv("GITHUB_TOKEN_ENCRYPTION_KEY", "not-a-fernet-key")
    get_settings.cache_clear()
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "not_configured"


async def test_complete_stores_a_payload_restored_by_a_concurrent_attempt(
    repo, audit, redis, monkeypatch
) -> None:
    """Our peek and the claimed value differ only by a concurrent attempt's restore count."""
    _pending(redis)
    real_claim = redis.claim

    async def claim_after_concurrent_restore(key: str):
        payload = json.loads(redis.store[key])
        redis.store[key] = json.dumps({**payload, "restores": 1})
        return await real_claim(key)

    monkeypatch.setattr(api_github_user, "_redis_claim", claim_after_concurrent_restore)
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 200
    assert repo.rows["user-1"]["github_login"] == "octocat"


async def test_terminal_store_rejection_does_not_restore_the_handle(repo, audit, redis) -> None:
    from neura.github.crypto import encrypt_token

    await _connect(repo, user_id="user-2")
    redis.store["github:user:oauth:pending:h1"] = json.dumps(
        {
            "user_id": "user-1",
            "client_id": CLIENT_ID,
            "github_user_id": 42,
            "github_login": "octocat",
            "access_token_enc": encrypt_token("ghu_x"),
            "refresh_token_enc": None,
        }
    )
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 409
    assert "github:user:oauth:pending:h1" not in redis.store


@respx.mock
async def test_transient_refresh_failure_is_502_and_keeps_connection(repo, audit) -> None:
    await _connect(repo, access_in=timedelta(minutes=-5))
    respx.post(user_auth.GITHUB_TOKEN_URL).mock(return_value=httpx.Response(503))
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "github_unavailable"
    assert repo.rows["user-1"]["status"] == "active"
    assert audit.rows[-1]["outcome"] == "rejected"


# ---------------------------------------------------------------------------
# OUTBOUND_DRY_RUN: act-as-user actions never reach GitHub
# ---------------------------------------------------------------------------

_DRY_RUN_ACTIONS = [
    (
        "merge",
        "merge",
        {"merge_method": "squash", "expected_head_sha": HEAD},
        {"merged": True, "dry_run": True},
    ),
    ("approve", "approve", {"expected_head_sha": HEAD}, {"state": "APPROVED", "commit_id": HEAD}),
    ("request-changes", "request_changes", {"body": "fix"}, {"state": "CHANGES_REQUESTED"}),
    ("comments", "comment", {"body": "hi"}, {"comment_id": None}),
    ("threads/PRRT_1/replies", "reply", {"body": "ok"}, {"comment_id": None}),
    (
        "threads/PRRT_1/resolve",
        "resolve_thread",
        None,
        {"thread_id": "PRRT_1", "is_resolved": True},
    ),
    ("threads/PRRT_1/unresolve", "unresolve_thread", None, {"is_resolved": False}),
    (
        "reviewers",
        "request_reviewers",
        {"reviewers": ["alice"], "team_reviewers": ["core"]},
        {"requested_reviewers": ["alice"], "requested_teams": ["core"]},
    ),
    ("draft", "convert_to_draft", None, {"is_draft": True}),
    ("ready-for-review", "ready_for_review", None, {"is_draft": False}),
    ("close", "close", None, {"state": "closed"}),
    ("reopen", "reopen", None, {"state": "open"}),
]


@pytest.fixture
def dry_run(monkeypatch: pytest.MonkeyPatch):
    from neura.config import get_settings

    monkeypatch.setenv("OUTBOUND_DRY_RUN", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.parametrize(("path", "action", "body", "expected"), _DRY_RUN_ACTIONS)
async def test_dry_run_simulates_every_action_without_github(
    repo, audit, dry_run, path, action, body, expected
) -> None:
    # Expired token on purpose: a dry run must not even refresh it.
    await _connect(repo, access_in=timedelta(minutes=-5))
    before = dict(repo.rows["user-1"])
    # respx with no routes: any outbound HTTP request fails the test.
    with (
        respx.mock(assert_all_mocked=True) as mock,
        structlog.testing.capture_logs() as logs,
        _client(repo, audit) as client,
    ):
        response = client.post(f"{PR}/{path}", json=body) if body else client.post(f"{PR}/{path}")
        assert mock.calls.call_count == 0
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["dry_run"] is True
    for key, value in expected.items():
        assert data[key] == value
    assert repo.rows["user-1"] == before  # no refresh write-back
    row = audit.rows[-1]
    assert (row["action"], row["outcome"], row["detail"]["dry_run"]) == (action, "ok", True)
    assert row["github_login"] == "octocat"
    events = [e for e in logs if e.get("event") == "outbound.dry_run"]
    assert events and events[-1]["action"] == action
    _assert_no_secrets(response.text, repr(logs), json.dumps(audit.rows, default=str))


async def test_dry_run_still_requires_a_connection(repo, audit, dry_run) -> None:
    with respx.mock(assert_all_mocked=True), _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "github_not_connected"
    assert audit.rows[-1]["detail"] == {
        "body_chars": 2,
        "code": "github_not_connected",
        "dry_run": True,
    }


async def test_dry_run_reports_reconnect_required(repo, audit, dry_run) -> None:
    await _connect(repo)
    await repo.mark_reconnect_required("user-1", "refresh_rejected")
    with respx.mock(assert_all_mocked=True), _client(repo, audit) as client:
        response = client.post(f"{PR}/close")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "github_reconnect_required"


@respx.mock
async def test_live_responses_are_not_flagged_dry_run(repo, audit) -> None:
    await _connect(repo)
    respx.post(f"{API}/repos/abhirupghosh/neura/issues/7/comments").mock(
        return_value=httpx.Response(201, json={"id": 1})
    )
    with _client(repo, audit) as client:
        response = client.post(f"{PR}/comments", json={"body": "hi"})
    assert response.json()["dry_run"] is False
    assert "dry_run" not in audit.rows[-1]["detail"]


def test_dry_run_keeps_auth_gates_in_front(repo, audit, dry_run, monkeypatch) -> None:
    """A dry run must not answer before the web-session, identity-key and verified checks."""
    from neura.config import get_settings

    with respx.mock(assert_all_mocked=True), _client(repo, audit, auth_value="user-1") as client:
        personal = client.post(f"{PR}/close")
    with respx.mock(assert_all_mocked=True), _client(repo, audit, unverified=True) as client:
        unverified = client.post(f"{PR}/close")
    monkeypatch.setenv("PROXY_IDENTITY_SIGNING_KEY", "")
    get_settings.cache_clear()
    with respx.mock(assert_all_mocked=True), _client(repo, audit) as client:
        shared_key = client.post(f"{PR}/close")
    assert personal.json()["detail"]["code"] == "web_session_required"
    assert unverified.status_code == 403
    assert shared_key.json()["detail"]["code"] == "dedicated_identity_key_required"
    assert audit.rows == []


@pytest.mark.skipif(
    not __import__("os").environ.get("GITHUB_USER_TEST_REDIS_URL"),
    reason="set GITHUB_USER_TEST_REDIS_URL to a scratch Redis to run the real claim test",
)
async def test_redis_claim_returns_remaining_ttl_against_real_redis(monkeypatch) -> None:
    import os

    from neura.config import get_settings

    monkeypatch.setenv("REDIS_URL", os.environ["GITHUB_USER_TEST_REDIS_URL"])
    get_settings.cache_clear()
    key = "github:user:oauth:pending:claim-test"
    await api_github_user._redis_setex(key, {"a": 1}, ttl=90)
    payload, ttl = await api_github_user._redis_claim(key)
    assert payload == {"a": 1}
    assert ttl is not None and 85 <= ttl <= 90
    assert await api_github_user._redis_claim(key) == (None, None)


async def test_pending_parked_before_a_disconnect_is_refused_and_revoked(
    repo, audit, redis, monkeypatch
) -> None:
    """A handle restored after a 5xx must not resurrect an account after "Disconnected"."""
    from neura.github.crypto import encrypt_token

    await _connect(repo)
    redis.now = 1000.0
    redis.store["github:user:oauth:pending:h1"] = json.dumps(
        {
            "user_id": "user-1",
            "client_id": CLIENT_ID,
            "github_user_id": 7,
            "github_login": "other",
            "access_token_enc": encrypt_token("ghu_b"),
            "refresh_token_enc": None,
            "minted_at": 900.0,
        }
    )
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(
            return_value=httpx.Response(204)
        )
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            disconnect = client.delete("/api/github-user/connection")
            # Later the settings page reloads with #github_user_pending=h1 and auto-finishes.
            complete = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert disconnect.json()["disconnected"] is True
    assert complete.status_code == 400
    assert complete.json()["detail"]["code"] == "expired"
    assert repo.rows == {}
    assert "github:user:oauth:pending:h1" not in redis.store
    # The refused payload's token is revoked (only it: never its whole grant).
    assert token.call_count == 1 and b"ghu_b" in token.calls.last.request.content
    assert all(b"ghu_b" not in call.request.content for call in grant.calls)
    assert audit.rows[-1]["detail"]["code"] == "superseded_by_disconnect"


async def test_pending_minted_after_a_disconnect_still_completes(
    repo, audit, redis, monkeypatch
) -> None:
    redis.store["github:user:oauth:disconnected:user-1"] = json.dumps({"at": "1000.000000"})
    _pending(redis, minted_at=1001.0)
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 200
    assert repo.rows["user-1"]["github_login"] == "octocat"


async def test_unreadable_disconnect_mark_leaves_the_pending_parked(
    repo, audit, redis, monkeypatch
) -> None:
    _pending(redis, minted_at=1001.0)
    real_read = redis.read

    async def read(key: str, *, delete: bool):
        if ":disconnected:" in key:
            raise ConnectionError("redis down")
        return await real_read(key, delete=delete)

    monkeypatch.setattr(api_github_user, "_redis_read", read)
    with _client(repo, audit) as client:
        response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert "github:user:oauth:pending:h1" in redis.store
    assert repo.rows == {}


def test_connect_start_stamps_minted_at_and_the_callback_carries_it(repo, audit, redis) -> None:
    """minted_at comes from Redis TIME at the start of the flow, not after the exchange."""
    redis.now = 1234.5
    with _client(repo, audit) as client:
        start = client.post("/api/github-user/connect")
    assert start.status_code == 200
    state_key = next(k for k in redis.store if ":state:" in k)
    assert json.loads(redis.store[state_key])["minted_at"] == 1234.5
    state = state_key.rsplit(":", 1)[1]
    redis.now = 9999.0  # later Redis time must not be what the pending carries
    with respx.mock:
        respx.post(user_auth.GITHUB_TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": ACCESS, "expires_in": 28800})
        )
        respx.get(f"{API}/user").mock(
            return_value=httpx.Response(200, json={"id": 42, "login": "octocat"})
        )
        with _client(repo, audit) as client:
            _callback(client, state)
    pending = [v for k, v in redis.store.items() if ":pending:" in k]
    assert pending and json.loads(pending[0])["minted_at"] == 1234.5


async def test_completion_that_loses_to_a_full_disconnect_is_undone(repo, audit, redis) -> None:
    """Cutoff read (absent), then a whole disconnect runs, then the store lands."""
    from neura.github.user_tokens import GitHubUserTokenService

    await _connect(repo)
    redis.now = 1000.0
    _pending(redis, minted_at=900.0, github_user_id=7, github_login="other")
    real_upsert = repo.upsert
    ran: list = []

    async def upsert(**kwargs):
        if not ran:
            ran.append(1)
            await redis.mark_disconnect("github:user:oauth:disconnected:user-1", 1200)
            ran.append(await GitHubUserTokenService(repo).disconnect("user-1"))
        return await real_upsert(**kwargs)

    repo.upsert = upsert  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(return_value=httpx.Response(204))
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert ran[1].had_connection is True
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "expired"
    assert repo.rows == {}  # nothing usable left after "Disconnected"
    assert token.call_count == 1 and b"ghu_x" in token.calls.last.request.content


async def test_failed_cutoff_write_fails_the_disconnect_before_touching_anything(
    repo, audit, redis, monkeypatch
) -> None:
    await _connect(repo)

    async def broken_mark(key, ttl):
        raise ConnectionError("redis blip")

    monkeypatch.setattr(api_github_user, "_redis_mark_disconnect", broken_mark)
    with respx.mock(assert_all_mocked=True), _client(repo, audit) as client:
        response = client.delete("/api/github-user/connection")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "unavailable"
    assert "user-1" in repo.rows  # no revoke (no GitHub call) and no delete


def _two_pending(redis: FakeRedis) -> None:
    from neura.github.crypto import encrypt_token

    for handle, token, minted in (("h1", "ghu_stale", 900.0), ("h2", "ghu_fresh", 1100.0)):
        redis.store[f"github:user:oauth:pending:{handle}"] = json.dumps(
            {
                "user_id": "user-1",
                "client_id": CLIENT_ID,
                "github_user_id": 42,
                "github_login": "octocat",
                "access_token_enc": encrypt_token(token),
                "refresh_token_enc": None,
                "minted_at": minted,
            }
        )
        redis.ttls[f"github:user:oauth:pending:{handle}"] = 600


async def test_stale_refusal_revokes_only_its_token_and_a_parked_fresh_one_survives(
    repo, audit, redis
) -> None:
    """Both handles are the same GitHub account: a grant revoke for A would kill B."""
    redis.store["github:user:oauth:disconnected:user-1"] = json.dumps({"at": "1000.000000"})
    _two_pending(redis)
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(
            return_value=httpx.Response(204)
        )
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            stale = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            fresh = client.post("/api/github-user/connect/complete", json={"token": "h2"})
    assert stale.status_code == 400
    assert fresh.status_code == 200
    assert grant.call_count == 0
    assert token.call_count == 1 and b"ghu_stale" in token.calls.last.request.content
    from neura.github.crypto import decrypt_token

    assert decrypt_token(repo.rows["user-1"]["access_token_encrypted"]) == "ghu_fresh"


async def test_stale_refusal_leaves_a_newer_stored_connection_untouched(repo, audit, redis) -> None:
    redis.store["github:user:oauth:disconnected:user-1"] = json.dumps({"at": "1000.000000"})
    await _connect(repo)  # account 42, connected after the cutoff
    _pending(redis, minted_at=900.0)  # same account 42
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(
            return_value=httpx.Response(204)
        )
        mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(return_value=httpx.Response(204))
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 400
    assert grant.call_count == 0
    assert repo.rows["user-1"]["status"] == "active"
    assert decrypt_token_of(repo) == ACCESS


def decrypt_token_of(repo: FakeTokenRepo) -> str:
    from neura.github.crypto import decrypt_token

    return decrypt_token(repo.rows["user-1"]["access_token_encrypted"])


async def test_older_flow_never_overwrites_a_newer_stored_connection(repo, audit, redis) -> None:
    """No cutoff involved: the flow started (1970) before the stored row was connected."""
    await _connect(repo)
    _pending(redis, minted_at=900.0, github_user_id=7, github_login="other")
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(
            return_value=httpx.Response(204)
        )
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 400
    assert decrypt_token_of(repo) == ACCESS  # the newer connection is still stored
    assert grant.call_count == 0  # and its grant untouched
    assert token.call_count == 1 and b"ghu_x" in token.calls.last.request.content


async def test_failed_post_store_reread_undoes_the_store_and_keeps_the_handle(
    repo, audit, redis, monkeypatch
) -> None:
    _pending(redis, minted_at=1100.0)
    real_read = redis.read
    cutoff_reads = 0

    async def read(key: str, *, delete: bool):
        nonlocal cutoff_reads
        if ":disconnected:" in key:
            cutoff_reads += 1
            if cutoff_reads == 2:  # the re-read after the store
                raise ConnectionError("redis blip")
        return await real_read(key, delete=delete)

    monkeypatch.setattr(api_github_user, "_redis_read", read)
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            assert response.status_code == 503
            assert repo.rows == {}
            # Undone by delete, not revoke: the token only lives in the restored pending.
            assert token.call_count == 0
            assert "github:user:oauth:pending:h1" in redis.store
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert retry.status_code == 200
    assert repo.rows["user-1"]["status"] == "active"


async def test_failed_discard_answers_503_and_keeps_the_handle(repo, audit, redis) -> None:
    _pending(redis, minted_at=900.0)
    real_upsert = repo.upsert

    async def upsert(**kwargs):
        row = await real_upsert(**kwargs)
        # A disconnect covering this flow lands right after the store.
        await redis.mark_disconnect("github:user:oauth:disconnected:user-1", 1200)
        return row

    async def broken_delete(user_id, *, ciphertext=None):
        raise ConnectionError("db blip")

    repo.upsert = upsert  # type: ignore[method-assign]
    repo.delete = broken_delete  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert "github:user:oauth:pending:h1" in redis.store
    # The row could not be removed, so its token is revoked: nothing usable stays.
    assert token.call_count == 1 and b"ghu_x" in token.calls.last.request.content


@pytest.mark.parametrize(
    ("minted_at", "refused"), [(None, True), (999.0, True), (1000.0, True), (1000.000001, False)]
)
async def test_cutoff_boundary_and_unstamped_payload(
    repo, audit, redis, minted_at, refused
) -> None:
    redis.store["github:user:oauth:disconnected:user-1"] = json.dumps({"at": "1000.000000"})
    extra = {} if minted_at is None else {"minted_at": minted_at}
    _pending(redis, **extra)
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(return_value=httpx.Response(204))
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == (400 if refused else 200)


async def test_disconnect_cutoff_ttl_and_monotonic(repo, audit, redis) -> None:
    key = "github:user:oauth:disconnected:user-1"
    redis.store[key] = json.dumps({"at": "5000.000000"})  # a later cutoff already stored
    redis.now = 1000.0  # this replica's Redis read is earlier (e.g. after a failover)
    with _client(repo, audit) as client:
        response = client.delete("/api/github-user/connection")
    assert response.status_code == 200
    assert redis.ttls[key] == api_github_user._DISCONNECT_MARK_TTL_SECONDS
    assert float(json.loads(redis.store[key])["at"]) == 5000.0  # never lowered


@pytest.mark.skipif(
    not __import__("os").environ.get("GITHUB_USER_TEST_REDIS_URL"),
    reason="set GITHUB_USER_TEST_REDIS_URL to a scratch Redis to run the real script test",
)
async def test_mark_disconnect_script_against_real_redis(monkeypatch) -> None:
    import os

    from neura.config import get_settings

    monkeypatch.setenv("REDIS_URL", os.environ["GITHUB_USER_TEST_REDIS_URL"])
    get_settings.cache_clear()
    key = "github:user:oauth:disconnected:script-test"
    now = await api_github_user._redis_now()
    first = await api_github_user._redis_mark_disconnect(key, 1200)
    assert abs(first - now) < 5
    await api_github_user._redis_setex(key, {"at": f"{first + 3600:.6f}"}, ttl=1200)
    kept = await api_github_user._redis_mark_disconnect(key, 1200)
    assert kept == round(first + 3600, 6)  # a later stored cutoff is never lowered
    assert api_github_user._cutoff(await api_github_user._redis_read(key, delete=False)) == kept


MARK = "github:user:oauth:disconnected:user-1"


def _flaky_delete(repo: FakeTokenRepo):
    real_delete = repo.delete
    state = {"fail": True}

    async def delete(user_id, *, ciphertext=None):
        if state["fail"]:
            raise ConnectionError("db blip")
        return await real_delete(user_id, ciphertext=ciphertext)

    repo.delete = delete  # type: ignore[method-assign]
    return state


def _flaky_cutoff_reread(redis: FakeRedis, monkeypatch, fail_on: int = 2) -> None:
    real_read = redis.read
    reads = {"n": 0}

    async def read(key: str, *, delete: bool):
        if ":disconnected:" in key:
            reads["n"] += 1
            if reads["n"] == fail_on:
                raise ConnectionError("blip")
        return await real_read(key, delete=delete)

    monkeypatch.setattr(api_github_user, "_redis_read", read)


async def test_late_disconnect_then_failed_discard_leaves_nothing_usable(
    repo, audit, redis
) -> None:
    """Disconnect lands before the store, the discard fails: revoke now, delete on retry."""
    from neura.github.crypto import decrypt_token
    from neura.github.user_tokens import GitHubUserTokenService

    redis.now = 1000.0
    _pending(redis, minted_at=900.0, github_user_id=7, github_login="other")
    real_upsert = repo.upsert
    disconnects: list = []

    async def upsert(**kwargs):
        if not disconnects:
            await redis.mark_disconnect(MARK, 1200)
            disconnects.append(await GitHubUserTokenService(repo).disconnect("user-1"))
        return await real_upsert(**kwargs)

    repo.upsert = upsert  # type: ignore[method-assign]
    flaky = _flaky_delete(repo)
    with respx.mock(assert_all_called=False) as mock:
        grant = mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(
            return_value=httpx.Response(204)
        )
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            assert first.status_code == 503
            # The undeletable row's token is already dead.
            assert token.call_count == 1
            assert decrypt_token(repo.rows["user-1"]["access_token_encrypted"]) == "ghu_x"
            flaky["fail"] = False  # the database recovers
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert disconnects[0].had_connection is False
    assert retry.status_code == 400  # refused by the cutoff
    assert repo.rows == {}  # and the refusal deleted the row
    assert grant.call_count == 0


async def test_late_disconnect_failed_discard_without_retry_still_revokes(
    repo, audit, redis
) -> None:
    """The user closes the tab: no retry ever comes, so the revoke cannot wait for one."""
    from neura.github.user_tokens import GitHubUserTokenService

    redis.now = 1000.0
    _pending(redis, minted_at=900.0, github_user_id=7, github_login="other")
    real_upsert = repo.upsert

    async def upsert(**kwargs):
        await redis.mark_disconnect(MARK, 1200)
        await GitHubUserTokenService(repo).disconnect("user-1")
        return await real_upsert(**kwargs)

    repo.upsert = upsert  # type: ignore[method-assign]
    _flaky_delete(repo)
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(return_value=httpx.Response(204))
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert token.call_count == 1 and b"ghu_x" in token.calls.last.request.content


async def test_reread_failure_retry_stores_a_live_token(repo, audit, redis, monkeypatch) -> None:
    """Undo by delete and keep the token alive in the pending: the retry stores it, unrevoked."""
    from neura.github.crypto import decrypt_token

    _pending(redis, minted_at=1100.0)
    _flaky_cutoff_reread(redis, monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert first.status_code == 503 and retry.status_code == 200
    assert token.call_count == 0  # never revoked
    assert decrypt_token(repo.rows["user-1"]["access_token_encrypted"]) == "ghu_x"


async def test_retry_whose_own_row_survived_is_success_not_superseded(
    repo, audit, redis, monkeypatch
) -> None:
    """Re-read fails and the discard fails: the retry finds its own row (exact token)."""
    from neura.github.crypto import decrypt_token

    redis.now = 1100.0
    _pending(redis, minted_at=1.0)  # flow started long before the store
    _flaky_cutoff_reread(redis, monkeypatch)
    flaky = _flaky_delete(repo)
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            flaky["fail"] = False
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert first.status_code == 503
    assert retry.status_code == 200
    assert token.call_count == 0
    assert decrypt_token(repo.rows["user-1"]["access_token_encrypted"]) == "ghu_x"
    assert repo.rows["user-1"]["status"] == "active"


async def test_restored_pending_then_disconnect_is_refused(repo, audit, redis, monkeypatch) -> None:
    redis.now = 1000.0
    _pending(redis, minted_at=900.0)
    _flaky_cutoff_reread(redis, monkeypatch)
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(return_value=httpx.Response(204))
        mock.delete(f"{API}/applications/{CLIENT_ID}/grant").mock(return_value=httpx.Response(204))
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            disconnect = client.delete("/api/github-user/connection")
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert first.status_code == 503 and disconnect.status_code == 200
    assert retry.status_code == 400
    assert repo.rows == {}


async def test_superseded_by_a_newer_connection_is_audited_as_such(repo, audit, redis) -> None:
    await _connect(repo)
    _pending(redis, minted_at=900.0, github_user_id=7, github_login="other")
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(return_value=httpx.Response(204))
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 400
    assert audit.rows[-1]["detail"]["code"] == "superseded_by_newer_connection"


def test_cutoff_ttl_covers_the_longest_pending_lifetime() -> None:
    """A flow minted at the cutoff: STATE to reach its callback, then PENDING to finish."""
    m = api_github_user
    assert m._DISCONNECT_MARK_TTL_SECONDS == (
        m._STATE_TTL_SECONDS + m._PENDING_TTL_SECONDS + m._CUTOFF_MARGIN_SECONDS
    )
    assert m._CUTOFF_MARGIN_SECONDS > 0


def test_callback_parks_the_pending_with_the_pending_ttl(repo, audit, redis) -> None:
    _park_state(redis)
    with respx.mock:
        respx.post(user_auth.GITHUB_TOKEN_URL).mock(
            return_value=httpx.Response(200, json={"access_token": ACCESS, "expires_in": 28800})
        )
        respx.get(f"{API}/user").mock(
            return_value=httpx.Response(200, json={"id": 42, "login": "octocat"})
        )
        with _client(repo, audit) as client:
            _callback(client)
    key = next(k for k in redis.store if ":pending:" in k)
    assert redis.ttls[key] == api_github_user._PENDING_TTL_SECONDS


async def test_pending_with_unknown_ttl_is_dropped_and_revoked_never_given_a_fresh_window(
    repo, audit, redis, monkeypatch
) -> None:
    _pending(redis, minted_at=1100.0)
    real_claim = redis.claim

    async def claim_without_ttl(key: str):
        payload, _ttl = await real_claim(key)
        return payload, None  # Redis could not tell how long it had left

    async def broken_upsert(**kwargs):
        raise ConnectionError("db down")

    monkeypatch.setattr(api_github_user, "_redis_claim", claim_without_ttl)
    repo.upsert = broken_upsert  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert "github:user:oauth:pending:h1" not in redis.store  # not restored with 600 s
    assert token.call_count == 1 and b"ghu_x" in token.calls.last.request.content


async def test_restore_cap_drops_and_revokes(repo, audit, redis) -> None:
    _pending(redis, minted_at=1100.0, restores=api_github_user._MAX_PENDING_RESTORES)

    async def broken_upsert(**kwargs):
        raise ConnectionError("db down")

    repo.upsert = broken_upsert  # type: ignore[method-assign]
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            response = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert response.status_code == 503
    assert "github:user:oauth:pending:h1" not in redis.store
    assert token.call_count == 1


async def test_late_cutoff_failed_discard_no_retry_never_leaves_an_active_row(
    repo, audit, redis
) -> None:
    """Ported probe: delete keeps failing and GitHub's token revoke fails too (502)."""
    from neura.github.user_tokens import GitHubUserTokenService

    redis.now = 1000.0
    _pending(redis, minted_at=900.0, github_user_id=7, github_login="other")
    real_upsert = repo.upsert
    results: list = []

    async def upsert(**kwargs):
        if not results:
            await redis.mark_disconnect(MARK, api_github_user._DISCONNECT_MARK_TTL_SECONDS)
            results.append(await GitHubUserTokenService(repo).disconnect("user-1"))
        return await real_upsert(**kwargs)

    repo.upsert = upsert  # type: ignore[method-assign]
    flaky = _flaky_delete(repo)
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(return_value=httpx.Response(502))
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            flaky["fail"] = False  # no retry ever comes; the user just looks at Settings
            status = client.get("/api/github-user/connection")
    assert first.status_code == 503
    assert repo.rows["user-1"]["status"] == "reconnect_required"
    assert repo.rows["user-1"]["status_reason"] == "superseded"
    assert status.json()["state"] == "reconnect_required"


async def test_reread_fail_discard_fail_restore_fail_never_leaves_an_active_row(
    repo, audit, redis, monkeypatch
) -> None:
    """Ported probe (triple fault): the retry finds no handle, and the row is inactive."""
    from neura.github.user_tokens import GitHubUserTokenService

    redis.now = 1000.0
    _pending(redis, minted_at=900.0)
    _flaky_cutoff_reread(redis, monkeypatch)
    real_upsert = repo.upsert
    results: list = []

    async def upsert(**kwargs):
        if not results:
            await redis.mark_disconnect(MARK, api_github_user._DISCONNECT_MARK_TTL_SECONDS)
            results.append(await GitHubUserTokenService(repo).disconnect("user-1"))
        return await real_upsert(**kwargs)

    repo.upsert = upsert  # type: ignore[method-assign]
    flaky = _flaky_delete(repo)

    async def broken_setex(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(api_github_user, "_redis_setex", broken_setex)
    with respx.mock(assert_all_called=False) as mock:
        mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(return_value=httpx.Response(204))
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            flaky["fail"] = False
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            status = client.get("/api/github-user/connection")
    assert first.status_code == 503 and retry.status_code == 400
    assert status.json()["state"] != "active"
    assert repo.rows["user-1"]["status"] == "reconnect_required"


async def test_reread_fail_discard_fail_then_retry_reactivates_its_own_row(
    repo, audit, redis, monkeypatch
) -> None:
    """No disconnect after all: the marked row is this flow's own and comes back."""
    from neura.github.crypto import decrypt_token

    _pending(redis, minted_at=1100.0)
    _flaky_cutoff_reread(redis, monkeypatch)
    flaky = _flaky_delete(repo)
    with respx.mock(assert_all_called=False) as mock:
        token = mock.delete(f"{API}/applications/{CLIENT_ID}/token").mock(
            return_value=httpx.Response(204)
        )
        with _client(repo, audit) as client:
            first = client.post("/api/github-user/connect/complete", json={"token": "h1"})
            assert repo.rows["user-1"]["status"] == "reconnect_required"
            flaky["fail"] = False
            retry = client.post("/api/github-user/connect/complete", json={"token": "h1"})
    assert first.status_code == 503 and retry.status_code == 200
    assert repo.rows["user-1"]["status"] == "active"
    assert decrypt_token(repo.rows["user-1"]["access_token_encrypted"]) == "ghu_x"
    assert token.call_count == 0
