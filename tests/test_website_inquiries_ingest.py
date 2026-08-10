"""Tests for ``POST /webhook/website-inquiry`` (project 030, HMAC-auth).

Shape follows ``tests/test_automations_tick.py``: a bare ``FastAPI()``
plus ``include_router``, a ``SimpleNamespace`` ctx on ``app.state``,
env via ``monkeypatch.setenv``, and ``get_settings.cache_clear()``
around every case.

One test deliberately breaks that shape and builds the **assembled**
app via :func:`neura.main.create_app`, because the claim "HMACMiddleware
lets non-GitHub ``/webhook/*`` paths through" is only true of the real
middleware stack — asserting it against a bare router would prove
nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from neura.config import get_settings
from neura.server.api_website_inquiries import (
    MAX_BODY_BYTES,
    WebsiteInquiryEnvelope,
    read_bounded_body,
    sanitize_context,
    website_inquiry_router,
)

_SECRET = "inquiry-secret"
_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "website_inquiry_v1.json"


def _signature(body: bytes, secret: str = _SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _fixture() -> dict[str, Any]:
    return json.loads(_FIXTURE_PATH.read_text())


def _encode(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode()


class _StubInquiryRepo:
    """In-memory stand-in that emulates ON CONFLICT (request_id) DO NOTHING."""

    def __init__(self) -> None:
        self.by_request_id: dict[str, str] = {}
        self.inserts: list[dict[str, Any]] = []
        self._next = 0

    async def insert_inquiry(self, **kwargs: Any) -> str | None:
        request_id = kwargs["request_id"]
        if request_id in self.by_request_id:
            return None
        self._next += 1
        new_id = f"00000000-0000-4000-8000-{self._next:012d}"
        self.by_request_id[request_id] = new_id
        self.inserts.append(kwargs)
        return new_id

    async def get_id_by_request_id(self, request_id: str) -> str | None:
        return self.by_request_id.get(request_id)


def _build_app(repo: object | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(website_inquiry_router)
    app.state.ctx = SimpleNamespace(website_inquiry_repo=repo or _StubInquiryRepo())
    return app


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def _enable_inquiries(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WEBSITE_INQUIRIES_ENABLED", "true")
    monkeypatch.setenv("WEBSITE_INQUIRY_INGEST_SECRET", _SECRET)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class TestInquiryFeatureFlag:
    def test_503_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WEBSITE_INQUIRIES_ENABLED", "false")
        monkeypatch.setenv("WEBSITE_INQUIRY_INGEST_SECRET", _SECRET)
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()

        body = _encode(_fixture())
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 503

    def test_503_when_secret_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Never fail open: an unconfigured secret must not accept traffic."""
        monkeypatch.setenv("WEBSITE_INQUIRIES_ENABLED", "true")
        monkeypatch.setenv("WEBSITE_INQUIRY_INGEST_SECRET", "")
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()

        body = _encode(_fixture())
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 503

    def test_flag_is_checked_before_signature(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A disabled deployment answers 503 even for an unsigned request.

        Mirrors the tick contract: no crypto work on unauthenticated
        input while the feature is off.
        """
        monkeypatch.setenv("WEBSITE_INQUIRIES_ENABLED", "false")
        monkeypatch.setenv("WEBSITE_INQUIRY_INGEST_SECRET", _SECRET)
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        get_settings.cache_clear()

        client = TestClient(_build_app())
        resp = client.post("/webhook/website-inquiry", content=b"{}")
        assert resp.status_code == 503


class TestInquiryAuth:
    def test_missing_signature_returns_401(self, _enable_inquiries) -> None:
        client = TestClient(_build_app())
        resp = client.post("/webhook/website-inquiry", content=_encode(_fixture()))
        assert resp.status_code == 401
        assert "Missing inquiry signature" in resp.text

    def test_wrong_signature_returns_401(self, _enable_inquiries) -> None:
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=_encode(_fixture()),
            headers={"X-Neura-Signature": "sha256=deadbeef"},
        )
        assert resp.status_code == 401
        assert "Invalid inquiry signature" in resp.text

    def test_signature_must_have_sha256_prefix(self, _enable_inquiries) -> None:
        body = _encode(_fixture())
        bare = hmac.new(_SECRET.encode(), body, hashlib.sha256).hexdigest()
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": bare},
        )
        assert resp.status_code == 401

    def test_non_ascii_signature_header_returns_401(self, _enable_inquiries) -> None:
        """Junk in the header must 401, not 500.

        Starlette decodes headers as latin-1, so any byte above 0x7F
        yields a non-ASCII ``str``. ``hmac.compare_digest`` raises
        ``TypeError`` on two such ``str`` operands; comparing bytes
        cannot raise, so the junk just fails the comparison.
        """
        body = _encode(_fixture())
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": "sha256=\u00e9".encode("latin-1")},
        )
        assert resp.status_code == 401
        assert "Invalid inquiry signature" in resp.text

    def test_high_byte_signature_header_returns_401(self, _enable_inquiries) -> None:
        body = _encode(_fixture())
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": bytes([0xFF, 0xFE, 0x80])},
        )
        assert resp.status_code == 401

    def test_signature_is_over_the_raw_body(self, _enable_inquiries) -> None:
        """Re-serializing the payload must invalidate the signature."""
        payload = _fixture()
        signed_body = json.dumps(payload, indent=2).encode()
        sent_body = json.dumps(payload, separators=(",", ":")).encode()
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=sent_body,
            headers={"X-Neura-Signature": _signature(signed_body)},
        )
        assert resp.status_code == 401


class TestInquiryIngest:
    def test_valid_payload_returns_202_accepted(self, _enable_inquiries) -> None:
        repo = _StubInquiryRepo()
        body = _encode(_fixture())
        client = TestClient(_build_app(repo))
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        payload = resp.json()
        assert payload["accepted"] is True
        assert payload["deduped"] is False
        assert payload["id"] == repo.by_request_id["3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b"]

        stored = repo.inserts[0]
        assert stored["form_type"] == "demo"
        assert stored["name"] == "Ada Lovelace"
        assert stored["work_email"] == "ada@example.com"
        assert stored["company"] == "Analytical Engines Ltd"
        assert stored["systems"] == "Salesforce, SAP ECC — ~40k tickets/month"
        # submittedAt is parsed into an aware datetime, not passed through
        # as a string — asyncpg binds timestamptz from datetime only.
        assert stored["submitted_at"].year == 2026
        assert stored["submitted_at"].utcoffset().total_seconds() == 0

    def test_work_email_is_lowercased(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["inquiry"]["workEmail"] = "  Ada@Example.COM "
        body = _encode(payload)
        repo = _StubInquiryRepo()
        client = TestClient(_build_app(repo))
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        assert repo.inserts[0]["work_email"] == "ada@example.com"

    def test_replay_of_same_request_id_is_deduped(self, _enable_inquiries) -> None:
        """A rescue retry must return the SAME id with deduped=true."""
        repo = _StubInquiryRepo()
        body = _encode(_fixture())
        client = TestClient(_build_app(repo))
        headers = {"X-Neura-Signature": _signature(body)}

        first = client.post("/webhook/website-inquiry", content=body, headers=headers)
        second = client.post("/webhook/website-inquiry", content=body, headers=headers)

        assert first.status_code == 202
        assert second.status_code == 202
        assert first.json()["deduped"] is False
        assert second.json()["deduped"] is True
        assert second.json()["id"] == first.json()["id"]
        assert len(repo.inserts) == 1

    def test_contact_form_payload_is_accepted(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["requestId"] = "8f6c1a11-1111-4222-8333-444455556666"
        payload["inquiry"]["formType"] = "contact"
        payload["inquiry"].pop("systems")
        payload["inquiry"]["message"] = "How does Neura handle PII redaction?"
        body = _encode(payload)
        repo = _StubInquiryRepo()
        client = TestClient(_build_app(repo))
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        assert repo.inserts[0]["form_type"] == "contact"
        assert repo.inserts[0]["message"] == "How does Neura handle PII redaction?"
        assert repo.inserts[0]["systems"] is None

    def test_503_when_repo_is_unwired(self, _enable_inquiries) -> None:
        """No storage ⇒ no 2xx. The website must fall back to its rescue."""
        app = FastAPI()
        app.include_router(website_inquiry_router)
        app.state.ctx = SimpleNamespace(website_inquiry_repo=None)
        body = _encode(_fixture())
        resp = TestClient(app).post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 503


class TestInquiryValidation:
    def test_schema_version_2_is_rejected(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["schemaVersion"] = 2
        body = _encode(payload)
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 422

    def test_unknown_form_type_is_rejected(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["inquiry"]["formType"] = "partnership"
        body = _encode(payload)
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 422

    def test_overlong_field_is_rejected(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["inquiry"]["name"] = "A" * 201
        body = _encode(payload)
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 422

    def test_oversize_body_is_rejected_with_413(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["inquiry"]["context"]["pageUrl"] = "https://x/" + ("a" * MAX_BODY_BYTES)
        body = _encode(payload)
        assert len(body) > MAX_BODY_BYTES
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 413

    def test_oversize_body_with_valid_signature_is_still_413(self, _enable_inquiries) -> None:
        """413 wins over signature verification — we do not hash the flood."""
        body = b"x" * (MAX_BODY_BYTES + 1)
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 413

    def test_oversize_body_is_rejected_without_a_signature_header(self, _enable_inquiries) -> None:
        """No header still 401s first — and without reading the body."""
        body = b"x" * (MAX_BODY_BYTES + 1)
        client = TestClient(_build_app())
        resp = client.post("/webhook/website-inquiry", content=body)
        assert resp.status_code == 401

    def test_malformed_json_is_rejected_with_400(self, _enable_inquiries) -> None:
        body = b"{not json"
        client = TestClient(_build_app())
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 400

    def test_request_id_inside_inquiry_is_ignored(self, _enable_inquiries) -> None:
        """``requestId`` is top-level only — one source for the dedup key."""
        payload = _fixture()
        payload["inquiry"]["requestId"] = "ffffffff-ffff-4fff-8fff-ffffffffffff"
        body = _encode(payload)
        repo = _StubInquiryRepo()
        client = TestClient(_build_app(repo))
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        assert repo.inserts[0]["request_id"] == "3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b"


class TestContextSanitization:
    def test_unknown_context_keys_are_dropped(self, _enable_inquiries) -> None:
        payload = _fixture()
        payload["inquiry"]["context"]["evilKey"] = "drop me"
        payload["inquiry"]["context"]["attribution"]["utm_evil"] = "drop me too"
        body = _encode(payload)
        repo = _StubInquiryRepo()
        client = TestClient(_build_app(repo))
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        stored_context = repo.inserts[0]["context"]
        assert "evilKey" not in stored_context
        assert "utm_evil" not in stored_context["attribution"]
        assert stored_context["attribution"] == {"utm_source": "linkedin"}
        assert stored_context["pagePath"] == "/book-a-demo"

    def test_nested_context_values_are_dropped_not_stringified(self) -> None:
        """A dict where a string belongs is dropped, not ``str()``-ed."""
        out = sanitize_context({"pagePath": {"deep": {"deeper": ["x"]}}})
        assert out == {}

    def test_context_with_nul_byte_survives_sanitization(self, _enable_inquiries) -> None:
        """Postgres jsonb rejects U+0000, so it must never reach a bind.

        The router strips it from the decoded payload and the repository
        strips it again before ``json.dumps`` — same fix class as
        NEURA-653, belt and braces because the route is not the only
        possible writer.
        """
        from neura.db.repositories.website_inquiry_repo import _json_for_jsonb

        payload = _fixture()
        payload["inquiry"]["context"]["pagePath"] = "/book-a-\x00demo"
        body = _encode(payload)
        repo = _StubInquiryRepo()
        client = TestClient(_build_app(repo))
        resp = client.post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        stored_context = repo.inserts[0]["context"]
        assert stored_context["pagePath"] == "/book-a-demo"
        rendered = _json_for_jsonb(stored_context)
        assert isinstance(rendered, str)
        assert "\\u0000" not in rendered
        assert json.loads(rendered)["pagePath"] == "/book-a-demo"

    def test_context_is_capped_at_16kb(self) -> None:
        out = sanitize_context(
            {
                "pagePath": "/p",
                "pageUrl": "https://x/" + "a" * 50_000,
                "referrer": "https://y/" + "b" * 50_000,
                "posthogDistinctId": "abc",
            }
        )
        assert len(json.dumps(out).encode()) <= 16 * 1024
        assert out["pagePath"] == "/p"
        assert out["posthogDistinctId"] == "abc"


class TestUnstorableCodePoints:
    """NUL and lone surrogates must never 500 the store of record.

    Both are reachable from the real website: its client-side
    ``.slice(0, 4000)`` truncation can cut an emoji in half and leave a
    trailing unpaired high surrogate. Before the fix, that lone
    surrogate made pydantic raise, the 422 handler echoed the offending
    value back, and Starlette's ``JSONResponse.render`` blew up with
    ``UnicodeEncodeError`` — a 500, which the website reads as "not
    stored" for a lead that was perfectly storable.
    """

    def _post(self, repo: _StubInquiryRepo, field: str, value: str):
        payload = _fixture()
        payload["inquiry"][field] = value
        body = _encode(payload)
        return TestClient(_build_app(repo)).post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )

    def test_lone_high_surrogate_in_systems_is_accepted(self, _enable_inquiries) -> None:
        repo = _StubInquiryRepo()
        resp = self._post(repo, "systems", "epic\ud83d")
        assert resp.status_code == 202, resp.text
        assert repo.inserts[0]["systems"] == "epic"

    def test_lone_low_surrogate_in_message_is_accepted(self, _enable_inquiries) -> None:
        repo = _StubInquiryRepo()
        resp = self._post(repo, "message", "hello \udc00 world")
        assert resp.status_code == 202, resp.text
        assert repo.inserts[0]["message"] == "hello  world"

    def test_nul_byte_in_systems_is_accepted_and_stripped(self, _enable_inquiries) -> None:
        repo = _StubInquiryRepo()
        resp = self._post(repo, "systems", "epic\x00cerner")
        assert resp.status_code == 202, resp.text
        assert repo.inserts[0]["systems"] == "epiccerner"
        assert "\x00" not in repo.inserts[0]["systems"]

    def test_lone_surrogate_in_name_is_accepted(self, _enable_inquiries) -> None:
        repo = _StubInquiryRepo()
        resp = self._post(repo, "name", "Ada\ud800 Lovelace")
        assert resp.status_code == 202, resp.text
        assert repo.inserts[0]["name"] == "Ada Lovelace"

    def test_valid_astral_characters_are_preserved(self, _enable_inquiries) -> None:
        """Only *unpaired* halves are dropped — real emoji survive."""
        repo = _StubInquiryRepo()
        resp = self._post(repo, "systems", "ServiceNow 😀 and SAP")
        assert resp.status_code == 202
        assert repo.inserts[0]["systems"] == "ServiceNow 😀 and SAP"

    def test_response_is_serialisable_for_a_surrogate_422(self, _enable_inquiries) -> None:
        """A genuine 422 must still render.

        ``formType`` is invalid *and* a text field carries a lone
        surrogate: the error detail echoes input, so if the sanitizer
        ran too late this would be a 500 instead of a 422.
        """
        payload = _fixture()
        payload["inquiry"]["formType"] = "partnership"
        payload["inquiry"]["systems"] = "epic\ud83d"
        body = _encode(payload)
        resp = TestClient(_build_app()).post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 422
        resp.json()


class TestBoundedBodyReader:
    """``read_bounded_body`` must never buffer past the cap.

    The route-level tests go through the test client, which always
    sends a ``Content-Length``. These drive the reader directly so the
    running check is exercised on a chunked upload that declares no
    length at all — the case an attacker would actually use.
    """

    @staticmethod
    def _request(chunks: list[bytes], headers: dict[str, str] | None = None) -> Request:
        pending = list(chunks)

        async def receive() -> dict[str, Any]:
            if pending:
                return {
                    "type": "http.request",
                    "body": pending.pop(0),
                    "more_body": bool(pending),
                }
            return {"type": "http.request", "body": b"", "more_body": False}

        scope = {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "path": "/webhook/website-inquiry",
            "raw_path": b"/webhook/website-inquiry",
            "query_string": b"",
            "headers": [
                (key.lower().encode(), value.encode()) for key, value in (headers or {}).items()
            ],
        }
        return Request(scope, receive)

    @pytest.mark.asyncio
    async def test_reads_a_body_under_the_cap(self) -> None:
        request = self._request([b"hel", b"lo"])
        assert await read_bounded_body(request) == b"hello"

    @pytest.mark.asyncio
    async def test_chunked_oversize_without_content_length_is_413(self) -> None:
        """No declared length — only the running total can catch this."""
        chunk = b"x" * 8192
        chunks = [chunk] * ((MAX_BODY_BYTES // len(chunk)) + 2)
        request = self._request(chunks)
        with pytest.raises(HTTPException) as exc:
            await read_bounded_body(request)
        assert exc.value.status_code == 413

    @pytest.mark.asyncio
    async def test_stops_reading_once_the_cap_is_crossed(self) -> None:
        """The flood is refused mid-stream, not buffered then measured."""
        chunk = b"x" * 8192
        total_chunks = (MAX_BODY_BYTES // len(chunk)) + 10
        consumed = 0

        pending = [chunk] * total_chunks

        async def receive() -> dict[str, Any]:
            nonlocal consumed
            consumed += 1
            return {
                "type": "http.request",
                "body": pending.pop(0),
                "more_body": bool(pending),
            }

        request = Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "POST",
                "path": "/webhook/website-inquiry",
                "raw_path": b"/webhook/website-inquiry",
                "query_string": b"",
                "headers": [],
            },
            receive,
        )
        with pytest.raises(HTTPException):
            await read_bounded_body(request)
        assert consumed < total_chunks, (
            "the reader must abort mid-stream rather than drain the whole upload"
        )

    @pytest.mark.asyncio
    async def test_oversized_content_length_is_413_without_reading(self) -> None:
        async def receive() -> dict[str, Any]:  # pragma: no cover - must not run
            raise AssertionError("body must not be read when Content-Length is oversized")

        request = Request(
            {
                "type": "http",
                "http_version": "1.1",
                "method": "POST",
                "path": "/webhook/website-inquiry",
                "raw_path": b"/webhook/website-inquiry",
                "query_string": b"",
                "headers": [(b"content-length", str(MAX_BODY_BYTES + 1).encode())],
            },
            receive,
        )
        with pytest.raises(HTTPException) as exc:
            await read_bounded_body(request)
        assert exc.value.status_code == 413

    @pytest.mark.asyncio
    async def test_a_lying_small_content_length_does_not_bypass_the_cap(self) -> None:
        """A declared length is only ever grounds to reject, never to trust."""
        chunk = b"x" * 8192
        chunks = [chunk] * ((MAX_BODY_BYTES // len(chunk)) + 2)
        request = self._request(chunks, headers={"content-length": "10"})
        with pytest.raises(HTTPException) as exc:
            await read_bounded_body(request)
        assert exc.value.status_code == 413

    @pytest.mark.asyncio
    async def test_non_numeric_content_length_falls_through_to_the_running_check(
        self,
    ) -> None:
        request = self._request([b"ok"], headers={"content-length": "banana"})
        assert await read_bounded_body(request) == b"ok"


class TestFixtureContract:
    """The website repo pins this fixture byte-identically."""

    def test_fixture_parses_with_no_field_loss(self) -> None:
        envelope = WebsiteInquiryEnvelope.model_validate(_fixture())
        assert envelope.schema_version == 1
        assert envelope.event == "website.inquiry.created"
        assert envelope.request_id == "3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b"
        assert envelope.submitted_at == "2026-08-09T12:00:00.000Z"

        inquiry = envelope.inquiry
        assert inquiry.form_type == "demo"
        assert inquiry.name == "Ada Lovelace"
        assert inquiry.work_email == "ada@example.com"
        assert inquiry.company == "Analytical Engines Ltd"
        assert inquiry.systems == "Salesforce, SAP ECC — ~40k tickets/month"
        assert inquiry.message is None

        context = sanitize_context(inquiry.context)
        assert context == {
            "pagePath": "/book-a-demo",
            "pageUrl": "https://www.abhirupghosh.com/book-a-demo?utm_source=linkedin",
            "referrer": "https://www.linkedin.com/",
            "posthogDistinctId": "0198c0de-aaaa-7bbb-8ccc-dddddddddddd",
            "posthogSessionId": "0198c0de-eeee-7fff-8000-111111111111",
            "posthogReplayUrl": (
                "https://us.posthog.com/project/12345/replay/0198c0de-eeee-7fff-8000-111111111111"
            ),
            "attribution": {"utm_source": "linkedin"},
        }

    def test_fixture_with_schema_version_2_is_rejected(self) -> None:
        from pydantic import ValidationError

        payload = _fixture()
        payload["schemaVersion"] = 2
        with pytest.raises(ValidationError):
            WebsiteInquiryEnvelope.model_validate(payload)


class TestAssembledAppMiddleware:
    """Prove the real middleware stack does not intercept this path.

    ``HMACMiddleware`` runs on every ``/webhook/*`` request. It only
    resolves a secret for ``/webhook/github``, so it should fall through
    for this route — but "should" is an assumption until the assembled
    app says so.
    """

    def test_route_is_reachable_through_create_app(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WEBSITE_INQUIRIES_ENABLED", "true")
        monkeypatch.setenv("WEBSITE_INQUIRY_INGEST_SECRET", _SECRET)
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
        monkeypatch.setenv("NEURA_SKIP_DB_LIFESPAN", "1")
        get_settings.cache_clear()

        from neura.main import create_app

        app = create_app()
        repo = _StubInquiryRepo()
        app.state.ctx = SimpleNamespace(website_inquiry_repo=repo)

        body = _encode(_fixture())
        # TestClient is deliberately not used as a context manager: that
        # would run the lifespan and try to connect real pools.
        resp = TestClient(app).post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202, (
            "HMACMiddleware must pass non-GitHub /webhook/* paths through to "
            f"the router; got {resp.status_code}: {resp.text[:200]}"
        )
        assert resp.json()["accepted"] is True

    def test_github_signature_header_is_not_required(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The GitHub secret is set but must not gate this path."""
        monkeypatch.setenv("WEBSITE_INQUIRIES_ENABLED", "true")
        monkeypatch.setenv("WEBSITE_INQUIRY_INGEST_SECRET", _SECRET)
        monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "a-real-github-secret")
        monkeypatch.setenv("NEURA_SKIP_DB_LIFESPAN", "1")
        get_settings.cache_clear()

        from neura.main import create_app

        app = create_app()
        app.state.ctx = SimpleNamespace(website_inquiry_repo=_StubInquiryRepo())

        body = _encode(_fixture())
        resp = TestClient(app).post(
            "/webhook/website-inquiry",
            content=body,
            headers={"X-Neura-Signature": _signature(body)},
        )
        assert resp.status_code == 202
        assert "Missing signature" not in resp.text
