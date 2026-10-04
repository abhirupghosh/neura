"""End-to-end reader tests over a REAL Postgres (Project 031).

Everything else covering rewind classification and in-session search
runs against fakes: ``tests/test_telemetry_branching.py`` feeds
:func:`classify_branches` hand-built row dicts, and
``tests/test_api_telemetry.py`` hangs ``AsyncMock`` repos off
``app.state.ctx``. Neither can catch the class of bug that actually
shipped here — SQL that reads ``payload->>'uuid'`` out of a payload the
real insert path never stored in that shape. So this module drives the
whole stack: ``POST /api/telemetry/events`` (the daemon's real upload
route, through ``TelemetryEventRepository.insert_batch``) → live JSONB
rows → ``GET /api/telemetry/sessions/{id}/events`` and
``/sessions/{id}/search`` (over the unprojected raw tail; the L1 half of
in-session search is covered by ``tests/test_telemetry_session_text_search.py``).

DSN opt-in is shared with ``tests/test_telemetry_repo.py``; without one
every test here skips.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import asyncpg
import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.repositories.telemetry_repo import (
    TelemetryDeviceRepository,
    TelemetryEventRepository,
    TelemetrySessionRepository,
)
from neura.db.repositories.telemetry_session_text_repo import TelemetrySessionTextRepository
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import (
    reset_branch_cache,
    telemetry_read_router,
    telemetry_router,
)
from tests.test_telemetry_repo import (
    _BOOTSTRAP_SQL,
    _DSN,
    _TABLES,
    _DatabasePoolAdapter,
    _init_connection,
    requires_db,
)

pytestmark = requires_db


@dataclass
class _U:
    id: str
    role: str = "viewer"
    is_active: bool = True


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    # The classification cache is process-global and keyed by session id
    # alone; a stale entry from a previous test would mask a real
    # regression here.
    reset_branch_cache()
    yield
    reset_branch_cache()
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _stub_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """No GitHub App configured — the read routes enrich from it otherwise."""
    from neura.telemetry import repo_matcher

    async def _empty(**_kwargs: object) -> list:
        return []

    monkeypatch.setattr(repo_matcher, "enumerate_app_accessible_repos", _empty)


@pytest_asyncio.fixture()
async def pg_pool() -> AsyncIterator[asyncpg.Pool]:
    assert _DSN is not None
    pool = await asyncpg.create_pool(dsn=_DSN, min_size=1, max_size=4, init=_init_connection)
    try:
        async with pool.acquire() as conn:
            await conn.execute(_BOOTSTRAP_SQL)
            await conn.execute(
                "ALTER TABLE public.telemetry_sessions ADD COLUMN IF NOT EXISTS repo_source TEXT"
            )
            await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        yield pool
    finally:
        try:
            async with pool.acquire() as conn:
                await conn.execute("TRUNCATE " + ", ".join(_TABLES) + " RESTART IDENTITY CASCADE")
        finally:
            await pool.close()


@pytest_asyncio.fixture()
async def client(pg_pool: asyncpg.Pool) -> AsyncIterator[tuple[httpx.AsyncClient, str]]:
    """The real telemetry routers wired to real repositories on ``pg_pool``."""
    user_id = uuid.uuid4().hex[:32]
    async with pg_pool.acquire() as conn:
        await conn.execute("INSERT INTO public.telemetry_test_users (id) VALUES ($1)", user_id)

    adapter = _DatabasePoolAdapter(pg_pool)
    app = FastAPI()
    app.include_router(telemetry_router)
    app.include_router(telemetry_read_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.dependency_overrides[read_rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):  # type: ignore[no-untyped-def]
            request.state.user = _U(id=user_id)
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        telemetry_device_repo=TelemetryDeviceRepository(adapter),  # type: ignore[arg-type]
        telemetry_session_repo=TelemetrySessionRepository(adapter),  # type: ignore[arg-type]
        telemetry_event_repo=TelemetryEventRepository(adapter),  # type: ignore[arg-type]
        telemetry_session_text_repo=TelemetrySessionTextRepository(adapter),  # type: ignore[arg-type]
        telemetry_agg_repo=None,
        database_view_repo=None,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http, user_id


_T0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)


def _line(
    idx: int,
    *,
    external_session_id: str,
    type: str,
    uuid_: str,
    parent: str | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One uploaded event, shaped like a Claude Code JSONL line.

    ``uuid`` / ``parentUuid`` / ``isSidechain`` sit at the TOP level of
    the payload — the shape ``neura.telemetry.derivation.event`` parses
    and the shape ``list_lineage_for_session`` projects.
    """
    payload: dict[str, Any] = {
        "uuid": uuid_,
        "parentUuid": parent,
        "isSidechain": False,
        "cwd": "/home/dev/proj",
        "gitBranch": "main",
    }
    payload.update(extra or {})
    return {
        "external_session_id": external_session_id,
        "tool": "claude",
        "type": type,
        "occurred_at": (_T0 + timedelta(seconds=idx)).isoformat(),
        # min_length=32 on the upload schema.
        "idempotency_key": f"{external_session_id}-{idx:04d}".ljust(32, "0"),
        "payload": payload,
    }


def _rewound_session(external_session_id: str) -> list[dict[str, Any]]:
    """A Claude session where the user rewound one turn and re-asked.

    File order (``seq``) vs lineage:

    * 0 ``user_message`` a         — "add the endpoint"
    * 1 ``assistant_message`` b    — parented on a
    * 2 ``user_message`` c         — parented on b  ─┐ ABANDONED: the
    * 3 ``assistant_message`` d    — parented on c   │ turn the user
    * 4 ``tool_call`` e            — parented on d  ─┘ rewound away from
    * 5 ``user_message`` f         — parented on b (the fork point)
    * 6 ``assistant_message`` g
    * 7 ``tool_call`` h
    * 8 ``tool_result`` i
    * 9 ``assistant_message`` j

    ``b`` has two children (2 and 5). The first subtree closes out at
    seq 4, strictly before the survivor's subtree opens at seq 5 — rule
    (e) — it runs to three nodes — rule (e2) — it carries conversation —
    rule (e3) — and none of it is a sidechain — rule (e4). So it is a
    real rewind, not an interleaved parallel tool call.
    """
    sid = external_session_id
    return [
        _line(0, external_session_id=sid, type="user_message", uuid_="a", parent=None),
        _line(1, external_session_id=sid, type="assistant_message", uuid_="b", parent="a"),
        _line(2, external_session_id=sid, type="user_message", uuid_="c", parent="b"),
        _line(3, external_session_id=sid, type="assistant_message", uuid_="d", parent="c"),
        _line(4, external_session_id=sid, type="tool_call", uuid_="e", parent="d"),
        _line(5, external_session_id=sid, type="user_message", uuid_="f", parent="b"),
        _line(6, external_session_id=sid, type="assistant_message", uuid_="g", parent="f"),
        _line(7, external_session_id=sid, type="tool_call", uuid_="h", parent="g"),
        _line(8, external_session_id=sid, type="tool_result", uuid_="i", parent="h"),
        _line(9, external_session_id=sid, type="assistant_message", uuid_="j", parent="i"),
    ]


async def _upload(http: httpx.AsyncClient, events: list[dict[str, Any]]) -> str:
    r = await http.post("/api/telemetry/events", json={"events": events})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] == len(events), body
    return next(iter(body["sessions"].values()))


class TestRewindClassificationOverRealRows:
    async def test_abandoned_branch_is_marked_across_a_page_boundary(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        http, _user_id = client
        session_id = await _upload(http, _rewound_session("rewind-1"))

        # limit=4 splits the abandoned subtree (seqs 2-4) across two
        # pages: the classification must come from the WHOLE session's
        # lineage, not from the rows on the page being rendered.
        p1 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/events",
                params={"limit": 4},
            )
        ).json()
        assert [e["seq"] for e in p1["events"]] == [0, 1, 2, 3]
        assert p1["next_after_seq"] == 3
        assert p1["branching"] == "computed"
        assert [e["branch"] for e in p1["events"]] == [
            "active",
            "active",
            "abandoned",
            "abandoned",
        ]
        assert [e["fork_id"] for e in p1["events"]] == [None, None, "fork-2", "fork-2"]

        # The fork inventory is whole-session, so page 1 can already
        # label a fork that runs past its last row (end_seq 4).
        assert p1["forks"] == [
            {
                "fork_id": "fork-2",
                "start_seq": 2,
                "end_seq": 4,
                "event_count": 3,
                "rejoin_seq": 5,
            }
        ]

        p2 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/events",
                params={"limit": 4, "after_seq": 3},
            )
        ).json()
        assert [e["seq"] for e in p2["events"]] == [4, 5, 6, 7]
        # seq 4 is the tail of the abandoned subtree; 5 is where the
        # surviving conversation picks back up.
        assert [e["branch"] for e in p2["events"]] == [
            "abandoned",
            "active",
            "active",
            "active",
        ]
        assert p2["forks"] == p1["forks"]
        assert p2["branching"] == "computed"

        p3 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/events",
                params={"limit": 4, "after_seq": 7},
            )
        ).json()
        assert [e["seq"] for e in p3["events"]] == [8, 9]
        assert all(e["branch"] == "active" for e in p3["events"])
        assert p3["next_after_seq"] is None

    async def test_lineage_projects_out_of_the_really_stored_payload(
        self,
        client: tuple[httpx.AsyncClient, str],
        pg_pool: asyncpg.Pool,
    ) -> None:
        """Guard on the insert path's JSONB shape.

        The classification above is only meaningful if the payload
        landed as a jsonb OBJECT. A double-encoded payload (a
        ``json.dumps`` codec stacked on ``_payload_for_jsonb``'s
        already-serialized string) stores a jsonb *string scalar*
        instead: ``payload->>'uuid'`` then returns NULL for every row,
        the lineage comes back empty, and every event silently reads
        "active" — a green-looking false negative. Assert the storage
        shape directly so that failure can never be silent again.
        """
        http, _user_id = client
        session_id = await _upload(http, _rewound_session("rewind-2"))

        async with pg_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT seq, jsonb_typeof(payload) AS kind, payload->>'uuid' AS uuid, "
                "payload->>'parentUuid' AS parent_uuid, payload->>'isSidechain' AS is_sidechain "
                "FROM public.telemetry_events WHERE session_id = $1 ORDER BY seq",
                uuid.UUID(session_id),
            )

        assert [r["kind"] for r in rows] == ["object"] * 10
        assert [r["uuid"] for r in rows] == list("abcdefghij")
        assert [r["parent_uuid"] for r in rows] == [
            None,
            "a",
            "b",
            "c",
            "d",
            "b",
            "f",
            "g",
            "h",
            "i",
        ]
        # ``->>`` renders JSON booleans as text; the classifier's
        # ``_flag`` parses that back rather than calling ``bool()``.
        assert {r["is_sidechain"] for r in rows} == {"false"}

    async def test_a_rewind_landing_between_pages_changes_the_version_and_the_map(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        """The staleness case the ``branch_version`` protocol exists for.

        A LIVE session: the reader pages the first five events while the
        user is still working, then the user rewinds. The rows the first
        page already delivered as ``active`` are now abandoned, but the
        reader is holding that page client-side and would keep the stale
        stamps until a full reload. ``branch_version`` moving is the
        signal, and ``/branches`` is the correction.
        """
        http, _user_id = client

        # Phase 1 — the straight a→b→c→d→e chain, no branch point yet.
        session_id = await _upload(http, _rewound_session("rewind-live")[:5])
        p1 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/events",
                params={"limit": 5},
            )
        ).json()
        assert [e["seq"] for e in p1["events"]] == [0, 1, 2, 3, 4]
        assert [e["branch"] for e in p1["events"]] == ["active"] * 5
        version_1 = p1["branch_version"]
        assert len(version_1) == 16

        # Phase 2 — the user rewinds to ``b`` and re-asks. seq 5 is
        # ``f``, parented on ``b``, which forks the session.
        assert await _upload(http, _rewound_session("rewind-live")[5:]) == session_id
        # Stand in for the 30s classification TTL expiring.
        reset_branch_cache()

        p2 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/events",
                params={"limit": 5, "after_seq": 4},
            )
        ).json()
        assert [e["seq"] for e in p2["events"]] == [5, 6, 7, 8, 9]
        assert p2["branching"] == "computed"
        version_2 = p2["branch_version"]
        assert version_2 != version_1

        # ...and the map re-classifies rows the FIRST page already
        # served as active. Re-stamping from here is what saves the
        # reader a full reload.
        branches = (await http.get(f"/api/telemetry/sessions/{session_id}/branches")).json()
        assert branches["branch_version"] == version_2
        assert branches["branching"] == "computed"
        assert branches["abandoned"] == [
            {"seq": 2, "fork_id": "fork-2"},
            {"seq": 3, "fork_id": "fork-2"},
            {"seq": 4, "fork_id": "fork-2"},
        ]
        assert branches["truncated"] is False
        assert branches["forks"] == [
            {
                "fork_id": "fork-2",
                "start_seq": 2,
                "end_seq": 4,
                "event_count": 3,
                "rejoin_seq": 5,
            }
        ]

    async def test_non_claude_session_stays_fully_active(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        # Codex ships no ``uuid``, so there is no lineage to read. The
        # answer must be "unavailable" + everything active, never a
        # confident "no forks found".
        http, _user_id = client
        events = [
            {
                "external_session_id": "codex-1",
                "tool": "codex",
                "type": "user_message",
                "occurred_at": (_T0 + timedelta(seconds=i)).isoformat(),
                "idempotency_key": f"codex-1-{i:04d}".ljust(32, "0"),
                "payload": {"text": f"step {i}"},
            }
            for i in range(3)
        ]
        session_id = await _upload(http, events)

        body = (await http.get(f"/api/telemetry/sessions/{session_id}/events")).json()
        assert body["branching"] == "unavailable"
        assert body["forks"] == []
        assert all(e["branch"] == "active" for e in body["events"])
        assert all(e["fork_id"] is None for e in body["events"])


class TestSearchInSessionOverRealRows:
    # Freshly uploaded events are past the session's L1 projection watermark
    # (nothing has projected them), so these exercise the raw tail of
    # in-session search: literal substring over the user / assistant MESSAGE
    # text, never the serialized payload. ``%`` and ``_`` are ILIKE wildcards
    # and ``\`` is the ESCAPE character, so all three have to survive the
    # round trip as literals. The multi-byte run in front of the needle
    # pushes the match past the 120-char snippet lead, where a byte-vs-
    # character confusion would show up as a lost or misplaced match.
    NEEDLE = "50%_off\\"
    CONTENT = "50%_off\\path"
    PREFIX = "é" * 200
    SUFFIX = "z" * 200

    async def _seed(self, http: httpx.AsyncClient, sid: str) -> str:
        events = [
            _line(
                0,
                external_session_id=sid,
                type="user_message",
                uuid_="a",
                parent=None,
                extra={"text": "nothing to see"},
            ),
            _line(
                1,
                external_session_id=sid,
                type="assistant_message",
                uuid_="b",
                parent="a",
                # Decoys: these match only if ``_`` / ``%`` leak through
                # as ILIKE wildcards instead of literal characters.
                extra={"text": "50%Zoff\\path and 50X_off\\path"},
            ),
            _line(
                2,
                external_session_id=sid,
                type="assistant_message",
                uuid_="c",
                parent="b",
                extra={"text": f"{self.PREFIX}{self.CONTENT}{self.SUFFIX}"},
            ),
            _line(
                3,
                external_session_id=sid,
                type="tool_call",
                uuid_="d",
                parent="c",
                # Tool traffic is not natural language: never a hit.
                extra={"text": f"cat notes.txt # {self.CONTENT}"},
            ),
        ]
        return await _upload(http, events)

    async def test_match_seq_and_snippet_offsets_are_right(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        http, _user_id = client
        session_id = await self._seed(http, "search-1")

        body = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": self.NEEDLE},
            )
        ).json()

        assert body["scan"] == "complete"
        # Only seq 2 — the wildcard decoys on seq 1 must not match, and the
        # tool call on seq 3 is not searched at all.
        assert [h["seq"] for h in body["hits"]] == [2]
        hit = body["hits"][0]
        assert hit["type"] == "assistant_message"
        assert body["next_after_seq"] is None

        snippet, offset = hit["snippet"], hit["snippet_offset"]
        assert offset >= 0
        # UTF-16 units; every character here is in the BMP, so they agree
        # with Python indices.
        assert snippet[offset : offset + hit["match_length"]] == self.NEEDLE
        # Clipped on both sides: the lead was trimmed (match is ~200 chars
        # in) and the window filled up before the suffix ran out.
        assert snippet.startswith("…")
        assert snippet.endswith("…")
        assert "é" in snippet[:offset]
        assert "z" in snippet[offset + len(self.CONTENT) :]
        assert self.CONTENT in snippet

    async def test_backslash_matches_the_text_not_its_json_escape(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        """A ``\\`` the user saw is one character to search, as typed.

        The old search scanned ``payload::text`` — serialized JSON — so a
        backslash only matched in its two-character escaped form. Search now
        reads the message text itself, so the literal finds the row and the
        JSON-escaped spelling finds nothing.
        """
        http, _user_id = client
        session_id = await self._seed(http, "search-esc")

        literal = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": self.CONTENT},
            )
        ).json()
        assert [h["seq"] for h in literal["hits"]] == [2]

        escaped = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": self.CONTENT.replace("\\", "\\\\")},
            )
        ).json()
        assert escaped["hits"] == []

    async def test_json_keys_never_match(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        http, _user_id = client
        session_id = await self._seed(http, "search-keys")

        body = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": "parentUuid"},
            )
        ).json()
        assert body["scan"] == "complete"
        assert body["hits"] == []

    async def test_wildcards_in_the_needle_stay_literal(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        http, _user_id = client
        session_id = await self._seed(http, "search-2")

        # Unescaped, ``%_%`` is the ILIKE pattern "any char, anywhere" —
        # it would return every message in the session. Escaped, it is a
        # three-character literal that appears in none of them.
        body = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": "%_%"},
            )
        ).json()
        assert body["scan"] == "complete"
        assert body["hits"] == []

        hit = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": "50%_off"},
            )
        ).json()
        assert [h["seq"] for h in hit["hits"]] == [2]

    async def test_keyset_pagination_walks_matches_in_seq_order(
        self,
        client: tuple[httpx.AsyncClient, str],
    ) -> None:
        http, _user_id = client
        sid = "search-page"
        events = [
            _line(
                i,
                external_session_id=sid,
                type="user_message",
                uuid_=f"u{i}",
                parent=None if i == 0 else f"u{i - 1}",
                extra={"text": f"needle-token run {i}"},
            )
            for i in range(5)
        ]
        session_id = await _upload(http, events)

        page1 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": "needle-token", "limit": 2},
            )
        ).json()
        assert [h["seq"] for h in page1["hits"]] == [0, 1]
        assert page1["next_after_seq"] == 1

        page2 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": "needle-token", "limit": 2, "after_seq": 1},
            )
        ).json()
        assert [h["seq"] for h in page2["hits"]] == [2, 3]
        assert page2["next_after_seq"] == 3

        page3 = (
            await http.get(
                f"/api/telemetry/sessions/{session_id}/search",
                params={"q": "needle-token", "limit": 2, "after_seq": 3},
            )
        ).json()
        assert [h["seq"] for h in page3["hits"]] == [4]
        assert page3["next_after_seq"] is None
