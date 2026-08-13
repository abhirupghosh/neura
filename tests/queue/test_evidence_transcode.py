"""Unit tests for WebM → MP4 transcode job."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from neura.queue.jobs import evidence_transcode as job


class _FakeRepo:
    def __init__(self, row: Any) -> None:
        self.row = row
        self.updates: list[dict[str, Any]] = []

    async def get(self, _evidence_id: str) -> Any:
        return self.row

    async def update_metadata(self, _evidence_id: str, metadata: dict[str, Any]) -> Any:
        self.updates.append(metadata)
        return self.row


class _FakeStorage:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.uploads: list[dict[str, Any]] = []

    async def download(self, _key: str) -> bytes:
        return self.payload

    async def upload_bytes(self, **kwargs: Any) -> None:
        self.uploads.append(kwargs)


@pytest.mark.asyncio
async def test_transcode_success(monkeypatch: pytest.MonkeyPatch) -> None:
    row = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        content_type="video/webm",
        r2_key="evidence/11111111-1111-1111-1111-111111111111/clip.webm",
    )
    repo = _FakeRepo(row)
    storage = _FakeStorage(b"\x1aE\xdf\xa3webm")

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(job, "get_pool", _pool)
    monkeypatch.setattr(job, "EvidenceRepo", lambda _pool: repo)
    monkeypatch.setattr(job, "build_storage_from_settings", lambda _s: storage)
    monkeypatch.setattr(job, "get_settings", lambda: object())

    async def _ffmpeg(_source: bytes) -> bytes:
        return b"ftypmp4-bytes"

    monkeypatch.setattr(job, "_run_ffmpeg", _ffmpeg)

    result = await job.process_evidence_transcode({}, evidence_id=row.id)
    assert result["status"] == "ready"
    assert storage.uploads[0]["content_type"] == "video/mp4"
    assert repo.updates[-1]["transcode"]["status"] == "ready"
    assert repo.updates[-1]["transcode"]["mp4_r2_key"].endswith("/derived.mp4")


@pytest.mark.asyncio
async def test_transcode_skips_non_webm(monkeypatch: pytest.MonkeyPatch) -> None:
    row = SimpleNamespace(id="x", content_type="image/png", r2_key="k")
    repo = _FakeRepo(row)

    async def _pool() -> object:
        return object()

    monkeypatch.setattr(job, "get_pool", _pool)
    monkeypatch.setattr(job, "EvidenceRepo", lambda _pool: repo)
    result = await job.process_evidence_transcode({}, evidence_id="x")
    assert result["status"] == "skipped"
    assert result["reason"] == "not_webm"


@pytest.mark.asyncio
async def test_transcode_ffmpeg_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    row = SimpleNamespace(id="x", content_type="video/webm", r2_key="k")
    repo = _FakeRepo(row)
    storage = _FakeStorage(b"webm")

    async def _pool() -> object:
        return object()

    async def _boom(_source: bytes) -> bytes:
        raise RuntimeError("ffmpeg exploded")

    monkeypatch.setattr(job, "get_pool", _pool)
    monkeypatch.setattr(job, "EvidenceRepo", lambda _pool: repo)
    monkeypatch.setattr(job, "build_storage_from_settings", lambda _s: storage)
    monkeypatch.setattr(job, "get_settings", lambda: object())
    monkeypatch.setattr(job, "_run_ffmpeg", _boom)

    result = await job.process_evidence_transcode({}, evidence_id="x")
    assert result["status"] == "failed"
    assert repo.updates[-1]["transcode"]["status"] == "failed"


@pytest.mark.asyncio
async def test_ffmpeg_argv_keeps_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from pathlib import Path

    captured: dict[str, tuple[str, ...]] = {}

    class _Proc:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            dest = Path(captured["args"][-1])
            dest.write_bytes(b"ftyp")
            return b"", b""

    async def _exec(*args: str, **_kwargs: Any) -> _Proc:
        captured["args"] = args
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _exec)
    out = await job._run_ffmpeg(b"\x1aE\xdf\xa3webm")
    assert out == b"ftyp"
    argv = captured["args"]
    assert "-an" not in argv
    assert "aac" in argv
    assert "libx264" in argv
