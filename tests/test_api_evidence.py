"""Tests for the authed evidence player API ``GET /api/evidence/{id}``.

Auth pattern mirrors ``tests/test_website_inquiries_read.py``: mount the
real router so a missing bearer is a real 401/403, then stub the repo
and storage for the 200 paths.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.agent_workbench.config import get_agent_workbench_settings
from neura.config import get_settings
from neura.server import api_auth, api_evidence
from neura.server.api_auth import RateLimiter
from neura.server.api_evidence import evidence_router
from neura.storage.s3 import RangedObject
from neura.workbench.models import Evidence, EvidenceLink

_TOKEN = "shared-api-token"
_USER_ID = "viewer-1"


def _user_headers() -> dict[str, str]:
    signature = hmac.new(_TOKEN.encode(), _USER_ID.encode(), "sha256").hexdigest()
    return {
        "Authorization": f"Bearer {_TOKEN}",
        "X-User-Id": _USER_ID,
        "X-User-Id-Signature": signature,
        "X-User-Email": "tester@abhirupghosh.com",
        "X-User-Name": "Tester",
    }


_AUTH = _user_headers()
_SHARED_ONLY = {"Authorization": f"Bearer {_TOKEN}"}
_EVIDENCE_ID = "11111111-1111-1111-1111-111111111111"
_ORIGINAL_KEY = f"evidence/{_EVIDENCE_ID}/clip.webm"
_DERIVED_KEY = f"evidence/{_EVIDENCE_ID}/derived.mp4"
_WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 12
_MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8


def _evidence(**overrides: Any) -> Evidence:
    row = {
        "id": _EVIDENCE_ID,
        "agent_id": "codex",
        "kind": "video",
        "status": "ready",
        "filename": "clip.webm",
        "content_type": "video/webm",
        "size_bytes": len(_WEBM),
        "checksum_sha256": "abc",
        "r2_key": _ORIGINAL_KEY,
        "public_url": None,
        "tags": [],
        "metadata": {
            "renderable": True,
            "media_kind": "video",
            "media_format": "webm",
            "preview_kind": "video",
            "transcode": {
                "status": "pending",
                "queued_at": datetime.now(UTC).isoformat(),
            },
        },
        "created_by": "tester@abhirupghosh.com",
        "created_at": datetime(2026, 8, 13, tzinfo=UTC),
        "updated_at": datetime(2026, 8, 13, tzinfo=UTC),
    }
    row.update(overrides)
    return Evidence.model_validate(row)


class _StubRepo:
    def __init__(
        self,
        row: Evidence | None = None,
        links: list[EvidenceLink] | None = None,
    ) -> None:
        self.row = row if row is not None else _evidence()
        self.links = links or []
        self.get_ids: list[str] = []

    async def get(self, evidence_id: str) -> Evidence | None:
        self.get_ids.append(evidence_id)
        if self.row is not None and self.row.id == evidence_id:
            return self.row
        return None

    async def list_links(self, evidence_id: str) -> list[EvidenceLink]:
        return list(self.links)

    async def insert(self, input_: Any, **kwargs: Any) -> Evidence:
        self.inserted = (input_, kwargs)
        row_id = kwargs.get("evidence_id") or getattr(input_, "id", _EVIDENCE_ID)
        self.row = _evidence(
            id=row_id,
            kind=input_.kind,
            status="ready",
            filename=input_.filename,
            content_type=input_.content_type,
            size_bytes=kwargs.get("size_bytes", 0),
            checksum_sha256=kwargs.get("checksum_sha256", "abc"),
            r2_key=kwargs.get("r2_key", f"evidence/{row_id}/committed/{input_.filename}"),
            metadata=input_.metadata,
            created_by=kwargs.get("created_by"),
        )
        return self.row

    async def attach_link(self, evidence_id: str, **kwargs: Any) -> EvidenceLink:
        link = EvidenceLink.model_validate(
            {
                "id": "33333333-3333-3333-3333-333333333333",
                "evidence_id": evidence_id,
                "kind": kwargs.get("kind", "github_pr"),
                "repo": kwargs["repo"],
                "pr_number": kwargs.get("pr_number"),
                "issue_number": kwargs.get("issue_number"),
                "branch": kwargs.get("branch"),
                "created_at": datetime(2026, 8, 13, tzinfo=UTC),
            }
        )
        self.links.append(link)
        return link

    async def merge_transcode(
        self,
        evidence_id: str,
        patch: dict[str, Any],
        *,
        drop_keys: tuple[str, ...] = (),
        if_not_status: str | None = None,
    ) -> Evidence | None:
        if self.row is None or self.row.id != evidence_id:
            return None
        current = dict((self.row.metadata or {}).get("transcode") or {})
        if if_not_status is not None and current.get("status") == if_not_status:
            return None
        current.update(patch)
        for key in drop_keys:
            current.pop(key, None)
        metadata = {**self.row.metadata, "transcode": current}
        self.row = self.row.model_copy(update={"metadata": metadata})
        return self.row


class _StubStorage:
    def __init__(self, blobs: dict[str, bytes] | None = None) -> None:
        self.blobs = blobs or {_ORIGINAL_KEY: _WEBM, _DERIVED_KEY: _MP4}
        self.download_keys: list[str] = []
        self.head_keys: list[str] = []
        self.range_calls: list[dict[str, Any]] = []

    async def head(self, key: str) -> Any:
        from neura.storage.s3 import ObjectHead

        self.head_keys.append(key)
        if key not in self.blobs:
            raise FileNotFoundError(key)
        data = self.blobs[key]
        return ObjectHead(
            storage_key=key,
            size_bytes=len(data),
            content_type="application/octet-stream",
            etag="etag",
        )

    async def download(self, key: str) -> bytes:
        self.download_keys.append(key)
        if key not in self.blobs:
            raise FileNotFoundError(key)
        return self.blobs[key]

    async def get_range(
        self,
        key: str,
        start: int | None = None,
        end: int | None = None,
        *,
        suffix: int | None = None,
    ) -> RangedObject:
        self.range_calls.append({"key": key, "start": start, "end": end, "suffix": suffix})
        data = self.blobs[key]
        if suffix is not None:
            start_i = max(0, len(data) - suffix)
            end_i = len(data) - 1
        else:
            start_i = 0 if start is None else start
            end_i = (len(data) - 1) if end is None else min(end, len(data) - 1)
        return RangedObject(
            data=data[start_i : end_i + 1],
            content_type="application/octet-stream",
            start=start_i,
            end=end_i,
            total_size=len(data),
        )

    async def upload_bytes(
        self,
        *,
        key: str,
        data: bytes,
        content_type: str,
        public: bool = False,
    ) -> Any:
        self.blobs[key] = data
        return SimpleNamespace(
            r2_key=key,
            public_url=None,
            size_bytes=len(data),
            checksum_sha256=hashlib.sha256(data).hexdigest(),
            content_type=content_type,
        )


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(evidence_router)
    return app


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    get_agent_workbench_settings.cache_clear()
    yield
    get_settings.cache_clear()
    get_agent_workbench_settings.cache_clear()


@pytest.fixture
def _authed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("API_AUTH_TOKEN", _TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _install_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    repo: _StubRepo | None = None,
    storage: _StubStorage | None = None,
) -> tuple[_StubRepo, _StubStorage]:
    stub_repo = repo or _StubRepo()
    stub_storage = storage or _StubStorage()

    async def _fake_repo() -> _StubRepo:
        return stub_repo

    monkeypatch.setattr(api_evidence, "_repo", _fake_repo)
    monkeypatch.setattr(api_evidence, "_storage", lambda: stub_storage)
    return stub_repo, stub_storage


class TestAuth:
    def test_metadata_requires_a_bearer(self, _authed) -> None:
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}")
        assert resp.status_code in (401, 403)

    def test_media_requires_a_bearer(self, _authed) -> None:
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media")
        assert resp.status_code in (401, 403)

    def test_wrong_bearer_is_rejected(self, _authed) -> None:
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}",
            headers={"Authorization": "Bearer nope"},
        )
        assert resp.status_code == 401

    def test_shared_token_without_user_is_rejected(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_stubs(monkeypatch)
        client = TestClient(_build_app())
        meta = client.get(f"/api/evidence/{_EVIDENCE_ID}", headers=_SHARED_ONLY)
        media = client.get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_SHARED_ONLY)
        assert meta.status_code == 401
        assert media.status_code == 401


class TestMetadata:
    def test_returns_player_payload(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        link = EvidenceLink.model_validate(
            {
                "id": "22222222-2222-2222-2222-222222222222",
                "evidence_id": _EVIDENCE_ID,
                "kind": "github_pr",
                "repo": "abhirupghosh/neura",
                "pr_number": 42,
                "issue_number": None,
                "branch": None,
                "created_at": datetime(2026, 8, 13, tzinfo=UTC),
            }
        )
        _install_stubs(monkeypatch, repo=_StubRepo(links=[link]))
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}", headers=_AUTH)
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == _EVIDENCE_ID
        assert body["kind"] == "video"
        assert body["filename"] == "clip.webm"
        assert body["content_type"] == "video/webm"
        assert body["player_url"].endswith(f"/evidence/{_EVIDENCE_ID}")
        assert body["transcode"]["status"] == "pending"
        assert body["transcode"]["queued_at"]
        assert body["attachments"][0]["kind"] == "github_pr"
        assert body["attachments"][0]["pr_number"] == 42

    def test_metadata_reenqueues_pending_outbox(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        queued: list[tuple[str, dict[str, object]]] = []

        async def _try(job_name: str, **kwargs: object) -> tuple[str | None, str | None]:
            queued.append((job_name, kwargs))
            return "job-1", None

        monkeypatch.setattr(
            "neura.workbench.workbench_mcp._try_enqueue_job",
            _try,
        )
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "transcode": {"status": "pending", "enqueue_error": "enqueue_failed"},
            }
        )
        _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}", headers=_AUTH)
        assert resp.status_code == 200
        body = resp.json()
        assert body["transcode"]["status"] == "pending"
        assert "enqueue_error" not in body["transcode"]
        assert queued and queued[0][0] == "process_evidence_transcode"
        assert queued[0][1]["job_id"] == f"evidence_transcode:{_EVIDENCE_ID}"

    def test_missing_row_is_404(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_stubs(monkeypatch, repo=_StubRepo(row=_evidence(id=_EVIDENCE_ID)))
        missing = "00000000-0000-0000-0000-000000000000"
        resp = TestClient(_build_app()).get(f"/api/evidence/{missing}", headers=_AUTH)
        assert resp.status_code == 404

    def test_invalid_id_is_404(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_stubs(monkeypatch)
        resp = TestClient(_build_app()).get("/api/evidence/not-a-uuid", headers=_AUTH)
        assert resp.status_code == 404


class TestMedia:
    def test_streams_original_without_range(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _repo, storage = _install_stubs(monkeypatch)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == _WEBM
        assert resp.headers["content-type"].startswith("video/webm")
        assert resp.headers["accept-ranges"] == "bytes"
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert storage.download_keys == [_ORIGINAL_KEY]
        assert "location" not in {k.lower() for k in resp.headers}

    def test_range_returns_206(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _repo, storage = _install_stubs(monkeypatch)
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media",
            headers={**_AUTH, "Range": "bytes=0-3"},
        )
        assert resp.status_code == 206
        assert resp.content == _WEBM[0:4]
        assert resp.headers["content-range"] == f"bytes 0-3/{len(_WEBM)}"
        assert storage.range_calls[0]["key"] == _ORIGINAL_KEY
        assert storage.range_calls[0]["start"] == 0
        assert storage.range_calls[0]["end"] == 3

    def test_range_on_derived_returns_206(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "media_format": "webm",
                "preview_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        _repo, storage = _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media?v=ready",
            headers={**_AUTH, "Range": "bytes=0-3"},
        )
        assert resp.status_code == 206
        assert resp.content == _MP4[0:4]
        assert resp.headers["content-type"].startswith("video/mp4")
        assert resp.headers["content-range"] == f"bytes 0-3/{len(_MP4)}"
        assert storage.range_calls[0]["key"] == _DERIVED_KEY
        assert storage.range_calls[0]["start"] == 0
        assert storage.range_calls[0]["end"] == 3

    def test_range_failure_on_derived_does_not_serve_webm_offsets(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM, _DERIVED_KEY: _MP4})
        original_range = storage.get_range

        async def _range(
            key: str,
            start: int | None = None,
            end: int | None = None,
            *,
            suffix: int | None = None,
        ) -> RangedObject:
            storage.range_calls.append({"key": key, "start": start, "end": end, "suffix": suffix})
            if key == _DERIVED_KEY:
                raise RuntimeError("range get failed")
            return await original_range(key, start, end, suffix=suffix)

        storage.get_range = _range  # type: ignore[method-assign]
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media?v=ready",
            headers={**_AUTH, "Range": "bytes=0-3"},
        )
        assert resp.status_code == 502
        assert resp.content != _WEBM[0:4]
        assert storage.range_calls == [{"key": _DERIVED_KEY, "start": 0, "end": 3, "suffix": None}]

    def test_ready_transcode_serves_derived_mp4(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "media_format": "webm",
                "preview_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        _repo, storage = _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == _MP4
        assert resp.headers["content-type"].startswith("video/mp4")
        assert storage.download_keys == [_DERIVED_KEY]
        assert resp.headers["x-content-type-options"] == "nosniff"

    def test_planted_mp4_key_is_ignored(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        planted = "agents/other/secret.mp4"
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "media_format": "webm",
                "preview_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": planted},
            }
        )
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM, planted: b"stolen"})
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == _WEBM
        assert storage.download_keys == [_ORIGINAL_KEY]
        assert planted not in storage.download_keys

    def test_image_with_planted_transcode_key_is_ignored(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
        png_key = f"evidence/{_EVIDENCE_ID}/shot.png"
        planted = "evidence/other-id/derived.mp4"
        row = _evidence(
            kind="screenshot",
            filename="shot.png",
            content_type="image/png",
            r2_key=png_key,
            metadata={
                "transcode": {"status": "ready", "mp4_r2_key": planted},
            },
        )
        storage = _StubStorage(blobs={png_key: png, planted: _MP4})
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == png
        assert resp.headers["content-type"].startswith("image/png")
        assert storage.download_keys == [png_key]

    def test_pending_row_is_not_streamed(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        row = _evidence(status="pending")
        _repo, storage = _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 409
        assert storage.download_keys == []

    def test_oversize_object_is_not_downloaded(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from neura.agent_workbench.config import get_agent_workbench_settings

        monkeypatch.setenv("AGENT_WORKBENCH_MAX_PRESIGN_BYTES", "8")
        get_agent_workbench_settings.cache_clear()
        huge = _WEBM + b"\x00" * 64
        storage = _StubStorage(blobs={_ORIGINAL_KEY: huge})
        _install_stubs(monkeypatch, storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 413
        assert storage.download_keys == []
        get_agent_workbench_settings.cache_clear()

    def test_html_is_served_as_attachment(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        html = b"<script>alert(1)</script>"
        html_key = f"evidence/{_EVIDENCE_ID}/note.html"
        row = _evidence(
            kind="html",
            filename="note.html",
            content_type="text/html",
            r2_key=html_key,
            metadata={},
        )
        storage = _StubStorage(blobs={html_key: html})
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/octet-stream")
        assert resp.headers["content-disposition"].startswith("attachment")
        assert resp.headers["x-content-type-options"] == "nosniff"

    def test_pending_transcode_is_not_cached(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_stubs(monkeypatch)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "private, no-store"

    def test_ready_transcode_may_be_cached(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "media_format": "webm",
                "preview_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "private, max-age=3600"

    def test_v_pending_keeps_webm_after_transcode_ready(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "media_format": "webm",
                "preview_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        _repo, storage = _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        client = TestClient(_build_app())
        pinned = client.get(
            f"/api/evidence/{_EVIDENCE_ID}/media?v=pending",
            headers={**_AUTH, "Range": "bytes=0-3"},
        )
        assert pinned.status_code == 206
        assert pinned.content == _WEBM[0:4]
        assert pinned.headers["content-type"].startswith("video/webm")
        assert storage.range_calls[0]["key"] == _ORIGINAL_KEY
        flipped = client.get(f"/api/evidence/{_EVIDENCE_ID}/media?v=ready", headers=_AUTH)
        assert flipped.status_code == 200
        assert flipped.content == _MP4
        assert flipped.headers["content-type"].startswith("video/mp4")

    def test_suffix_range(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _repo, storage = _install_stubs(monkeypatch)
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media",
            headers={**_AUTH, "Range": "bytes=-4"},
        )
        assert resp.status_code == 206
        assert resp.content == _WEBM[-4:]
        assert storage.range_calls[0]["suffix"] == 4

    def test_unsatisfiable_range_is_416(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _repo, storage = _install_stubs(monkeypatch)
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media",
            headers={**_AUTH, "Range": f"bytes={len(_WEBM) + 8}-{len(_WEBM) + 16}"},
        )
        assert resp.status_code == 416
        assert resp.headers["content-range"] == f"bytes */{len(_WEBM)}"
        assert storage.range_calls == []

    def test_failed_transcode_serves_original(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "transcode": {"status": "failed", "error": "ffmpeg exploded"},
            }
        )
        _repo, storage = _install_stubs(monkeypatch, repo=_StubRepo(row=row))
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media?v=ready", headers=_AUTH
        )
        assert resp.status_code == 200
        assert resp.content == _WEBM
        assert storage.download_keys == [_ORIGINAL_KEY]

    def test_media_range_burst_is_not_write_limited(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_stubs(monkeypatch)
        write = RateLimiter(max_requests=1, window_seconds=60)
        media = RateLimiter(max_requests=3, window_seconds=60)
        monkeypatch.setattr(api_auth, "_rate_limiter", write)
        monkeypatch.setattr(api_auth, "_media_rate_limiter", media)
        client = TestClient(_build_app())
        headers = {**_AUTH, "Range": "bytes=0-3"}
        assert client.get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=headers).status_code == 206
        assert client.get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=headers).status_code == 206
        assert client.get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=headers).status_code == 206
        limited = client.get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=headers)
        assert limited.status_code == 429

    def test_missing_derived_falls_back_to_original(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM})
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(
            f"/api/evidence/{_EVIDENCE_ID}/media?v=ready", headers=_AUTH
        )
        assert resp.status_code == 200
        assert resp.content == _WEBM
        assert resp.headers["content-type"].startswith("video/webm")
        assert storage.download_keys == [_ORIGINAL_KEY]

    def test_oversize_derived_falls_back_to_original(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from neura.agent_workbench.config import get_agent_workbench_settings

        monkeypatch.setenv("AGENT_WORKBENCH_MAX_PRESIGN_BYTES", str(len(_WEBM)))
        get_agent_workbench_settings.cache_clear()
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        huge_mp4 = _MP4 + b"\x00" * 64
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM, _DERIVED_KEY: huge_mp4})
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == _WEBM
        assert storage.download_keys == [_ORIGINAL_KEY]
        get_agent_workbench_settings.cache_clear()

    def test_head_exception_on_derived_falls_back(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM, _DERIVED_KEY: _MP4})
        original_head = storage.head

        async def _head(key: str) -> Any:
            if key == _DERIVED_KEY:
                raise RuntimeError("r2 down")
            return await original_head(key)

        storage.head = _head  # type: ignore[method-assign]
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == _WEBM

    def test_download_exception_on_derived_falls_back(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        row = _evidence(
            metadata={
                "renderable": True,
                "media_kind": "video",
                "transcode": {"status": "ready", "mp4_r2_key": _DERIVED_KEY},
            }
        )
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM, _DERIVED_KEY: _MP4})
        original_download = storage.download

        async def _download(key: str) -> bytes:
            if key == _DERIVED_KEY:
                raise RuntimeError("get failed")
            return await original_download(key)

        storage.download = _download  # type: ignore[method-assign]
        _install_stubs(monkeypatch, repo=_StubRepo(row=row), storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 200
        assert resp.content == _WEBM

    def test_storage_exception_on_original_is_502(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        storage = _StubStorage(blobs={_ORIGINAL_KEY: _WEBM})

        async def _head(_key: str) -> Any:
            raise RuntimeError("r2 down")

        storage.head = _head  # type: ignore[method-assign]
        _install_stubs(monkeypatch, storage=storage)
        resp = TestClient(_build_app()).get(f"/api/evidence/{_EVIDENCE_ID}/media", headers=_AUTH)
        assert resp.status_code == 502


_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _stub_enqueue(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(*_args: object, **_kwargs: object) -> bool:
        return False

    monkeypatch.setattr("neura.workbench.workbench_mcp._maybe_enqueue_transcode", _noop)


class TestHttpUpload:
    def test_shared_token_without_user_is_rejected(
        self, _authed, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_stubs(monkeypatch)
        _stub_enqueue(monkeypatch)
        resp = TestClient(_build_app()).post(
            "/api/evidence/",
            headers=_SHARED_ONLY,
            files={"file": ("shot.png", _PNG, "image/png")},
            data={"kind": "screenshot", "filename": "shot.png", "content_type": "image/png"},
        )
        assert resp.status_code == 401

    def test_uploads_png_and_attaches_pr(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        repo, storage = _install_stubs(monkeypatch)
        _stub_enqueue(monkeypatch)
        resp = TestClient(_build_app()).post(
            "/api/evidence/",
            headers=_AUTH,
            files={"file": ("shot.png", _PNG, "image/png")},
            data={
                "kind": "screenshot",
                "filename": "shot.png",
                "content_type": "image/png",
                "title": "After compress",
                "repo": "abhirupghosh/neura",
                "pr_number": "345",
            },
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["kind"] == "screenshot"
        assert body["filename"] == "shot.png"
        assert body["size_bytes"] == len(_PNG)
        assert body["status"] == "ready"
        assert body["attachments"][0]["pr_number"] == 345
        assert any(key.endswith("shot.png") for key in storage.blobs)
        assert repo.links[0].repo == "abhirupghosh/neura"

    def test_rejects_invalid_png_magic(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_stubs(monkeypatch)
        _stub_enqueue(monkeypatch)
        resp = TestClient(_build_app()).post(
            "/api/evidence/",
            headers=_AUTH,
            files={"file": ("shot.png", b"not-a-png", "image/png")},
            data={"kind": "screenshot", "filename": "shot.png", "content_type": "image/png"},
        )
        assert resp.status_code == 422

    def test_rejects_oversize(self, _authed, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.agent_workbench.config import get_agent_workbench_settings

        monkeypatch.setenv("AGENT_WORKBENCH_MAX_UPLOAD_BYTES", "16")
        get_agent_workbench_settings.cache_clear()
        _install_stubs(monkeypatch)
        _stub_enqueue(monkeypatch)
        resp = TestClient(_build_app()).post(
            "/api/evidence/",
            headers=_AUTH,
            files={"file": ("shot.png", _PNG, "image/png")},
            data={"kind": "screenshot", "filename": "shot.png", "content_type": "image/png"},
        )
        assert resp.status_code == 413
