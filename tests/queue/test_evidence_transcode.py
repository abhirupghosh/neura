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

    with pytest.raises(RuntimeError, match="ffmpeg exploded"):
        await job.process_evidence_transcode({}, evidence_id="x")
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
            dest.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 24)
            return b"", b""

    async def _exec(*args: str, **_kwargs: Any) -> _Proc:
        captured["args"] = args
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _exec)
    out = await job._run_ffmpeg(b"\x1aE\xdf\xa3webm")
    assert b"ftyp" in out[:64]
    argv = captured["args"]
    assert "-an" not in argv
    assert "aac" in argv
    assert "libx264" in argv


@pytest.mark.asyncio
async def test_ffmpeg_rejects_header_only_output(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from pathlib import Path

    class _Proc:
        returncode = 0

        def __init__(self, dest: str) -> None:
            self._dest = dest

        async def communicate(self) -> tuple[bytes, bytes]:
            Path(self._dest).write_bytes(b"\x00\x00\x00\x18ftyp")
            return b"", b""

    async def _exec(*args: str, **_kwargs: Any) -> _Proc:
        return _Proc(args[-1])

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _exec)
    with pytest.raises(RuntimeError, match="too small"):
        await job._run_ffmpeg(b"\x1aE\xdf\xa3webm")


@pytest.mark.asyncio
async def test_maybe_enqueue_transcode_records_outbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.updates: list[dict[str, Any]] = []

        async def update_metadata(self, evidence_id: str, metadata: dict[str, Any]) -> None:
            self.updates.append({"id": evidence_id, **metadata})

    async def _none(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(wm, "_enqueue_best_effort", _none)
    repo = _Repo()
    queued = await wm._maybe_enqueue_transcode("video/webm", "eid-1", repo)  # type: ignore[arg-type]
    assert queued is False
    assert repo.updates[-1]["transcode"]["status"] == "pending"
    assert repo.updates[-1]["transcode"]["enqueue_error"] == "enqueue_failed"
