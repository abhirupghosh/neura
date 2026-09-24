"""Route tests for ``POST /api/telemetry/git-context`` (git-context contract v1).

Same harness shape as ``tests/test_api_telemetry.py``: auth + rate limit
dependencies overridden, ``request.state.user`` stamped by a middleware,
the repository an in-memory fake hung off ``app.state.ctx``. The SQL is
covered by ``tests/test_telemetry_git_context_repo.py``.
"""

from __future__ import annotations

import asyncio
import gzip
import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.repositories.telemetry_git_context_repo import (
    GitContextUpsert,
    GitContextUpsertResult,
    ReattributionResult,
)
from neura.server import api_telemetry
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import (
    MAX_CONCURRENT_GIT_CONTEXT_SWEEPS,
    MAX_GIT_CONTEXT_BODY_BYTES,
    MAX_GIT_CONTEXT_ENTRIES,
    _reattribute_git_contexts,
    telemetry_read_router,
    telemetry_router,
)
from neura.server.middleware import GzipRequestMiddleware, RequestBodyLimitMiddleware

URL = "/api/telemetry/git-context"
ROOT = "/home/dev/code/neura-frontend"


@dataclass
class _U:
    id: str = "user-1"
    role: str = "viewer"
    is_active: bool = True


@dataclass
class _FakeRepo:
    """In-memory stand-in with the repository's idempotency rule."""

    rows: dict[tuple[str, str, str], GitContextUpsert] = field(default_factory=dict)
    calls: list[tuple[str, str, list[GitContextUpsert]]] = field(default_factory=list)
    swept: list[tuple[str, str, list[str]]] = field(default_factory=list)

    async def upsert_many(
        self, *, user_id: str, hostname: str, entries: list[GitContextUpsert]
    ) -> GitContextUpsertResult:
        self.calls.append((user_id, hostname, list(entries)))
        result = GitContextUpsertResult()
        for entry in entries:
            key = (user_id, hostname, entry.root_path)
            prev = self.rows.get(key)
            triple = (entry.commit, entry.branch, entry.remote_url)
            if prev is not None and (prev.commit, prev.branch, prev.remote_url) == triple:
                result.unchanged += 1
                continue
            self.rows[key] = entry
            result.accepted += 1
            if entry.repo_name and (prev is None or prev.repo_name != entry.repo_name):
                result.reattribute_roots.append(entry.root_path)
        return result

    async def reattribute(
        self, *, user_id: str, hostname: str, root_paths: list[str]
    ) -> ReattributionResult:
        self.swept.append((user_id, hostname, list(root_paths)))
        return ReattributionResult(candidates=1, written=1)


_UNSET: Any = object()


def _client(
    repo: Any = _UNSET,
    *,
    user: _U | None | Any = _UNSET,
    middlewares: tuple = (),
) -> TestClient:
    if user is _UNSET:
        user = _U()
    app = FastAPI()
    app.include_router(telemetry_router)
    app.include_router(telemetry_read_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.dependency_overrides[read_rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if user is not None:
                request.state.user = user
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    for middleware, kwargs in middlewares:
        app.add_middleware(middleware, **kwargs)
    app.state.ctx = SimpleNamespace(
        telemetry_git_context_repo=_FakeRepo() if repo is _UNSET else repo,
    )
    return TestClient(app)


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "root_path": ROOT,
        "observed_path": f"{ROOT}/app/page.tsx",
        "kind": "touched_path",
        "remote_url": "https://github.com/abhirupghosh/neura-frontend.git",
        "branch": "main",
        "commit": "0123abcd",
        "is_worktree": False,
        "main_repo_path": "",
        "captured_at": "2026-09-24T12:00:00Z",
        "resolver_version": 2,
    }
    entry.update(overrides)
    return entry


def _body(*entries: dict[str, Any], hostname: str = "devbox-1") -> dict[str, Any]:
    return {"device_id": "", "hostname": hostname, "entries": list(entries) or [_entry()]}


class TestAuth:
    def test_missing_user_is_401(self) -> None:
        repo = _FakeRepo()
        r = _client(repo, user=None).post(URL, json=_body())
        assert r.status_code == 401
        assert repo.calls == []

    def test_auth_dependency_is_enforced(self) -> None:
        """Without the test override the real bearer check runs, as for /events."""
        app = FastAPI()
        app.include_router(telemetry_router)
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        repo = _FakeRepo()
        app.state.ctx = SimpleNamespace(telemetry_git_context_repo=repo)
        r = TestClient(app).post(URL, json=_body())
        assert r.status_code in (401, 403)
        assert repo.calls == []

    def test_unwired_repo_is_503(self) -> None:
        r = _client(None).post(URL, json=_body())
        assert r.status_code == 503


class TestLimits:
    def test_more_than_500_entries_is_413_too_many_entries(self) -> None:
        repo = _FakeRepo()
        entries = [_entry(root_path=f"/r/{i}") for i in range(MAX_GIT_CONTEXT_ENTRIES + 1)]
        r = _client(repo).post(URL, json=_body(*entries))
        assert r.status_code == 413
        assert r.json() == {"error": "too_many_entries"}
        assert repo.calls == []

    def test_exactly_500_entries_is_accepted(self) -> None:
        repo = _FakeRepo()
        entries = [_entry(root_path=f"/r/{i}") for i in range(MAX_GIT_CONTEXT_ENTRIES)]
        r = _client(repo).post(URL, json=_body(*entries))
        assert r.status_code == 200, r.text
        assert r.json()["accepted"] == MAX_GIT_CONTEXT_ENTRIES

    def test_body_over_1_mib_is_413(self) -> None:
        repo = _FakeRepo()
        big = _entry(observed_path="/" + "x" * 4000)
        entries = [big] * 300  # ~1.3 MB of JSON, under the entry cap
        payload = json.dumps(_body(*entries)).encode()
        assert len(payload) > MAX_GIT_CONTEXT_BODY_BYTES
        r = _client(repo).post(URL, content=payload, headers={"Content-Type": "application/json"})
        assert r.status_code == 413
        assert repo.calls == []

    def test_gzip_body_inflates_like_events(self) -> None:
        repo = _FakeRepo()
        client = _client(
            repo,
            middlewares=(
                (GzipRequestMiddleware, {}),
                (RequestBodyLimitMiddleware, {"max_bytes": 1024 * 1024}),
            ),
        )
        r = client.post(
            URL,
            content=gzip.compress(json.dumps(_body()).encode()),
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"accepted": 1, "unchanged": 0, "rejected": 0}

    def test_wire_limit_applies_to_git_context_path(self) -> None:
        repo = _FakeRepo()
        client = _client(repo, middlewares=((RequestBodyLimitMiddleware, {"max_bytes": 64}),))
        r = client.post(URL, json=_body())
        assert r.status_code == 413
        assert repo.calls == []

    @pytest.mark.parametrize(
        "body",
        [
            {"hostname": "h", "entries": []},
            {"hostname": "h"},
            {"hostname": "", "entries": [_entry()]},
            {"entries": [_entry()]},
            [1, 2],
        ],
    )
    def test_malformed_envelope_is_422(self, body: Any) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(URL, json=body)
        assert r.status_code == 422
        assert repo.calls == []

    def test_invalid_json_is_422(self) -> None:
        r = _client().post(URL, content=b"{nope", headers={"Content-Type": "application/json"})
        assert r.status_code == 422


class TestEntries:
    def test_userinfo_is_stripped_and_remote_reparsed(self) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(
            URL,
            json=_body(
                _entry(remote_url="https://ghp_TOKEN@github.com/abhirupghosh/neura-frontend.git")
            ),
        )
        assert r.status_code == 200
        (_user, _host, [stored]) = repo.calls[0]
        assert stored.remote_url == "https://github.com/abhirupghosh/neura-frontend.git"
        assert "TOKEN" not in json.dumps(stored.__dict__, default=str)
        assert (stored.repo_owner, stored.repo_name) == ("abhirupghosh", "neura-frontend")

    def test_non_github_remote_is_accepted_without_identity(self) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(
            URL, json=_body(_entry(remote_url="https://oauth2:tok@gitlab.com/o/r.git"))
        )
        assert r.status_code == 200
        assert r.json()["accepted"] == 1
        stored = repo.calls[0][2][0]
        assert stored.remote_url == "https://gitlab.com/o/r.git"
        assert (stored.repo_owner, stored.repo_name) == (None, None)
        assert repo.swept == []

    def test_path_remote_does_not_mint_an_identity(self) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(URL, json=_body(_entry(remote_url="/home/dev/code/app")))
        assert r.status_code == 200
        stored = repo.calls[0][2][0]
        assert (stored.repo_owner, stored.repo_name) == (None, None)

    def test_identity_comes_from_the_user_token_not_the_body(self) -> None:
        repo = _FakeRepo()
        body = _body()
        body["user_id"] = "someone-else"
        _client(repo, user=_U(id="user-42")).post(URL, json=body)
        assert repo.calls[0][0] == "user-42"

    def test_bad_entries_are_rejected_individually(self) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(
            URL,
            json=_body(
                _entry(),
                _entry(root_path="relative/path"),
                _entry(root_path="/"),
                _entry(root_path="/home/dev/code/b", kind="bogus"),
                _entry(root_path="/home/dev/code/c", captured_at="not-a-date"),
                "not-an-object",
            ),
        )
        assert r.status_code == 200
        assert r.json() == {"accepted": 1, "unchanged": 0, "rejected": 5}

    def test_normalisation(self) -> None:
        repo = _FakeRepo()
        _client(repo).post(
            URL,
            json=_body(
                _entry(
                    root_path=f"file://{ROOT}/",
                    branch="",
                    commit="",
                    is_worktree=True,
                    main_repo_path="/home/dev/code/main-checkout/",
                    captured_at="2026-09-24T12:00:00",
                )
            ),
        )
        stored = repo.calls[0][2][0]
        assert stored.root_path == ROOT
        assert (stored.branch, stored.commit) == (None, None)
        assert stored.main_repo_path == "/home/dev/code/main-checkout"
        assert stored.captured_at is not None and stored.captured_at.tzinfo is not None

    def test_main_repo_path_ignored_when_not_a_worktree(self) -> None:
        repo = _FakeRepo()
        _client(repo).post(URL, json=_body(_entry(main_repo_path="/x")))
        assert repo.calls[0][2][0].main_repo_path is None


class TestIdempotency:
    def test_resend_counts_unchanged_and_new_commit_counts_accepted(self) -> None:
        repo = _FakeRepo()
        client = _client(repo)
        first = client.post(URL, json=_body())
        assert first.json() == {"accepted": 1, "unchanged": 0, "rejected": 0}
        again = client.post(URL, json=_body())
        assert again.json() == {"accepted": 0, "unchanged": 1, "rejected": 0}
        moved = client.post(URL, json=_body(_entry(commit="fedcba98")))
        assert moved.json() == {"accepted": 1, "unchanged": 0, "rejected": 0}

    def test_new_identity_schedules_a_background_sweep(self) -> None:
        repo = _FakeRepo()
        client = _client(repo)
        client.post(URL, json=_body())
        # TestClient runs background tasks before returning.
        assert repo.swept == [("user-1", "devbox-1", [ROOT])]
        client.post(URL, json=_body())
        assert len(repo.swept) == 1

    def test_sweep_failure_does_not_fail_the_request(self) -> None:
        class _Boom(_FakeRepo):
            async def reattribute(self, **_: Any) -> ReattributionResult:
                raise RuntimeError("db down")

        r = _client(_Boom()).post(URL, json=_body())
        assert r.status_code == 200
        assert r.json()["accepted"] == 1


class TestDatabaseUnstorableValues:
    """Review finding: one unstorable value failed the whole multi-row upsert."""

    @pytest.mark.parametrize(
        "field_name",
        ["root_path", "observed_path", "remote_url", "branch", "commit", "main_repo_path"],
    )
    def test_nul_in_any_text_field_rejects_only_that_entry(self, field_name: str) -> None:
        repo = _FakeRepo()
        bad = _entry(root_path="/home/dev/code/b", is_worktree=True)
        bad[field_name] = (bad.get(field_name) or "/home/dev/code/b") + "\x00x"
        r = _client(repo).post(URL, json=_body(_entry(), bad))
        assert r.status_code == 200
        assert r.json() == {"accepted": 1, "unchanged": 0, "rejected": 1}
        assert [e.root_path for e in repo.calls[0][2]] == [ROOT]

    @pytest.mark.parametrize("version", [2_147_483_648, -1, 10**30])
    def test_resolver_version_outside_int4_rejects_only_that_entry(self, version: int) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(
            URL,
            json=_body(_entry(), _entry(root_path="/home/dev/code/b", resolver_version=version)),
        )
        assert r.status_code == 200
        assert r.json() == {"accepted": 1, "unchanged": 0, "rejected": 1}

    def test_int4_max_is_accepted(self) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(URL, json=_body(_entry(resolver_version=2_147_483_647)))
        assert r.json()["accepted"] == 1

    def test_nul_in_hostname_is_422(self) -> None:
        repo = _FakeRepo()
        r = _client(repo).post(URL, json=_body(hostname="box\x00"))
        assert r.status_code == 422
        assert repo.calls == []

    def test_roots_refused_by_the_host_cap_count_as_rejected(self) -> None:
        class _Capped(_FakeRepo):
            async def upsert_many(self, **kw: Any) -> GitContextUpsertResult:
                result = await super().upsert_many(**kw)
                result.rejected = 2
                return result

        r = _client(_Capped()).post(URL, json=_body())
        assert r.json() == {"accepted": 1, "unchanged": 0, "rejected": 2}


class TestSweepScheduling:
    """Review finding: sweeps were neither coalesced nor bounded."""

    @pytest.fixture(autouse=True)
    def _reset(self) -> Any:
        api_telemetry._git_context_sweep_pending.clear()
        api_telemetry._git_context_sweep_running.clear()
        yield
        api_telemetry._git_context_sweep_pending.clear()
        api_telemetry._git_context_sweep_running.clear()

    def test_one_sweep_in_flight_per_host_drains_queued_roots(self) -> None:
        class _Slow:
            def __init__(self) -> None:
                self.calls: list[list[str]] = []
                self.release = asyncio.Event()

            async def reattribute(self, *, user_id: str, hostname: str, root_paths: list[str]):
                self.calls.append(root_paths)
                await self.release.wait()
                return ReattributionResult()

        async def scenario() -> list[list[str]]:
            repo = _Slow()
            first = asyncio.create_task(
                _reattribute_git_contexts(repo, user_id="u", hostname="h", root_paths=["/a"])
            )
            await asyncio.sleep(0)
            # Two more uploads while the first sweep runs: no new sweeps.
            await _reattribute_git_contexts(repo, user_id="u", hostname="h", root_paths=["/b"])
            await _reattribute_git_contexts(repo, user_id="u", hostname="h", root_paths=["/c"])
            assert repo.calls == [["/a"]]
            repo.release.set()
            await first
            return repo.calls

        calls = asyncio.run(scenario())
        # The running sweep picked the queued roots up in one more pass.
        assert calls == [["/a"], ["/b", "/c"]]
        assert api_telemetry._git_context_sweep_running == set()

    def test_sweeps_are_capped_process_wide(self) -> None:
        async def scenario() -> int:
            active = peak = 0
            gate = asyncio.Event()

            class _Repo:
                async def reattribute(self, **_: Any) -> ReattributionResult:
                    nonlocal active, peak
                    active += 1
                    peak = max(peak, active)
                    await gate.wait()
                    active -= 1
                    return ReattributionResult()

            repo = _Repo()
            tasks = [
                asyncio.create_task(
                    _reattribute_git_contexts(
                        repo, user_id="u", hostname=f"h{i}", root_paths=["/a"]
                    )
                )
                for i in range(MAX_CONCURRENT_GIT_CONTEXT_SWEEPS + 3)
            ]
            for _ in range(5):
                await asyncio.sleep(0)
            gate.set()
            await asyncio.gather(*tasks)
            return peak

        assert asyncio.run(scenario()) == MAX_CONCURRENT_GIT_CONTEXT_SWEEPS
