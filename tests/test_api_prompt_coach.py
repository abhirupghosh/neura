"""``POST /api/telemetry/coach/prompt`` and the prompt-coach helpers (project 033)."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency
from neura.server.api_prompt_coach import (
    coach_auth_dependency,
    coach_rate_limit_dependency,
    prompt_coach_router,
)
from neura.telemetry.jev import EVALUATE_URL, JevClient
from neura.telemetry.prompt_coach import (
    COACH_QUESTIONS,
    SPEC_CRITERIA,
    build_nudge,
    missing_criteria,
    prompt_hash,
    skip_reason,
)

URL = "/api/telemetry/coach/prompt"
PROMPT = "Fix the flaky retry test in tests/test_queue.py; run pytest -k retry to verify."
BODY = {
    "tool": "claude",
    "session_external_id": "sess-1",
    "cwd": "/home/u/code/neura",
    "repo": "abhirupghosh/neura",
    "prompt_text": PROMPT,
    "client_ts": "2026-09-25T10:00:00Z",
    "hook_version": "1",
}


def _spec(*probs: float) -> dict:
    return {
        c: {"type": "boolean", "probability": p} for c, p in zip(SPEC_CRITERIA, probs, strict=True)
    }


def _jev_ok(score: float = 0.6, vague: float = 0.2) -> dict:
    return {
        "answers": {
            **_spec(score, score, score, score, score),
            "vague": {"type": "boolean", "probability": vague},
            "task_type": {
                "type": "choice",
                "choice": "bugfix",
                "probabilities": {"bugfix": 0.9, "other": 0.1},
            },
        },
        "usage": {"inputTokens": 40},
        "providerMetadata": {"gateway": {"routing": {"finalProvider": "typesafe-ai"}}},
    }


@dataclass
class _U:
    id: str = "user-1"


class _Repo:
    def __init__(self) -> None:
        self.rows: list[Any] = []

    async def record(self, ev: Any) -> None:
        self.rows.append(ev)


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "COACH_MODE", "log_only")
    monkeypatch.setattr(s, "COACH_BUDGET_MS", 800)
    monkeypatch.setattr(s, "COACH_JEV_TIMEOUT_MS", 600)
    return s


def _client(
    repo: _Repo, *, jev: Any = None, override_auth: bool = True, user: Any = None
) -> TestClient:
    app = FastAPI()
    app.include_router(prompt_coach_router)
    if override_auth:
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[coach_rate_limit_dependency] = lambda: None

        class UserMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = user or _U()
                return await call_next(request)

        app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(telemetry_prompt_coach_repo=repo, coach_jev_client=jev)
    app.state.coach_jev_client = jev
    return TestClient(app)


def _jev(**kw: Any) -> JevClient:
    return JevClient("k", max_attempts=1, **kw)


# --- helpers -------------------------------------------------------------------------------


def test_question_set_shapes():
    q = COACH_QUESTIONS.questions
    assert COACH_QUESTIONS.key == "prompt_coach.v2"
    # jev ``score`` criteria are ordered levels, not a checklist: one boolean per criterion.
    assert not [n for n, v in q.items() if v["type"] == "score"]
    assert all(q[c]["type"] == "boolean" for c in SPEC_CRITERIA) and len(SPEC_CRITERIA) == 5
    assert q["vague"]["type"] == "boolean"
    assert q["task_type"]["type"] == "choice" and isinstance(q["task_type"]["criteria"], dict)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("/commit-phase add tests", "slash_command"),
        ("yes", "short"),
        ("merged", "short"),
        ("ok go ahead", "short"),
        ("please fix the failing login test", None),
    ],
)
def test_skip_reason(text, reason):
    assert skip_reason(text) == reason


def test_prompt_hash_is_sha256_hex():
    h = prompt_hash("abc")
    assert len(h) == 64 and h == prompt_hash("abc") != prompt_hash("abd")


def test_missing_criteria_reads_each_criterion_boolean():
    assert missing_criteria(_spec(0.9, 0.9, 0.9, 0.9, 0.9)) == []
    # Not "the last three in order": exactly the criteria jev said are absent.
    assert missing_criteria(_spec(0.1, 0.9, 0.2, 0.9, 0.9)) == [
        "names_components",
        "says_how_to_verify",
    ]
    assert missing_criteria(_spec(0, 0, 0, 0, 0)) == list(SPEC_CRITERIA)
    assert missing_criteria(None) is None
    assert missing_criteria({"type": "score", "score": 0.4}) is None  # old shape is unusable


def test_build_nudge():
    full = {**_spec(0.9, 0.9, 0.9, 0.9, 0.9), "vague": {"probability": 0.1}}
    assert build_nudge(full) is None
    text = build_nudge({**_spec(0.9, 0.9, 0.1, 0.1, 0.1), "vague": {"probability": 0.9}})
    assert text is not None
    assert "ambiguous" in text and "how to verify it" in text and "what done looks like" not in text
    assert "clarifying question" in text


# --- endpoint --------------------------------------------------------------------------------


def test_auth_required(settings):
    repo = _Repo()
    r = _client(repo, override_auth=False).post(URL, json=BODY)
    assert r.status_code in (401, 403)
    assert repo.rows == []


@respx.mock
def test_log_only_evaluates_logs_and_never_returns_nudge(settings):
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=_jev_ok(0.2, 0.95)))
    repo = _Repo()
    t0 = time.perf_counter()
    r = _client(repo, jev=_jev()).post(URL, json=BODY)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200
    assert r.json() == {"logged": True, "mode": "log_only", "evaluated": True}
    assert elapsed_ms < 800
    sent = json.loads(route.calls[0].request.read())
    assert {q["type"] for q in sent["questions"].values()} == {"boolean", "choice"}
    (ev,) = repo.rows
    assert ev.status == "evaluated" and ev.mode == "log_only"
    assert ev.spec_score == pytest.approx(0.2) and ev.vague_p == 0.95 and ev.task_type == "bugfix"
    assert ev.question_set == "prompt_coach.v2"
    assert ev.prompt_hash == prompt_hash(PROMPT) and ev.prompt_chars == len(PROMPT)
    assert ev.nudge_text is None
    assert PROMPT not in repr(ev.answers)
    assert ev.user_id == "user-1" and ev.session_external_id == "sess-1"


@respx.mock
def test_nudge_mode_returns_additional_context(settings, monkeypatch):
    monkeypatch.setattr(settings, "COACH_MODE", "nudge")
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=_jev_ok(0.2, 0.95)))
    repo = _Repo()
    body = _client(repo, jev=_jev()).post(URL, json=BODY).json()
    assert body["mode"] == "nudge" and "clarifying question" in body["additional_context"]
    assert repo.rows[0].nudge_text == body["additional_context"]


def test_timeout_path_logs_and_answers_within_budget(settings):
    class _Slow:
        async def evaluate(self, *_a, **_k):
            await asyncio.sleep(5)

    repo = _Repo()
    t0 = time.perf_counter()
    r = _client(repo, jev=_Slow()).post(URL, json=BODY)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert r.json() == {"logged": True, "mode": "log_only", "evaluated": False}
    assert elapsed_ms < 800, elapsed_ms
    assert repo.rows[0].status == "timeout" and repo.rows[0].latency_ms < 800


@respx.mock
def test_jev_error_is_logged_not_raised(settings):
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(503))
    repo = _Repo()
    r = _client(repo, jev=_jev()).post(URL, json=BODY)
    assert r.status_code == 200
    assert r.json() == {"logged": True, "mode": "log_only", "evaluated": False}
    assert repo.rows[0].status in ("error", "timeout")


@respx.mock
def test_non_zdr_provider_is_an_error(settings):
    data = _jev_ok()
    data["providerMetadata"]["gateway"]["routing"]["finalProvider"] = "other"
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=data))
    repo = _Repo()
    assert _client(repo, jev=_jev()).post(URL, json=BODY).json()["evaluated"] is False
    assert repo.rows[0].status == "error" and repo.rows[0].spec_score is None


@respx.mock
@pytest.mark.parametrize("text", ["/clear", "yes", "merged", "  ok  "])
def test_trivial_prompt_is_skipped_without_jev(settings, text):
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=_jev_ok()))
    repo = _Repo()
    r = _client(repo, jev=_jev()).post(URL, json={**BODY, "prompt_text": text})
    assert r.json() == {"logged": True, "mode": "log_only", "evaluated": False}
    assert route.call_count == 0
    assert repo.rows[0].status == "skipped" and "skip_reason" in repo.rows[0].answers


def test_jev_not_configured_logs_disabled(settings):
    repo = _Repo()
    r = _client(repo, jev=None)
    r.app.state.coach_jev_client = None
    assert r.post(URL, json=BODY).json()["evaluated"] is False
    assert repo.rows[0].status == "disabled"


def test_log_failure_reports_logged_false(settings):
    class _Broken:
        async def record(self, ev):
            raise RuntimeError("db down")

    r = _client(_Broken(), jev=None)  # type: ignore[arg-type]
    r.app.state.coach_jev_client = None
    assert r.post(URL, json=BODY).json() == {
        "logged": False,
        "mode": "log_only",
        "evaluated": False,
    }


def test_shared_token_without_user_is_rejected(settings):
    app = FastAPI()
    app.include_router(prompt_coach_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[coach_rate_limit_dependency] = lambda: None
    app.state.ctx = SimpleNamespace(telemetry_prompt_coach_repo=_Repo())
    assert TestClient(app).post(URL, json=BODY).status_code == 401


def test_rate_limit_applies(settings, monkeypatch):
    class _Deny:
        def is_allowed(self, _key):
            return False

    monkeypatch.setattr("neura.server.api_prompt_coach.get_rate_limiter", lambda: _Deny())
    app = FastAPI()
    app.include_router(prompt_coach_router)
    app.dependency_overrides[coach_auth_dependency] = lambda: "test"
    app.state.ctx = SimpleNamespace(telemetry_prompt_coach_repo=_Repo())
    assert TestClient(app).post(URL, json=BODY).status_code == 429


def test_coach_uses_its_own_rate_limit_bucket(settings, monkeypatch):
    seen: list[str] = []

    class _Record:
        def is_allowed(self, key):
            seen.append(key)
            return True

    monkeypatch.setattr("neura.server.api_prompt_coach.get_rate_limiter", lambda: _Record())
    app = FastAPI()
    app.include_router(prompt_coach_router)
    app.dependency_overrides[coach_auth_dependency] = lambda: "test"
    app.state.ctx = SimpleNamespace(telemetry_prompt_coach_repo=_Repo())
    TestClient(app).post(URL, json=BODY)
    assert seen and all(k.startswith("coach:") for k in seen)


@respx.mock
def test_jev_error_log_never_contains_prompt_text(settings):
    import json

    from structlog.testing import capture_logs

    def echo(request: httpx.Request) -> httpx.Response:
        state = json.loads(request.content)["state"]
        return httpx.Response(400, json={"error": {"message": state}})

    respx.post(EVALUATE_URL).mock(side_effect=echo)
    repo = _Repo()
    with capture_logs() as logs:
        r = _client(repo, jev=_jev()).post(URL, json=BODY)
    assert r.json()["evaluated"] is False and repo.rows[0].status == "error"
    failed = [e for e in logs if e["event"] == "prompt_coach.jev_failed"]
    assert failed and "flaky retry test" not in str(logs)
    assert "status=400" in failed[0]["error"]


# --- budget starts at request start ------------------------------------------------------------


def _slow_auth_client(monkeypatch, repo: _Repo, *, auth_s: float, jev: Any) -> TestClient:
    """Real dependency chain with an auth step that takes ``auth_s`` seconds."""

    async def slow_auth(request, credentials):
        await asyncio.sleep(auth_s)
        request.state.user = _U()
        return "user-1"

    monkeypatch.setattr("neura.server.api_prompt_coach.api_auth_dependency", slow_auth)
    app = FastAPI()
    app.include_router(prompt_coach_router)
    app.state.ctx = SimpleNamespace(telemetry_prompt_coach_repo=repo, coach_jev_client=jev)
    return TestClient(app, headers={"Authorization": "Bearer t"})


@respx.mock
def test_budget_includes_auth_time(settings, monkeypatch):
    """Slow auth leaves less for jev: the whole request stays inside COACH_BUDGET_MS."""

    async def slow_jev(request):
        await asyncio.sleep(0.5)
        return httpx.Response(200, json=_jev_ok())

    respx.post(EVALUATE_URL).mock(side_effect=slow_jev)
    repo = _Repo()
    client = _slow_auth_client(monkeypatch, repo, auth_s=0.4, jev=_jev())
    t0 = time.perf_counter()
    r = client.post(URL, json=BODY)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200 and r.json()["evaluated"] is False
    assert repo.rows[0].status == "timeout"
    assert repo.rows[0].latency_ms >= 400  # measured from request start, auth included
    assert elapsed_ms < 800 + 150


def test_auth_over_budget_answers_fast_without_evaluating(settings, monkeypatch):
    repo = _Repo()
    client = _slow_auth_client(monkeypatch, repo, auth_s=5.0, jev=_jev())
    t0 = time.perf_counter()
    r = client.post(URL, json=BODY)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200
    assert r.json() == {"logged": False, "mode": "log_only", "evaluated": False}
    assert elapsed_ms < 800 + 150 and repo.rows == []
