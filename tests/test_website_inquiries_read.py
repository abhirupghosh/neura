"""Tests for the authed read surface ``GET /api/website-inquiries``.

Same shape as ``tests/test_website_inquiries_ingest.py``: bare
``FastAPI()`` + ``include_router``, a ``SimpleNamespace`` ctx on
``app.state``, ``monkeypatch.setenv``, ``get_settings.cache_clear()``.

The router carries its auth as router-level dependencies, so the
"401 without a bearer" cases mount the real router rather than a stub —
an auth test that stubs out auth proves nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.server.api_website_inquiries import (
    MAX_LIST_LIMIT,
    MAX_LIST_OFFSET,
    posthog_links,
    website_inquiries_router,
)

_TOKEN = "shared-api-token"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}


def _row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": "0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa",
        "request_id": "3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b",
        "form_type": "demo",
        "name": "Ada Lovelace",
        "work_email": "ada@example.com",
        "company": "Analytical Engines Ltd",
        "systems": "Salesforce, SAP ECC",
        "topic": None,
        "message": None,
        "context": {
            "pagePath": "/book-a-demo",
            "referrer": "https://www.linkedin.com/",
            "attribution": {"utm_source": "linkedin"},
            "posthogDistinctId": "0198c0de-aaaa-7bbb-8ccc-dddddddddddd",
            "posthogSessionId": "0198c0de-eeee-7fff-8000-111111111111",
        },
        "submitted_at": datetime(2026, 8, 9, 12, 0, tzinfo=UTC),
        "received_at": datetime(2026, 8, 9, 12, 0, 5, tzinfo=UTC),
        "posthog_snapshot": None,
        "posthog_snapshot_at": None,
        "processing_status": "pending",
        "created_at": datetime(2026, 8, 9, 12, 0, 5, tzinfo=UTC),
    }
    row.update(overrides)
    return row


class _StubRepo:
    def __init__(self, rows: list[dict[str, Any]] | None = None, total: int | None = None):
        self.rows = rows if rows is not None else [_row()]
        self.total = total if total is not None else len(self.rows)
        self.list_kwargs: dict[str, Any] = {}
        self.get_ids: list[str] = []

    async def list_inquiries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        self.list_kwargs = kwargs
        return list(self.rows), self.total

    async def get(self, inquiry_id: str) -> dict[str, Any] | None:
        self.get_ids.append(inquiry_id)
        for row in self.rows:
            if str(row["id"]) == inquiry_id:
                return row
        return None


def _build_app(repo: object | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(website_inquiries_router)
    app.state.ctx = SimpleNamespace(website_inquiry_repo=repo or _StubRepo())
    return app


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def _authed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("API_AUTH_TOKEN", _TOKEN)
    monkeypatch.setenv("POSTHOG_PROJECT_ID", "12345")
    monkeypatch.setenv("POSTHOG_API_HOST", "https://us.posthog.com")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class TestAuth:
    def test_list_requires_a_bearer(self, _authed) -> None:
        resp = TestClient(_build_app()).get("/api/website-inquiries")
        assert resp.status_code in (401, 403)

    def test_detail_requires_a_bearer(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            "/api/website-inquiries/0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa"
        )
        assert resp.status_code in (401, 403)

    def test_wrong_bearer_is_rejected(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            "/api/website-inquiries",
            headers={"Authorization": "Bearer nope"},
        )
        assert resp.status_code == 401

    def test_shared_token_is_accepted(self, _authed) -> None:
        resp = TestClient(_build_app()).get("/api/website-inquiries", headers=_AUTH)
        assert resp.status_code == 200


class TestList:
    def test_returns_rows_and_total(self, _authed) -> None:
        repo = _StubRepo([_row()], total=1)
        resp = TestClient(_build_app(repo)).get("/api/website-inquiries", headers=_AUTH)
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["limit"] == 50
        assert body["offset"] == 0
        assert body["next_offset"] is None
        item = body["inquiries"][0]
        assert item["name"] == "Ada Lovelace"
        assert item["company"] == "Analytical Engines Ltd"
        assert item["page_path"] == "/book-a-demo"
        assert item["attribution"] == {"utm_source": "linkedin"}
        assert item["has_snapshot"] is False
        # The raw context is a detail-only field — the table does not need it.
        assert "context" not in item

    def test_default_limit_is_50(self, _authed) -> None:
        repo = _StubRepo()
        TestClient(_build_app(repo)).get("/api/website-inquiries", headers=_AUTH)
        assert repo.list_kwargs["limit"] == 50
        assert repo.list_kwargs["offset"] == 0

    def test_limit_over_the_cap_is_422(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            f"/api/website-inquiries?limit={MAX_LIST_LIMIT + 1}", headers=_AUTH
        )
        assert resp.status_code == 422

    def test_limit_at_the_cap_is_allowed(self, _authed) -> None:
        repo = _StubRepo()
        resp = TestClient(_build_app(repo)).get(
            f"/api/website-inquiries?limit={MAX_LIST_LIMIT}", headers=_AUTH
        )
        assert resp.status_code == 200
        assert repo.list_kwargs["limit"] == MAX_LIST_LIMIT

    def test_zero_and_negative_limits_are_422(self, _authed) -> None:
        client = TestClient(_build_app())
        assert client.get("/api/website-inquiries?limit=0", headers=_AUTH).status_code == 422
        assert client.get("/api/website-inquiries?offset=-1", headers=_AUTH).status_code == 422

    def test_offset_over_the_cap_is_422(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            f"/api/website-inquiries?offset={MAX_LIST_OFFSET + 1}", headers=_AUTH
        )
        assert resp.status_code == 422

    def test_int64_overflow_offset_is_422_not_500(self, _authed) -> None:
        """``?offset=2**63`` passes ``ge=0`` but overflows asyncpg's int8
        codec, and no handler catches OverflowError — a 500 on a read
        anyone authenticated can call."""
        repo = _StubRepo()
        resp = TestClient(_build_app(repo)).get(
            f"/api/website-inquiries?offset={2**63}", headers=_AUTH
        )
        assert resp.status_code == 422
        assert repo.list_kwargs == {}, "an overflowing offset must not reach the database"

    def test_offset_at_the_cap_is_allowed(self, _authed) -> None:
        repo = _StubRepo()
        resp = TestClient(_build_app(repo)).get(
            f"/api/website-inquiries?offset={MAX_LIST_OFFSET}", headers=_AUTH
        )
        assert resp.status_code == 200
        assert repo.list_kwargs["offset"] == MAX_LIST_OFFSET

    def test_next_offset_advances_while_rows_remain(self, _authed) -> None:
        repo = _StubRepo([_row(), _row(id="b"), _row(id="c")], total=10)
        resp = TestClient(_build_app(repo)).get(
            "/api/website-inquiries?limit=3&offset=0", headers=_AUTH
        )
        assert resp.json()["next_offset"] == 3

    def test_next_offset_is_null_on_the_last_page(self, _authed) -> None:
        repo = _StubRepo([_row()], total=4)
        resp = TestClient(_build_app(repo)).get(
            "/api/website-inquiries?limit=3&offset=3", headers=_AUTH
        )
        assert resp.json()["next_offset"] is None

    def test_status_filter_is_forwarded(self, _authed) -> None:
        repo = _StubRepo()
        resp = TestClient(_build_app(repo)).get(
            "/api/website-inquiries?status=snapshot_done", headers=_AUTH
        )
        assert resp.status_code == 200
        assert repo.list_kwargs["processing_status"] == "snapshot_done"

    def test_unknown_status_is_422_not_an_empty_page(self, _authed) -> None:
        """An empty page reads as 'no leads', which is a lie worth avoiding."""
        resp = TestClient(_build_app()).get("/api/website-inquiries?status=bogus", headers=_AUTH)
        assert resp.status_code == 422

    def test_form_type_filter_is_forwarded(self, _authed) -> None:
        repo = _StubRepo()
        TestClient(_build_app(repo)).get("/api/website-inquiries?form_type=contact", headers=_AUTH)
        assert repo.list_kwargs["form_type"] == "contact"

    def test_unknown_form_type_is_422(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            "/api/website-inquiries?form_type=partnership", headers=_AUTH
        )
        assert resp.status_code == 422

    def test_503_when_storage_is_unwired(self, _authed) -> None:
        app = FastAPI()
        app.include_router(website_inquiries_router)
        app.state.ctx = SimpleNamespace(website_inquiry_repo=None)
        resp = TestClient(app).get("/api/website-inquiries", headers=_AUTH)
        assert resp.status_code == 503


class TestHasSnapshot:
    """The list query computes the boolean in SQL; the detail query
    selects the blob. Both shapes must produce the same field."""

    def test_list_uses_the_computed_column(self, _authed) -> None:
        row = _row(processing_status="snapshot_done")
        row.pop("posthog_snapshot")
        row["has_snapshot"] = True
        resp = TestClient(_build_app(_StubRepo([row]))).get("/api/website-inquiries", headers=_AUTH)
        assert resp.json()["inquiries"][0]["has_snapshot"] is True

    def test_list_computed_false_is_respected(self, _authed) -> None:
        row = _row()
        row.pop("posthog_snapshot")
        row["has_snapshot"] = False
        resp = TestClient(_build_app(_StubRepo([row]))).get("/api/website-inquiries", headers=_AUTH)
        assert resp.json()["inquiries"][0]["has_snapshot"] is False

    def test_detail_falls_back_to_the_blob(self, _authed) -> None:
        repo = _StubRepo([_row(posthog_snapshot={"personEvents": []})])
        resp = TestClient(_build_app(repo)).get(
            "/api/website-inquiries/0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa", headers=_AUTH
        )
        assert resp.json()["has_snapshot"] is True


class TestHasSessionRecording:
    """Tri-state: ``true`` / ``false`` / ``null``.

    PostHog mints a session id for every visitor whether or not a
    recording is ever captured, so a well-formed ``posthog_replay_url``
    can point at a session with nothing behind it. The snapshot job
    resolves that into ``posthog_snapshot.hasSessionRecording``; this is
    the field that surfaces it.

    ``null`` is not a decoration. The job runs on a 30-minute settle
    window, so a fresh lead legitimately has no answer, and collapsing
    that into ``false`` would tell a salesperson "no recording" for the
    first half hour of every lead's life.
    """

    def _list_item(self, repo: _StubRepo) -> dict[str, Any]:
        resp = TestClient(_build_app(repo)).get("/api/website-inquiries", headers=_AUTH)
        assert resp.status_code == 200
        return resp.json()["inquiries"][0]

    def _detail(self, repo: _StubRepo) -> dict[str, Any]:
        resp = TestClient(_build_app(repo)).get(
            "/api/website-inquiries/0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa", headers=_AUTH
        )
        assert resp.status_code == 200
        return resp.json()

    # -- detail: derived from the blob the detail query selects ---------

    def test_detail_true_when_the_snapshot_says_so(self, _authed) -> None:
        repo = _StubRepo(
            [
                _row(
                    processing_status="snapshot_done",
                    posthog_snapshot={"hasSessionRecording": True, "personEvents": []},
                )
            ]
        )
        assert self._detail(repo)["has_session_recording"] is True

    def test_detail_false_when_the_snapshot_says_so(self, _authed) -> None:
        repo = _StubRepo(
            [
                _row(
                    processing_status="snapshot_done",
                    posthog_snapshot={"hasSessionRecording": False, "personEvents": []},
                )
            ]
        )
        assert self._detail(repo)["has_session_recording"] is False

    def test_detail_null_when_there_is_no_snapshot(self, _authed) -> None:
        """The row is younger than the settle window — nobody has looked."""
        assert self._detail(_StubRepo([_row()]))["has_session_recording"] is None

    def test_detail_null_when_the_snapshot_predates_the_flag(self, _authed) -> None:
        repo = _StubRepo([_row(posthog_snapshot={"personEvents": [], "sessionEvents": []})])
        assert self._detail(repo)["has_session_recording"] is None

    def test_detail_tolerates_a_json_string_snapshot(self, _authed) -> None:
        """The column is JSONB on a pool with no asyncpg codec."""
        repo = _StubRepo([_row(posthog_snapshot='{"hasSessionRecording": true}')])
        assert self._detail(repo)["has_session_recording"] is True

    def test_detail_null_for_a_non_boolean_flag(self, _authed) -> None:
        """A shape we did not write is 'not determined', not 'yes'."""
        repo = _StubRepo([_row(posthog_snapshot={"hasSessionRecording": "yes"})])
        assert self._detail(repo)["has_session_recording"] is None

    # -- list: derived from the column the page query computes in SQL ---

    def _list_row(self, value: bool | None) -> dict[str, Any]:
        row = _row(processing_status="snapshot_done")
        row.pop("posthog_snapshot")
        row["has_snapshot"] = True
        row["has_session_recording"] = value
        return row

    def test_list_true_from_the_computed_column(self, _authed) -> None:
        assert self._list_item(_StubRepo([self._list_row(True)]))["has_session_recording"] is True

    def test_list_false_from_the_computed_column(self, _authed) -> None:
        assert self._list_item(_StubRepo([self._list_row(False)]))["has_session_recording"] is False

    def test_list_null_from_the_computed_column(self, _authed) -> None:
        """SQL NULL — no snapshot yet, or one written before the flag."""
        assert self._list_item(_StubRepo([self._list_row(None)]))["has_session_recording"] is None

    def test_list_falls_back_to_the_blob_when_the_column_is_absent(self, _authed) -> None:
        repo = _StubRepo([_row(posthog_snapshot={"hasSessionRecording": True})])
        assert self._list_item(repo)["has_session_recording"] is True

    def test_replay_url_survives_a_false_flag(self, _authed) -> None:
        """The URL is not suppressed server-side.

        The UI needs it for the positive case and needs the flag to
        decide; the person link stays useful either way, because the
        person page resolves whether or not a recording exists.
        """
        item = self._list_item(_StubRepo([self._list_row(False)]))
        assert item["posthog_replay_url"] == (
            "https://us.posthog.com/project/12345/replay/0198c0de-eeee-7fff-8000-111111111111"
        )
        assert item["posthog_person_url"] == (
            "https://us.posthog.com/project/12345/person/0198c0de-aaaa-7bbb-8ccc-dddddddddddd"
        )


class TestDetail:
    def test_returns_the_full_row(self, _authed) -> None:
        snapshot = {"personEvents": [{"event": "$pageview"}], "sessionEvents": []}
        repo = _StubRepo(
            [
                _row(
                    posthog_snapshot=snapshot,
                    posthog_snapshot_at=datetime(2026, 8, 9, 12, 35, tzinfo=UTC),
                    processing_status="snapshot_done",
                )
            ]
        )
        resp = TestClient(_build_app(repo)).get(
            "/api/website-inquiries/0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa", headers=_AUTH
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["posthog_snapshot"] == snapshot
        assert body["has_snapshot"] is True
        assert body["context"]["pagePath"] == "/book-a-demo"
        assert body["processing_status"] == "snapshot_done"

    def test_unknown_id_is_404(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            "/api/website-inquiries/11111111-1111-4111-8111-111111111111", headers=_AUTH
        )
        assert resp.status_code == 404

    def test_malformed_id_is_404_not_500(self, _authed) -> None:
        """``id`` is a uuid column — a non-UUID bind would raise DataError."""
        repo = _StubRepo()
        resp = TestClient(_build_app(repo)).get("/api/website-inquiries/not-a-uuid", headers=_AUTH)
        assert resp.status_code == 404
        assert repo.get_ids == [], "a malformed id must not reach the database"


class TestPostHogLinks:
    """Link derivation is server-side so the rules live in one place."""

    def test_ignores_the_stored_replay_url_entirely(self, _authed) -> None:
        """The stored URL is never rendered, even when it looks fine.

        posthog-js builds it as /project/<api_token>/replay/<id> — the
        write key where the UI wants the numeric project id — so the
        links did not resolve. We hold the session id, so the canonical
        URL is always constructible; the stored one is pure downside.
        """
        stored = "https://us.posthog.com/project/phc_liveWriteKey/replay/sess-1?t=699"
        replay, _ = posthog_links({"posthogReplayUrl": stored, "posthogSessionId": "sess-2"})
        assert replay == "https://us.posthog.com/project/12345/replay/sess-2"
        assert "phc_" not in replay

    def test_token_shaped_stored_url_never_reaches_the_href(self, _authed) -> None:
        """Regression lock for the 2026-08-10 dead-link bug."""
        stored = (
            "https://us.posthog.com/project/"
            "phc_CY9ScDHAYWNVWWDHQnhBYgFPfXZxdeC87H5pFx47uqJZ/replay/"
            "019feaf9-47c7-7159-864d-0923b25a2f2f?t=699"
        )
        replay, _ = posthog_links(
            {"posthogReplayUrl": stored, "posthogSessionId": "019feaf9-47c7-7159-864d-0923b25a2f2f"}
        )
        assert replay == (
            "https://us.posthog.com/project/12345/replay/019feaf9-47c7-7159-864d-0923b25a2f2f"
        )

    def test_constructs_a_replay_url_from_the_session_id(self, _authed) -> None:
        replay, _ = posthog_links({"posthogSessionId": "0198c0de-eeee-7fff"})
        assert replay == "https://us.posthog.com/project/12345/replay/0198c0de-eeee-7fff"

    def test_no_ids_means_no_links(self, _authed) -> None:
        assert posthog_links({"pagePath": "/book-a-demo"}) == (None, None)

    def test_non_dict_context_is_tolerated(self, _authed) -> None:
        assert posthog_links(None) == (None, None)
        assert posthog_links("nope") == (None, None)

    def test_person_url_uses_the_distinct_id(self, _authed) -> None:
        _, person = posthog_links({"posthogDistinctId": "abc123"})
        assert person == "https://us.posthog.com/project/12345/person/abc123"

    def test_distinct_id_is_url_encoded(self, _authed) -> None:
        _, person = posthog_links({"posthogDistinctId": "ada@example.com/x?y=1"})
        assert person == (
            "https://us.posthog.com/project/12345/person/ada%40example.com%2Fx%3Fy%3D1"
        )

    def test_session_id_is_url_encoded(self, _authed) -> None:
        replay, _ = posthog_links({"posthogSessionId": "a/b c"})
        assert replay == "https://us.posthog.com/project/12345/replay/a%2Fb%20c"

    @pytest.mark.parametrize(
        "hostile",
        [
            "javascript:alert(1)",
            "https://evil.example.com/project/12345/replay/x",
            "data:text/html,<script>alert(1)</script>",
            "not a url at all",
        ],
    )
    def test_hostile_stored_replay_url_is_not_rendered(self, _authed, hostile: str) -> None:
        """``posthogReplayUrl`` is client-supplied and ends up in an href.

        A ``javascript:`` value would be stored XSS against whoever
        opens the lead; an off-host https value would be a phishing hop
        wearing our chrome. Ignoring the stored value outright (rather
        than sanitising it) makes this structurally impossible.
        """
        replay, _ = posthog_links({"posthogReplayUrl": hostile, "posthogSessionId": "sess-1"})
        assert replay == "https://us.posthog.com/project/12345/replay/sess-1"

    def test_hostile_stored_url_with_no_session_id_yields_none(self, _authed) -> None:
        replay, _ = posthog_links({"posthogReplayUrl": "javascript:alert(1)"})
        assert replay is None

    def test_links_appear_on_list_items(self, _authed) -> None:
        resp = TestClient(_build_app()).get("/api/website-inquiries", headers=_AUTH)
        item = resp.json()["inquiries"][0]
        assert item["posthog_replay_url"] == (
            "https://us.posthog.com/project/12345/replay/0198c0de-eeee-7fff-8000-111111111111"
        )
        assert item["posthog_person_url"] == (
            "https://us.posthog.com/project/12345/person/0198c0de-aaaa-7bbb-8ccc-dddddddddddd"
        )

    def test_links_are_null_when_the_context_has_no_ids(self, _authed) -> None:
        repo = _StubRepo([_row(context={"pagePath": "/book-a-demo"})])
        resp = TestClient(_build_app(repo)).get("/api/website-inquiries", headers=_AUTH)
        item = resp.json()["inquiries"][0]
        assert item["posthog_replay_url"] is None
        assert item["posthog_person_url"] is None

    def test_project_id_and_host_come_from_settings(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("POSTHOG_PROJECT_ID", "999")
        monkeypatch.setenv("POSTHOG_API_HOST", "https://eu.posthog.com/")
        get_settings.cache_clear()
        replay, person = posthog_links({"posthogSessionId": "s1", "posthogDistinctId": "d1"})
        assert replay == "https://eu.posthog.com/project/999/replay/s1"
        assert person == "https://eu.posthog.com/project/999/person/d1"
