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
* :class:`TestListSessionEvents` — 404 on missing, after_seq pagination,
  next_after_seq populated when there's more.
* :class:`TestSearchSessionEvents` — in-session payload search: 404 on
  missing (repo never queried), short-query short-circuit, hit mapping,
  keyset pagination, ``scan="timed_out"`` passthrough.
"""

from __future__ import annotations

import gzip
import json
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import structlog.testing
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.repositories.telemetry_repo import (
    BatchResult,
    _payload_for_jsonb,
)
from neura.db.repositories.telemetry_session_text_repo import (
    FamilyDigest,
    FamilyHit,
    FamilyMatch,
    FamilySearchFilters,
    FamilySearchResult,
    InSessionSearchResult,
    SearchCoverage,
)
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import (
    _KNOWN_TELEMETRY_EDGE_RELS,
    _KNOWN_TELEMETRY_TOOLS,
    _UNKNOWN_SHAPE_MAX_GROUPS,
    _UNKNOWN_SHAPE_MAX_KEY_CHARS,
    MAX_DIFF_PREVIEW_CHARS,
    MAX_EDGES_PER_BATCH,
    MAX_SUMMARY_BLOCKS,
    MAX_SUMMARY_BLOCKS_DIFF_CHARS,
    MAX_SUMMARY_BLOCKS_TEXT_CHARS,
    MAX_SUMMARY_LINEAGE_CHARS,
    MAX_SUMMARY_TEXT_CHARS,
    MIN_SUMMARY_BLOCK_DIFF_CHARS,
    MIN_SUMMARY_BLOCK_TEXT_CHARS,
    EventUpload,
    _bound_event_payload,
    _claude_content_block,
    _edit_diff_preview,
    _summarize_tool_input,
    reset_branch_cache,
    telemetry_read_router,
    telemetry_router,
)
from neura.server.middleware import (
    GzipRequestMiddleware,
    RequestBodyLimitMiddleware,
    _DecompressedBodyTooLargeError,
    _inflate_bounded,
)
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
    session_text: object | None = None,
    digests: object | None = None,
    productivity: object | None = None,
    user: _U | None | Any = _UNSET,
    user_repo: object | None = None,
    auth: bool = True,
) -> TestClient:
    """Build a telemetry app around stub repositories.

    ``user_repo`` defaults to ``None`` — an unwired context, so
    ``_is_org_admin`` fails closed to False. Pass :func:`_fake_user_repo`
    to make a caller an admin for the routes that gate on it.
    """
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
        telemetry_session_text_repo=session_text,
        telemetry_session_digest_repo=digests,
        productivity_repo=productivity,
        telemetry_agg_repo=agg,
        database_view_repo=database_views,
        user_repo=user_repo,
    )
    return TestClient(app)


def _fake_user_repo(row: _U | None) -> AsyncMock:
    """A ``ctx.user_repo`` stand-in whose ``get_by_id`` returns *row*.

    ``_is_org_admin`` resolves the role from the database row keyed by
    the signed user id, never from ``request.state.user`` — so a test
    that wants an admin has to say so here.
    """
    repo = AsyncMock()
    repo.get_by_id.return_value = row
    return repo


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

    def test_multi_member_gzip_body_inflates_whole(self) -> None:
        """Concatenated gzip members must round-trip like a single member.

        ``gzip.decompress`` handled multi-member streams; a bare
        ``zlib.decompressobj`` stops at the first member's trailer and
        parks the rest in ``unused_data``. Go's ``gzip.Writer`` emits
        exactly this shape when a pooled writer is ``Reset`` per chunk,
        and so does any intermediary that re-frames the stream. Dropping
        the tail 422s a batch the daemon re-reads from the same JSONL
        offset forever — and if a member boundary lands on a
        JSON-complete prefix, silently discards the rest at 200.
        """
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)
        app = FastAPI()
        app.add_middleware(GzipRequestMiddleware)
        app.include_router(telemetry_router)
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        app.state.ctx = SimpleNamespace(
            telemetry_session_repo=sessions,
            telemetry_event_repo=events,
        )

        class UserMiddleware(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = _U()
                return await call_next(request)

        app.add_middleware(UserMiddleware)
        client = TestClient(app)
        body = {
            "events": [
                _ev("sess-A", "kMM0", tool="codex"),
                _ev("sess-A", "kMM1", tool="codex", offset_min=1),
            ]
        }
        encoded = json.dumps(body).encode()
        mid = len(encoded) // 2
        multi = gzip.compress(encoded[:mid]) + gzip.compress(encoded[mid:])
        # Sanity: the stdlib one-shot this replaced accepts it.
        assert gzip.decompress(multi) == encoded

        r = client.post(
            "/api/telemetry/events",
            content=multi,
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["accepted"] == 2

    def test_inflate_bounded_handles_members_and_still_caps(self) -> None:
        """Unit-level: member restart, parity with ``gzip``, cap across members."""
        assert _inflate_bounded(gzip.compress(b"abc"), max_bytes=1024) == b"abc"
        three = gzip.compress(b"a") + gzip.compress(b"b") + gzip.compress(b"c")
        assert _inflate_bounded(three, max_bytes=1024) == b"abc"

        # A truncated member is still an error, as it was before.
        with pytest.raises((zlib.error, OSError)):
            _inflate_bounded(gzip.compress(b"abc")[:-8], max_bytes=1024)
        # So is trailing non-gzip garbage — ``gzip.decompress`` raises too.
        with pytest.raises((zlib.error, OSError)):
            _inflate_bounded(gzip.compress(b"abc") + b"notgzip", max_bytes=1024)

        # The cap is on total output, not per member.
        bomb = gzip.compress(b"0" * 200_000) * 4
        with pytest.raises(_DecompressedBodyTooLargeError):
            _inflate_bounded(bomb, max_bytes=250_000)

    def test_inflate_bounded_skips_nul_padding_like_gzip_does(self) -> None:
        """NUL padding between/after members must not turn a valid body into a 400.

        Block-oriented writers pad a gzip member out to a boundary, and
        ``gzip.decompress`` strips that padding (CPython:
        ``data = do.unused_data[8:].lstrip(b"\\x00")``). A conforming
        client does not replay a 4xx (docs/telemetry-analytics.md §7.2),
        so a padded-but-valid batch rejected here is a batch lost.
        """
        padded = gzip.compress(b"abc") + b"\x00" * 16
        assert gzip.decompress(padded) == b"abc"
        assert _inflate_bounded(padded, max_bytes=1024) == b"abc"

        between = gzip.compress(b"ab") + b"\x00" * 8 + gzip.compress(b"cd")
        assert gzip.decompress(between) == b"abcd"
        assert _inflate_bounded(between, max_bytes=1024) == b"abcd"


def _gzip_bomb(*, chunks: int = 200, chunk_bytes: int = 1_000_000) -> bytes:
    """A small gzip stream that inflates to ``chunks * chunk_bytes``.

    Built incrementally so the *test* never holds 200 MB either — the
    point is to prove the server refuses to.
    """
    comp = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    out = bytearray()
    for _ in range(chunks):
        out.extend(comp.compress(b"0" * chunk_bytes))
    out.extend(comp.flush())
    return bytes(out)


def _ingest_client(
    *,
    sessions: object | None = None,
    events: object | None = None,
    middlewares: tuple[tuple[type, dict[str, Any]], ...] = (),
) -> TestClient:
    """A telemetry-ingest client with real ASGI middleware wrapped around it.

    ``_client`` deliberately skips the middleware stack; the bound-checking
    tests need it, and need it in the same order ``main.py`` registers it.
    """
    app = FastAPI()
    for cls, kwargs in middlewares:
        app.add_middleware(cls, **kwargs)
    app.include_router(telemetry_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.state.ctx = SimpleNamespace(
        telemetry_session_repo=sessions,
        telemetry_event_repo=events,
    )

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = _U()
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    return TestClient(app)


class TestIngestBodyBounds:
    """Wire/decompressed byte caps (Project 031 Phase 1C, docs §7.2)."""

    def test_gzip_bomb_rejected_before_the_repo_is_touched(self) -> None:
        events = AsyncMock()
        client = _ingest_client(
            events=events,
            middlewares=((GzipRequestMiddleware, {}),),
        )
        cap = get_settings().TELEMETRY_MAX_DECOMPRESSED_BYTES
        r = client.post(
            "/api/telemetry/events",
            content=_gzip_bomb(),
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r.status_code == 413, r.text
        assert str(cap) in r.text
        events.insert_batch.assert_not_awaited()

    def test_invalid_gzip_still_400s(self) -> None:
        events = AsyncMock()
        client = _ingest_client(events=events, middlewares=((GzipRequestMiddleware, {}),))
        r = client.post(
            "/api/telemetry/events",
            content=b"not gzip at all",
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        assert r.status_code == 400
        events.insert_batch.assert_not_awaited()

    def test_oversized_plain_body_rejected(self) -> None:
        events = AsyncMock()
        client = _ingest_client(
            events=events,
            middlewares=((RequestBodyLimitMiddleware, {"max_bytes": 1024}),),
        )
        r = client.post(
            "/api/telemetry/events",
            content=b"x" * 4096,
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 413, r.text
        assert "1024" in r.text
        events.insert_batch.assert_not_awaited()

    def test_lying_content_length_rejected_without_reading_the_body(self) -> None:
        events = AsyncMock()
        client = _ingest_client(
            events=events,
            middlewares=((RequestBodyLimitMiddleware, {"max_bytes": 1024}),),
        )
        r = client.post(
            "/api/telemetry/events",
            content=b"{}",
            headers={"Content-Type": "application/json", "Content-Length": "999999"},
        )
        assert r.status_code == 413, r.text
        events.insert_batch.assert_not_awaited()

    def test_chunked_body_with_no_content_length_still_bounded(self) -> None:
        events = AsyncMock()
        client = _ingest_client(
            events=events,
            middlewares=((RequestBodyLimitMiddleware, {"max_bytes": 1024}),),
        )

        def _stream():
            for _ in range(8):
                yield b"x" * 512

        r = client.post(
            "/api/telemetry/events",
            content=_stream(),
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code == 413, r.text
        events.insert_batch.assert_not_awaited()

    def test_non_telemetry_path_is_not_buffered(self) -> None:
        """The cap is path-scoped so document/S3 uploads stay untouched."""
        app = FastAPI()
        app.add_middleware(RequestBodyLimitMiddleware, max_bytes=16)

        @app.post("/api/documents/upload")
        async def _upload(request: Request) -> dict[str, int]:
            return {"size": len(await request.body())}

        client = TestClient(app)
        r = client.post("/api/documents/upload", content=b"y" * 4096)
        assert r.status_code == 200
        assert r.json() == {"size": 4096}

    def test_valid_gzip_under_the_caps_round_trips_through_both(self) -> None:
        sessions = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "codex",
            "external_session_id": "sess-A",
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        # Same registration order as main.py: the byte cap is added last, so
        # it runs outermost and sees the compressed bytes.
        client = _ingest_client(
            sessions=sessions,
            events=events,
            middlewares=(
                (GzipRequestMiddleware, {}),
                (RequestBodyLimitMiddleware, {"max_bytes": 32 * 1024 * 1024}),
            ),
        )
        body = {"events": [_ev("sess-A", "kGZ1", tool="codex")]}
        r = client.post(
            "/api/telemetry/events",
            content=gzip.compress(json.dumps(body).encode()),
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
            "truncated": 0,  # nothing here was over the per-event payload cap
            "rejected": 0,  # every tool is one the substrate can store
            "edges_dropped": 0,  # no edges supplied
            "edges_rejected": 0,  # ... so none had an unstorable tool/rel either
            "sessions": {"sess-A": "internal-A", "sess-B": "internal-B"},
            "session_keys": {
                "claude:sess-A": "internal-A",
                "claude:sess-B": "internal-B",
            },
            "commits": 0,  # no git_commit events in the batch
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
        # The batch's sessions are re-rooted once, right after the upserts.
        sessions.refresh_lineage_roots.assert_awaited_once()
        assert sorted(sessions.refresh_lineage_roots.await_args.args[0]) == [
            "internal-A",
            "internal-B",
        ]

    def test_a_failed_re_root_never_fails_the_upload(self) -> None:
        sessions = AsyncMock()
        events = AsyncMock()
        sessions.upsert.return_value = {
            "id": "internal-A",
            "user_id": "user-1",
            "tool": "claude",
            "external_session_id": "sess-A",
        }
        sessions.refresh_lineage_roots.side_effect = RuntimeError("deadlock detected")
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        r = client.post("/api/telemetry/events", json={"events": [_ev("sess-A", "k0")]})

        assert r.status_code == 200, r.text
        events.insert_batch.assert_awaited_once()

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

    def test_claude_workflow_journal_batch_is_a_workflow_run(self) -> None:
        """A ``wf_<id>`` journal batch is a workflow run; its agents' transcripts are not.

        The daemon ships ``journal.jsonl`` lines verbatim as ``raw_event``
        under the workflow directory's name, and each ``agent-<id>.jsonl``
        beside it under the agent id. Only the first is re-kinded.
        """
        sessions = AsyncMock()
        sessions.upsert.side_effect = lambda **kw: {
            "id": "internal-" + kw["external_session_id"],
            "user_id": "user-1",
            "tool": kw["tool"],
            "external_session_id": kw["external_session_id"],
        }
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=5, deduped=0)
        journal = [
            {"type": "launched"},
            {"type": "started", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d"},
            {"type": "result", "key": "v2:59f1", "agentId": "acaefc5d3f2b4404d", "result": "ok"},
            {"type": "failed", "key": "v2:4627", "agentId": "a36e6a450dd882d45"},
        ]
        agent_line = {
            "type": "user",
            "isSidechain": True,
            "agentId": "acaefc5d3f2b4404d",
            "sessionId": "bed5f243-bc78-4ac4-81eb-f9514597b3eb",
            "uuid": "0b0c0d0e-0000-4000-8000-000000000001",
            "userType": "external",
            "message": {"role": "user", "content": "Build the thing."},
        }
        body_events = [
            _ev("wf_00e559de-19a", f"kW{i}", type="raw_event", offset_min=i, payload=line)
            for i, line in enumerate(journal)
        ]
        body_events.append(_ev("acaefc5d3f2b4404d", "kG0", payload=agent_line))

        r = _client(sessions=sessions, events=events).post(
            "/api/telemetry/events", json={"events": body_events}
        )

        assert r.status_code == 200, r.text
        idents = {
            c.kwargs["external_session_id"]: c.kwargs["identity"]
            for c in sessions.upsert.await_args_list
        }
        assert idents["wf_00e559de-19a"]["kind"] == "workflow_run"
        assert idents["wf_00e559de-19a"]["parent_external_id"] is None
        # The agent transcript keeps today's identity: parent named, kind untouched.
        assert idents["acaefc5d3f2b4404d"]["kind"] == "human_root"
        assert idents["acaefc5d3f2b4404d"]["parent_external_id"] == agent_line["sessionId"]
        # Nothing in a journal names a parent, so no edge touches the run;
        # the agent transcript still draws its sidechain edge to its parent.
        edges = [c.kwargs for c in sessions.upsert_edge.await_args_list]
        assert not any(
            "wf_00e559de-19a" in (e["src_external_id"], e["dst_external_id"]) for e in edges
        )
        assert {(e["src_external_id"], e["dst_external_id"], e["rel"]) for e in edges} == {
            (agent_line["sessionId"], "acaefc5d3f2b4404d", "sidechain")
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
    **fact: object,
) -> dict:
    """A repo row as ``list_for_user`` returns it.

    The ``telemetry_fact_sessions`` rollup columns default to None (no
    fact row) — pass e.g. ``interruption_count=2`` to simulate one.
    """
    row = {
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
        "duration_sec": None,
        "user_turn_count": None,
        "tool_calls": None,
        "hook_block_count": None,
        "tool_denial_count": None,
        "interruption_count": None,
        "stuck_loop_detected": None,
        "child_count": 0,
    }
    row.update(fact)
    return row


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
        # Exact on purpose: a new summary key has to be added here
        # deliberately. Widened (not loosened) for the row anatomy —
        # duration / turns / tool calls / errors / children / outcome — and
        # again for the canonical-repo match the row's label needs, for
        # the owner a team-scoped list has to name, and for the family
        # digest's title / outcome the row shows in place of the prompt,
        # and for the orphan marker an agent run with no parent page carries.
        assert set(body["sessions"][0]) == {
            "id",
            "user_id",
            "owner_name",
            "digest_title",
            "digest_outcome",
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
            "github_issue",
            "repo_full_name",
            "repo_owner_canonical",
            "repo_matched",
            "duration_sec",
            "turn_count",
            "tool_call_count",
            "error_count",
            "stuck",
            "child_count",
            "outcome",
            "orphan_reason",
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

    def test_default_lists_family_roots_only(self) -> None:
        """Agent runs are never top-level rows unless a caller opts out.

        The default is what every client gets (the dashboard, MCP tools,
        scripts): the sessions people started, children folded under them.
        """
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions")

        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["roll_up_children"] is True
        assert kwargs["orphans"] is False
        assert kwargs["since"] is None
        assert kwargs["has_errors"] is False
        assert kwargs["has_issue_ref"] is False

    def test_roll_up_opt_out_lists_every_session_flat(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)

        # ``orphans`` means nothing on a flat list, so it is not forwarded.
        r = client.get("/api/telemetry/sessions?roll_up_children=false&orphans=true")

        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["roll_up_children"] is False
        assert kwargs["orphans"] is False

    def test_orphans_view_reaches_the_repository(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions?orphans=true")

        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["roll_up_children"] is True
        assert kwargs["orphans"] is True

    @pytest.mark.parametrize(
        ("row", "expected"),
        [
            # A session a person started: nothing to mark.
            ({"parent_listed": False}, None),
            # A child whose parent is on record lives on that parent's page.
            ({"parent_listed": True, "parent_external_id": "p"}, None),
            # Names a parent that was never uploaded.
            ({"parent_listed": False, "parent_external_id": "gone"}, "parent_not_captured"),
            # A subagent kind with no parent link at all.
            # A subagent kind naming no launcher at all: something started it.
            ({"parent_listed": False, "kind": "spawned_subagent"}, "automated"),
            # A quoted thread id or a fork is no launcher: a person's session.
            (
                {
                    "parent_listed": False,
                    "parent_external_id": "t",
                    "parent_via": "source_thread_id",
                },
                None,
            ),
            # A program started it and nothing links it to a session.
            ({"parent_listed": False, "originator": "codex_exec"}, "automated"),
            ({"parent_listed": False, "originator": "Claude Code"}, "automated"),
            # Codex Desktop is a person at a keyboard.
            ({"parent_listed": False, "originator": "Codex Desktop"}, None),
        ],
    )
    def test_rows_carry_the_orphan_reason(self, row: dict[str, Any], expected: str | None) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_for_user.return_value = [
            {
                "id": "s1",
                "user_id": "u1",
                "tool": "codex",
                "external_session_id": "ext",
                "started_at": t0,
                "last_event_at": t0,
                "cwd": "/repo",
                "repo_owner": None,
                "repo_name": None,
                "branch": None,
                "created_at": t0,
                **row,
            }
        ]
        client = _client(sessions=sessions)

        for view in ("summary", "full"):
            r = client.get(f"/api/telemetry/sessions?view={view}&roll_up_children=false")
            assert r.status_code == 200
            assert r.json()["sessions"][0]["orphan_reason"] == expected, view

    def test_facet_params_reach_the_repository(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        client = _client(sessions=sessions)

        r = client.get(
            "/api/telemetry/sessions"
            "?roll_up_children=true&since=2026-05-01T00:00:00Z"
            "&has_errors=true&has_issue_ref=true"
        )

        assert r.status_code == 200
        kwargs = sessions.list_for_user.await_args.kwargs
        assert kwargs["roll_up_children"] is True
        assert kwargs["since"] == datetime(2026, 5, 1, tzinfo=UTC)
        assert kwargs["has_errors"] is True
        assert kwargs["has_issue_ref"] is True

    @pytest.mark.parametrize(
        ("fact", "age", "expected"),
        [
            # 1. A stuck loop wins over everything else.
            (
                {"stuck_loop_detected": True, "interruption_count": 3},
                timedelta(days=2),
                "stuck",
            ),
            # 2. Recent activity ⇒ still running.
            ({"user_turn_count": 4}, timedelta(minutes=1), "active"),
            # 3. Cold + interrupted.
            ({"interruption_count": 2}, timedelta(days=2), "interrupted"),
            # 4. Cold, clean ⇒ ended (never "completed": unknowable).
            ({"user_turn_count": 9, "interruption_count": 0}, timedelta(days=2), "ended"),
            # 5. No fact row at all ⇒ no pill.
            ({}, timedelta(minutes=1), None),
        ],
    )
    def test_outcome_is_derived_not_read(
        self, fact: dict, age: timedelta, expected: str | None
    ) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = [
            _session_row(id="s1", last_event_at=datetime.now(UTC) - age, **fact)
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions?limit=10")

        assert r.status_code == 200
        assert r.json()["sessions"][0]["outcome"] == expected

    def test_error_count_sums_hook_blocks_and_tool_denials(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = [
            _session_row(
                id="s1",
                last_event_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
                hook_block_count=2,
                tool_denial_count=3,
                stuck_loop_detected=False,
            )
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions?limit=10")

        row = r.json()["sessions"][0]
        assert row["error_count"] == 5
        assert row["stuck"] is False

    def test_rollup_fields_surface_on_summary_rows(self) -> None:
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
                "github_issue": "abhirupghosh/neura#7",
                "duration_sec": 900,
                "user_turn_count": 12,
                "tool_calls": 40,
                "hook_block_count": 1,
                "tool_denial_count": 0,
                "interruption_count": 0,
                "stuck_loop_detected": False,
                "child_count": 3,
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions?limit=10&view=summary")

        row = r.json()["sessions"][0]
        assert row["child_count"] == 3
        assert row["duration_sec"] == 900
        assert row["turn_count"] == 12
        assert row["tool_call_count"] == 40
        assert row["error_count"] == 1
        assert row["github_issue"] == "abhirupghosh/neura#7"
        assert row["outcome"] == "ended"


# ---------------------------------------------------------------------------
# GET /sessions/search
# ---------------------------------------------------------------------------


def _family_hit(
    family_id: str,
    *matches: tuple[str, int, str],
    rank: float = 0.5,
    match_count: int | None = None,
) -> FamilyHit:
    """A repo-level family hit; ``matches`` are ``(session_id, seq, speaker)``."""
    t0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    return FamilyHit(
        family_root_session_id=family_id,
        best_rank=rank,
        match_count=match_count if match_count is not None else len(matches),
        session_count=len({m[0] for m in matches}),
        last_match_at=t0,
        matches=[
            FamilyMatch(
                session_id=sid,
                seq=seq,
                unit_index=0,
                speaker=speaker,
                occurred_at=t0,
                rank=rank,
                snippet="please inspect the alembic lock",
                highlights=[(7, 7)],
                event_id=f"evt-{sid}-{seq}",
                event_type="user_message",
            )
            for sid, seq, speaker in matches
        ],
    )


def _summary(id: str, *, user_id: str = "user-1", **extra: object) -> dict:  # noqa: A002
    t0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    return {
        "id": id,
        "user_id": user_id,
        "tool": "claude",
        "external_session_id": f"ext-{id}",
        "started_at": t0,
        "last_event_at": t0,
        "cwd": "/repo",
        "repo_owner": "abhirupghosh",
        "repo_name": "neura",
        "branch": "main",
        "kind": "human_root",
        "nick": None,
        "parent_external_id": None,
        "first_prompt_preview": "fix the alembic lock",
        "hostname": "dev-mbp",
        **extra,
    }


def _profiles_repo(names: dict[str, str]) -> AsyncMock:
    repo = AsyncMock()
    repo.list_profiles.return_value = [
        {"id": uid, "name": name, "email": f"{uid}@example.com"} for uid, name in names.items()
    ]
    return repo


class TestSearchSessionMessages:
    def test_rolls_up_to_families_with_owner_and_matches(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("root", ("child", 4, "parent_agent"), ("root", 2, "human"))],
            total=1,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("root", user_id="user-2"),
            _summary(
                "child",
                user_id="user-2",
                kind="spawned_subagent",
                parent_external_id="ext-root",
            ),
        ]
        client = _client(
            sessions=sessions,
            session_text=text,
            user_repo=_profiles_repo({"user-2": "Jordan"}),
        )

        r = client.get("/api/telemetry/sessions/search?q=alembic+lock&limit=10")

        assert r.status_code == 200
        body = r.json()
        assert body["body_scan"] == "complete"
        assert body["total"] == 1
        assert body["next_cursor"] is None
        (hit,) = body["hits"]
        # The family root labels the hit, owned by somebody else (team scope).
        assert hit["session"]["id"] == "root"
        assert hit["session"]["owner_name"] == "Jordan"
        assert hit["session"]["user_id"] == "user-2"
        assert hit["family_root_session_id"] == "root"
        assert hit["hostname"] == "dev-mbp"
        # The flat fields repeat the best match — which is in the subagent.
        assert hit["seq"] == 4
        assert hit["speaker"] == "parent_agent"
        assert hit["event_type"] == "user_message"
        assert hit["highlights"] == [{"offset": 7, "length": 7}]
        assert [m["session_id"] for m in hit["matches"]] == ["child", "root"]
        assert hit["matches"][0]["is_root"] is False
        assert hit["matches"][0]["kind"] == "spawned_subagent"
        assert hit["matches"][0]["parent_external_id"] == "ext-root"
        assert hit["matches"][0]["unit_index"] == 0
        assert hit["matches"][1]["is_root"] is True
        assert hit["session_count"] == 2
        assert r.headers["x-neura-projection-mode"] == "sessions:family_search"

        kwargs = text.search_families.await_args.kwargs
        assert kwargs["query"] == "alembic lock"
        assert kwargs["limit"] == 11
        assert kwargs["offset"] == 0
        # Default scope is the team: no owner predicate, no time window.
        assert kwargs["filters"] == FamilySearchFilters()

    def test_a_hit_in_an_agent_run_surfaces_as_its_root(self) -> None:
        """A provisional family root with a captured parent is lifted to the top.

        The text projection resolved the subagent as its own root because it
        was projected before its parent was uploaded. The session list never
        shows it, so search must not either: the hit is the parent's, and
        merges with the parent's own hit on the page.
        """
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[
                _family_hit("child", ("child", 4, "parent_agent"), rank=0.9),
                _family_hit("root", ("root", 2, "human"), rank=0.4),
            ],
            total=2,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("root", parent_listed=False),
            _summary(
                "child",
                kind="spawned_subagent",
                parent_external_id="ext-root",
                parent_listed=True,
                nick="explore",
            ),
        ]
        sessions.resolve_family_tops.return_value = {"child": "root"}
        client = _client(sessions=sessions, session_text=text)

        body = client.get("/api/telemetry/sessions/search?q=alembic").json()

        (hit,) = body["hits"]
        assert hit["session"]["id"] == "root"
        assert hit["family_root_session_id"] == "root"
        assert [m["session_id"] for m in hit["matches"]] == ["child", "root"]
        assert [m["is_root"] for m in hit["matches"]] == [False, True]
        assert hit["matches"][0]["nick"] == "explore"
        assert hit["match_count"] == 2
        assert hit["session_count"] == 2
        sessions.resolve_family_tops.assert_awaited_once_with(["child"])

    def test_the_roots_own_digest_labels_a_merged_hit(self) -> None:
        """A provisional family's digest never titles the real root."""
        stale = _family_hit("child", ("child", 4, "parent_agent"), rank=0.9)
        stale.digest = FamilyDigest(title="Stale child title", outcome="partial")
        native = _family_hit("root", ("root", 2, "human"), rank=0.4)
        native.digest = FamilyDigest(title="The real task", outcome="completed")
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[stale, native], total=2, scan="complete"
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("root", parent_listed=False),
            _summary("child", parent_external_id="ext-root", parent_listed=True),
        ]
        sessions.resolve_family_tops.return_value = {"child": "root"}
        client = _client(sessions=sessions, session_text=text)

        (hit,) = client.get("/api/telemetry/sessions/search?q=alembic").json()["hits"]

        assert hit["session"]["digest_title"] == "The real task"
        assert hit["digest"]["title"] == "The real task"

    def test_a_provisional_digest_alone_never_titles_the_root(self) -> None:
        stale = _family_hit("child", ("child", 4, "parent_agent"))
        stale.digest = FamilyDigest(title="Stale child title", outcome="partial")
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[stale], total=1, scan="complete"
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("root", parent_listed=False),
            _summary("child", parent_external_id="ext-root", parent_listed=True),
        ]
        sessions.resolve_family_tops.return_value = {"child": "root"}
        client = _client(sessions=sessions, session_text=text)

        (hit,) = client.get("/api/telemetry/sessions/search?q=alembic").json()["hits"]

        assert hit["session"]["id"] == "root"
        assert hit["session"]["digest_title"] is None

    def test_a_lifted_root_off_the_page_is_fetched(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("child", ("child", 4, "parent_agent"))],
            total=1,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.side_effect = [
            [_summary("child", parent_external_id="ext-top", parent_listed=True)],
            [_summary("top", parent_listed=False, first_prompt_preview="the real task")],
        ]
        sessions.resolve_family_tops.return_value = {"child": "top"}
        client = _client(sessions=sessions, session_text=text)

        body = client.get("/api/telemetry/sessions/search?q=alembic").json()

        (hit,) = body["hits"]
        assert hit["session"]["id"] == "top"
        assert hit["session"]["first_prompt_preview"] == "the real task"
        assert hit["matches"][0]["is_root"] is False
        assert sessions.list_summaries_by_ids.await_args_list[1].args == (["top"],)

    def test_a_failing_root_lift_keeps_the_page_as_ranked(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("child", ("child", 4, "parent_agent"))],
            total=1,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("child", parent_external_id="ext-top", parent_listed=True)
        ]
        sessions.resolve_family_tops.side_effect = RuntimeError("boom")
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/search?q=alembic")

        assert r.status_code == 200
        assert r.json()["hits"][0]["session"]["id"] == "child"

    def test_an_orphan_family_is_marked(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("exec", ("exec", 1, "human"))],
            total=1,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("exec", parent_listed=False, originator="codex_exec")
        ]
        client = _client(sessions=sessions, session_text=text)

        body = client.get("/api/telemetry/sessions/search?q=alembic").json()

        assert body["hits"][0]["session"]["orphan_reason"] == "automated"
        sessions.resolve_family_tops.assert_not_awaited()

    def test_scope_mine_filters_to_the_caller(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(hits=[], total=0, scan="complete")
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=drogo&scope=mine")

        assert r.status_code == 200
        assert text.search_families.await_args.kwargs["filters"].user_id == "user-1"

    def test_scope_mine_rejects_another_user(self) -> None:
        text = AsyncMock()
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=drogo&scope=mine&user_id=user-2")

        assert r.status_code == 400
        text.search_families.assert_not_awaited()

    def test_forwards_every_facet(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(hits=[], total=0, scan="complete")
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get(
            "/api/telemetry/sessions/search?q=drogo&user_id=user-2&repo_key=neura"
            "&branch=main&tool=codex&speaker=human&speaker=assistant"
            "&from=2026-09-01T00:00:00Z&to=2026-10-01T00:00:00Z&has_pr=true"
        )

        assert r.status_code == 200
        f = text.search_families.await_args.kwargs["filters"]
        assert f.user_id == "user-2"
        assert f.repo_name == "neura"
        assert f.repo_name_is_null is False
        assert f.branch == "main"
        assert f.tool == "codex"
        assert f.speakers == ("human", "assistant")
        assert f.since == datetime(2026, 9, 1, tzinfo=UTC)
        assert f.until == datetime(2026, 10, 1, tzinfo=UTC)
        assert f.has_pr is True

    def test_unattributed_repo_sentinel(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(hits=[], total=0, scan="complete")
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=drogo&repo_key=__none__")

        assert r.status_code == 200
        f = text.search_families.await_args.kwargs["filters"]
        assert f.repo_name is None
        assert f.repo_name_is_null is True

    def test_days_is_a_lower_bound_only_without_from(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(hits=[], total=0, scan="complete")
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=drogo&days=30")

        assert r.status_code == 200
        since = text.search_families.await_args.kwargs["filters"].since
        assert timedelta(days=29) < datetime.now(UTC) - since < timedelta(days=31)

    def test_rejects_unknown_speaker(self) -> None:
        client = _client(session_text=AsyncMock(), sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=drogo&speaker=tool_result")

        assert r.status_code == 422

    def test_offset_cursor_round_trip(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit(f"f{i}", (f"f{i}", 1, "assistant")) for i in range(3)],
            total=7,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [_summary(f"f{i}") for i in range(3)]
        client = _client(session_text=text, sessions=sessions)

        r = client.get("/api/telemetry/sessions/search?q=hello&limit=2")

        assert r.status_code == 200
        body = r.json()
        assert [h["session"]["id"] for h in body["hits"]] == ["f0", "f1"]
        assert body["next_cursor"] is not None
        assert body["total"] == 7

        r2 = client.get(
            f"/api/telemetry/sessions/search?q=hello&limit=2&cursor={body['next_cursor']}"
        )
        assert r2.status_code == 200
        assert text.search_families.await_args.kwargs["offset"] == 2

    def test_invalid_cursor_is_400(self) -> None:
        client = _client(session_text=AsyncMock(), sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=hello&cursor=bm90LWpzb24")

        assert r.status_code == 400

    @pytest.mark.parametrize("offset", [10_001, 10**30])
    def test_oversized_offset_cursor_is_400_not_500(self, offset: int) -> None:
        import base64

        cursor = base64.urlsafe_b64encode(json.dumps({"o": offset}).encode()).decode().rstrip("=")
        text = AsyncMock()
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get(f"/api/telemetry/sessions/search?q=hello&cursor={cursor}")

        assert r.status_code == 400
        assert "too large" in r.json()["detail"]
        text.search_families.assert_not_awaited()

    @pytest.mark.parametrize(
        "cursor",
        [
            "eyJvIjpJbmZpbml0eX0",  # {"o":Infinity}: int() raised OverflowError → 500
            "eyJvIjpOYU59",  # {"o":NaN}
            "eyJvIjoxZTMwfQ",  # {"o":1e30}
            "eyJvIjoyLjV9",  # {"o":2.5}
            "eyJvIjp0cnVlfQ",  # {"o":true}
            "eyJvIjoiNyJ9",  # {"o":"7"}
        ],
    )
    def test_non_integer_offset_cursor_is_400(self, cursor: str) -> None:
        text = AsyncMock()
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get(f"/api/telemetry/sessions/search?q=hello&cursor={cursor}")

        assert r.status_code == 400
        text.search_families.assert_not_awaited()

    def test_next_cursor_is_never_past_the_offset_cap(self) -> None:
        """The deepest page ends the list instead of minting a cursor that 400s."""
        from neura.server.api_telemetry import MAX_SEARCH_OFFSET, _encode_offset_cursor

        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit(f"f{i}", (f"f{i}", 1, "assistant")) for i in range(3)],
            total=MAX_SEARCH_OFFSET + 50,
            scan="complete",
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [_summary(f"f{i}") for i in range(3)]
        client = _client(session_text=text, sessions=sessions)
        cursor = _encode_offset_cursor(MAX_SEARCH_OFFSET - 1)

        r = client.get(f"/api/telemetry/sessions/search?q=hello&limit=2&cursor={cursor}")

        assert r.status_code == 200
        assert r.json()["next_cursor"] is None

    def test_rejects_unknown_tool(self) -> None:
        """A product name is not a tool id: 422 listing the ids, not an empty page."""
        text = AsyncMock()
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=hello&tool=Claude+Code")

        assert r.status_code == 422
        text.search_families.assert_not_awaited()

    def test_unknown_scope_never_widens_to_the_team(self) -> None:
        from neura.server.api_telemetry import _owner_filter

        assert _owner_filter("user-1", scope="mine", user_id=None) == "user-1"
        assert _owner_filter("user-1", scope="team", user_id=None) is None
        assert _owner_filter("user-1", scope="team", user_id="user-2") == "user-2"
        with pytest.raises(ValueError, match="Unknown transcript scope"):
            _owner_filter("user-1", scope="Mine", user_id=None)  # type: ignore[arg-type]

    def test_missing_root_falls_back_to_best_match_session(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("gone", ("child", 4, "assistant"))], total=1, scan="complete"
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [_summary("child")]
        client = _client(session_text=text, sessions=sessions)

        r = client.get("/api/telemetry/sessions/search?q=hello")

        (hit,) = r.json()["hits"]
        assert hit["session"]["id"] == "child"
        assert hit["family_root_session_id"] == "gone"

    def test_subject_is_redacted(self) -> None:
        token = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("root", ("root", 1, "human"))], total=1, scan="complete"
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("root", first_prompt_preview=f"use {token} to push")
        ]
        client = _client(session_text=text, sessions=sessions)

        r = client.get("/api/telemetry/sessions/search?q=push")

        subject = r.json()["hits"][0]["session"]["first_prompt_preview"]
        assert token not in subject
        assert "[REDACTED:" in subject

    def test_timed_out_scan_passes_through(self) -> None:
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(hits=[], total=0, scan="timed_out")
        sessions = AsyncMock()
        client = _client(session_text=text, sessions=sessions)

        r = client.get("/api/telemetry/sessions/search?q=the+fix")

        assert r.status_code == 200
        assert r.json()["body_scan"] == "timed_out"
        sessions.list_summaries_by_ids.assert_not_awaited()

    def test_partial_scan_and_coverage_pass_through(self) -> None:
        through = datetime(2026, 10, 4, 9, 57, tzinfo=UTC)
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[],
            total=0,
            scan="partial",
            coverage=SearchCoverage(
                stale_sessions=7, pending_sessions=2, indexed_through=through, stale_digests=4
            ),
            capped=True,
        )
        client = _client(session_text=text, sessions=AsyncMock())

        r = client.get("/api/telemetry/sessions/search?q=the+fix")

        assert r.status_code == 200
        body = r.json()
        assert (body["body_scan"], body["stale_sessions"]) == ("partial", 7)
        assert body["pending_sessions"] == 2
        assert datetime.fromisoformat(body["indexed_through"]) == through
        assert body["capped"] is True and body["stale_digests"] == 4

    def test_inactive_caller_is_403(self) -> None:
        text = AsyncMock()
        client = _client(session_text=text, sessions=AsyncMock(), user=_U(is_active=False))

        r = client.get("/api/telemetry/sessions/search?q=hello")

        assert r.status_code == 403
        text.search_families.assert_not_awaited()


class TestListTeam:
    def test_lists_session_owners_and_skips_accounts_with_none(self) -> None:
        users = AsyncMock()
        users.list_active_profiles.return_value = [
            {"id": "user-1", "name": "Abhirup", "email": "a@example.com"},
            {"id": "user-2", "name": "", "email": "jordan@example.com"},
            {"id": "user-3", "name": "Audit", "email": "codex-e2e-1@example.com"},
        ]
        sessions = AsyncMock()
        sessions.list_owner_ids.return_value = ["user-1", "user-2"]
        client = _client(user_repo=users, sessions=sessions)

        r = client.get("/api/telemetry/team")

        assert r.status_code == 200
        assert r.json()["members"] == [
            {"user_id": "user-1", "name": "Abhirup"},
            {"user_id": "user-2", "name": "jordan"},
        ]

    def test_no_user_repo_is_503_not_an_empty_team(self) -> None:
        r = _client().get("/api/telemetry/team")

        assert r.status_code == 503
        assert "members" not in r.json()

    def test_no_session_repo_is_503_not_the_unfiltered_roster(self) -> None:
        users = AsyncMock()
        users.list_active_profiles.return_value = [
            {"id": "user-1", "name": "Abhirup", "email": "a@example.com"},
        ]
        r = _client(user_repo=users).get("/api/telemetry/team")

        assert r.status_code == 503
        assert "members" not in r.json()
        users.list_active_profiles.assert_not_awaited()

    def test_lookup_failure_is_503_not_an_empty_team(self) -> None:
        users = AsyncMock()
        users.list_active_profiles.side_effect = RuntimeError("main db down")
        sessions = AsyncMock()
        sessions.list_owner_ids.return_value = ["user-1"]
        client = _client(user_repo=users, sessions=sessions)

        r = client.get("/api/telemetry/team")

        assert r.status_code == 503
        assert "main db down" not in r.text

    def test_owner_lookup_failure_is_503_not_an_empty_team(self) -> None:
        users = AsyncMock()
        users.list_active_profiles.return_value = [
            {"id": "user-1", "name": "Abhirup", "email": "a@example.com"},
        ]
        sessions = AsyncMock()
        sessions.list_owner_ids.side_effect = RuntimeError("telemetry down")
        client = _client(user_repo=users, sessions=sessions)

        r = client.get("/api/telemetry/team")

        assert r.status_code == 503
        assert "telemetry down" not in r.text


# ---------------------------------------------------------------------------
# GET /sessions/{id}
# ---------------------------------------------------------------------------


class TestGetSession:
    def test_returns_owned_session(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.get.return_value = _session_row(id="s1", last_event_at=t0)
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1")

        assert r.status_code == 200
        assert r.json()["id"] == "s1"
        sessions.get.assert_awaited_once_with("s1")

    def test_includes_on_host_resume_and_tailnet_sources(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        row = _session_row(
            id="s1", last_event_at=t0, tool="grok", ext_id="01a00854-96cc-7481-91a3-4ba2e03ae6fa"
        )
        row["hostname"] = "devbox"
        sessions.get.return_value = row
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

    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/missing-uuid")

        assert r.status_code == 404

    def test_carries_repo_source_and_the_repos_it_also_touched(self) -> None:
        sessions = AsyncMock()
        row = _session_row(id="s1", last_event_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC))
        row["repo_source"] = "jev"
        sessions.get.return_value = row
        sessions.list_session_repos.return_value = [
            {
                "repo_owner": "",
                "repo_name": "neura-frontend",
                "role": "extra",
                "source": "path_prefix",
                "confidence": None,
            },
            {
                "repo_owner": "abhirupghosh",
                "repo_name": "UI",
                "role": "secondary",
                "source": "jev",
                "confidence": 0.81,
            },
        ]
        client = _client(sessions=sessions)

        body = client.get("/api/telemetry/sessions/s1").json()

        assert body["repo_source"] == "jev"
        assert body["also_touched"] == [
            {
                "repo_owner": None,
                "repo_name": "neura-frontend",
                "role": "extra",
                "source": "path_prefix",
                "confidence": None,
            },
            {
                "repo_owner": "abhirupghosh",
                "repo_name": "UI",
                "role": "secondary",
                "source": "jev",
                "confidence": 0.81,
            },
        ]
        sessions.list_session_repos.assert_awaited_once_with("s1")

    def test_also_touched_failure_never_fails_the_read(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        )
        sessions.list_session_repos.side_effect = RuntimeError("db down")
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1")

        assert r.status_code == 200 and r.json()["also_touched"] == []


# ---------------------------------------------------------------------------
# GET /sessions/{id}/tree
# ---------------------------------------------------------------------------


class TestGetSessionTree:
    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/missing-uuid/tree")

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
        sessions.get.return_value = child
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

    def test_an_orphan_has_no_ancestors_and_says_why(self) -> None:
        """A direct link to an agent run whose parent was never uploaded.

        The page still opens (it is reachable from the orphans view and from
        search); it has no parent to lead back to, so it says why instead.
        """
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        orphan = _session_row(id="lost", ext_id="ext-lost", last_event_at=t0) | {
            "kind": "spawned_subagent",
            "nick": "explore",
            "parent_external_id": "ext-never-uploaded",
            "parent_listed": False,
        }
        kid = _session_row(id="kid", ext_id="ext-kid", last_event_at=t0) | {
            "kind": "spawned_subagent",
            "parent_external_id": "ext-lost",
            "parent_listed": True,
        }
        sessions = AsyncMock()
        sessions.get.return_value = orphan
        sessions.get_by_external.return_value = None
        sessions.list_children.return_value = [kid]

        body = _client(sessions=sessions).get("/api/telemetry/sessions/lost/tree").json()

        assert body["ancestors"] == []
        assert body["session"]["orphan_reason"] == "parent_not_captured"
        # Its own children hang under it as on any parent page.
        assert [node["session"]["id"] for node in body["children"]] == ["kid"]
        assert body["children"][0]["session"]["orphan_reason"] is None


# ---------------------------------------------------------------------------
# GET /sessions/{id}/files
# ---------------------------------------------------------------------------


class TestListSessionFiles:
    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/missing-uuid/files")

        assert r.status_code == 404
        sessions.list_file_hotspots.assert_not_awaited()

    def test_returns_ranked_hotspots(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(id="s1", last_event_at=t0)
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
        sessions.get.return_value = _session_row(id="s1", last_event_at=t0)
        sessions.list_file_hotspots.side_effect = RuntimeError("timescale timeout")
        client = _client(sessions=sessions)

        with pytest.raises(RuntimeError, match="timescale timeout"):
            client.get("/api/telemetry/sessions/s1/files")


class TestListSessionMemory:
    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/missing-uuid/memory")

        assert r.status_code == 404
        sessions.list_session_memory.assert_not_awaited()

    def test_returns_memory_files_on_agent_path(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        row = _session_row(id="s1", last_event_at=t0, tool="claude")
        row["cwd"] = "/home/a/data/code/neura"
        sessions.get.return_value = row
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
    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        client = _client(sessions=sessions)
        r = client.get("/api/telemetry/sessions/missing-uuid/space")
        assert r.status_code == 404

    def test_builds_twin_trees(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(id="s1", last_event_at=t0)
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
        sessions.get.return_value = _session_row(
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
# Team read access (D2): any active user reads any user's transcripts
# ---------------------------------------------------------------------------

_GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"


def _other_users_session(**extra: object) -> dict:
    row = _session_row(id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC))
    row["user_id"] = "user-2"
    row.update(extra)
    return row


class TestTeamReadAccess:
    @pytest.fixture(autouse=True)
    def _clear_branch_cache(self):
        reset_branch_cache()
        yield
        reset_branch_cache()

    def test_list_defaults_to_the_callers_own_sessions(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        r = _client(sessions=sessions).get("/api/telemetry/sessions")
        assert r.status_code == 200
        assert sessions.list_for_user.await_args.kwargs["user_id"] == "user-1"

    def test_team_scope_lists_everyone_with_owner_names(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = [_other_users_session()]
        client = _client(sessions=sessions, user_repo=_profiles_repo({"user-2": "Jordan"}))

        r = client.get("/api/telemetry/sessions?scope=team&view=summary")

        assert r.status_code == 200
        assert sessions.list_for_user.await_args.kwargs["user_id"] is None
        row = r.json()["sessions"][0]
        assert row["user_id"] == "user-2"
        assert row["owner_name"] == "Jordan"

    def test_team_scope_narrows_to_one_owner(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = []
        r = _client(sessions=sessions).get("/api/telemetry/sessions?scope=team&user_id=user-2")
        assert r.status_code == 200
        assert sessions.list_for_user.await_args.kwargs["user_id"] == "user-2"

    def test_mine_scope_naming_someone_else_is_400(self) -> None:
        sessions = AsyncMock()
        r = _client(sessions=sessions).get("/api/telemetry/sessions?scope=mine&user_id=user-2")
        assert r.status_code == 400
        sessions.list_for_user.assert_not_awaited()

    def test_owner_name_lookup_failure_never_fails_the_list(self) -> None:
        sessions = AsyncMock()
        sessions.list_for_user.return_value = [_other_users_session()]
        users = AsyncMock()
        users.list_profiles.side_effect = RuntimeError("main db down")
        r = _client(sessions=sessions, user_repo=users).get("/api/telemetry/sessions?scope=team")
        assert r.status_code == 200
        assert r.json()["sessions"][0]["owner_name"] is None

    def test_repos_team_scope(self) -> None:
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = []
        r = _client(sessions=sessions).get("/api/telemetry/repos?scope=team")
        assert r.status_code == 200
        sessions.list_repos_for_user.assert_awaited_once_with(user_id=None)

    def test_repos_team_scope_counts_one_teammate(self) -> None:
        """The Person facet narrows the Repo facet's counts to that teammate."""
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = []
        r = _client(sessions=sessions).get("/api/telemetry/repos?scope=team&user_id=user-2")
        assert r.status_code == 200
        sessions.list_repos_for_user.assert_awaited_once_with(user_id="user-2")

    def test_repos_mine_scope_refuses_another_user(self) -> None:
        sessions = AsyncMock()
        r = _client(sessions=sessions).get("/api/telemetry/repos?scope=mine&user_id=user-2")
        assert r.status_code == 400
        sessions.list_repos_for_user.assert_not_awaited()

    def test_opens_another_users_session_with_owner_name(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(first_prompt_preview=f"push {_GHP}")
        client = _client(sessions=sessions, user_repo=_profiles_repo({"user-2": "Jordan"}))

        r = client.get("/api/telemetry/sessions/s1")

        assert r.status_code == 200
        body = r.json()
        assert body["user_id"] == "user-2"
        assert body["owner_name"] == "Jordan"
        assert _GHP not in body["first_prompt_preview"]

    def test_inactive_caller_reads_nothing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        r = _client(sessions=sessions, user=_U(is_active=False)).get("/api/telemetry/sessions/s1")
        assert r.status_code == 403
        sessions.get.assert_not_awaited()

    def test_unauthenticated_is_401(self) -> None:
        sessions = AsyncMock()
        r = _client(sessions=sessions, user=None).get("/api/telemetry/sessions/s1")
        assert r.status_code == 401

    def test_tree_walks_under_the_sessions_owner(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(parent_external_id="ext-root")
        sessions.get_by_external.return_value = None
        sessions.list_children.return_value = []

        r = _client(sessions=sessions).get("/api/telemetry/sessions/s1/tree")

        assert r.status_code == 200
        assert sessions.get_by_external.await_args.kwargs["user_id"] == "user-2"
        assert sessions.list_children.await_args.kwargs["user_id"] == "user-2"

    def test_side_tables_are_read_under_the_sessions_owner(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        sessions.list_file_hotspots.return_value = []
        sessions.list_session_memory.return_value = []
        sessions.list_space_touches.return_value = []
        client = _client(sessions=sessions)

        assert client.get("/api/telemetry/sessions/s1/files").status_code == 200
        assert client.get("/api/telemetry/sessions/s1/memory").status_code == 200
        assert client.get("/api/telemetry/sessions/s1/space").status_code == 200

        assert sessions.list_file_hotspots.await_args.kwargs["user_id"] == "user-2"
        assert sessions.list_session_memory.await_args.kwargs["user_id"] == "user-2"
        assert sessions.list_space_touches.await_args.kwargs["user_id"] == "user-2"

    def test_memory_content_is_redacted(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        sessions.list_session_memory.return_value = [
            {"locator": "CLAUDE.md", "content": f"GITHUB_TOKEN={_GHP}"}
        ]
        r = _client(sessions=sessions).get("/api/telemetry/sessions/s1/memory")
        content = r.json()["files"][0]["content"]
        assert _GHP not in content
        assert "[REDACTED:" in content

    @pytest.mark.parametrize("payload_mode", ["full", "summary"])
    def test_event_payloads_are_redacted_for_every_viewer(self, payload_mode: str) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": "evt-0",
                "session_id": "s1",
                "seq": 0,
                "type": "tool_result",
                "payload": {
                    "type": "user",
                    "uuid": "9f4c3a52-2f4e-4bb8-a1b9-0c6f5a1b2c3d",
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "toolu_01ABCdefGHIjklMNOpqrSTU",
                                "content": f"remote: https://x-access-token:{_GHP}@github.com/o/r",
                            }
                        ],
                    },
                },
                "occurred_at": t0,
                "ingested_at": t0,
            }
        ]
        client = _client(sessions=sessions, events=events)

        r = client.get(f"/api/telemetry/sessions/s1/events?payload_mode={payload_mode}")

        assert r.status_code == 200
        payload = r.json()["events"][0]["payload"]
        serialized = json.dumps(payload)
        assert _GHP not in serialized
        if payload_mode == "full":
            # Structure the reader threads on survives.
            assert payload["uuid"] == "9f4c3a52-2f4e-4bb8-a1b9-0c6f5a1b2c3d"
            block = payload["message"]["content"][0]
            assert block["tool_use_id"] == "toolu_01ABCdefGHIjklMNOpqrSTU"
            assert "[REDACTED:" in block["content"]

    @staticmethod
    def _one_event(payload: dict) -> AsyncMock:
        events = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        events.list_for_session.return_value = [
            {
                "id": "evt-0",
                "session_id": "s1",
                "seq": 0,
                "type": "assistant_message",
                "payload": payload,
                "occurred_at": t0,
                "ingested_at": t0,
            }
        ]
        return events

    @pytest.mark.parametrize("secret", [_GHP, "a1b2c3d4" * 8])
    def test_summary_redacts_a_secret_straddling_the_cut(self, secret: str) -> None:
        """Clipped first, a token is too short for its pattern and its prefix leaks."""
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        # The secret starts 16 characters before the 500-character cut.
        lead = "x" * (MAX_SUMMARY_TEXT_CHARS - 30) + " api token "
        text = f"{lead}{secret} and then more words after it"
        events = self._one_event(
            {"type": "assistant", "message": {"role": "assistant", "content": text}}
        )
        r = _client(sessions=sessions, events=events).get(
            "/api/telemetry/sessions/s1/events?payload_mode=summary"
        )
        assert r.status_code == 200
        serialized = json.dumps(r.json()["events"][0]["payload"])
        assert "x" * 100 in serialized  # the clipped text is in the summary
        assert secret[:10] not in serialized
        assert secret[4:14] not in serialized

    def test_summary_diff_preview_redacts_across_its_cap(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        # The token starts 26 characters before the diff-preview cap.
        new = "y" * (MAX_DIFF_PREVIEW_CHARS - 40) + f" pushed {_GHP}"
        events = self._one_event(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_01",
                            "name": "Edit",
                            "input": {"file_path": "a.py", "old_string": "x", "new_string": new},
                        }
                    ],
                },
            }
        )
        r = _client(sessions=sessions, events=events).get(
            "/api/telemetry/sessions/s1/events?payload_mode=summary"
        )
        serialized = json.dumps(r.json()["events"][0]["payload"])
        assert "diff_preview" in serialized
        assert _GHP[:10] not in serialized

    def test_summary_diff_preview_redacts_a_removed_assignment(self) -> None:
        """A ``-`` glued to a column-0 ``DB_PASSWORD=…`` must not shield the old value."""
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        events = self._one_event(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "toolu_01",
                            "name": "Edit",
                            "input": {
                                "file_path": ".env",
                                "old_string": "DEBUG=1\nDB_PASSWORD=Hunter2pass99xx",
                                "new_string": "DEBUG=1\nDB_PASSWORD=Rotated7secret42zz",
                            },
                        }
                    ],
                },
            }
        )
        r = _client(sessions=sessions, events=events).get(
            "/api/telemetry/sessions/s1/events?payload_mode=summary"
        )
        assert r.status_code == 200
        serialized = json.dumps(r.json()["events"][0]["payload"])
        assert "diff_preview" in serialized
        assert "Hunter2pass99xx" not in serialized
        assert "Rotated7secret42zz" not in serialized
        assert "-DB_PASSWORD=[REDACTED:" in serialized

    @pytest.mark.parametrize("payload_mode", ["full", "summary"])
    def test_truncated_preview_drops_a_token_cut_raw_at_ingest(self, payload_mode: str) -> None:
        """A marker stored before ingest redacted first ends inside a token."""
        from neura.server.api_telemetry import _TRUNCATION_PREVIEW_CHARS

        # The raw cut lands 12 characters into the token.
        tail = " my token "
        lead = '{"text": "' + "w" * (_TRUNCATION_PREVIEW_CHARS - 12 - 10 - len(tail)) + tail
        preview = (lead + _GHP)[:_TRUNCATION_PREVIEW_CHARS]
        assert preview.endswith(" my token " + _GHP[:12])
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        events = self._one_event(
            {
                "type": "assistant",
                "_neura_truncated": True,
                "_neura_original_bytes": 2_000_000,
                "_neura_truncated_at": 1_048_576,
                "_neura_truncated_preview": preview,
            }
        )
        r = _client(sessions=sessions, events=events).get(
            f"/api/telemetry/sessions/s1/events?payload_mode={payload_mode}"
        )
        assert r.status_code == 200
        serialized = json.dumps(r.json()["events"][0]["payload"])
        assert _GHP[:6] not in serialized

    def test_full_payload_pages_are_clamped(self) -> None:
        from neura.server.api_telemetry import MAX_FULL_EVENTS_LIMIT

        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        events = self._one_event({"text": "hi"})
        client = _client(sessions=sessions, events=events)

        client.get("/api/telemetry/sessions/s1/events?payload_mode=full&limit=500")
        assert events.list_for_session.await_args.kwargs["limit"] == MAX_FULL_EVENTS_LIMIT + 1
        client.get("/api/telemetry/sessions/s1/events?payload_mode=summary&limit=500")
        assert events.list_for_session.await_args.kwargs["limit"] == 501

    def test_stored_subject_cut_inside_a_token_loses_the_partial_word(self) -> None:
        """Rows stored raw-cut at 180 chars can end in a token too short to match."""
        from neura.telemetry.chat_network import SUBJECT_PREVIEW_CHARS

        hex64 = "a1b2c3d4" * 8
        lead = "please rotate the neura api token now and paste it below: "
        stored = (lead + "w " * 60)[: SUBJECT_PREVIEW_CHARS - 30] + " " + hex64
        stored = stored[:SUBJECT_PREVIEW_CHARS]
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session() | {"first_prompt_preview": stored}
        r = _client(sessions=sessions).get("/api/telemetry/sessions/s1")
        subject = r.json()["first_prompt_preview"]
        assert hex64[:20] not in subject
        assert subject.endswith("…")

    def test_legacy_collapsed_subject_loses_a_hex_token_that_was_alone_on_its_line(
        self,
    ) -> None:
        """Ingest collapsed whitespace before redacting, so a 64-hex token pasted
        on a line of its own reached the store mid-line in a long subject,
        where the contextual hex rule keeps it. Every teammate sees subjects."""
        from neura.telemetry.chat_network import SUBJECT_PREVIEW_CHARS

        hex64 = "9853b6c2" + "a1b2c3d4" * 7
        raw = (
            "Here are the notes for the deploy worker, read them all carefully "
            f"before starting the rollout please:\n{hex64}\nthanks a lot"
        )
        stored = " ".join(raw.split())[:SUBJECT_PREVIEW_CHARS]  # the legacy ingest
        assert hex64 in stored and len(stored.split()) > 12
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session() | {"first_prompt_preview": stored}
        r = _client(sessions=sessions).get("/api/telemetry/sessions/s1")
        subject = r.json()["first_prompt_preview"]
        assert hex64 not in subject
        assert "[REDACTED:hex_token]" in subject
        assert subject.startswith("Here are the notes")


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

    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        client = _client(sessions=sessions, events=AsyncMock())
        r = client.get("/api/telemetry/sessions/missing-uuid/events")
        assert r.status_code == 404

    def test_returns_events_with_no_more(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = []
        client = _client(sessions=sessions, events=events)

        r = client.get(
            "/api/telemetry/sessions/s1/events?event_type=tool_call&limit=25&payload_mode=summary"
        )

        assert r.status_code == 200
        events.list_for_session.assert_awaited_once_with(
            session_id="s1",
            after_seq=-1,
            event_type="tool_call",
            tool_class=None,
            speaker=None,
            agent_driven=False,
            limit=26,
        )

    def test_passes_tool_class_filter_to_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = []
        client = _client(sessions=sessions, events=events)

        r = client.get(
            "/api/telemetry/sessions/s1/events?tool_class=shell&limit=25&payload_mode=summary"
        )

        assert r.status_code == 200
        events.list_for_session.assert_awaited_once_with(
            session_id="s1",
            after_seq=-1,
            event_type=None,
            tool_class="shell",
            speaker=None,
            agent_driven=False,
            limit=26,
        )

    def test_passes_speaker_filter_to_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        events = AsyncMock()
        events.list_for_session.return_value = []
        client = _client(sessions=sessions, events=events)

        r = client.get(
            "/api/telemetry/sessions/s1/events?speaker=human&limit=25&payload_mode=summary"
        )

        assert r.status_code == 200
        events.list_for_session.assert_awaited_once_with(
            session_id="s1",
            after_seq=-1,
            event_type=None,
            tool_class=None,
            speaker="human",
            agent_driven=False,
            limit=26,
        )

    def test_event_row_includes_speaker(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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

    def test_event_row_carries_task_notification_speaker(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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
                "payload": {"text": "<task-notification><status>completed</status>"},
                "occurred_at": t0,
                "ingested_at": t0,
                "speaker": "task_notification",
            }
        ]
        client = _client(sessions=sessions, events=events)
        r = client.get("/api/telemetry/sessions/s1/events?speaker=task_notification&limit=10")
        assert r.status_code == 200
        assert r.json()["events"][0]["speaker"] == "task_notification"
        assert events.list_for_session.await_args.kwargs["speaker"] == "task_notification"

    def test_rejects_unknown_tool_class(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        client = _client(sessions=sessions, events=AsyncMock())

        r = client.get("/api/telemetry/sessions/s1/events?tool_class=not-real")

        assert r.status_code == 422

    def test_summary_payload_omits_large_raw_fields(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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
        # Exact equality is the point of this test: nothing but the
        # projected keys survives. ``blocks`` joined them when the
        # conversation reader needed per-block structure to pair a tool
        # call with its result.
        assert event["payload"] == {
            "_summary": True,
            "text": "[tool_use Bash]",
            "name": "Bash",
            "input_summary": "cmd=printf hello",
            "blocks": [{"type": "tool_use", "name": "Bash", "input_summary": "cmd=printf hello"}],
        }

    # -- structured blocks projection (Project 031, conversation reader) --

    def _blocks_client(self, payload: dict[str, object], event_type: str = "assistant_message"):
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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
                "type": event_type,
                "payload": payload,
                "occurred_at": t0,
                "ingested_at": t0,
            }
        ]
        return _client(sessions=sessions, events=events)

    def _summary_payload(
        self, payload: dict[str, object], event_type: str = "assistant_message"
    ) -> dict[str, Any]:
        client = self._blocks_client(payload, event_type)
        r = client.get("/api/telemetry/sessions/s1/events?payload_mode=summary")
        assert r.status_code == 200
        return r.json()["events"][0]["payload"]

    @staticmethod
    def _fixture_payload(relative: str) -> dict[str, Any]:
        path = Path(__file__).parent / "fixtures" / "telemetry" / relative
        return json.loads(path.read_text())["payload"]

    def test_summary_payload_carries_parallel_tool_use_blocks_with_ids(self) -> None:
        # The legacy ``name`` key stops at the first tool_use, so a turn
        # that fans out three calls looked like one call to the reader.
        payload = self._summary_payload(
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "Reading both files."},
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "Read",
                            "input": {"file_path": "src/a.py"},
                        },
                        {
                            "type": "tool_use",
                            "id": "toolu_2",
                            "name": "Grep",
                            "input": {"pattern": "def main"},
                        },
                    ],
                },
            }
        )

        assert payload["blocks"] == [
            {"type": "text", "text": "Reading both files."},
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "Read",
                "input_summary": "file_path=src/a.py",
            },
            {
                "type": "tool_use",
                "id": "toolu_2",
                "name": "Grep",
                "input_summary": "pattern=def main",
            },
        ]
        # Legacy keys unchanged: first tool wins, flattened text as before.
        assert payload["name"] == "Read"
        assert payload["text"] == "Reading both files.\n\n[tool_use Read]\n\n[tool_use Grep]"

    def test_summary_payload_carries_tool_result_pairing_id_and_error(self) -> None:
        payload = self._summary_payload(
            self._fixture_payload("claude/user_tool_result_error.json"),
            event_type="user_message",
        )

        assert payload["blocks"] == [
            {
                "type": "tool_result",
                "tool_use_id": "toolu_00000000000000000001",
                "is_error": True,
                "text": "Command exited with code 1",
            }
        ]

    def test_summary_payload_carries_thinking_blocks(self) -> None:
        payload = self._summary_payload(
            {
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "Weighing two options."},
                        {"type": "text", "text": "Going with the second."},
                    ],
                }
            }
        )

        assert payload["blocks"] == [
            {"type": "thinking", "text": "Weighing two options."},
            {"type": "text", "text": "Going with the second."},
        ]
        # Thinking stays out of the flattened legacy text, as it always has.
        assert payload["text"] == "Going with the second."

    def test_summary_payload_carries_codex_call_id_and_exit_code(self) -> None:
        call = self._summary_payload(
            self._fixture_payload("codex/tool_call_exec_command.json"),
            event_type="tool_call",
        )
        assert call["blocks"][0]["id"] == "call_00000000000000000001"
        assert call["blocks"][0]["name"] == "exec_command"

        # The fixture UNMODIFIED. Codex ships no ``exit_code`` and no
        # ``is_error`` on a ``function_call_output``: the failure lives only
        # in the output text. Injecting ``exit_code=2`` here (as this test
        # once did) exercised a shape production never emits, and let every
        # failed Codex shell call render as ``data-status="ok"``.
        result = self._summary_payload(
            self._fixture_payload("codex/tool_result_nonzero_exit.json"),
            event_type="tool_result",
        )

        assert result["blocks"] == [
            {
                "type": "tool_result",
                "tool_use_id": "call_00000000000000000001",
                "text": "process exited with code 2\nusage: example",
                "is_error": True,
            }
        ]

    def test_summary_payload_leaves_a_clean_codex_exit_unflagged(self) -> None:
        # The other half of the rule: a success must not be flagged as an
        # error just because its output mentions an exit code.
        result = self._summary_payload(
            {
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": "call_ok",
                    "output": "process exited with code 0",
                },
            },
            event_type="tool_result",
        )
        assert "is_error" not in result["blocks"][0]

    def test_summary_payload_carries_tool_use_id_on_a_flat_tool_result(self) -> None:
        # The pairing blocker. A standalone ``tool_result`` event carries its
        # identity at the TOP level (Grok, and the flat Claude shape), and
        # summary mode used to copy only the output text — so the reader fell
        # back to pairing by arrival order and attached the outputs of two
        # concurrent calls to each other's cards.
        result = self._summary_payload(
            {"tool_call_id": "call_B", "content": "B", "exit_code": 0},
            event_type="tool_result",
        )
        assert result["blocks"] == [{"type": "tool_result", "tool_use_id": "call_B", "text": "B"}]

        call = self._summary_payload(
            {"tool_call_id": "call_B", "tool_name": "bash", "arguments": {"command": "echo B"}},
            event_type="tool_call",
        )
        assert call["blocks"] == [
            {
                "type": "tool_use",
                "name": "bash",
                "id": "call_B",
                "input_summary": "command=echo B",
            }
        ]

    def test_summary_payload_carries_marker_scalars(self) -> None:
        # Every one of these reduced to ``{"_summary": true, "type": "<t>"}``,
        # so the reader's disclosure opened onto the event-type word it
        # already had from the label.
        denial = self._summary_payload(
            {"type": "tool_denial", "reason": "blocked by the branch-protection hook"},
            event_type="tool_denial",
        )
        assert denial["reason"] == "blocked by the branch-protection hook"

        mode = self._summary_payload(
            {"type": "permission_mode_change", "mode": "acceptEdits"},
            event_type="permission_mode_change",
        )
        assert mode["mode"] == "acceptEdits"

        usage = self._summary_payload(
            {
                "type": "token_usage",
                "input_tokens": 12400,
                "output_tokens": 940,
                "cache_read_input_tokens": 8000,
            },
            event_type="token_usage",
        )
        # Kept as integers: the reader formats them, and the string `"12400"`
        # would make its numeric reads meaningless.
        assert usage["input_tokens"] == 12400
        assert usage["output_tokens"] == 940
        assert usage["cache_read_input_tokens"] == 8000

        meta = self._summary_payload(
            {"type": "session_meta", "model": "claude-opus-5", "cwd": "/w/repo", "version": "2.1"},
            event_type="session_meta",
        )
        assert (meta["model"], meta["cwd"], meta["version"]) == (
            "claude-opus-5",
            "/w/repo",
            "2.1",
        )

        turn = self._summary_payload(
            {"type": "turn_context", "turn_id": "t1", "permission_mode": "plan"},
            event_type="turn_context",
        )
        assert (turn["turn_id"], turn["permission_mode"]) == ("t1", "plan")

    def test_summary_payload_carries_subagent_identity(self) -> None:
        # Without these the card's entire content is the word "Subagent".
        payload = self._summary_payload(
            {
                "subagent_type": "backend-testing",
                "description": "write the exhausted-retries test",
                "uuid": "u2",
            },
            event_type="subagent_spawn",
        )
        assert payload["subagent_type"] == "backend-testing"
        assert payload["description"] == "write the exhausted-retries test"

    def test_summary_payload_flags_truncated_prose(self) -> None:
        # Summary mode is the ONLY mode the conversation view requests, so a
        # clipped answer with no flag is content the reader can never reach.
        payload = self._summary_payload(
            {"message": {"role": "assistant", "content": [{"type": "text", "text": "A" * 4000}]}}
        )
        block = payload["blocks"][0]
        assert block["truncated"] is True
        assert len(block["text"]) == MAX_SUMMARY_TEXT_CHARS

        short = self._summary_payload(
            {"message": {"role": "assistant", "content": [{"type": "text", "text": "short"}]}}
        )
        assert "truncated" not in short["blocks"][0]

    def test_summary_payload_does_not_flag_text_redaction_only_shortened(self) -> None:
        """Over the cap raw, under it once redacted: nothing was cut, nothing to show.

        The flag was ``len(text) < len(raw)``, which redaction alone satisfies,
        so the reader offered a "show full" that showed the same text.
        """
        pem_body = "\n".join("MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" + f"{i:032d}" for i in range(12))
        pem_kind = "PRIVATE KEY"
        pem = f"-----BEGIN {pem_kind}-----\n{pem_body}\n-----END {pem_kind}-----"
        text = "here is the key:\n" + pem + "\nuse it carefully"
        assert len(text) > MAX_SUMMARY_TEXT_CHARS
        payload = self._summary_payload(
            {"message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}
        )
        block = payload["blocks"][0]
        assert "MIIEvQIBADAN" not in block["text"]
        assert block["text"].endswith("use it carefully")
        assert "truncated" not in block

    def test_summary_redacts_each_raw_head_once_per_event(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The one-line summary and the content block share one redaction."""
        from neura.telemetry import redacted_cut

        seen: list[int] = []
        real = redacted_cut.redact_text

        def counting(text: str) -> str:
            seen.append(len(text))
            return real(text)

        monkeypatch.setattr(redacted_cut, "redact_text", counting)
        long = "deploy the migration again " * 400
        self._summary_payload(
            {"message": {"role": "assistant", "content": [{"type": "text", "text": long}]}}
        )
        assert len([n for n in seen if n > MAX_SUMMARY_TEXT_CHARS]) == 1

    def test_summary_payload_bounds_parallel_edit_diff_previews(self) -> None:
        # ``diff_preview`` sat outside the per-event text budget, so 24
        # parallel Edit blocks serialized to ~96 KB — 19 MB for a 200-event
        # page against a nominal 2,000-char budget.
        old = "\n".join("x" * 60 for _ in range(200))
        new = "\n".join("y" * 60 for _ in range(200))

        def _edit(index: int) -> dict[str, Any]:
            return {
                "type": "tool_use",
                "id": f"toolu_{index}",
                "name": "Edit",
                "input": {"file_path": "a.py", "old_string": old, "new_string": new},
            }

        payload = self._summary_payload(
            {"message": {"role": "assistant", "content": [_edit(i) for i in range(24)]}}
        )
        total = sum(len(b.get("diff_preview", "")) for b in payload["blocks"])
        assert total <= MAX_SUMMARY_BLOCKS_DIFF_CHARS + 24 * MIN_SUMMARY_BLOCK_DIFF_CHARS
        assert len(json.dumps(payload)) < 20_000

        # A single edit — the overwhelmingly common case — comes out
        # byte-identical to what the unbudgeted projection produced.
        single = self._summary_payload({"message": {"role": "assistant", "content": [_edit(1)]}})
        assert single["blocks"][0]["diff_preview"] == _edit_diff_preview(_edit(1)["input"])
        assert len(single["blocks"][0]["diff_preview"]) <= MAX_DIFF_PREVIEW_CHARS

    def test_summary_payload_keeps_grok_prose_beside_its_tool_calls(self) -> None:
        # ``grok/assistant_message.json`` carries BOTH; emitting only the
        # calls dropped the assistant's own words from the transcript.
        payload = self._summary_payload(
            self._fixture_payload("grok/assistant_message.json"),
            event_type="assistant_message",
        )
        assert payload["blocks"][0] == {"type": "text", "text": "Reading the entrypoint."}
        assert payload["blocks"][1]["type"] == "tool_use"

    def test_summary_payload_carries_every_grok_tool_call(self) -> None:
        payload = self._summary_payload(
            {
                "type": "assistant",
                "tool_calls": [
                    {"id": "call_a", "name": "read_file", "arguments": {"target_file": "a.py"}},
                    {"id": "call_b", "name": "read_file", "arguments": {"target_file": "b.py"}},
                ],
            },
            event_type="tool_call",
        )

        assert payload["blocks"] == [
            {
                "type": "tool_use",
                "id": "call_a",
                "name": "read_file",
                "input_summary": "target_file=a.py",
            },
            {
                "type": "tool_use",
                "id": "call_b",
                "name": "read_file",
                "input_summary": "target_file=b.py",
            },
        ]
        assert payload["name"] == "read_file"

    def test_summary_payload_caps_block_count(self) -> None:
        payload = self._summary_payload(
            {
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": f"line {i}"} for i in range(40)],
                }
            }
        )

        blocks = payload["blocks"]
        assert len(blocks) == 24
        assert blocks[-1] == {"type": "truncated", "dropped": 17}

    def test_summary_payload_marks_a_compaction_boundary(self) -> None:
        boundary = self._summary_payload(
            {"type": "system", "subtype": "compact_boundary"}, event_type="system"
        )
        assert boundary["type"] == "system"
        assert boundary["subtype"] == "compact_boundary"

        compacted = self._summary_payload(
            {
                "type": "user",
                "isCompactSummary": "true",
                "message": {"role": "user", "content": "summary of prior context"},
            },
            event_type="user_message",
        )
        assert compacted["isCompactSummary"] is True

    def test_summary_payload_omits_blocks_for_plain_string_content(self) -> None:
        # A bare-string ``content`` has no block structure to project;
        # emitting an empty or synthesised ``blocks`` here would break
        # the exact-equality lineage assertions below.
        payload = self._summary_payload(
            {"message": {"role": "user", "content": "hi"}}, event_type="user_message"
        )

        assert "blocks" not in payload

    def test_summary_payload_carries_a_blocking_hook_attachment(self) -> None:
        # A Claude hook line's top-level ``type`` is "system", so without
        # the attachment the reader cannot tell a hook that BLOCKED a step
        # from one that merely ran — and renders the blocked one as hidden
        # plumbing.
        payload = self._summary_payload(
            self._fixture_payload("claude/hook_blocking.json"), event_type="hook_event"
        )

        assert payload["attachment"] == {
            "type": "hook_blocking_error",
            "stderr": "PreToolUse hook blocked the edit: feature branch required",
        }

    def test_summary_payload_ignores_a_non_hook_attachment(self) -> None:
        payload = self._summary_payload(
            {"type": "system", "attachment": {"type": "file_edit", "stderr": "noise"}},
            event_type="system",
        )

        assert "attachment" not in payload

    def test_summary_payload_bounds_block_text_on_a_tool_fan_out(self) -> None:
        # Each block re-applying MAX_SUMMARY_TEXT_CHARS independently made
        # one event's ceiling ~12 KB, and the loader asks for 200 events a
        # page. The budget is per event, spent in payload order.
        fan_out = self._summary_payload(
            {
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": f"toolu_{i}", "content": "x" * 900}
                        for i in range(40)
                    ],
                }
            },
            event_type="user_message",
        )

        block_text = sum(len(b.get("text", "")) for b in fan_out["blocks"])
        assert block_text <= (
            MAX_SUMMARY_BLOCKS_TEXT_CHARS + MAX_SUMMARY_BLOCKS * MIN_SUMMARY_BLOCK_TEXT_CHARS
        )
        assert len(json.dumps(fan_out)) < 8_000
        # The budget is spent, not merely truncated to a floor: the first
        # block still reads at full length, the tail degrades to a stub.
        assert len(fan_out["blocks"][0]["text"]) == MAX_SUMMARY_TEXT_CHARS
        assert len(fan_out["blocks"][-2]["text"]) == MIN_SUMMARY_BLOCK_TEXT_CHARS

    def test_summary_payload_does_not_truncate_a_lone_prose_block(self) -> None:
        # The budget must not cost the common case anything: one assistant
        # paragraph still gets the full per-block allowance.
        payload = self._summary_payload(
            {"message": {"role": "assistant", "content": [{"type": "text", "text": "y" * 400}]}}
        )

        assert payload["blocks"] == [{"type": "text", "text": "y" * 400}]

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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        # A ``str_replace`` IS an edit, so the summary now carries the churn
        # ``_edit_churn`` counts off ``old_string``/``new_string`` — one line
        # out, one line in. The reader renders it as ``Edit … +1 −1``.
        assert (
            rows[0]["payload"]["input_summary"]
            == "target_file=src/neura/main.py lines_added=1 lines_removed=1"
        )
        assert rows[0]["payload"]["type"] == "assistant"
        assert rows[1]["payload"]["name"] == "read_file"
        assert rows[1]["payload"]["input_summary"] == "target_file=src/neura/config.py"

    @pytest.mark.parametrize(
        "tool_input",
        [
            {"name": "DATABASE_PASSWORD", "value": "Summer2024Prod"},
            json.dumps({"name": "DATABASE_PASSWORD", "value": "Summer2024Prod"}),
            {"env": {"DB_PASSWORD": "Summer2024Prod"}},
            [{"key": "API_TOKEN", "value": "Summer2024Prod"}],
            {"arguments": json.dumps({"password": "Summer2024Prod"})},
        ],
    )
    def test_summarize_tool_input_redacts_by_key_before_flattening(self, tool_input: Any) -> None:
        """No text key: the JSON fallback must not drop the key a value is judged by.

        Flattened first, ``{"name": "DATABASE_PASSWORD", "value": "…"}`` reached
        the redactor as text under the non-secret ``input_summary`` key and
        its value survived summary mode, every teammate's default view.
        """
        summary = _summarize_tool_input(tool_input)
        assert summary is not None
        assert "Summer2024Prod" not in summary
        assert "[REDACTED:" in summary

    def test_summarize_tool_input_json_fallback_is_bounded(self) -> None:
        summary = _summarize_tool_input({"blob": "w " * 100_000})
        assert summary is not None
        assert len(summary) <= MAX_SUMMARY_TEXT_CHARS

    def test_summarize_tool_input_carries_a_read_line_window(self) -> None:
        # The conversation reader turns this back into `Read a.py · L10-L59`.
        assert (
            _summarize_tool_input({"file_path": "a.py", "offset": 10, "limit": 50})
            == "file_path=a.py offset=10 limit=50"
        )

    def test_summarize_tool_input_carries_edit_churn_when_the_harness_supplies_it(
        self,
    ) -> None:
        assert (
            _summarize_tool_input({"file_path": "a.py", "lines_added": 12, "lines_removed": 3})
            == "file_path=a.py lines_added=12 lines_removed=3"
        )

    def test_summarize_tool_input_derives_edit_churn_from_a_real_edit_input(self) -> None:
        """
        The shape Claude's ``Edit`` tool actually emits.

        Without deriving here the reader can never show an edit's churn: it
        only requests ``payload_mode=summary``, which drops the raw ``input``
        it would otherwise have counted from, and nothing anywhere in the
        pipeline puts ``lines_added`` in a tool input. Replace-style counts,
        so the card title agrees with the diff pane under it.
        """
        assert (
            _summarize_tool_input(
                {"file_path": "a.py", "old_string": "x\ny", "new_string": "x\nz\nw"}
            )
            == "file_path=a.py lines_added=3 lines_removed=2"
        )

    def test_summarize_tool_input_counts_a_pure_insertion_as_removing_nothing(self) -> None:
        # An empty ``old_string`` is an insertion, not the removal of one
        # blank line — ``"".split("\\n")`` would say 1.
        assert (
            _summarize_tool_input({"file_path": "a.py", "old_string": "", "new_string": "x\ny"})
            == "file_path=a.py lines_added=2 lines_removed=0"
        )

    def test_summarize_tool_input_prefers_counts_the_harness_supplied(self) -> None:
        assert (
            _summarize_tool_input(
                {
                    "file_path": "a.py",
                    "old_string": "x\ny",
                    "new_string": "x\nz\nw",
                    "lines_added": 1,
                    "lines_removed": 1,
                }
            )
            == "file_path=a.py lines_added=1 lines_removed=1"
        )

    def test_edit_diff_preview_renders_the_replaced_lines(self) -> None:
        """
        The hunk the reader's diff pane draws, shipped in summary mode.

        Without it an ``Edit`` card whose title promised ``+12 −3`` expanded
        to the single line ``Edit applied to …``: summary mode drops the raw
        ``input``, so ``old_string``/``new_string`` never reached the browser.
        """
        assert (
            _edit_diff_preview({"file_path": "a.py", "old_string": "x\ny", "new_string": "z"})
            == "-x\n-y\n+z"
        )

    def test_edit_diff_preview_is_absent_without_both_sides(self) -> None:
        # A write (``content``, no ``old_string``) has nothing to diff against,
        # and the card must fall back to its Output pane rather than draw an
        # all-additions hunk that claims to be a replacement.
        assert _edit_diff_preview({"file_path": "a.py", "content": "x"}) is None
        assert _edit_diff_preview({"file_path": "a.py", "old_string": "", "new_string": ""}) is None
        assert _edit_diff_preview("not a mapping") is None

    def test_edit_diff_preview_caps_both_halves(self) -> None:
        """
        A 2,000-line rewrite must not turn one event into a megabyte of JSON.

        Budgeted evenly rather than first-come: spending the whole cap on the
        removals would show none of what replaced them, which is the half the
        reader opened the card for.
        """
        preview = _edit_diff_preview(
            {
                "old_string": "\n".join(f"old{i}" for i in range(100)),
                "new_string": "\n".join(f"new{i}" for i in range(100)),
            }
        )
        assert preview is not None
        lines = preview.split("\n")
        assert lines.count("-old0") == 1
        assert "… 80 more removed lines" in lines
        assert "… 80 more added lines" in lines
        assert any(line.startswith("+new") for line in lines)

    def test_summary_block_carries_the_edit_diff_preview(self) -> None:
        block = _claude_content_block(
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "Edit",
                "input": {"file_path": "a.py", "old_string": "x", "new_string": "y"},
            }
        )
        assert block is not None
        # Next to ``input_summary``, never inside it: that string has a strict
        # ``key=value`` grammar the reader parses by splitting on known keys,
        # and a multi-line value would break every card in the session.
        assert block["input_summary"] == "file_path=a.py lines_added=1 lines_removed=1"
        assert block["diff_preview"] == "-x\n+y"

    def test_summarize_tool_input_leaves_a_shell_command_whole(self) -> None:
        # No numeric keys are invented for a command, and the value is never
        # split: the reader's parser treats an integer tail as a read window,
        # so a command that happens to end in one must not gain extra keys.
        assert (
            _summarize_tool_input(
                {"command": "curl -s https://api.example.com/v1 -d offset=0 -d limit=50"}
            )
            == "command=curl -s https://api.example.com/v1 -d offset=0 -d limit=50"
        )

    def test_summarize_tool_input_ignores_a_non_integer_line_window(self) -> None:
        # ``offset=True`` would serialise as ``offset=True`` and break the
        # reader's "the tail is integers to the end" test for the whole tail.
        assert (
            _summarize_tool_input({"file_path": "a.py", "offset": True, "limit": "lots"})
            == "file_path=a.py"
        )

    def test_summary_payload_reduces_serialized_event_bytes(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
            sessions.get.return_value = _session_row(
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
            sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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

    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        events = self._events_with_lineage()
        client = _client(sessions=sessions, events=events)

        r = client.get("/api/telemetry/sessions/missing-uuid/branches")

        assert r.status_code == 404
        # The cache is keyed by session_id alone, so the ownership check
        # has to run BEFORE it is consulted — never another user's map.
        events.list_lineage_for_session.assert_not_awaited()

    def test_non_claude_tool_is_unavailable_with_an_empty_map(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
        sessions.get.return_value = _session_row(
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
    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        text = AsyncMock()
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/missing-uuid/search?q=bash")

        assert r.status_code == 404
        # No query for a session that does not exist.
        text.search_in_session.assert_not_awaited()

    def test_short_query_short_circuits(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(rows=[], scan="skipped")
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/search?q=b")

        assert r.status_code == 200
        body = r.json()
        assert body["hits"] == []
        assert body["scan"] == "skipped"
        assert body["next_after_seq"] is None

    def test_returns_hits_with_no_more(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(
            rows=[_search_hit(3), _search_hit(9)], scan="complete"
        )
        client = _client(sessions=sessions, session_text=text)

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
        text.search_in_session.assert_awaited_once_with(
            session_id="s1",
            query="bash",
            after_seq=-1,
            limit=11,
        )
        # Omitting ``speaker`` must not grow the repo call.
        assert "speakers" not in text.search_in_session.await_args.kwargs

    def test_next_after_seq_populated_when_over_fetch_returns_more(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        # limit=2 → repo returns 3.
        text.search_in_session.return_value = InSessionSearchResult(
            rows=[_search_hit(i) for i in (4, 7, 11)], scan="complete"
        )
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash&limit=2&after_seq=1")

        assert r.status_code == 200
        body = r.json()
        assert [h["seq"] for h in body["hits"]] == [4, 7]
        assert body["next_after_seq"] == 7
        assert text.search_in_session.await_args.kwargs["after_seq"] == 1

    def test_short_page_with_a_resume_cursor_still_pages(self) -> None:
        """The tail stopped at its batch bound: a short page is not the end."""
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(
            rows=[_search_hit(4)], scan="complete", resume_after_seq=900
        )
        client = _client(sessions=sessions, session_text=text)

        body = client.get("/api/telemetry/sessions/s1/search?q=bash&limit=10").json()

        assert [h["seq"] for h in body["hits"]] == [4]
        assert body["next_after_seq"] == 900

    def test_timed_out_scan_surfaces_as_200(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(rows=[], scan="timed_out")
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash")

        assert r.status_code == 200
        body = r.json()
        assert body["scan"] == "timed_out"
        assert body["hits"] == []

    def test_sets_route_metrics_headers(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(
            rows=[_search_hit(3)], scan="complete"
        )
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash&limit=10")

        assert r.headers["x-neura-row-count"] == "1"
        assert r.headers["x-neura-projection-mode"] == "events:search"
        assert r.headers["x-neura-cursor-present"] == "false"
        assert int(r.headers["x-neura-serialized-bytes"]) > 0
        assert float(r.headers["x-neura-elapsed-ms"]) >= 0

    def test_literal_sessions_search_route_still_wins(self) -> None:
        """``/sessions/search`` must stay the cross-session family search."""
        sessions = AsyncMock()
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(hits=[], total=0, scan="complete")
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/search?q=bash")

        assert r.status_code == 200
        assert "body_scan" in r.json()
        text.search_in_session.assert_not_awaited()
        sessions.get.assert_not_awaited()

    def test_reads_another_users_session(self) -> None:
        """Team-readable (D2): a session owned by someone else is searchable."""
        sessions = AsyncMock()
        row = _session_row(id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC))
        row["user_id"] = "user-2"
        sessions.get.return_value = row
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(
            rows=[_search_hit(3) | {"speaker": "human"}], scan="complete"
        )
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash")

        assert r.status_code == 200
        assert r.json()["hits"][0]["speaker"] == "human"

    def test_503_without_session_text_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash")

        assert r.status_code == 503

    def test_forwards_repeated_speaker(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.search_in_session.return_value = InSessionSearchResult(
            rows=[_search_hit(3) | {"speaker": "human"}], scan="complete"
        )
        client = _client(sessions=sessions, session_text=text)

        r = client.get(
            "/api/telemetry/sessions/s1/search?q=bash&speaker=human&speaker=assistant&speaker=human"
        )

        assert r.status_code == 200
        assert r.json()["hits"][0]["speaker"] == "human"
        assert text.search_in_session.await_args.kwargs["speakers"] == ("human", "assistant")

    def test_rejects_unknown_speaker(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/search?q=bash&speaker=tool_result")

        assert r.status_code == 422
        text.search_in_session.assert_not_awaited()


def _turn_row(
    seq: int,
    text: str = "fix the lock",
    *,
    speaker: str = "human",
    assistant_text: str | None = None,
) -> dict:
    return {
        "seq": seq,
        "occurred_at": datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
        "speaker": speaker,
        "text": text,
        "assistant_text": assistant_text,
    }


class TestListSessionTurns:
    def test_404_when_session_missing(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        text = AsyncMock()
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/missing-uuid/turns")

        assert r.status_code == 404
        text.list_turns.assert_not_awaited()

    def test_empty_projection_is_not_a_404(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.list_turns.return_value = []
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/turns")

        assert r.status_code == 200
        assert r.json() == {"turns": [], "next_after_seq": None}
        assert r.headers["x-neura-row-count"] == "0"
        assert r.headers["x-neura-projection-mode"] == "events:turns"
        assert r.headers["x-neura-cursor-present"] == "false"
        text.list_turns.assert_awaited_once_with(session_id="s1", after_seq=-1, limit=201)

    def test_parent_agent_is_not_a_turn(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.list_turns.return_value = [
            _turn_row(1, "fix the lock", assistant_text="on it"),
            _turn_row(2, "you are a reviewer", speaker="parent_agent"),
            _turn_row(4, "thanks"),
        ]
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/turns")

        assert r.status_code == 200
        body = r.json()
        assert [t["seq"] for t in body["turns"]] == [1, 4]
        assert [t["speaker"] for t in body["turns"]] == ["human", "human"]
        assert body["turns"][0]["assistant_text"] == "on it"
        assert body["turns"][1]["assistant_text"] is None
        assert body["next_after_seq"] is None
        assert "parent_agent" not in r.text
        assert "you are a reviewer" not in r.text

    def test_next_after_seq_when_over_fetch_returns_more(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        text.list_turns.return_value = [_turn_row(seq) for seq in (3, 8, 11)]
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/s1/turns?limit=2&after_seq=1")

        assert r.status_code == 200
        body = r.json()
        assert [t["seq"] for t in body["turns"]] == [3, 8]
        assert body["next_after_seq"] == 8
        assert r.headers["x-neura-cursor-present"] == "true"
        assert r.headers["x-neura-projection-mode"] == "events:turns"
        assert r.headers["x-neura-row-count"] == "2"
        assert text.list_turns.await_args.kwargs == {
            "session_id": "s1",
            "after_seq": 1,
            "limit": 3,
        }

    def test_rejects_bad_paging(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        text = AsyncMock()
        client = _client(sessions=sessions, session_text=text)

        assert client.get("/api/telemetry/sessions/s1/turns?limit=0").status_code == 422
        assert client.get("/api/telemetry/sessions/s1/turns?limit=501").status_code == 422
        assert client.get("/api/telemetry/sessions/s1/turns?after_seq=-2").status_code == 422
        text.list_turns.assert_not_awaited()

    def test_503_without_session_text_repo(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(
            id="s1", last_event_at=datetime(2026, 5, 29, tzinfo=UTC)
        )
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/s1/turns")

        assert r.status_code == 503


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
                    # No ``root_session_count`` in the row → the total, so a
                    # rollup source predating the column reads as "every
                    # session is top-level" rather than zero.
                    "root_session_count": 4,
                    # Absent from an older rollup source → 0.
                    "orphan_root_count": 0,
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
            ],
        }

    def test_orphan_counts_are_surfaced_per_repo(self) -> None:
        """The repo rows print the orphans view's own count while it is on."""
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 9,
                "root_session_count": 2,
                "orphan_root_count": 3,
                "last_event_at": None,
                "tools": ["codex"],
            }
        ]
        client = _client(sessions=sessions)

        body = client.get("/api/telemetry/repos?scope=team").json()

        assert body["repos"][0]["orphan_root_count"] == 3


class TestCountSessions:
    """``GET /sessions/count``: the size of the list the same facets open (F7)."""

    def test_forwards_every_facet_like_the_list(self) -> None:
        sessions = AsyncMock()
        sessions.count_for_user.return_value = 4
        client = _client(sessions=sessions)

        r = client.get(
            "/api/telemetry/sessions/count?scope=team&orphans=true&tool=codex"
            "&repo_key=__none__&since=2026-05-01T00:00:00Z&has_errors=true&has_issue_ref=true"
        )

        assert r.status_code == 200
        assert r.json() == {"count": 4}
        kwargs = sessions.count_for_user.await_args.kwargs
        assert kwargs == {
            "user_id": None,
            "tool": "codex",
            "repo_name": None,
            "repo_name_is_null": True,
            "roll_up_children": True,
            "orphans": True,
            "since": datetime(2026, 5, 1, tzinfo=UTC),
            "has_errors": True,
            "has_issue_ref": True,
        }

    def test_is_not_mistaken_for_a_session_id(self) -> None:
        sessions = AsyncMock()
        sessions.count_for_user.return_value = 0
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions/count")

        assert r.status_code == 200
        sessions.get.assert_not_awaited()
        assert sessions.count_for_user.await_args.kwargs["user_id"] == "user-1"

    def test_root_session_count_is_surfaced_separately(self) -> None:
        """The number the UI labels its lists with is the top-level one.

        ``session_count`` counts subagent runs a rolled-up list folds under
        their parent, so publishing it as the header count advertised a
        total the list could never reach.
        """
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 342,
                "root_session_count": 142,
                "last_event_at": None,
                "tools": ["claude"],
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/repos")

        assert r.status_code == 200
        row = r.json()["repos"][0]
        assert row["session_count"] == 342
        assert row["root_session_count"] == 142

    def test_zero_root_session_count_is_not_rewritten_to_the_total(self) -> None:
        """A repo whose every session is a child really does render no rows."""
        sessions = AsyncMock()
        sessions.list_repos_for_user.return_value = [
            {
                "repo_key": "neura",
                "session_count": 9,
                "root_session_count": 0,
                "last_event_at": None,
                "tools": ["claude"],
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/repos")

        assert r.json()["repos"][0]["root_session_count"] == 0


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

    def test_summary_view_carries_the_same_canonical_match(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The projection `/transcripts` actually fetches must be enriched too.

        Every surface that renders the new session row asks for
        ``view=summary``. Unenriched, those rows could never answer "is this
        repo linked?" — so the list printed "Not linked · <cwd basename>"
        beside a facet rail, fed by the enriched ``/telemetry/repos``, that
        named the very same repo as linked.
        """
        _set_registry(monkeypatch, [_app_repo("abhirupghosh/neura")])
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_for_user.return_value = [
            {
                "id": "s1",
                "tool": "claude",
                "external_session_id": "ext",
                "started_at": t0,
                "last_event_at": t0,
                "cwd": "/home/dev/code/neura",
                # The catch-up shape: ingest fills ``repo_owner`` only when
                # the payload carried a git remote, so it is NULL far more
                # often than not, and the cwd rung cannot save the label.
                "repo_owner": None,
                "repo_name": "neura",
                "branch": "main",
            }
        ]
        client = _client(sessions=sessions)

        r = client.get("/api/telemetry/sessions?limit=10&view=summary")

        assert r.status_code == 200
        row = r.json()["sessions"][0]
        assert row["repo_matched"] is True
        assert row["repo_full_name"] == "abhirupghosh/neura"
        assert row["repo_owner_canonical"] == "abhirupghosh"

    def test_message_search_hits_carry_the_canonical_match(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A hit renders the same repo label off the same summary row."""
        _set_registry(monkeypatch, [_app_repo("abhirupghosh/neura")])
        text = AsyncMock()
        text.search_families.return_value = FamilySearchResult(
            hits=[_family_hit("s1", ("s1", 3, "human"))], total=1, scan="complete"
        )
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("s1", repo_owner=None, cwd="/home/dev/code/neura")
        ]
        client = _client(sessions=sessions, session_text=text)

        r = client.get("/api/telemetry/sessions/search?q=subagents")

        assert r.status_code == 200
        session = r.json()["hits"][0]["session"]
        assert session["repo_matched"] is True
        assert session["repo_full_name"] == "abhirupghosh/neura"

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
    unknown_event_count_24h: int = 12,
    unknown_event_rate_24h: float | None = 0.002,
    unknown_event_types_24h: dict[str, int] | None | Any = _UNSET,
    unknown_scan: str = "ok",
) -> dict[str, Any]:
    """Build a substrate-health snapshot dict mirroring the repo contract.

    ``last_fact_ingested_at`` uses the ``_UNSET`` sentinel so callers
    can explicitly pass ``None`` (cold-start) without the default
    silently overriding it.
    """
    if last_fact_ingested_at is _UNSET:
        last_fact_ingested_at = datetime(2026, 5, 31, 6, 30, 0, tzinfo=UTC)
    if unknown_event_types_24h is _UNSET:
        unknown_event_types_24h = {"claude:new_thing": 9, "codex:turn_diff": 3}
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
        "unknown_event_count_24h": unknown_event_count_24h,
        "unknown_event_rate_24h": unknown_event_rate_24h,
        "unknown_event_types_24h": unknown_event_types_24h,
        "unknown_scan": unknown_scan,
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

    def test_drift_fields_round_trip_for_an_admin(self) -> None:
        """Vendor-drift aggregates reach an admin's response verbatim."""
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot()
        client = _client(
            agg=agg,
            user=_U(id="user-1", role="admin"),
            user_repo=_fake_user_repo(_U(id="user-1", role="admin")),
        )

        r = client.get("/api/telemetry/health")

        assert r.status_code == 200
        body = r.json()
        assert body["unknown_event_count_24h"] == 12
        assert body["unknown_event_rate_24h"] == 0.002
        assert body["unknown_event_types_24h"] == {
            "claude:new_thing": 9,
            "codex:turn_diff": 3,
        }
        assert body["unknown_scan"] == "ok"

    def test_drift_breakdown_is_hidden_from_a_non_admin(self) -> None:
        """The ``provider:type`` keys echo other tenants' client strings.

        ``_neura_original_type`` is copied verbatim from whatever a
        client put in ``EventUpload.type``, and ``get_substrate_health``
        has no user filter, so the breakdown is a cross-user read. Every
        cross-user read on this surface is gated by a server-side admin
        check with a default scope of "self"; a non-admin gets the
        integer aggregates and nothing carrying another tenant's text.
        """
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot(
            unknown_event_types_24h={"claude:proj-orion-launch-2026": 9},
        )
        client = _client(
            agg=agg,
            user=_U(id="user-2", role="viewer"),
            user_repo=_fake_user_repo(_U(id="user-2", role="viewer")),
        )

        r = client.get("/api/telemetry/health")

        assert r.status_code == 200
        body = r.json()
        # The foreign string does not appear anywhere in the response.
        assert "proj-orion-launch-2026" not in r.text
        assert body["unknown_event_types_24h"] is None
        # …and the identity-free aggregates are untouched.
        assert body["unknown_event_count_24h"] == 12
        assert body["unknown_event_rate_24h"] == 0.002
        assert body["unknown_scan"] == "ok"

    def test_drift_breakdown_is_hidden_from_the_shared_token(self) -> None:
        """No ``ctx.user_repo`` (shared-token uptime monitor) → fail closed."""
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot(
            unknown_event_types_24h={"claude:proj-orion-launch-2026": 9},
        )
        client = _client(agg=agg, user_repo=None)

        r = client.get("/api/telemetry/health")

        assert r.status_code == 200
        assert "proj-orion" not in r.text
        assert r.json()["unknown_event_types_24h"] is None

    def test_drift_scan_timeout_is_200_with_nulls(self) -> None:
        """A cut-off drift scan degrades; it must never fail ``/health``."""
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot(
            unknown_event_count_24h=0,
            unknown_event_rate_24h=None,
            unknown_event_types_24h=None,
            unknown_scan="timed_out",
        )
        client = _client(agg=agg)

        r = client.get("/api/telemetry/health")

        assert r.status_code == 200
        body = r.json()
        assert body["unknown_scan"] == "timed_out"
        assert body["unknown_event_rate_24h"] is None
        assert body["unknown_event_types_24h"] is None
        assert body["unknown_event_count_24h"] == 0

    def test_response_carries_no_identifying_fields(self) -> None:
        """``/health`` is shared-token reachable — it must stay identity-free.

        The count/rate drift fields are plumbing aggregates of the same
        class as ``events_count``. Payload key names, user ids, session
        ids, cwds, repo names and branches belong in the structured log,
        not in a response an uptime monitor can read — and so does any
        client-chosen ``type`` string, which is asserted by *value*
        below rather than by key name, because a grep for fixed key
        names cannot catch content smuggled into a map key.
        """
        agg = AsyncMock()
        agg.get_substrate_health.return_value = _health_snapshot(
            unknown_event_types_24h={"claude:cwd=/home/other/secret-repo": 4},
        )
        client = _client(agg=agg)

        r = client.get("/api/telemetry/health")

        assert r.status_code == 200
        raw = r.text
        for forbidden in (
            "user_id",
            "session_id",
            "cwd",
            "repo_name",
            "repo_full_name",
            "gitBranch",
            "git_branch",
            "top_level_keys",
            "secret-repo",
        ):
            assert forbidden not in raw


class TestIngestDriftSignal:
    """``telemetry.ingest.unknown_shape`` — one record per distinct shape."""

    @staticmethod
    def _sessions() -> AsyncMock:
        sessions = AsyncMock()
        sessions.upsert.side_effect = lambda **kw: {
            "id": "internal-" + kw["external_session_id"],
            "user_id": "user-1",
            "tool": kw["tool"],
            "external_session_id": kw["external_session_id"],
        }
        # Nothing stored yet: the route subtracts the already-persisted
        # links before applying MAX_EDGES_PER_BATCH.
        sessions.existing_edge_keys.return_value = set()
        return sessions

    def test_one_warning_per_distinct_provider_type_and_key_set(self) -> None:
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=5, deduped=0)
        client = _client(sessions=sessions, events=events)

        shape_a = {"alpha": 1, "beta": "two"}
        shape_b = {"gamma": 3}
        body = {
            "events": [
                # Two events, same provider + same type + same key set:
                # must collapse into ONE record with count=2.
                _ev("sess-D", "kD0", tool="claude", type="widget_open", payload=shape_a),
                _ev("sess-D", "kD1", tool="claude", type="widget_open", payload=dict(shape_a)),
                # Same provider + type, different key set → its own record.
                _ev("sess-D", "kD2", tool="claude", type="widget_open", payload=shape_b),
                # Different provider → its own record.
                _ev("sess-E", "kD3", tool="codex", type="turn_diff", payload=shape_b),
                # Known type → no record at all.
                _ev("sess-E", "kD4", tool="codex", type="user_message"),
            ]
        }

        with structlog.testing.capture_logs() as logs:
            r = client.post("/api/telemetry/events", json=body)

        assert r.status_code == 200, r.text
        drift = [entry for entry in logs if entry["event"] == "telemetry.ingest.unknown_shape"]
        assert len(drift) == 3
        assert all(entry["log_level"] == "warning" for entry in drift)

        by_key = {(e["provider"], e["event_type"], e["top_level_keys_hash"]): e for e in drift}
        assert len(by_key) == 3

        collapsed = next(
            e
            for e in drift
            if e["provider"] == "claude" and e["top_level_keys"] == ["alpha", "beta"]
        )
        assert collapsed["event_type"] == "widget_open"
        assert collapsed["count"] == 2

        codex = next(e for e in drift if e["provider"] == "codex")
        assert codex["event_type"] == "turn_diff"
        assert codex["top_level_keys"] == ["gamma"]
        assert codex["count"] == 1

        # Same key set under two providers → same hash, different record.
        claude_gamma = next(
            e for e in drift if e["provider"] == "claude" and e["top_level_keys"] == ["gamma"]
        )
        assert claude_gamma["top_level_keys_hash"] == codex["top_level_keys_hash"]

    def test_payload_key_names_are_logged_not_returned(self) -> None:
        """Key names are schema an operator needs — but only in the log."""
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        body = {
            "events": [
                _ev(
                    "sess-F",
                    "kF0",
                    tool="claude",
                    type="brand_new_class",
                    payload={"secretish_key_name": "v", "other": 2},
                )
            ]
        }

        with structlog.testing.capture_logs() as logs:
            r = client.post("/api/telemetry/events", json=body)

        assert r.status_code == 200, r.text
        drift = [entry for entry in logs if entry["event"] == "telemetry.ingest.unknown_shape"]
        assert len(drift) == 1
        assert drift[0]["top_level_keys"] == ["other", "secretish_key_name"]
        assert "secretish_key_name" not in r.text

        # Storage behaviour is unchanged: still event_msg + the marker.
        stored = events.insert_batch.await_args.args[0][0]
        assert stored.type == "event_msg"
        assert stored.payload["_neura_original_type"] == "brand_new_class"

    def test_distinct_shape_count_is_capped_with_a_summary_record(self) -> None:
        """Grouping is not a bound — ``type`` is client-chosen.

        One POST of many distinct unknown types used to emit one warning
        record per type, i.e. up to ``MAX_BATCH_SIZE`` records from a
        single request. That is a log-volume amplifier and it drowns the
        genuine drift signal the feature exists to surface.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=60, deduped=0)
        client = _client(sessions=sessions, events=events)

        # 30 distinct shapes; the 5 loudest carry 3 events each so we can
        # assert the cap keeps the biggest offenders.
        body_events = []
        for i in range(30):
            repeats = 3 if i < 5 else 1
            for j in range(repeats):
                body_events.append(
                    _ev(
                        "sess-C",
                        f"kC{i}x{j}",
                        tool="claude",
                        type=f"new_class_{i}",
                        payload={"k": 1},
                    )
                )

        with structlog.testing.capture_logs() as logs:
            r = client.post("/api/telemetry/events", json={"events": body_events})

        assert r.status_code == 200, r.text
        drift = [e for e in logs if e["event"] == "telemetry.ingest.unknown_shape"]
        assert len(drift) == _UNKNOWN_SHAPE_MAX_GROUPS

        summary = [e for e in logs if e["event"] == "telemetry.ingest.unknown_shape_suppressed"]
        assert len(summary) == 1
        assert summary[0]["suppressed_shapes"] == 30 - _UNKNOWN_SHAPE_MAX_GROUPS
        assert summary[0]["suppressed_events"] == 30 - _UNKNOWN_SHAPE_MAX_GROUPS

        # Ranked by count: the five 3-event shapes survive the cap.
        logged_types = {e["event_type"] for e in drift}
        assert {f"new_class_{i}" for i in range(5)} <= logged_types

    def test_long_key_names_and_types_are_clipped_in_the_log(self) -> None:
        """Every client-supplied string in a drift record is length-capped.

        ``top_level_keys`` was count-capped but each key NAME was copied
        verbatim, so one event carrying a single 500 kB key wrote 500 kB
        into the structured-log pipeline. The hash still fingerprints the
        full key set, so a clipped display name loses nothing.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        huge_key = "K" * 500_000
        body = {
            "events": [
                _ev(
                    "sess-G",
                    "kG0",
                    tool="claude",
                    type="T" * 5_000,
                    payload={huge_key: 1},
                )
            ]
        }

        with structlog.testing.capture_logs() as logs:
            r = client.post("/api/telemetry/events", json=body)

        assert r.status_code == 200, r.text
        drift = [e for e in logs if e["event"] == "telemetry.ingest.unknown_shape"]
        assert len(drift) == 1
        record = drift[0]
        assert len(record["top_level_keys"][0]) == _UNKNOWN_SHAPE_MAX_KEY_CHARS + 1
        assert len(record["event_type"]) == _UNKNOWN_SHAPE_MAX_KEY_CHARS + 1
        # The fingerprint is over the FULL key set, so it is unaffected.
        assert len(record["top_level_keys_hash"]) == 12

        # The batch summary line carries the same clipped strings — it is
        # the other place a raw ``type`` used to land in the log whole.
        batch = next(e for e in logs if e["event"] == "telemetry.events.batch")
        assert batch["unknown_event_type_count"] == 1
        assert all(len(t) <= _UNKNOWN_SHAPE_MAX_KEY_CHARS + 1 for t in batch["unknown_event_types"])
        assert len(batch["unknown_event_types"]) <= _UNKNOWN_SHAPE_MAX_GROUPS

    def test_batch_log_carries_the_derivation_failure_count(self) -> None:
        """``BatchResult.derivation_failures`` has to reach an operator.

        ``docs/telemetry-analytics.md`` describes it as the cheap
        per-batch signal next to ``/health``'s authoritative 24h
        ``derivation_gap_count``. Computed and threaded through five
        return sites but never logged or returned, it was dead plumbing:
        an operator grepping for the per-batch number after a vendor
        JSONL change would find nothing at all.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=3, deduped=0, derivation_failures=2)
        client = _client(sessions=sessions, events=events)

        with structlog.testing.capture_logs() as logs:
            r = client.post(
                "/api/telemetry/events",
                json={"events": [_ev("sess-H", "kH0", tool="claude")]},
            )

        assert r.status_code == 200, r.text
        batch = next(e for e in logs if e["event"] == "telemetry.events.batch")
        assert batch["derivation_failures"] == 2

    def test_known_types_emit_no_drift_record(self) -> None:
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        with structlog.testing.capture_logs() as logs:
            r = client.post(
                "/api/telemetry/events",
                json={"events": [_ev("sess-G", "kG0", type="tool_call")]},
            )

        assert r.status_code == 200, r.text
        assert not [e for e in logs if e["event"] == "telemetry.ingest.unknown_shape"]


class TestIngestPayloadBounds:
    """Per-event truncation + malformed-event rejection (docs §7.2)."""

    @staticmethod
    def _sessions() -> AsyncMock:
        sessions = AsyncMock()
        sessions.upsert.side_effect = lambda **kw: {
            "id": "internal-" + kw["external_session_id"],
            "user_id": "user-1",
            "tool": kw["tool"],
            "external_session_id": kw["external_session_id"],
        }
        # Nothing stored yet: the route subtracts the already-persisted
        # links before applying MAX_EDGES_PER_BATCH.
        sessions.existing_edge_keys.return_value = set()
        return sessions

    def test_oversized_payload_is_truncated_not_rejected(self) -> None:
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=3, deduped=0)
        client = _client(sessions=sessions, events=events)

        big = {
            "big": "x" * 2_000_000,
            "uuid": "u-big",
            "parentUuid": "p-big",
            "isSidechain": False,
            "cwd": "/repo",
            "gitBranch": "main",
        }
        small_a = {"uuid": "u-a", "note": "small"}
        small_b = {"uuid": "u-b", "note": "also small"}
        body = {
            "events": [
                _ev("sess-T", "kT0", payload=small_a),
                _ev("sess-T", "kT1", payload=big),
                _ev("sess-T", "kT2", payload=small_b),
            ]
        }

        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["truncated"] == 1

        inputs = events.insert_batch.await_args.args[0]
        assert len(inputs) == 3
        # Siblings stored byte-identical to what was posted.
        assert inputs[0].payload == small_a
        assert inputs[2].payload == small_b

        marker = inputs[1].payload
        assert marker["_neura_truncated"] is True
        assert marker["_neura_original_bytes"] > 1_000_000
        assert marker["_neura_truncated_at"] == 1 * 1024 * 1024
        assert marker["_neura_truncated_preview"].startswith("{")
        assert len(marker["_neura_truncated_preview"]) == 4096
        # Identity/branching keys survive the truncation.
        assert marker["uuid"] == "u-big"
        assert marker["parentUuid"] == "p-big"
        assert marker["isSidechain"] is False
        assert marker["cwd"] == "/repo"
        assert marker["gitBranch"] == "main"
        assert "big" not in marker

    def test_session_identity_survives_an_oversized_payload(self) -> None:
        """Truncation runs AFTER ``_canonicalize_upload_session_id``."""
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        recovered_id = "11111111-2222-4333-8444-555555555555"
        payload = {"id": recovered_id, "blob": "x" * 2_000_000}
        event = _ev("ignored", "kID0", payload=payload)
        event.pop("external_session_id")

        r = client.post("/api/telemetry/events", json={"events": [event]})
        assert r.status_code == 200, r.text
        assert r.json()["truncated"] == 1
        assert sessions.upsert.await_args.kwargs["external_session_id"] == recovered_id
        assert events.insert_batch.await_args.args[0][0].payload["_neura_truncated"] is True

    def test_unknown_tool_drops_that_event_and_keeps_the_batch(self) -> None:
        """One unknown ``tool`` must not take its valid siblings down.

        A whole-batch 422 here would mean that the first daemon build to
        emit a runtime the server has not been widened for (CLAUDE.md
        names OpenCode and Pi as P2 runtimes) stops claude/codex ingest
        for that user entirely — and per §7.2 a conforming client does
        not replay a 4xx, so those siblings would be lost, not retried.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        body = {
            "events": [
                _ev("sess-A", "kU0", tool="claude"),
                _ev("sess-A", "kU1", tool="aider"),
            ]
        }
        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["rejected"] == 1
        assert r.json()["accepted"] == 1

        inputs = events.insert_batch.await_args.args[0]
        assert len(inputs) == 1
        assert inputs[0].idempotency_key.startswith("kU0-")
        # The unknown tool never reaches the session UPSERT either — it
        # would trip ``ck_telemetry_sessions_tool`` and 500.
        upserted_tools = {c.kwargs["tool"] for c in sessions.upsert.await_args_list}
        assert upserted_tools == {"claude"}

    def test_batch_of_only_unknown_tools_is_accepted_and_reported(self) -> None:
        """Nothing ingestable is still a 200 — a 4xx would wedge the queue."""
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=0, deduped=0)
        client = _client(sessions=sessions, events=events)

        body = {"events": [_ev("sess-A", "kU2", tool="aider")]}
        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["rejected"] == 1
        assert r.json()["accepted"] == 0
        assert r.json()["sessions"] == {}
        sessions.upsert.assert_not_awaited()

    def test_unknown_tool_is_dropped_before_session_id_canonicalization(self) -> None:
        """The drop must precede every per-event step that can 4xx the batch.

        ``_canonicalize_upload_session_id`` raises a whole-batch 422 for
        an event with neither a usable ``external_session_id`` nor a
        recoverable one in its payload. When the unknown-``tool`` filter
        ran after it, a single ``tool="aider"`` event with a missing
        session id 422'd the valid claude/codex events beside it — and
        since a conforming daemon does not replay a 4xx (§7.2), those
        siblings were lost outright, even though the offender was going
        to be dropped anyway.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)
        client = _client(sessions=sessions, events=events)

        poison = _ev("sess-A", "kP0", tool="aider")
        poison["external_session_id"] = None
        poison["payload"] = {"note": "no recoverable atomic id anywhere in here"}

        body = {
            "events": [
                _ev("sess-A", "kP1", tool="claude"),
                poison,
                _ev("sess-A", "kP2", tool="codex"),
            ]
        }
        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["rejected"] == 1
        assert r.json()["accepted"] == 2

        inputs = events.insert_batch.await_args.args[0]
        assert {i.idempotency_key.split("-")[0] for i in inputs} == {"kP1", "kP2"}

        # Self-check that the poison event really is un-canonicalizable:
        # the identical batch with a KNOWN tool on that event still 422s,
        # which is the behaviour the filter is stepping in front of.
        still_poison = dict(poison, tool="claude")
        r2 = client.post(
            "/api/telemetry/events",
            json={"events": [_ev("sess-A", "kP3", tool="claude"), still_poison]},
        )
        assert r2.status_code == 422, r2.text

    def test_overlong_type_is_absorbed_not_rejected(self) -> None:
        """A long vendor ``type`` becomes ``event_msg``, clipped, batch intact."""
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=2, deduped=0)
        client = _client(sessions=sessions, events=events)

        bad = _ev("sess-A", "kL1")
        bad["type"] = "t" * 500
        body = {"events": [_ev("sess-A", "kL0"), bad]}

        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text

        inputs = events.insert_batch.await_args.args[0]
        assert len(inputs) == 2
        assert inputs[1].type == "event_msg"
        original = inputs[1].payload["_neura_original_type"]
        # Clipped to the documented cap (+ the ellipsis marker), so an
        # unbounded client string never becomes a durable JSONB value or
        # a ``/health`` breakdown key.
        assert len(original) == 65
        assert original.startswith("t" * 64)

    @pytest.mark.parametrize(("field", "value"), [("idempotency_key", "k" * 129)])
    def test_overlong_framing_fields_name_the_event_index(self, field: str, value: str) -> None:
        """``idempotency_key`` keeps its hard bound: it is framing, not content.

        Unlike ``tool`` / ``type``, a mis-sized idempotency key is a
        client bug the client can fix by re-deriving it, and it is the
        dedupe arbiter — silently reshaping it would corrupt dedupe.
        """
        events = AsyncMock()
        client = _client(sessions=AsyncMock(), events=events)

        bad = _ev("sess-A", "kL1")
        bad[field] = value
        body = {"events": [_ev("sess-A", "kL0"), bad]}

        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 422, r.text
        loc = r.json()["detail"][0]["loc"]
        assert "events" in loc
        assert 1 in loc
        assert field in loc
        events.insert_batch.assert_not_awaited()

    def test_excess_edges_are_dropped_not_rejected(self) -> None:
        """The edge set only grows, so a cap on it must never 422.

        ``telemetry_session_edges`` is a first-wins set recomputed from
        the daemon's sqlite sidecar on every upload. Rejecting the batch
        over it stops EVENT ingestion for that laptop permanently, with
        no operator lever short of shipping a new daemon.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        edges = [
            {"src_external_id": f"a{i}", "dst_external_id": "b", "rel": "spawned_subagent"}
            for i in range(MAX_EDGES_PER_BATCH + 3)
        ]
        body = {"events": [_ev("sess-A", "kE0")], "edges": edges}

        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["edges_dropped"] == 3
        assert r.json()["accepted"] == 1
        events.insert_batch.assert_awaited()
        assert sessions.upsert_edge.await_count == MAX_EDGES_PER_BATCH

    def test_repeated_uploads_eventually_ingest_the_whole_edge_set(self) -> None:
        """The per-batch edge cap must not starve the tail of the set.

        The sidecar recomputes the full edge set on every upload and it
        only grows, so a cap applied to the raw request slice re-upserts
        the same leading ``MAX_EDGES_PER_BATCH`` forever and edge
        ``MAX_EDGES_PER_BATCH + 1`` is never reached — permanent loss,
        not the transient drop the old comment claimed. Subtracting the
        already-stored links first makes every upload advance.
        """
        stored: set[tuple[str, str, str, str]] = set()

        sessions = self._sessions()
        sessions.existing_edge_keys.side_effect = lambda **kw: {
            key for key in stored if key[1] in set(kw["src_external_ids"])
        }
        sessions.upsert_edge.side_effect = lambda **kw: stored.add(
            (kw["tool"], kw["src_external_id"], kw["dst_external_id"], kw["rel"])
        )
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        total = MAX_EDGES_PER_BATCH + 5
        edges = [
            {
                "src_external_id": f"a{i}",
                "dst_external_id": "b",
                "rel": "spawned_subagent",
                "tool": "claude",
            }
            for i in range(total)
        ]

        first = client.post(
            "/api/telemetry/events", json={"events": [_ev("sess-A", "kE0")], "edges": edges}
        )
        assert first.status_code == 200, first.text
        assert first.json()["edges_dropped"] == 5
        assert len(stored) == MAX_EDGES_PER_BATCH

        # Second upload of the SAME set: the leading 2000 are already
        # stored, so the budget goes to the tail instead of being spent
        # re-upserting them.
        second = client.post(
            "/api/telemetry/events", json={"events": [_ev("sess-A", "kE1")], "edges": edges}
        )
        assert second.status_code == 200, second.text
        assert second.json()["edges_dropped"] == 0
        assert len(stored) == total
        assert ("claude", f"a{total - 1}", "b", "spawned_subagent") in stored

    def test_unstorable_edge_tool_or_rel_is_dropped_not_500(self) -> None:
        """An edge with an unknown ``tool``/``rel`` must never reach asyncpg.

        Both columns carry CHECK constraints
        (``ck_telemetry_session_edges_tool`` / ``..._rel``). An unlisted
        value handed to ``upsert_edge`` is an unhandled CheckViolation →
        HTTP 500, and per §7.2 the daemon replays a 5xx forever — one
        edge naming a newer runtime would permanently wedge that user's
        whole event queue, which is the exact failure this branch exists
        to remove. Same contract as ``EventUpload.tool``: drop and count.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        body = {
            "events": [_ev("sess-A", "kE0")],
            "edges": [
                # Unknown rel.
                {
                    "src_external_id": "S1",
                    "dst_external_id": "S2",
                    "rel": "handoff_to_human",
                    "tool": "claude",
                },
                # Unknown tool.
                {
                    "src_external_id": "S3",
                    "dst_external_id": "S4",
                    "rel": "spawned_subagent",
                    "tool": "opencode; DROP",
                },
                # Storable — must still land.
                {
                    "src_external_id": "S5",
                    "dst_external_id": "S6",
                    "rel": "sidechain",
                    "tool": "codex",
                },
            ],
        }

        r = client.post("/api/telemetry/events", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["edges_rejected"] == 2
        assert r.json()["accepted"] == 1

        persisted = [
            (kw["tool"], kw["rel"])
            for kw in (c.kwargs for c in sessions.upsert_edge.await_args_list)
        ]
        assert ("codex", "sidechain") in persisted
        assert all(tool in _KNOWN_TELEMETRY_TOOLS for tool, _rel in persisted)
        assert all(rel in _KNOWN_TELEMETRY_EDGE_RELS for _tool, rel in persisted)

    def test_unencodable_payload_is_truncated_rather_than_raising(self) -> None:
        """A payload ``json.dumps`` refuses is treated as over-limit.

        Unit-level on purpose: anything that arrives over HTTP has already
        survived a JSON decode (lone surrogates included — ``json.dumps``
        escapes those rather than raising), so only an in-process caller
        can build a payload holding a non-JSON value. The guard exists so
        that caller gets a truncation marker and a log line instead of a
        500 from inside the request handler.
        """
        ev = EventUpload(
            external_session_id="sess-A",
            tool="claude",
            type="user_message",
            occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            idempotency_key="k" * 32,
            payload={"uuid": "u-s", "text": {1, 2, 3}},
        )
        bounded, original_bytes, payload_json = _bound_event_payload(ev, limit=1024)
        assert original_bytes == -1
        assert bounded.payload["_neura_truncated"] is True
        assert bounded.payload["_neura_truncated_preview"] == ""
        assert bounded.payload["uuid"] == "u-s"
        assert "text" not in bounded.payload
        assert json.loads(payload_json) == bounded.payload

    def test_truncation_preview_is_redacted_before_its_cut(self) -> None:
        """A token straddling the preview cut is redacted whole, not stored clipped."""
        from neura.server.api_telemetry import _TRUNCATION_PREVIEW_CHARS

        token = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
        # ``{"text": "`` is 10 characters; the token starts 12 before the cut.
        text = "w " * ((_TRUNCATION_PREVIEW_CHARS - 22) // 2) + token + " " + "x" * 5000
        ev = EventUpload(
            external_session_id="sess-A",
            tool="claude",
            type="user_message",
            occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            idempotency_key="k" * 32,
            payload={"text": text},
        )
        encoded = json.dumps(ev.payload)
        at = encoded.index(token)
        assert at < _TRUNCATION_PREVIEW_CHARS < at + len(token)
        bounded, _, _ = _bound_event_payload(ev, limit=4096)
        preview = bounded.payload["_neura_truncated_preview"]
        assert len(preview) <= _TRUNCATION_PREVIEW_CHARS
        assert token[:6] not in preview
        assert "[REDACTED:" in preview

    def test_payload_the_redactor_cannot_walk_keeps_its_marker(self) -> None:
        """A redactor failure must not 500 the batch: the daemon would re-send
        it from the same JSONL offset forever."""
        ev = EventUpload(
            external_session_id="sess-A",
            tool="claude",
            type="user_message",
            occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            idempotency_key="k" * 32,
            payload={"uuid": "u-d", "content": "[" * 20_000},
        )
        bounded, original_bytes, _ = _bound_event_payload(ev, limit=1024)
        assert original_bytes > 1024
        assert bounded.payload["_neura_truncated"] is True
        assert bounded.payload["uuid"] == "u-d"
        # Deep JSON text is judged as text, so the preview survives.
        assert bounded.payload["_neura_truncated_preview"].startswith('{"uuid"')
        with patch(
            "neura.server.api_telemetry.redact_json_preview", side_effect=RuntimeError("boom")
        ):
            bounded, _, payload_json = _bound_event_payload(ev, limit=1024)
        assert bounded.payload["_neura_truncated"] is True
        assert bounded.payload["_neura_truncated_preview"] == ""
        assert json.loads(payload_json) == bounded.payload

    def test_truncation_preview_is_redacted_by_key(self) -> None:
        """An oversized event's stored preview judges values by their key."""
        args = json.dumps({"name": "DB_PASSWORD", "value": "Summer2024Prod"})
        ev = EventUpload(
            external_session_id="sess-A",
            tool="codex",
            type="tool_call",
            occurred_at=datetime(2026, 5, 29, 10, 0, tzinfo=UTC),
            idempotency_key="k" * 32,
            payload={
                "env": [{"name": "API_TOKEN", "value": "Zx9Yw8Vu7Ts6Rq5P"}],
                "arguments": args,
                "blob": "x " * 5000,
            },
        )
        bounded, _, _ = _bound_event_payload(ev, limit=4096)
        preview = bounded.payload["_neura_truncated_preview"]
        assert "Summer2024Prod" not in preview
        assert "Zx9Yw8Vu7Ts6Rq5P" not in preview
        assert len(preview) <= 4096

    def test_payload_is_encoded_once_and_handed_to_the_repository(self) -> None:
        """The size check's encoding is reused for the INSERT bind.

        Measuring with one ``dumps`` and storing with another doubled
        JSON work on the hottest ingest path for every batch. The string
        threaded onto ``EventInput`` must be byte-identical to what
        ``_payload_for_jsonb`` would have produced.
        """
        sessions = self._sessions()
        events = AsyncMock()
        events.insert_batch.return_value = BatchResult(accepted=1, deduped=0)
        client = _client(sessions=sessions, events=events)

        payload = {"uuid": "u-r", "note": "reuse me"}
        r = client.post(
            "/api/telemetry/events",
            json={"events": [_ev("sess-A", "kR0", payload=payload)]},
        )
        assert r.status_code == 200, r.text

        stored = events.insert_batch.await_args.args[0][0]
        assert stored.payload_json == _payload_for_jsonb(stored.payload)


def test_summary_cut_of_a_value_redacted_whole_is_not_flagged_truncated() -> None:
    """A short prefix plus one long JWT: the redacted head covers the whole
    value, so the reader must not be offered a full view that adds nothing."""
    from neura.server.api_telemetry import _truncate_summary_text_flagged

    jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0In0" * 200 + ".c2lnbmF0dXJl"
    value = "see this token " + jwt
    assert len(value) > MAX_SUMMARY_TEXT_CHARS
    assert _truncate_summary_text_flagged(value) == ("see this token [REDACTED:jwt]", False)
    # Prose past the window is still cut, and says so.
    text, truncated = _truncate_summary_text_flagged("word " * 2000)
    assert truncated and text.endswith("...")


# ---------------------------------------------------------------------------
# Session-family digests (telemetry migration 025)
# ---------------------------------------------------------------------------


def _digest_row(root: str = "root", **extra: object) -> dict:
    t0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
    row = {
        "family_root_session_id": root,
        "user_id": "user-2",
        "tool": "claude",
        "repo_owner": "abhirupghosh",
        "repo_name": "neura",
        "branch": "main",
        "title": "Repair the alembic head",
        "goal": "Unblock migrations",
        "outcome": "shipped",
        "summary_md": "# Repair the alembic head\n",
        "decisions": [{"what": "rebase", "why": "two heads", "alternatives_rejected": ["merge"]}],
        "dead_ends": [{"tried": "stamp", "why_failed": "hid it"}],
        "gotchas": [{"symptom": "two heads", "cause": "parallel work", "fix": "rebase"}],
        "follow_ups": ["add a CI check"],
        "artifacts": {
            "repos": ["abhirupghosh/neura"],
            "branches": ["main"],
            "prs": [
                {
                    "repo": "abhirupghosh/neura",
                    "number": 412,
                    "url": "https://github.com/abhirupghosh/neura/pull/412",
                    "confidence": "high",
                }
            ],
            "commits": [{"sha": "abc1234", "repo": None, "branch": None}],
            "files_touched": ["a.py"],
        },
        "model": "openai/gpt-6-luna",
        "prompt_version": "1",
        "redaction_version": "4",
        "source_watermark": t0,
        "source_sessions": 2,
        "family_started_at": t0,
        "family_last_activity_at": t0,
        "generated_at": t0,
    }
    row.update(extra)
    return row


class TestSessionDigest:
    def _effort_row(self) -> dict[str, Any]:
        return _digest_row(
            useful_work=True,
            useful_work_reason="Merged the fix",
            complexity="medium",
            human_equiv_hours=6.0,
        )

    def test_effort_estimate_hidden_until_the_owner_self_reports(self) -> None:
        import neura.server.api_telemetry as mod

        mod._EFFORT_GATE_CACHE.clear()
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(id="root")
        digests = AsyncMock()
        digests.get_for_session.return_value = self._effort_row()
        prod = AsyncMock()
        prod.has_calibration.return_value = False
        prod.calibration_pairs.return_value = []  # gate closed
        client = _client(sessions=sessions, digests=digests, productivity=prod)

        body = client.get("/api/telemetry/sessions/root/digest").json()
        assert body["human_equiv_hours"] is None and body["complexity"] is None
        assert body["useful_work"] is True  # the verdict itself is not an anchor

        prod.has_calibration.return_value = True
        body = client.get("/api/telemetry/sessions/root/digest").json()
        assert body["human_equiv_hours"] == 6.0 and body["complexity"] == "medium"

    def test_effort_estimate_shown_once_the_gate_passes(self) -> None:
        import neura.server.api_telemetry as mod

        mod._EFFORT_GATE_CACHE.clear()
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(id="root")
        digests = AsyncMock()
        digests.get_for_session.return_value = self._effort_row()
        prod = AsyncMock()
        prod.has_calibration.return_value = False
        prod.calibration_pairs.return_value = [
            {
                "user_id": f"u{i % 5}",
                "human_equiv_hours": 4.0,
                "self_reported_hours": 4.0,
                "complexity": ("medium", "large")[i % 2],
            }
            for i in range(30)
        ]
        body = (
            _client(sessions=sessions, digests=digests, productivity=prod)
            .get("/api/telemetry/sessions/root/digest")
            .json()
        )
        assert body["human_equiv_hours"] == 6.0
        mod._EFFORT_GATE_CACHE.clear()

    def test_no_productivity_repo_hides_the_estimate(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(id="root")
        digests = AsyncMock()
        digests.get_for_session.return_value = self._effort_row()
        body = (
            _client(sessions=sessions, digests=digests)
            .get("/api/telemetry/sessions/root/digest")
            .json()
        )
        assert body["human_equiv_hours"] is None

    def test_a_subagent_resolves_to_its_family_digest(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(id="child")
        digests = AsyncMock()
        digests.get_for_session.return_value = _digest_row()
        client = _client(sessions=sessions, digests=digests)

        r = client.get("/api/telemetry/sessions/child/digest")

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["session_id"] == "child"
        assert body["family_root_session_id"] == "root"
        assert body["is_root"] is False
        assert body["title"] == "Repair the alembic head"
        assert body["outcome"] == "shipped"
        assert body["decisions"][0]["alternatives_rejected"] == ["merge"]
        assert body["gotchas"][0]["fix"] == "rebase"
        assert body["artifacts"]["prs"][0]["url"].endswith("/pull/412")
        assert body["source_sessions"] == 2
        digests.get_for_session.assert_awaited_once_with("child")

    def test_the_root_is_the_root_whatever_the_path_spelling(self) -> None:
        root = "11111111-2222-4333-8444-555555555555"
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session(id=root)
        digests = AsyncMock()
        digests.get_for_session.return_value = _digest_row(family_root_session_id=root)
        client = _client(sessions=sessions, digests=digests)

        r = client.get(f"/api/telemetry/sessions/{root.upper()}/digest")

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["session_id"] == root and body["is_root"] is True
        digests.get_for_session.assert_awaited_once_with(root)

    def test_no_digest_yet_is_404(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        digests = AsyncMock()
        digests.get_for_session.return_value = None
        r = _client(sessions=sessions, digests=digests).get("/api/telemetry/sessions/s1/digest")
        assert r.status_code == 404

    def test_unknown_session_is_404_before_any_digest_read(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = None
        digests = AsyncMock()
        r = _client(sessions=sessions, digests=digests).get("/api/telemetry/sessions/nope/digest")
        assert r.status_code == 404
        digests.get_for_session.assert_not_awaited()

    def test_no_digest_repo_is_503(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _other_users_session()
        r = _client(sessions=sessions).get("/api/telemetry/sessions/s1/digest")
        assert r.status_code == 503

    def test_inactive_account_reads_nothing(self) -> None:
        sessions = AsyncMock()
        digests = AsyncMock()
        client = _client(sessions=sessions, digests=digests, user=_U(is_active=False))
        assert client.get("/api/telemetry/sessions/s1/digest").status_code == 403
        digests.get_for_session.assert_not_awaited()

    def test_list_rows_carry_the_digest_title(self) -> None:
        sessions = AsyncMock()
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        sessions.list_for_user.return_value = [
            _session_row(id="root", last_event_at=t0),
            _session_row(id="other", last_event_at=t0),
        ]
        digests = AsyncMock()
        digests.titles_for.return_value = {
            "root": {"title": "Repair the alembic head", "outcome": "shipped"}
        }
        client = _client(sessions=sessions, digests=digests)

        for view in ("summary", "full"):
            r = client.get(f"/api/telemetry/sessions?view={view}&scope=team")
            assert r.status_code == 200
            rows = {row["id"]: row for row in r.json()["sessions"]}
            assert rows["root"]["digest_title"] == "Repair the alembic head"
            assert rows["root"]["digest_outcome"] == "shipped"
            assert rows["other"]["digest_title"] is None
        assert sorted(digests.titles_for.await_args.args[0]) == ["other", "root"]

    def test_tree_rows_carry_the_digest_title_in_one_lookup(self) -> None:
        t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
        root = _session_row(id="root", ext_id="ext-root", last_event_at=t0) | {
            "parent_external_id": None
        }
        child = _session_row(id="child", ext_id="ext-child", last_event_at=t0) | {
            "parent_external_id": "ext-root"
        }
        grandchild = _session_row(id="gc", ext_id="ext-gc", last_event_at=t0) | {
            "kind": "workflow_run",
            "parent_external_id": "ext-child",
        }
        sessions = AsyncMock()
        sessions.get.return_value = child
        sessions.get_by_external.return_value = root
        sessions.list_children.return_value = [grandchild]
        digests = AsyncMock()
        digests.titles_for.return_value = {
            "root": {"title": "Repair the alembic head", "outcome": "shipped"}
        }
        r = _client(sessions=sessions, digests=digests).get("/api/telemetry/sessions/child/tree")
        assert r.status_code == 200
        body = r.json()
        # Same label list_sessions / get_session give the root row.
        assert body["ancestors"][0]["session"]["digest_title"] == "Repair the alembic head"
        assert body["ancestors"][0]["session"]["digest_outcome"] == "shipped"
        assert body["session"]["digest_title"] is None
        assert body["children"][0]["session"]["digest_title"] is None
        digests.titles_for.assert_awaited_once()
        assert sorted(digests.titles_for.await_args.args[0]) == ["child", "gc", "root"]

    def test_get_session_carries_the_digest_title(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _session_row(id="s1", last_event_at=None)
        digests = AsyncMock()
        digests.titles_for.return_value = {"s1": {"title": "T", "outcome": "partial"}}
        r = _client(sessions=sessions, digests=digests).get("/api/telemetry/sessions/s1")
        assert r.status_code == 200
        assert (r.json()["digest_title"], r.json()["digest_outcome"]) == ("T", "partial")


class TestSearchWithDigests:
    def _sessions(self) -> AsyncMock:
        sessions = AsyncMock()
        sessions.list_summaries_by_ids.return_value = [
            _summary("root", user_id="user-2"),
            _summary("solo", user_id="user-2", first_prompt_preview="speed up the job"),
        ]
        return sessions

    def test_digest_titles_label_families_and_digest_only_hits_are_kept(self) -> None:
        text = AsyncMock()
        with_units = _family_hit("root", ("root", 2, "human"), rank=0.9)
        with_units.digest = FamilyDigest(
            title="Repair the alembic head",
            outcome="shipped",
            matched=True,
            snippet="Repair the alembic head",
            highlights=[(11, 7)],
        )
        digest_only = FamilyHit(
            family_root_session_id="solo",
            best_rank=0.3,
            match_count=0,
            session_count=0,
            last_match_at=datetime(2026, 9, 21, tzinfo=UTC),
            digest=FamilyDigest(
                title="Rebuild the flywheel cache",
                outcome="partial",
                matched=True,
                snippet="Rebuild the flywheel cache",
                highlights=[(12, 8)],
            ),
        )
        text.search_families.return_value = FamilySearchResult(
            hits=[with_units, digest_only], total=2, scan="complete"
        )
        client = _client(sessions=self._sessions(), session_text=text)

        r = client.get("/api/telemetry/sessions/search?q=alembic")

        assert r.status_code == 200, r.text
        first, second = r.json()["hits"]
        assert first["session"]["digest_title"] == "Repair the alembic head"
        assert first["session"]["first_prompt_preview"] == "fix the alembic lock"
        assert first["digest"]["matched"] is True
        assert first["digest"]["highlights"] == [{"offset": 11, "length": 7}]
        assert first["seq"] == 2 and first["matches"]
        # Matched only in its digest: kept, with no event to jump to.
        assert second["family_root_session_id"] == "solo"
        assert second["matches"] == []
        assert second["seq"] == -1 and second["event_type"] == "digest"
        assert second["snippet"] == "Rebuild the flywheel cache"
        assert second["speaker"] is None
        assert second["session"]["digest_title"] == "Rebuild the flywheel cache"
        assert second["match_count"] == 0

    def test_unmatched_digest_still_titles_the_family(self) -> None:
        text = AsyncMock()
        hit = _family_hit("root", ("root", 2, "human"))
        hit.digest = FamilyDigest(title="Repair the alembic head", outcome="shipped")
        text.search_families.return_value = FamilySearchResult(hits=[hit], total=1, scan="complete")
        r = _client(sessions=self._sessions(), session_text=text).get(
            "/api/telemetry/sessions/search?q=alembic"
        )
        (body,) = r.json()["hits"]
        assert body["session"]["digest_title"] == "Repair the alembic head"
        assert body["digest"] == {
            "title": "Repair the alembic head",
            "outcome": "shipped",
            "matched": False,
            "snippet": None,
            "highlights": [],
        }
        assert body["snippet"] == "please inspect the alembic lock"

    def test_a_family_with_neither_units_nor_a_matched_digest_is_dropped(self) -> None:
        text = AsyncMock()
        empty = FamilyHit(
            family_root_session_id="root",
            best_rank=0.1,
            match_count=0,
            session_count=0,
            last_match_at=None,
            digest=FamilyDigest(title="T", outcome="unknown"),
        )
        text.search_families.return_value = FamilySearchResult(
            hits=[empty], total=1, scan="complete"
        )
        r = _client(sessions=self._sessions(), session_text=text).get(
            "/api/telemetry/sessions/search?q=alembic"
        )
        assert r.json()["hits"] == []
