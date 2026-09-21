"""Tests for the bearer-authed ``/api/telemetry/*`` routes (NEURA-644).

Mirrors the AsyncMock-backed FastAPI ``TestClient`` pattern used in
``tests/test_automations_routes.py``: override the auth + rate-limit
dependencies, stamp ``request.state.user`` via middleware, hang
mocked repos off ``app.state.ctx``. The repo SQL itself is covered by
``tests/test_telemetry_repo.py``.

Coverage:

* :class:`TestAuth` — unauthenticated paths return 401.
* :class:`TestRegisterDevice` — round-trips DeviceResponse.
* :class:`TestUploadEvents` — UPSERTs one session per
  ``(tool, external_session_id)`` in the batch, stamps internal session
  ids onto events, returns ``{accepted, deduped, sessions}``.
* :class:`TestListSessions` — cursor round-trip, tool filter, has-more
  detection.
* :class:`TestListSessionEvents` — 404 on unowned, after_seq pagination,
  next_after_seq populated when there's more.
* :class:`TestSearchSessionEvents` — in-session payload search: 404 on
  unowned (repo never queried), short-query short-circuit, hit mapping,
  keyset pagination, ``scan="timed_out"`` passthrough.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.repositories.telemetry_repo import (
    BatchResult,
    MessageSearchResult,
    SessionSearchResult,
)
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import (
    MAX_SUMMARY_LINEAGE_CHARS,
    reset_branch_cache,
    telemetry_read_router,
    telemetry_router,
)
from neura.server.middleware import GzipRequestMiddleware
from neura.telemetry.branching import BranchClassification


@dataclass
class _U:
    id: str = "user-1"
    role: str = "viewer"
    is_active: bool = True


# Sentinel so callers can pass ``user=None`` to mean "no middleware stamp"
# while the default ``user=_UNSET`` still resolves to a fresh ``_U()``.
_UNSET: Any = object()


def _client(
    *,
    devices: object | None = None,
    sessions: object | None = None,
    events: object | None = None,
    agg: object | None = None,
    database_views: object | None = None,
    user: _U | None | Any = _UNSET,
    auth: bool = True,
) -> TestClient:
    if user is _UNSET:
        user = _U()
    app = FastAPI()
    app.include_router(telemetry_router)
    app.include_router(telemetry_read_router)
    if auth:
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        app.dependency_overrides[read_rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if user is not None:
                request.state.user = user
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        telemetry_device_repo=devices,
        telemetry_session_repo=sessions,
        telemetry_event_repo=events,
        telemetry_agg_repo=agg,
        database_view_repo=database_views,
    )
    return TestClient(app)


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _stub_registry(monkeypatch: pytest.MonkeyPatch):
    """Stub the canonical-repo registry enumerator to an empty list.

    The ``/repos`` + ``/sessions`` read endpoints enrich rows from the
    GitHub App's accessible-repo registry. Left unstubbed, that would
    attempt real GitHub IO (or hit the enumerator's process-wide
    in-proc cache and leak across tests). Default to ``[]`` — i.e. "no
    App configured" → every row unmatched — and let the enrichment
    tests override via :func:`_set_registry`.
    """
    from neura.telemetry import repo_matcher

    async def _empty(**_kwargs: object) -> list:
        return []

    monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _empty)


def _set_registry(monkeypatch: pytest.MonkeyPatch, repos: list) -> None:
    """Override the stubbed registry enumerator with concrete repos."""
    from neura.telemetry import repo_matcher

    async def _fake(**_kwargs: object) -> list:
        return list(repos)

    monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _fake)


def _app_repo(full_name: str):
    from neura.github.repos_enumerator import AppAccessibleRepo

    return AppAccessibleRepo(
        repo_full_name=full_name,
        html_url=f"https://github.com/{full_name}",
        description=None,
        installation_id=1,
    )


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class TestAuth:
    def test_missing_user_state_returns_401(self) -> None:
        """Shared-token requests without a proxy-signed user header → 401."""
        client = _client(
            devices=AsyncMock(),
            sessions=AsyncMock(),
            events=AsyncMock(),
            user=None,  # no middleware stamp
        )
        r = client.post(
            "/api/telemetry/devices/register",
            json={"hostname": "my-mbp.local"},
        )
        assert r.status_code == 401
        assert "per-user identity" in r.json()["detail"].lower()


# ---------------------------------------------------------------------------
# /devices/register
# ---------------------------------------------------------------------------


class TestRegisterDevice:
    def test_round_trips_response(self) -> None:
        now = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        devices = AsyncMock()
        devices.register.return_value = {
            "id": "dev-uuid-1",
            "user_id": "user-1",
            "hostname": "my-mbp.local",
            "os": "darwin",
            "daemon_version": "0.1.0",
            "first_seen_at": now,
            "last_seen_at": now,
        }
        client = _client(devices=devices)
        r = client.post(
            "/api/telemetry/devices/register",
            json={"hostname": "my-mbp.local", "os": "darwin", "daemon_version": "0.1.0"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["device_id"] == "dev-uuid-1"
        assert body["hostname"] == "my-mbp.local"
        assert body["os"] == "darwin"
        devices.register.assert_awaited_once_with(
            user_id="user-1",
            hostname="my-mbp.local",
            os="darwin",
            daemon_version="0.1.0",
        )

    def test_503_when_devices_repo_missing(self) -> None:
        client = _client(devices=None)
        r = client.post(
            "/api/telemetry/devices/register",
            json={"hostname": "my-mbp.local"},
        )
        assert r.status_code == 503


# ---------------------------------------------------------------------------
# /events (batch upload)
# ---------------------------------------------------------------------------


def _ev(
    ext_id: str,
    key: str,
    *,
    tool: str = "claude",
    type: str = "user_message",  # noqa: A002
    offset_min: int = 0,
    payload: dict | None = None,
) -> dict:
    occurred = datetime(2026, 5, 29, 10, 0, tzinfo=UTC) + timedelta(minutes=offset_min)
    return {
        "external_session_id": ext_id,
        "tool": tool,
        "type": type,
        "occurred_at": occurred.isoformat(),
        "idempotency_key": key + "-" + "0" * (32 - len(key) - 1),
        "payload": payload or {},
    }


class TestGzipUpload:
    def test_gzipped_event_batch_inflates(self) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        app = FastAPI()
        app.add_middleware(GzipRequestMiddleware)
        app.include_router(telemetry_router)
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        app.state.ctx = SimpleNamespace(
            telemetry_session_repo=sessions,
            telemetry_event_repo=events,
        )

        # User stamp
        class UserMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = _U()
                return await call_next(request)

        app.add_middleware(UserMiddleware)
        client = TestClient(app)
        body = {"events": [_ev("sess-A", "kGZ0", tool="codex")]}
        raw = gzip.compress(json.dumps(body).encode())
        r = client.post(
            "/api/telemetry/events",
            content=raw,
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["accepted"] == 1


class TestUploadEvents:
    def test_groups_by_external_session_and_returns_mapping(self) -> None:
        sessions = AsyncMock()
        events = AsyncMock()

        # The route calls .upsert once per distinct (tool, external_session_id).
        # Stub it to return predictable internal IDs.
        session_returns = {
            "sess-A": {
                "id": "internal-A",
                "user_id": "user-1",
                "tool": "claude",
                "external_session_id": "sess-A",
            },
            "sess-B": {
                "id": "internal-B",
                "user_id": "user-1",
                "tool": "claude",
                "external_session_id": "sess-B",
            },
        }
        sessions.upsert.side_effect = lambda **kw: session_returns[kw["external_session_id"]]
        events.insert_batch.return_value = BatchResult(accepted=3, deduped=1)

        client = _client(sessions=sessions, events=events)
        body_events = [
            _ev("sess-A", "kA0"),
            _ev("sess-A", "kA1", offset_min=1),
            _ev("sess-B", "kB0"),
            _ev("sess-A", "kA0"),  # dupe of first
        ]
        r = client.post("/api/telemetry/events", json={"events": body_events})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body == {
            "accepted": 3,
            "deduped": 1,
            "sessions": {"sess-A": "internal-A", "sess-B": "internal-B"},
            "session_keys": {
                "claude:sess-A": "internal-A",
                "claude:sess-B": "internal-B",
            },
        }
        # Two distinct sessions in batch → two upsert calls.
        assert sessions.upsert.await_count == 2
        # Single events.insert_batch with all 4 EventInput rows.
        events.insert_batch.assert_awaited_once()
        batch_arg = events.insert_batch.await_args.args[0]
        assert len(batch_arg) == 4
        # Each EventInput stamped with the *internal* session id (not the external).
        internal_ids = {ev.session_id for ev in batch_arg}
        assert internal_ids == {"internal-A", "internal-B"}

    def test_session_keys_preserve_same_external_id_across_tools(self) -> None:
        sessions = AsyncMock()
        events = AsyncMock()

        session_returns = {
            ("claude", "shared-ext"): {
                "id": "internal-claude",
                "user_id": "user-1",
                "tool": "claude",
                "external_session_id": "shared-ext",
            },
            ("codex", "shared-ext"): {
                "id": "internal-codex",
                "user_id": "user-1",
                "tool": "codex",
                "external_session_id": "shared-ext",
            },
        }
        sessions.upsert.side_effect = lambda **kw: session_returns[
            (kw["tool"], kw["external_session_id"])
        ]
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)

        client = _client(sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    _ev("shared-ext", "kC0", tool="claude"),
                    _ev("shared-ext", "kX0", tool="codex"),
                ]
            },
        )

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["session_keys"] == {
            "claude:shared-ext": "internal-claude",
            "codex:shared-ext": "internal-codex",
        }
        # Backward-compatible legacy map cannot represent both rows; it
        # remains present for older daemons, while new clients should use
        # the tool-qualified map.
        assert body["sessions"] == {"shared-ext": "internal-codex"}
        batch_arg = events.insert_batch.await_args.args[0]
        assert {ev.session_id for ev in batch_arg} == {
            "internal-claude",
            "internal-codex",
        }

    def test_accepts_newer_codex_event_classes(self) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)

        client = _client(sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={"events": [_ev("sess-A", "kT0", tool="codex", type="turn_context")]},
        )

        assert r.status_code == 200, r.text
        batch_arg = events.insert_batch.await_args.args[0]
        assert batch_arg[0].type == "turn_context"

    def test_materializes_database_view_project_links_for_touched_sessions(self) -> None:
        sessions = AsyncMock()
        session_returns = {
            "sess-A": {
                "id": "internal-A",
                "user_id": "user-1",
                "tool": "claude",
                "external_session_id": "sess-A",
            },
            "sess-B": {
                "id": "internal-B",
                "user_id": "user-1",
                "tool": "claude",
                "external_session_id": "sess-B",
            },
        }
        sessions.upsert.side_effect = lambda **kw: session_returns[kw["external_session_id"]]
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)
        database_views = AsyncMock()

        client = _client(sessions=sessions, events=events, database_views=database_views)
        response = client.post(
            "/api/telemetry/events",
            json={"events": [_ev("sess-A", "kM0"), _ev("sess-B", "kM1")]},
        )

        assert response.status_code == 200, response.text
        database_views.materialize_telemetry_session_project_links.assert_awaited_once_with(
            session_ids=["internal-A", "internal-B"]
        )

    def test_database_view_project_link_materialization_failure_does_not_reject_batch(
        self,
    ) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "claude",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        database_views = AsyncMock()
        database_views.materialize_telemetry_session_project_links.side_effect = RuntimeError(
            "linker unavailable"
        )

        client = _client(sessions=sessions, events=events, database_views=database_views)
        response = client.post(
            "/api/telemetry/events",
            json={"events": [_ev("sess-A", "kM2")]},
        )

        assert response.status_code == 200, response.text
        assert response.json()["sessions"] == {"sess-A": "internal-A"}

    def test_unknown_event_class_normalizes_without_dropping_batch(self) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)

        client = _client(sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    _ev("sess-A", "kT0", tool="codex", type="turn_context"),
                    _ev(
                        "sess-A",
                        "kU0",
                        tool="codex",
                        type="future_agent_frame",
                        offset_min=1,
                        payload={"message": "new frame shape"},
                    ),
                ]
            },
        )

        assert r.status_code == 200, r.text
        batch_arg = events.insert_batch.await_args.args[0]
        assert [ev.type for ev in batch_arg] == ["turn_context", "event_msg"]
        assert batch_arg[1].payload == {
            "message": "new frame shape",
            "type": "future_agent_frame",
            "_neura_original_type": "future_agent_frame",
        }

    @pytest.mark.parametrize(
        ("external_session_id", "payload", "omit_external_id"),
        [
            (None, {"sessionId": "payload-session"}, True),
            ("   ", {"session_id": "payload-session"}, False),
            ("unknown", {"payload": {"sessionId": "payload-session"}}, False),
            ("__unknown__", {"payload": {"session_id": "payload-session"}}, False),
            ("no-session", {"session_meta": {"sessionId": "payload-session"}}, False),
        ],
    )
    def test_recovers_external_session_id_from_supported_payload_shapes(
        self,
        external_session_id: str | None,
        payload: dict[str, object],
        omit_external_id: bool,
    ) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-payload",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "payload-session",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)

        event = _ev(
            "ignored",
            "kR0",
            tool="codex",
            type="turn_context",
            payload=payload,
        )
        if omit_external_id:
            event.pop("external_session_id")
        else:
            event["external_session_id"] = external_session_id

        client = _client(sessions=sessions, events=events)
        r = client.post("/api/telemetry/events", json={"events": [event]})

        assert r.status_code == 200, r.text
        assert r.json()["sessions"] == {"payload-session": "internal-payload"}
        sessions.upsert.assert_awaited_once()
        assert sessions.upsert.await_args.kwargs["external_session_id"] == "payload-session"
        batch_arg = events.insert_batch.await_args.args[0]
        assert batch_arg[0].session_id == "internal-payload"

    def test_codex_payload_id_wins_over_family_session_id(self) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-child",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "child-uuid",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    _ev(
                        "",
                        "kID0",
                        tool="codex",
                        type="session_meta",
                        payload={
                            "type": "session_meta",
                            "payload": {
                                "id": "child-uuid",
                                "session_id": "parent-family",
                                "thread_source": "subagent",
                                "parent_thread_id": "parent-family",
                            },
                        },
                    )
                ]
            },
        )
        assert r.status_code == 200, r.text
        assert sessions.upsert.await_args.kwargs["external_session_id"] == "child-uuid"
        ident = sessions.upsert.await_args.kwargs["identity"]
        assert ident["parent_external_id"] == "parent-family"
        assert ident["kind"] == "spawned_subagent"
        sessions.upsert_edge.assert_awaited()

    def test_valid_external_session_id_wins_over_payload_fallback_in_mixed_batch(self) -> None:
        sessions = AsyncMock()
        session_returns = {
            ("codex", "submitted-session"): {
                "id": "internal-submitted",
                "user_id": "user-1",
                "tool": "codex",
                "external_session_id": "submitted-session",
            },
            ("codex", "payload-session"): {
                "id": "internal-payload",
                "user_id": "user-1",
                "tool": "codex",
                "external_session_id": "payload-session",
            },
        }
        sessions.upsert.side_effect = lambda **kw: session_returns[
            (kw["tool"], kw["external_session_id"])
        ]
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)

        client = _client(sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={
                "events": [
                    _ev(
                        " submitted-session ",
                        "kR1",
                        tool="codex",
                        type="session_meta",
                        payload={
                            "sessionId": "payload-session",
                            "payload": {"session_id": "nested-session"},
                            "session_meta": {"sessionId": "meta-session"},
                        },
                    ),
                    _ev(
                        "unknown",
                        "kR2",
                        tool="codex",
                        type="session_meta",
                        payload={"sessionId": "payload-session"},
                    ),
                ]
            },
        )

        assert r.status_code == 200, r.text
        assert r.json()["sessions"] == {
            "submitted-session": "internal-submitted",
            "payload-session": "internal-payload",
        }
        assert {call.kwargs["external_session_id"] for call in sessions.upsert.await_args_list} == {
            "submitted-session",
            "payload-session",
        }
        batch_arg = events.insert_batch.await_args.args[0]
        assert [ev.session_id for ev in batch_arg] == [
            "internal-submitted",
            "internal-payload",
        ]

    def test_rejects_unresolved_external_session_id_without_writes(self) -> None:
        sessions = AsyncMock()
        events = AsyncMock()

        client = _client(sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={"events": [_ev("", "kR2", tool="codex", payload={"message": "no id"})]},
        )

        assert r.status_code == 422
        sessions.upsert.assert_not_called()
        events.insert_batch.assert_not_called()

    def test_ignores_device_id_owned_by_other_user(self) -> None:
        devices = AsyncMock()
        devices.get.return_value = {"id": "dev-x", "user_id": "user-2"}
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "claude",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)

        client = _client(devices=devices, sessions=sessions, events=events)
        r = client.post(
            "/api/telemetry/events",
            json={"device_id": "dev-x", "events": [_ev("sess-A", "k0")]},
        )
        assert r.status_code == 200
        # The session upsert should have been called with device_id=None
        # (the supplied device belongs to another user, so the route
        # quietly drops it rather than 403-ing the batch).
        call_kwargs = sessions.upsert.await_args.kwargs
        assert call_kwargs["device_id"] is None

    def test_rejects_too_few_events(self) -> None:
        client = _client(sessions=AsyncMock(), events=AsyncMock())
        r = client.post("/api/telemetry/events", json={"events": []})
        assert r.status_code == 422  # Pydantic min_length=1


# ---------------------------------------------------------------------------
# GET /sessions
# ---------------------------------------------------------------------------


def _session_row(
    *,
    id: str,  # noqa: A002
    last_event_at: datetime | None,
    tool: str = "claude",
    ext_id: str = "ext",
) -> dict:
    return {
        "id": id,
        "user_id": "user-1",
        "device_id": None,
        "tool": tool,
        "external_session_id": ext_id,
        "started_at": last_event_at,
        "last_event_at": last_event_at,
        "cwd": None,
        "repo_owner": None,
        "repo_name": None,
        "branch": None,
        "base_commit": None,
        "created_at": last_event_at or datetime(2026, 5, 29, tzinfo=UTC),
    }


class TestListSessions:
    def test_returns_sessions_and_no_cursor_when_under_limit(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_for_user.return_value = [
            _session_row(id="s1", last_event_at=t0),
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?limit=10")
        assert r.status_code == 200
        body = r.json()
        assert len(body["sessions"]) == 1
        assert body["next_cursor"] is None
        assert "metrics" not in body
        assert r.headers["x-neura-row-count"] == "1"
        assert r.headers["x-neura-projection-mode"] == "sessions:full"
        assert int(r.headers["x-neura-serialized-bytes"]) > 0
        assert float(r.headers["x-neura-elapsed-ms"]) >= 0
        # Repo asked for limit+1 (over-fetch one to detect more).
        assert sessions.list_for_user.await_args.kwargs["limit"] == 11
        assert sessions.list_for_user.await_args.kwargs["view"] == "full"

    def test_summary_view_uses_summary_projection(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_for_user.return_value = [
            {
                "id": "s1",
                "tool": "claude",
                "external_session_id": "ext",
                "started_at": t0,
                "last_event_at": t0,
                "cwd": "/repo",
                "repo_owner": "abhirupghosh",
                "repo_name": "neura",
                "branch": "main",
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions?limit=10&view=summary")

        assert r.status_code == 200
        body = r.json()
        assert set(body["sessions"][0]) == {
            "id",
            "tool",
            "external_session_id",
            "started_at",
            "last_event_at",
            "cwd",
            "repo_owner",
            "repo_name",
            "branch",
            "kind",
            "nick",
            "parent_external_id",
            "first_prompt_preview",
        }
        assert r.headers["x-neura-projection-mode"] == "sessions:summary"
        assert sessions.list_for_user.await_args.kwargs["view"] == "summary"

    def test_summary_view_reduces_serialized_session_bytes(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_for_user.side_effect = [
            [
                _session_row(
                    id="s1",
                    ext_id="ext",
                    tool="codex",
                    last_event_at=t0,
                )
                | {
                    "device_id": "device-1",
                    "base_commit": "a" * 40,
                    "created_at": t0,
                }
            ],
            [
                {
                    "id": "s1",
                    "tool": "codex",
                    "external_session_id": "ext",
                    "started_at": t0,
                    "last_event_at": t0,
                    "cwd": "/repo",
                    "repo_owner": "abhirupghosh",
                    "repo_name": "neura",
                    "branch": "main",
                }
            ],
        ]
        client = _client(sessions=sessions)

        full = client.get("/api/telemetry/sessions?limit=10")
        summary = client.get("/api/telemetry/sessions?limit=10&view=summary")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert int(summary.headers["x-neura-serialized-bytes"]) < int(
            full.headers["x-neura-serialized-bytes"]
        )
        assert len(summary.content) < len(full.content)

    def test_emits_next_cursor_when_over_fetch_returns_more(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        # Page size 2, repo returns 3 (limit+1) → has-more.
        sessions.list_for_user.return_value = [
            _session_row(id=f"s{i}", last_event_at=t0 - timedelta(minutes=i)) for i in range(3)
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?limit=2")
        assert r.status_code == 200
        body = r.json()
        assert len(body["sessions"]) == 2
        assert body["next_cursor"] is not None

        # Round-trip the cursor: pass it back to get the next page.
        r2 = client.get(f"/api/telemetry/sessions?limit=2&cursor={body['next_cursor']}")
        assert r2.status_code == 200
        # The route should have decoded the cursor and passed it through.
        last_call_kwargs = sessions.list_for_user.await_args.kwargs
        assert last_call_kwargs["before_id"] == "s1"
        assert last_call_kwargs["before_last_event_at"] is not None

    def test_rejects_malformed_cursor(self) -> None:
        client = _client(sessions=AsyncMock())
        r = client.get("/api/telemetry/sessions?cursor=not-base64!!!")
        assert r.status_code == 400


# ---------------------------------------------------------------------------
# GET /sessions/search
# ---------------------------------------------------------------------------


class TestSearchSessionMessages:
    def test_returns_hits_and_does_not_collide_with_session_id(self) -> None:
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.search_messages_for_user.return_value = [
            {
                "id": "s1",
                "tool": "claude",
                "external_session_id": "ext-1",
                "started_at": t0,
                "last_event_at": t0,
                "cwd": "/repo",
                "repo_owner": "abhirupghosh",
                "repo_name": "neura",
                "branch": "main",
                "kind": "human_root",
                "nick": None,
                "parent_external_id": None,
                "first_prompt_preview": "please inspect this",
                "event_id": "e1",
                "seq": 3,
                "event_type": "user_message",
                "occurred_at": t0,
                "snippet": "please inspect this",
                "match_count": 2,
                "hostname": "dev-mbp",
            }
        ]
        client = _client(events=events)

        r = client.get("/api/telemetry/sessions/search?q=inspect&limit=10")

        assert r.status_code == 200
        body = r.json()
        assert body["next_cursor"] is None
        assert len(body["hits"]) == 1
        hit = body["hits"][0]
        assert hit["session"]["id"] == "s1"
        assert hit["snippet"] == "please inspect this"
        assert hit["hostname"] == "dev-mbp"
        assert hit["match_count"] == 2
        assert hit["event_type"] == "user_message"
        assert r.headers["x-neura-projection-mode"] == "sessions:message_search"
        assert events.search_messages_for_user.await_args.kwargs["query"] == "inspect"
        assert events.search_messages_for_user.await_args.kwargs["limit"] == 11
        age = datetime.now(UTC) - events.search_messages_for_user.await_args.kwargs["since"]
        assert timedelta(days=89) < age < timedelta(days=91)
        assert body["body_scan"] == "complete"

    def test_forwards_days_window(self) -> None:
        events = AsyncMock()
        events.search_messages_for_user.return_value = []
        client = _client(events=events)
        r = client.get("/api/telemetry/sessions/search?q=drogo&days=30")
        assert r.status_code == 200
        age = datetime.now(UTC) - events.search_messages_for_user.await_args.kwargs["since"]
        assert timedelta(days=29) < age < timedelta(days=31)

    def test_emits_next_cursor_when_over_fetch_returns_more(self) -> None:
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.search_messages_for_user.return_value = [
            {
                "id": f"s{i}",
                "tool": "claude",
                "external_session_id": f"ext-{i}",
                "started_at": t0,
                "last_event_at": t0 - timedelta(minutes=i),
                "cwd": None,
                "repo_owner": None,
                "repo_name": None,
                "branch": None,
                "kind": None,
                "nick": None,
                "parent_external_id": None,
                "first_prompt_preview": None,
                "event_id": f"e{i}",
                "seq": 1,
                "event_type": "assistant_message",
                "occurred_at": t0,
                "snippet": "hello world",
                "match_count": 1,
            }
            for i in range(3)
        ]
        client = _client(events=events)

        r = client.get("/api/telemetry/sessions/search?q=hello&limit=2")

        assert r.status_code == 200
        body = r.json()
        assert len(body["hits"]) == 2
        assert body["next_cursor"] is not None

        r2 = client.get(
            f"/api/telemetry/sessions/search?q=hello&limit=2&cursor={body['next_cursor']}"
        )
        assert r2.status_code == 200
        kwargs = events.search_messages_for_user.await_args.kwargs
        assert kwargs["before_id"] == "s1"
        assert kwargs["before_last_event_at"] is not None


# ---------------------------------------------------------------------------
# GET /sessions/{id}
# ---------------------------------------------------------------------------


class TestGetSession:
    def test_returns_owned_session(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.get_for_user.return_value = _session_row(id="s1", last_event_at=t0)
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1")

        assert r.status_code == 200
        assert r.json()["id"] == "s1"
        sessions.get_for_user.assert_awaited_once_with(session_id="s1", user_id="user-1")

    def test_includes_on_host_resume_and_tailnet_sources(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        row = _session_row(
            id="s1", last_event_at=t0, tool="grok", ext_id="01a00854-96cc-7481-91a3-4ba2e03ae6fa"
        )
        row["hostname"] = "devbox"
        sessions.get_for_user.return_value = row
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1")

        assert r.status_code == 200
        body = r.json()
        assert body["hostname"] == "devbox"
        assert body["resume"]["available"] is True
        assert body["resume"]["command"] == "grok --resume 01a00854-96cc-7481-91a3-4ba2e03ae6fa"
        assert body["resume"]["tailnet"] == "devbox"
        names = [src["tailnet"] for src in body["resume"]["sources"]]
        assert "devbox" in names
        assert "team-laptop" in names
        assert "dev-work-laptop" in names
        assert "devbox-2" in names
        devbox = next(src for src in body["resume"]["sources"] if src["tailnet"] == "devbox")
        assert devbox["is_session_host"] is True
        assert devbox["command"].startswith("ssh devbox -t ")

    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/other-uuid")

        assert r.status_code == 404


# ---------------------------------------------------------------------------
# GET /sessions/{id}/tree
# ---------------------------------------------------------------------------


class TestGetSessionTree:
    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/other-uuid/tree")

        assert r.status_code == 404
        sessions.get_by_external.assert_not_awaited()
        sessions.list_children.assert_not_awaited()

    def test_walks_ancestors_and_lists_children(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        root = _session_row(id="root", ext_id="ext-root", last_event_at=t0) | {
            "kind": "human_root",
            "nick": None,
            "parent_external_id": None,
        }
        child = _session_row(id="child", ext_id="ext-child", last_event_at=t0) | {
            "kind": "spawned_subagent",
            "nick": "explore",
            "parent_external_id": "ext-root",
        }
        grandchild = _session_row(id="gc", ext_id="ext-gc", last_event_at=t0) | {
            "kind": "workflow_run",
            "nick": "review",
            "parent_external_id": "ext-child",
        }
        sessions = AsyncMock()
        sessions.get_for_user.return_value = child
        sessions.get_by_external.return_value = root
        sessions.list_children.return_value = [grandchild]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/child/tree")

        assert r.status_code == 200
        body = r.json()
        assert body["session"]["id"] == "child"
        assert body["session"]["nick"] == "explore"
        assert [node["session"]["id"] for node in body["ancestors"]] == ["root"]
        assert [node["session"]["id"] for node in body["children"]] == ["gc"]
        assert body["children"][0]["rel"] == "workflow_run"
        sessions.get_by_external.assert_awaited_once_with(
            user_id="user-1",
            tool="claude",
            external_session_id="ext-root",
        )
        sessions.list_children.assert_awaited_once_with(
            user_id="user-1",
            tool="claude",
            parent_external_id="ext-child",
        )


# ---------------------------------------------------------------------------
# GET /sessions/{id}/files
# ---------------------------------------------------------------------------


class TestListSessionFiles:
    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/other-uuid/files")

        assert r.status_code == 404
        sessions.list_file_hotspots.assert_not_awaited()

    def test_returns_ranked_hotspots(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(id="s1", last_event_at=t0)
        sessions.list_file_hotspots.return_value = [
            {
                "path_rel": "src/neura/main.py",
                "access": "edit",
                "n": 4,
                "last_at": t0,
                "lines_added": 12,
                "lines_removed": 3,
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1/files?limit=12")

        assert r.status_code == 200
        body = r.json()
        assert len(body["files"]) == 1
        file_row = body["files"][0]
        assert file_row["path_rel"] == "src/neura/main.py"
        assert file_row["access"] == "edit"
        assert file_row["n"] == 4
        assert file_row["lines_added"] == 12
        assert file_row["lines_removed"] == 3
        sessions.list_file_hotspots.assert_awaited_once_with(
            session_id="s1", user_id="user-1", limit=12
        )

    def test_propagates_hotspot_query_failure(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(id="s1", last_event_at=t0)
        sessions.list_file_hotspots.side_effect = RuntimeError("timescale timeout")
        client = _client(sessions=sessions)

        with pytest.raises(RuntimeError, match="timescale timeout"):
            client.get("/api/telemetry/sessions/s1/files")


class TestListSessionMemory:
    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/other-uuid/memory")

        assert r.status_code == 404
        sessions.list_session_memory.assert_not_awaited()

    def test_returns_memory_files_on_agent_path(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        row = _session_row(id="s1", last_event_at=t0, tool="claude")
        row["cwd"] = "/home/a/data/code/neura"
        sessions.get_for_user.return_value = row
        sessions.list_session_memory.return_value = [
            {
                "locator": "-home-a-data-code-neura/MEMORY.md",
                "role": "index",
                "on_path": "loaded",
                "content": "# Memory Index",
                "bytes": 16,
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1/memory")

        assert r.status_code == 200
        body = r.json()
        assert body["files"][0]["on_path"] == "loaded"
        assert body["files"][0]["content"] == "# Memory Index"
        sessions.list_session_memory.assert_awaited_once()


class TestListMemoryFiles:
    def test_audit_list(self) -> None:
        sessions = AsyncMock()
        sessions.list_memory_files.return_value = [
            {
                "locator": "MEMORY.md",
                "provider": "grok",
                "role": "index",
                "scope": "global",
                "content": "prefs",
            }
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/memory?tool=grok")
        assert r.status_code == 200
        assert r.json()["files"][0]["provider"] == "grok"
        sessions.list_memory_files.assert_awaited_once_with(
            user_id="user-1", provider="grok", limit=200
        )


class TestSessionSpace:
    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions/other-uuid/space")
        assert r.status_code == 404

    def test_builds_twin_trees(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(id="s1", last_event_at=t0)
        sessions.list_space_touches.return_value = [
            {
                "locator": "src/main.py",
                "kind": "file",
                "action": "edit",
                "occurred_at": t0,
                "session_id": "s1",
            },
            {
                "locator": "proj/MEMORY.md",
                "kind": "memory",
                "action": "inject",
                "occurred_at": t0,
                "session_id": "s1",
            },
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions/s1/space")
        assert r.status_code == 200
        body = r.json()
        assert body["files"] == 1
        assert body["memory_files"] == 1
        assert body["code"]["children"][0]["name"] == "src"

    def test_empty_touches_still_return_twin_payload(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        sessions.list_space_touches.return_value = []
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions/s1/space")
        assert r.status_code == 200
        body = r.json()
        assert body["files"] == 0
        assert body["memory_files"] == 0
        assert body["burst_gap_seconds"] == 90


# ---------------------------------------------------------------------------
# GET /sessions/{id}/events
# ---------------------------------------------------------------------------


class TestListSessionEvents:
    @pytest.fixture(autouse=True)
    def _clear_branch_cache(self):
        """The rewind classification is cached per session_id across requests.

        Every test in this class drives session ``s1``, so without this
        the second test to run would be served the first one's cached
        classification and assert against a stale answer.
        """
        reset_branch_cache()
        yield
        reset_branch_cache()

    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        client = _client(sessions=sessions, events=AsyncMock())
        r = client.get("/api/telemetry/sessions/other-uuid/events")
        assert r.status_code == 404

    def test_returns_events_with_no_more(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": "evt-0",
                "session_id": "s1",
                "seq": 0,
                "idempotency_key": "k0",
                "type": "user_message",
                "payload": {"text": "hi"},
                "occurred_at": t0,
                "ingested_at": t0,
            }
        ]
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=10")
        assert r.status_code == 200
        body = r.json()
        assert len(body["events"]) == 1
        assert body["events"][0]["seq"] == 0
        assert body["events"][0]["payload"] == {"text": "hi"}
        assert body["events"][0]["payload_mode"] == "full"
        assert body["next_after_seq"] is None
        assert "metrics" not in body
        assert r.headers["x-neura-row-count"] == "1"
        assert r.headers["x-neura-projection-mode"] == "events:full"
        assert int(r.headers["x-neura-serialized-bytes"]) > 0
        assert float(r.headers["x-neura-elapsed-ms"]) >= 0

    def test_next_after_seq_populated_when_over_fetch_returns_more(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        # limit=2 → repo returns 3.
        events.list_for_session.return_value = [
            {
                "id": f"evt-{i}",
                "session_id": "s1",
                "seq": i,
                "idempotency_key": f"k{i}",
                "type": "user_message",
                "payload": {},
                "occurred_at": t0,
                "ingested_at": t0,
            }
            for i in range(3)
        ]
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=2")
        body = r.json()
        assert len(body["events"]) == 2
        assert body["next_after_seq"] == 1

    def test_passes_event_type_filter_to_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = []
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/events?event_type=tool_call&limit=25")

        assert r.status_code == 200
        events.list_for_session.assert_awaited_once_with(
            session_id="s1",
            after_seq=-1,
            event_type="tool_call",
            tool_class=None,
            speaker=None,
            limit=26,
        )

    def test_passes_tool_class_filter_to_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = []
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/events?tool_class=shell&limit=25")

        assert r.status_code == 200
        events.list_for_session.assert_awaited_once_with(
            session_id="s1",
            after_seq=-1,
            event_type=None,
            tool_class="shell",
            speaker=None,
            limit=26,
        )

    def test_passes_speaker_filter_to_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = []
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/events?speaker=human&limit=25")

        assert r.status_code == 200
        events.list_for_session.assert_awaited_once_with(
            session_id="s1",
            after_seq=-1,
            event_type=None,
            tool_class=None,
            speaker="human",
            limit=26,
        )

    def test_event_row_includes_speaker(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": "evt-0",
                "session_id": "s1",
                "seq": 0,
                "idempotency_key": "k0",
                "type": "user_message",
                "payload": {"text": "hi"},
                "occurred_at": t0,
                "ingested_at": t0,
                "speaker": "human",
            }
        ]
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=10")
        assert r.status_code == 200
        assert r.json()["events"][0]["speaker"] == "human"

    def test_rejects_unknown_tool_class(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        client = _client(sessions=sessions, events=AsyncMock())

        r = client.get("/api/telemetry/sessions/s1/events?tool_class=not-real")

        assert r.status_code == 422

    def test_summary_payload_omits_large_raw_fields(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": "evt-0",
                "session_id": "s1",
                "seq": 0,
                "idempotency_key": "k0",
                "type": "tool_call",
                "payload": {
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "name": "Bash",
                                "input": {
                                    "cmd": "printf hello",
                                    "huge": "x" * 5000,
                                },
                            }
                        ]
                    }
                },
                "occurred_at": t0,
                "ingested_at": t0,
            }
        ]
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        assert r.status_code == 200
        event = r.json()["events"][0]
        assert event["payload_mode"] == "summary"
        assert event["payload"] == {
            "_summary": True,
            "text": "[tool_use Bash]",
            "name": "Bash",
            "input_summary": "cmd=printf hello",
        }

    @staticmethod
    def _lineage_event(payload: dict[str, object]) -> dict[str, object]:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        return {
            "id": "evt-0",
            "session_id": "s1",
            "seq": 0,
            "idempotency_key": "k0",
            "type": "user_message",
            "payload": payload,
            "occurred_at": t0,
            "ingested_at": t0,
        }

    def _lineage_client(self, payload: dict[str, object]):
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = [self._lineage_event(payload)]
        return _client(sessions=sessions, events=events)

    def test_summary_payload_carries_uuid_and_parent_uuid(self) -> None:
        client = self._lineage_client(
            {
                "uuid": "11111111-1111-4111-8111-111111111111",
                "parentUuid": "22222222-2222-4222-8222-222222222222",
                "cwd": "/home/abhirup/code",
                "gitBranch": "main",
                "message": {"role": "user", "content": "hi"},
            }
        )

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        assert r.status_code == 200
        # Exact equality is the point: lineage is carried, and no other
        # raw key (cwd, gitBranch) leaks through summary mode.
        assert r.json()["events"][0]["payload"] == {
            "_summary": True,
            "text": "hi",
            "role": "user",
            "uuid": "11111111-1111-4111-8111-111111111111",
            "parentUuid": "22222222-2222-4222-8222-222222222222",
        }

    def test_summary_payload_omits_null_parent_uuid(self) -> None:
        client = self._lineage_client(
            {
                "uuid": "11111111-1111-4111-8111-111111111111",
                "parentUuid": None,
                "message": {"role": "user", "content": "hi"},
            }
        )

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        payload = r.json()["events"][0]["payload"]
        assert payload["uuid"] == "11111111-1111-4111-8111-111111111111"
        assert "parentUuid" not in payload

    def test_summary_payload_truncates_an_oversized_lineage_id(self) -> None:
        # ``EventUpload.payload`` is an unvalidated ``dict[str, Any]``, so a
        # buggy (or hostile) daemon can ship a megabyte under ``uuid``. Without
        # a bound these are the only raw caller-supplied strings summary mode
        # emits, and a 200-event page would carry 200 MB — twice, since
        # ``_set_route_metrics_headers`` re-serialises the body to size it.
        client = self._lineage_client(
            {
                "uuid": "a" * 1_000_000,
                "parentUuid": "b" * 1_000_000,
                "message": {"role": "user", "content": "hi"},
            }
        )

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        payload = r.json()["events"][0]["payload"]
        assert payload["uuid"] == "a" * MAX_SUMMARY_LINEAGE_CHARS
        assert payload["parentUuid"] == "b" * MAX_SUMMARY_LINEAGE_CHARS

    def test_summary_payload_carries_sidechain_membership(self) -> None:
        # What tells the reader's Gantt that a row is subagent work. Nesting
        # read off the parentUuid chain alone cannot: Claude's main thread is
        # one linear chain, so a Task spawn would indent every turn after it
        # for the rest of the session.
        client = self._lineage_client(
            {
                "uuid": "11111111-1111-4111-8111-111111111111",
                "isSidechain": True,
                "message": {"role": "user", "content": "hi"},
            }
        )

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        assert r.json()["events"][0]["payload"]["isSidechain"] is True

    def test_summary_payload_reads_a_stringified_sidechain_flag(self) -> None:
        # ``payload->>'isSidechain'`` projects to text on the lineage read
        # path; mirror ``neura.telemetry.branching._flag`` rather than letting
        # ``bool("false")`` call every main-thread row a sidechain.
        client = self._lineage_client(
            {
                "uuid": "11111111-1111-4111-8111-111111111111",
                "isSidechain": "true",
                "message": {"role": "user", "content": "hi"},
            }
        )

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        assert r.json()["events"][0]["payload"]["isSidechain"] is True

    def test_summary_payload_omits_falsy_sidechain_membership(self) -> None:
        # Main-thread rows are the overwhelming majority; carrying
        # ``"isSidechain": false`` on every one of them is bytes for nothing,
        # and absence already means "not subagent work" to the reader.
        for flag in (False, "false", "FALSE", None, "yes", 1):
            client = self._lineage_client(
                {
                    "uuid": "11111111-1111-4111-8111-111111111111",
                    "isSidechain": flag,
                    "message": {"role": "user", "content": "hi"},
                }
            )

            r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

            assert "isSidechain" not in r.json()["events"][0]["payload"], flag

    def test_summary_payload_omits_non_string_or_blank_lineage_ids(self) -> None:
        client = self._lineage_client(
            {
                "uuid": {"not": "a string"},
                "parentUuid": "   ",
                "message": {"role": "user", "content": "hi"},
            }
        )

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        payload = r.json()["events"][0]["payload"]
        assert "uuid" not in payload
        assert "parentUuid" not in payload

    def test_full_payload_mode_still_returns_raw_lineage_payload(self) -> None:
        raw = {
            "uuid": "11111111-1111-4111-8111-111111111111",
            "parentUuid": "22222222-2222-4222-8222-222222222222",
            "cwd": "/home/abhirup/code",
            "gitBranch": "main",
            "message": {"role": "user", "content": "hi"},
        }
        client = self._lineage_client(raw)

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=full")

        event = r.json()["events"][0]
        assert event["payload_mode"] == "full"
        assert event["payload"] == raw

    def test_summary_payload_keeps_grok_tool_calls_and_target_file(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": "evt-0",
                "session_id": "s1",
                "seq": 0,
                "idempotency_key": "k0",
                "type": "tool_call",
                "payload": {
                    "type": "assistant",
                    "tool_calls": [
                        {
                            "name": "str_replace",
                            "arguments": {
                                "target_file": "src/neura/main.py",
                                "old_string": "foo",
                                "new_string": "bar",
                            },
                        }
                    ],
                },
                "occurred_at": t0,
                "ingested_at": t0,
            },
            {
                "id": "evt-1",
                "session_id": "s1",
                "seq": 1,
                "idempotency_key": "k1",
                "type": "tool_call",
                "payload": {
                    "type": "tool_call",
                    "tool_calls": [
                        {
                            "name": "read_file",
                            "arguments": '{"target_file":"src/neura/config.py"}',
                        }
                    ],
                },
                "occurred_at": t0,
                "ingested_at": t0,
            },
        ]
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        assert r.status_code == 200
        rows = r.json()["events"]
        assert rows[0]["payload"]["name"] == "str_replace"
        assert rows[0]["payload"]["input_summary"] == "target_file=src/neura/main.py"
        assert rows[0]["payload"]["type"] == "assistant"
        assert rows[1]["payload"]["name"] == "read_file"
        assert rows[1]["payload"]["input_summary"] == "target_file=src/neura/config.py"

    def test_summary_payload_reduces_serialized_event_bytes(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        heavy_event = {
            "id": "evt-0",
            "session_id": "s1",
            "seq": 0,
            "idempotency_key": "k0",
            "type": "tool_call",
            "payload": {
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "Bash",
                            "input": {
                                "cmd": "printf hello",
                                "huge": "x" * 5000,
                            },
                        }
                    ]
                }
            },
            "occurred_at": t0,
            "ingested_at": t0,
        }
        events.list_for_session.side_effect = [[heavy_event], [heavy_event]]
        client = _client(sessions=sessions, events=events)

        full = client.get("/api/telemetry/sessions/s1/events?payload_mode=full")
        summary = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")

        assert full.status_code == 200
        assert summary.status_code == 200
        assert int(summary.headers["x-neura-serialized-bytes"]) < int(
            full.headers["x-neura-serialized-bytes"]
        )
        assert len(summary.content) < len(full.content)

    # -- rewind / abandoned-branch stamping (Project 031) ------------------

    @staticmethod
    def _lineage_rows() -> list[dict]:
        """Parent at seq 0; branch A (1-3) rewound, branch B (4-11) survives."""
        rows: list[dict] = [{"seq": 0, "uuid": "root", "parent_uuid": None}]
        for i in range(1, 4):
            rows.append(
                {"seq": i, "uuid": f"a{i}", "parent_uuid": "root" if i == 1 else f"a{i - 1}"}
            )
        for i in range(4, 12):
            rows.append(
                {"seq": i, "uuid": f"b{i}", "parent_uuid": "root" if i == 4 else f"b{i - 1}"}
            )
        return rows

    def _events_with_lineage(self, seqs: list[int]) -> AsyncMock:
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": f"evt-{i}",
                "session_id": "s1",
                "seq": i,
                "idempotency_key": f"k{i}",
                "type": "user_message",
                "payload": {},
                "occurred_at": t0,
                "ingested_at": t0,
            }
            for i in seqs
        ]
        events.list_lineage_for_session.return_value = self._lineage_rows()
        return events

    def test_claude_session_stamps_branch_fork_and_inventory(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=50")
        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "computed"
        by_seq = {e["seq"]: e for e in body["events"]}
        for seq in (1, 2, 3):
            assert by_seq[seq]["branch"] == "abandoned"
            assert by_seq[seq]["fork_id"] == "fork-1"
        for seq in [0] + list(range(4, 12)):
            assert by_seq[seq]["branch"] == "active"
            assert by_seq[seq]["fork_id"] is None
        assert body["forks"] == [
            {
                "fork_id": "fork-1",
                "start_seq": 1,
                "end_seq": 3,
                "event_count": 3,
                "rejoin_seq": 4,
            }
        ]
        events.list_lineage_for_session.assert_awaited_once_with(session_id="s1")

    def test_fork_inventory_covers_whole_session_not_just_the_page(self) -> None:
        # Page renders seqs 4-11 only; the fork lives at 1-3 and must
        # still be listed so the reader can label what it has not loaded.
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(4, 12)))
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?after_seq=3&limit=50")
        assert r.status_code == 200
        body = r.json()
        assert [e["branch"] for e in body["events"]] == ["active"] * 8
        assert [f["fork_id"] for f in body["forks"]] == ["fork-1"]

    def test_codex_session_skips_lineage_entirely(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="codex"
        )
        events = self._events_with_lineage([0, 1, 2])
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=50")
        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "unavailable"
        assert body["forks"] == []
        assert all(e["branch"] == "active" for e in body["events"])
        assert all(e["fork_id"] is None for e in body["events"])
        events.list_lineage_for_session.assert_not_awaited()

    def test_lineage_failure_still_returns_the_event_page(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        events.list_lineage_for_session.side_effect = RuntimeError("statement timeout")
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=50")
        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "unavailable"
        assert body["forks"] == []
        assert len(body["events"]) == 12
        assert all(e["branch"] == "active" for e in body["events"])

    def test_paging_reuses_one_lineage_scan(self) -> None:
        # The lineage read detoasts the whole session's JSONB, so firing
        # it once per "Load more" makes a full read quadratic. Every page
        # still needs the classification (it stamps branch/fork_id), so
        # the fix is a cache, not skipping the work.
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        client = _client(sessions=sessions, events=events)
        for after_seq in (-1, 3, 7):
            r = client.get(f"/api/telemetry/sessions/s1/events?after_seq={after_seq}&limit=4")
            assert r.status_code == 200
            # The inventory must survive the cache, not just the first page.
            assert [f["fork_id"] for f in r.json()["forks"]] == ["fork-1"]
        assert events.list_lineage_for_session.await_count == 1

    def test_lineage_failure_is_not_cached(self) -> None:
        # A transient timeout must not pin "unavailable" for the whole
        # TTL — the next page gets a fresh attempt.
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        events.list_lineage_for_session.side_effect = [
            RuntimeError("statement timeout"),
            self._lineage_rows(),
        ]
        client = _client(sessions=sessions, events=events)
        assert client.get("/api/telemetry/sessions/s1/events?limit=50").json()["branching"] == (
            "unavailable"
        )
        assert client.get("/api/telemetry/sessions/s1/events?limit=50").json()["branching"] == (
            "computed"
        )
        assert events.list_lineage_for_session.await_count == 2

    def test_branch_cache_is_not_shared_across_sessions(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        client = _client(sessions=sessions, events=events)
        client.get("/api/telemetry/sessions/s1/events?limit=50")
        events.list_lineage_for_session.return_value = [
            {"seq": i, "uuid": None, "parent_uuid": None} for i in range(3)
        ]
        r = client.get("/api/telemetry/sessions/s2/events?limit=50")
        assert r.json()["branching"] == "unavailable"
        assert events.list_lineage_for_session.await_count == 2

    def test_branch_cache_is_bounded_by_mapped_seqs_not_entry_count(self) -> None:
        # Each entry holds two per-seq dicts, so entry COUNT is a poor
        # size proxy: 256 entries at the 12,500-abandoned ceiling
        # measured 558 MB. Feed the cache oversized classifications
        # directly and assert the seq bound evicts long before 256.
        from neura.server import api_telemetry as mod

        mod.reset_branch_cache()
        try:
            for index in range(40):
                mod._branch_cache[f"bulk-{index}"] = (
                    monotonic() + 999,
                    BranchClassification(
                        branch_by_seq={s: "abandoned" for s in range(12_500)},
                        fork_id_by_seq={s: "fork-0" for s in range(12_500)},
                        forks=[],
                        status="computed",
                    ),
                )
            sessions = AsyncMock()
            sessions.get_for_user.return_value = _session_row(
                id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
            )
            events = self._events_with_lineage(list(range(12)))
            client = _client(sessions=sessions, events=events)
            assert client.get("/api/telemetry/sessions/s1/events?limit=50").status_code == 200

            assert len(mod._branch_cache) < 40
            assert mod._branch_cache_mapped_seqs() <= mod._BRANCH_CACHE_MAX_MAPPED_SEQS
        finally:
            mod.reset_branch_cache()

    def test_expired_entries_are_swept_on_insert(self) -> None:
        # Lazy per-session expiry only fires when the SAME session is
        # requested again, so a burst of one-shot sessions would hold
        # every classification until 256 newer ones displaced them.
        from neura.server import api_telemetry as mod

        mod.reset_branch_cache()
        try:
            mod._branch_cache["stale"] = (
                monotonic() - 1,
                BranchClassification(status="computed"),
            )
            sessions = AsyncMock()
            sessions.get_for_user.return_value = _session_row(
                id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
            )
            events = self._events_with_lineage(list(range(12)))
            client = _client(sessions=sessions, events=events)
            client.get("/api/telemetry/sessions/s1/events?limit=50")

            assert "stale" not in mod._branch_cache
            assert "s1" in mod._branch_cache
        finally:
            mod.reset_branch_cache()

    def test_claude_session_without_uuids_is_unavailable(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage([0, 1, 2])
        events.list_lineage_for_session.return_value = [
            {"seq": i, "uuid": None, "parent_uuid": None} for i in range(3)
        ]
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?limit=50")
        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "unavailable"
        assert all(e["branch"] == "active" for e in body["events"])

    def test_branch_version_matches_the_branches_endpoint(self) -> None:
        # The reader compares the ``branch_version`` on a page it is
        # holding against the one on a fresh page, then re-stamps from
        # /branches. That only works if both routes hash the same
        # classification, so pin them equal.
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        client = _client(sessions=sessions, events=events)

        page = client.get("/api/telemetry/sessions/s1/events?limit=50").json()
        branches = client.get("/api/telemetry/sessions/s1/branches").json()

        assert len(page["branch_version"]) == 16
        assert page["branch_version"] == branches["branch_version"]
        assert page["branching"] == branches["branching"] == "computed"

    def test_both_routes_carry_the_ordering_stamp(self) -> None:
        # ``branch_version`` says the two answers differ, never which is
        # newer — and the reader's map can be behind the events page as
        # easily as ahead of it (two processes, two independent 30s
        # classification caches). Without this stamp the reader has to
        # guess, and guessing "map wins" reinstates a superseded shape.
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage(list(range(12)))
        client = _client(sessions=sessions, events=events)

        page = client.get("/api/telemetry/sessions/s1/events?limit=50").json()
        branches = client.get("/api/telemetry/sessions/s1/branches").json()

        # One cached classification, so one instant — not merely both
        # non-zero.
        assert page["branch_classified_at"] > 0
        assert page["branch_classified_at"] == branches["branch_classified_at"]

    def test_ordering_stamp_is_zero_when_classification_fails(self) -> None:
        # The degrade path must not hand the reader a FRESH stamp on an
        # EMPTY classification: that is exactly the combination that
        # outranks correct per-page stamps and then wipes them.
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage([0, 1, 2])
        events.list_lineage_for_session.side_effect = RuntimeError("statement timeout")
        client = _client(sessions=sessions, events=events)

        page = client.get("/api/telemetry/sessions/s1/events?limit=50").json()
        branches = client.get("/api/telemetry/sessions/s1/branches").json()

        assert page["branching"] == branches["branching"] == "unavailable"
        assert page["branch_classified_at"] == branches["branch_classified_at"] == 0.0
        assert page["branch_version"] == branches["branch_version"] == ""


# ---------------------------------------------------------------------------
# GET /sessions/{id}/branches — whole-session seq → classification map
# ---------------------------------------------------------------------------


class TestSessionBranchMap:
    @pytest.fixture(autouse=True)
    def _clear_branch_cache(self):
        """Same process-global cache as ``TestListSessionEvents``."""
        reset_branch_cache()
        yield
        reset_branch_cache()

    @staticmethod
    def _events_with_lineage() -> AsyncMock:
        """Parent at seq 0; branch A (1-3) rewound, branch B (4-11) survives."""
        events = AsyncMock()
        rows: list[dict] = [{"seq": 0, "uuid": "root", "parent_uuid": None}]
        for i in range(1, 4):
            rows.append(
                {"seq": i, "uuid": f"a{i}", "parent_uuid": "root" if i == 1 else f"a{i - 1}"}
            )
        for i in range(4, 12):
            rows.append(
                {"seq": i, "uuid": f"b{i}", "parent_uuid": "root" if i == 4 else f"b{i - 1}"}
            )
        events.list_lineage_for_session.return_value = rows
        return events

    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        events = self._events_with_lineage()
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/other-uuid/branches")

        assert r.status_code == 404
        # The cache is keyed by session_id alone, so the ownership check
        # has to run BEFORE it is consulted — never another user's map.
        events.list_lineage_for_session.assert_not_awaited()

    def test_non_claude_tool_is_unavailable_with_an_empty_map(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="codex"
        )
        events = self._events_with_lineage()
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/branches")

        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "unavailable"
        assert body["branch_version"] == ""
        assert body["abandoned"] == []
        assert body["forks"] == []
        assert body["truncated"] is False
        events.list_lineage_for_session.assert_not_awaited()

    def test_abandoned_map_mirrors_the_classification(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage()
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/branches")

        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "computed"
        assert len(body["branch_version"]) == 16
        # Sparse and seq ASC: only the abandoned seqs are listed.
        assert body["abandoned"] == [
            {"seq": 1, "fork_id": "fork-1"},
            {"seq": 2, "fork_id": "fork-1"},
            {"seq": 3, "fork_id": "fork-1"},
        ]
        assert body["forks"] == [
            {
                "fork_id": "fork-1",
                "start_seq": 1,
                "end_seq": 3,
                "event_count": 3,
                "rejoin_seq": 4,
            }
        ]
        assert body["truncated"] is False
        assert r.headers["x-neura-projection-mode"] == "branches"
        assert r.headers["x-neura-row-count"] == "3"
        assert r.headers["x-neura-cursor-present"] == "false"

    def test_lineage_failure_degrades_to_unavailable_not_500(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = self._events_with_lineage()
        events.list_lineage_for_session.side_effect = RuntimeError("statement timeout")
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/branches")

        assert r.status_code == 200
        body = r.json()
        assert body["branching"] == "unavailable"
        assert body["branch_version"] == ""
        assert body["abandoned"] == []
        assert body["forks"] == []

    def test_oversized_map_is_clipped_and_flagged_truncated(self) -> None:
        from neura.server import api_telemetry as mod

        cap = mod._MAX_BRANCH_MAP_SEQS
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC), tool="claude"
        )
        events = AsyncMock()
        client = _client(sessions=sessions, events=events)
        # Seed the cache directly: driving the classifier to more than
        # 20k abandoned seqs would first trip its own honesty guard.
        mod._branch_cache["s1"] = (
            monotonic() + 999,
            BranchClassification(
                branch_by_seq={s: "abandoned" for s in range(cap + 5)},
                fork_id_by_seq={s: "fork-0" for s in range(cap + 5)},
                forks=[],
                status="computed",
                version="deadbeefdeadbeef",
            ),
        )

        r = client.get("/api/telemetry/sessions/s1/branches")

        assert r.status_code == 200
        body = r.json()
        assert body["truncated"] is True
        assert len(body["abandoned"]) == cap
        # Clipped by seq ASC, so the first N survive.
        assert body["abandoned"][0]["seq"] == 0
        assert body["abandoned"][-1]["seq"] == cap - 1
        assert body["branch_version"] == "deadbeefdeadbeef"


# ---------------------------------------------------------------------------
# GET /sessions/{id}/search — server-side in-session payload search
# ---------------------------------------------------------------------------


def _search_hit(seq: int, *, snippet: str = "…and then bash ran…", offset: int = 10) -> dict:
    return {
        "id": f"evt-{seq}",
        "seq": seq,
        "type": "tool_call",
        "occurred_at": datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
        "snippet": snippet,
        "snippet_offset": offset,
    }


class TestSearchSessionEvents:
    def test_404_when_session_not_owned(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = None
        events = AsyncMock()
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/other-uuid/search?q=bash")

        assert r.status_code == 404
        # Never another user's data, and never a query on their behalf.
        events.search_in_session.assert_not_awaited()

    def test_short_query_short_circuits(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.search_in_session.return_value = SessionSearchResult(rows=[], scan="skipped")
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/search?q=b")

        assert r.status_code == 200
        body = r.json()
        assert body["hits"] == []
        assert body["scan"] == "skipped"
        assert body["next_after_seq"] is None

    def test_returns_hits_with_no_more(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.search_in_session.return_value = SessionSearchResult(
            rows=[_search_hit(3), _search_hit(9)], scan="complete"
        )
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash&limit=10")

        assert r.status_code == 200
        body = r.json()
        assert [h["seq"] for h in body["hits"]] == [3, 9]
        assert body["hits"][0]["event_id"] == "evt-3"
        assert body["hits"][0]["type"] == "tool_call"
        assert body["hits"][0]["snippet"] == "…and then bash ran…"
        assert body["hits"][0]["snippet_offset"] == 10
        assert body["next_after_seq"] is None
        assert body["scan"] == "complete"
        events.search_in_session.assert_awaited_once_with(
            session_id="s1",
            query="bash",
            after_seq=-1,
            limit=11,
        )

    def test_next_after_seq_populated_when_over_fetch_returns_more(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        # limit=2 → repo returns 3.
        events.search_in_session.return_value = SessionSearchResult(
            rows=[_search_hit(i) for i in (4, 7, 11)], scan="complete"
        )
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash&limit=2&after_seq=1")

        assert r.status_code == 200
        body = r.json()
        assert [h["seq"] for h in body["hits"]] == [4, 7]
        assert body["next_after_seq"] == 7
        assert events.search_in_session.await_args.kwargs["after_seq"] == 1

    def test_timed_out_scan_surfaces_as_200(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.search_in_session.return_value = SessionSearchResult(rows=[], scan="timed_out")
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash")

        assert r.status_code == 200
        body = r.json()
        assert body["scan"] == "timed_out"
        assert body["hits"] == []

    def test_sets_route_metrics_headers(self) -> None:
        sessions = AsyncMock()
        sessions.get_for_user.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.search_in_session.return_value = SessionSearchResult(
            rows=[_search_hit(3)], scan="complete"
        )
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash&limit=10")

        assert r.headers["x-neura-row-count"] == "1"
        assert r.headers["x-neura-projection-mode"] == "events:search"
        assert r.headers["x-neura-cursor-present"] == "false"
        assert int(r.headers["x-neura-serialized-bytes"]) > 0
        assert float(r.headers["x-neura-elapsed-ms"]) >= 0

    def test_literal_sessions_search_route_still_wins(self) -> None:
        """``/sessions/search`` must stay the cross-session message search."""
        sessions = AsyncMock()
        events = AsyncMock()
        events.search_messages_for_user.return_value = MessageSearchResult(
            rows=[], body_scan="complete"
        )
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/search?q=bash")

        assert r.status_code == 200
        assert "body_scan" in r.json()
        events.search_in_session.assert_not_awaited()
        sessions.get_for_user.assert_not_awaited()


# ---------------------------------------------------------------------------
# repo_key filter on GET /sessions (NEURA-656)
# ---------------------------------------------------------------------------


class TestSessionsRepoKeyFilter:
    def test_repo_key_filter_passes_through_repo_name(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?repo_key=neura&limit=5")
        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["repo_name"] == "neura"
        assert kwargs["repo_name_is_null"] is False

    def test_repo_key_none_sentinel_filters_for_null(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?repo_key=__none__&limit=5")
        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["repo_name"] is None
        assert kwargs["repo_name_is_null"] is True

    def test_omitted_repo_key_does_not_filter(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?limit=5")
        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["repo_name"] is None
        assert kwargs["repo_name_is_null"] is False


# ---------------------------------------------------------------------------
# GET /repos (NEURA-656)
# ---------------------------------------------------------------------------


class TestListRepos:
    def test_returns_repos_sorted_by_recency(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 12,
                "last_event_at": t0,
                "tools": ["claude", "codex"],
            },
            {
                "repo_key": "code-telemetry",
                "session_count": 3,
                "last_event_at": t0 - timedelta(hours=2),
                "tools": ["codex"],
            },
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        body = r.json()
        assert [repo["repo_key"] for repo in body["repos"]] == [
            "neura",
            "code-telemetry",
        ]
        assert body["repos"][0]["session_count"] == 12
        assert body["repos"][0]["tools"] == ["claude", "codex"]
        sessions.list_repos_for_user.assert_awaited_once_with(user_id="user-1")

    def test_empty_repos_when_no_sessions(self) -> None:
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = []
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        assert r.json() == {"repos": []}

    def test_requires_per_user_identity(self) -> None:
        client = _client(sessions=AsyncMock(), user=None)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 401

    def test_is_primary_distinguishes_extra_only_repos(self) -> None:
        """Extra-only keys are surfaced but flagged.

        Only a session's *primary* repo reaches
        ``telemetry_fact_events.repo_name``, so an extra-only key can
        never match an ``/agg/*`` ``repo_name`` filter. The analytics
        Repo dropdown reads this flag rather than offering a choice
        that always renders an empty chart.
        """
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 12,
                "last_event_at": t0,
                "tools": ["claude"],
                "is_primary": True,
            },
            {
                "repo_key": "agent-skills",
                "session_count": 4,
                "last_event_at": t0,
                "tools": ["claude"],
                "is_primary": False,
            },
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        by_key = {repo["repo_key"]: repo for repo in r.json()["repos"]}
        assert by_key["neura"]["is_primary"] is True
        assert by_key["agent-skills"]["is_primary"] is False

    def test_is_primary_defaults_true_when_the_column_is_absent(self) -> None:
        """A row from the no-extras-table fallback carries primaries only."""
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 1,
                "last_event_at": datetime(2026, 5, 29, tzinfo=UTC),
                "tools": ["claude"],
            }
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        assert r.json()["repos"][0]["is_primary"] is True

    def test_tolerates_null_tools_array(self) -> None:
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "lonely-repo",
                "session_count": 1,
                "last_event_at": None,
                "tools": None,  # asyncpg can surface NULL for ARRAY_AGG over empty groups
            }
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        assert r.json()["repos"][0]["tools"] == []

    def test_returns_unattributed_repo_bucket(self) -> None:
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "__none__",
                "session_count": 4,
                "last_event_at": None,
                "tools": ["claude"],
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/repos")

        assert r.status_code == 200
        assert r.json() == {
            "repos": [
                {
                    "repo_key": "__none__",
                    "session_count": 4,
                    "last_event_at": None,
                    "tools": ["claude"],
                    "repo_full_name": None,
                    "repo_owner": None,
                    "matched": False,
                    "ambiguous": False,
                    # The sentinel bucket comes from the primary branch
                    # (``COALESCE(repo_name, '__none__')``), so it is
                    # "primary" even though it names no repo.
                    "is_primary": True,
                }
            ]
        }


# ---------------------------------------------------------------------------
# Canonical-repo enrichment on /repos + /sessions (transcripts-repo-tying)
# ---------------------------------------------------------------------------


class TestReposEnrichment:
    def test_matched_repo_carries_canonical_fields(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_registry(monkeypatch, [_app_repo("abhirupghosh/neura")])
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 4,
                "last_event_at": t0,
                "tools": ["claude"],
            },
            {
                "repo_key": "some-unknown-repo",
                "session_count": 1,
                "last_event_at": t0,
                "tools": ["codex"],
            },
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        repos = {row["repo_key"]: row for row in r.json()["repos"]}

        matched = repos["neura"]
        assert matched["matched"] is True
        assert matched["ambiguous"] is False
        assert matched["repo_full_name"] == "abhirupghosh/neura"
        assert matched["repo_owner"] == "abhirupghosh"

        unmatched = repos["some-unknown-repo"]
        assert unmatched["matched"] is False
        assert unmatched["ambiguous"] is False
        assert unmatched["repo_full_name"] is None
        assert unmatched["repo_owner"] is None

    def test_ambiguous_multi_owner_flags_without_owner(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _set_registry(monkeypatch, [_app_repo("OrgA/widgets"), _app_repo("OrgB/widgets")])
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "widgets",
                "session_count": 2,
                "last_event_at": None,
                "tools": ["claude"],
            }
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        row = r.json()["repos"][0]
        assert row["ambiguous"] is True
        assert row["matched"] is False
        assert row["repo_owner"] is None

    def test_no_app_configured_leaves_all_unmatched(self) -> None:
        # The autouse ``_stub_registry`` fixture defaults the enumerator
        # to ``[]`` — i.e. no GitHub App. Enrichment must still 200 with
        # unmatched defaults rather than 5xx.
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 1,
                "last_event_at": None,
                "tools": ["claude"],
            }
        ]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/repos")
        assert r.status_code == 200
        row = r.json()["repos"][0]
        assert row["matched"] is False
        assert row["repo_full_name"] is None


class TestSessionsEnrichment:
    def test_sessions_carry_canonical_match(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_registry(monkeypatch, [_app_repo("abhirupghosh/neura")])
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        matched_row = _session_row(id="s1", last_event_at=t0)
        matched_row["repo_name"] = "neura"
        unmatched_row = _session_row(id="s2", last_event_at=t0)
        unmatched_row["repo_name"] = "mystery-repo"
        sessions.list_for_user.return_value = [matched_row, unmatched_row]

        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?limit=10")
        assert r.status_code == 200
        rows = {row["id"]: row for row in r.json()["sessions"]}

        assert rows["s1"]["repo_matched"] is True
        assert rows["s1"]["repo_full_name"] == "abhirupghosh/neura"
        assert rows["s1"]["repo_owner_canonical"] == "abhirupghosh"
        # The cwd-derived ``repo_name`` column is untouched by enrichment.
        assert rows["s1"]["repo_name"] == "neura"

        assert rows["s2"]["repo_matched"] is False
        assert rows["s2"]["repo_full_name"] is None
        assert rows["s2"]["repo_owner_canonical"] is None

    def test_null_repo_name_session_is_unmatched(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _set_registry(monkeypatch, [_app_repo("abhirupghosh/neura")])
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        # repo_name stays None (no recoverable repo) → passthrough.
        sessions.list_for_user.return_value = [_session_row(id="s1", last_event_at=t0)]
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions?limit=10")
        assert r.status_code == 200
        row = r.json()["sessions"][0]
        assert row["repo_matched"] is False
        assert row["repo_full_name"] is None


# ---------------------------------------------------------------------------
# /health (NEURA-653) — substrate freshness probe
# ---------------------------------------------------------------------------


def _health_snapshot(
    *,
    events_count: int = 437_000,
    fact_events_count: int = 436_825,
    fact_sessions_count: int = 1_356,
    fact_parallelism_count: int = 19,
    fact_transitions_count: int = 436_428,
    derivation_lag_seconds: float | None = 0.0,
    derivation_gap_count: int = 175,
    last_fact_ingested_at: datetime | None | Any = _UNSET,
    caggs: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a substrate-health snapshot dict mirroring the repo contract.

    ``last_fact_ingested_at`` uses the ``_UNSET`` sentinel so callers
    can explicitly pass ``None`` (cold-start) without the default
    silently overriding it.
    """
    if last_fact_ingested_at is _UNSET:
        last_fact_ingested_at = datetime(2026, 5, 31, 6, 30, 0, tzinfo=UTC)
    if caggs is None:
        caggs = {
            "agg_sessions_hourly": {
                "latest_bucket": datetime(2026, 5, 31, 6, 0, 0, tzinfo=UTC),
                "lag_minutes": 29.8,
            },
            "agg_tool_calls_hourly": {
                "latest_bucket": datetime(2026, 5, 31, 6, 0, 0, tzinfo=UTC),
                "lag_minutes": 29.8,
            },
            "agg_skill_invocations_hourly": {
                "latest_bucket": datetime(2026, 5, 31, 6, 0, 0, tzinfo=UTC),
                "lag_minutes": 29.8,
            },
            "agg_tokens_hourly": {
                "latest_bucket": datetime(2026, 5, 31, 6, 0, 0, tzinfo=UTC),
                "lag_minutes": 29.8,
            },
            "agg_failures_hourly": {
                "latest_bucket": datetime(2026, 5, 31, 6, 0, 0, tzinfo=UTC),
                "lag_minutes": 29.8,
            },
        }
    return {
        "events_count": events_count,
        "fact_events_count": fact_events_count,
        "fact_sessions_count": fact_sessions_count,
        "fact_parallelism_count": fact_parallelism_count,
        "fact_transitions_count": fact_transitions_count,
        "derivation_lag_seconds": derivation_lag_seconds,
        "derivation_gap_count": derivation_gap_count,
        "last_fact_ingested_at": last_fact_ingested_at,
        "caggs": caggs,
    }


class TestHealth:
    """``GET /api/telemetry/health`` — substrate freshness snapshot."""

    def test_returns_snapshot(self) -> None:
        """Happy path: row counts, derivation lag, CAGG lag all round-trip."""
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot()
        client = _client(agg=agg)

        r = client.get("/api/telemetry/health")

        assert r.status_code == 200
        body = r.json()
        assert body["events_count"] == 437_000
        assert body["fact_events_count"] == 436_825
        assert body["fact_sessions_count"] == 1_356
        assert body["fact_parallelism_count"] == 19
        assert body["fact_transitions_count"] == 436_428
        assert body["derivation_lag_seconds"] == 0.0
        assert body["derivation_gap_count"] == 175
        assert set(body["caggs"].keys()) == {
            "agg_sessions_hourly",
            "agg_tool_calls_hourly",
            "agg_skill_invocations_hourly",
            "agg_tokens_hourly",
            "agg_failures_hourly",
        }
        for cagg in body["caggs"].values():
            assert cagg["latest_bucket"] is not None
            assert cagg["lag_minutes"] == 29.8

    def test_503_when_agg_repo_unwired(self) -> None:
        """Cold-start (``TELEMETRY_DATABASE_URL`` unset) → 503 not 500."""
        client = _client(agg=None)
        r = client.get("/api/telemetry/health")
        assert r.status_code == 503

    def test_no_user_required(self) -> None:
        """Shared-token reachability: no per-user identity needed.

        ``/health`` is an org-wide plumbing probe so it must work with
        the shared API_AUTH_TOKEN alone (no proxy-signed X-User-Id
        header). Without this, an external uptime monitor would need
        per-user credentials it has no business holding.
        """
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot()
        client = _client(agg=agg, user=None)

        r = client.get("/api/telemetry/health")
        assert r.status_code == 200

    def test_tolerates_cold_caggs(self) -> None:
        """Cold-start: no CAGG rows yet → ``latest_bucket=None``."""
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot(
            events_count=0,
            fact_events_count=0,
            fact_sessions_count=0,
            fact_parallelism_count=0,
            fact_transitions_count=0,
            derivation_lag_seconds=None,
            derivation_gap_count=0,
            last_fact_ingested_at=None,
            caggs={
                "agg_sessions_hourly": {"latest_bucket": None, "lag_minutes": None},
                "agg_tool_calls_hourly": {"latest_bucket": None, "lag_minutes": None},
                "agg_skill_invocations_hourly": {
                    "latest_bucket": None,
                    "lag_minutes": None,
                },
                "agg_tokens_hourly": {"latest_bucket": None, "lag_minutes": None},
                "agg_failures_hourly": {"latest_bucket": None, "lag_minutes": None},
            },
        )
        client = _client(agg=agg)

        r = client.get("/api/telemetry/health")
        assert r.status_code == 200
        body = r.json()
        assert body["events_count"] == 0
        assert body["derivation_lag_seconds"] is None
        assert body["last_fact_ingested_at"] is None
        for cagg in body["caggs"].values():
            assert cagg["latest_bucket"] is None
            assert cagg["lag_minutes"] is None
