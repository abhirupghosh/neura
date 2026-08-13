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

    async def merge_transcode(
        self,
        _evidence_id: str,
        patch: dict[str, Any],
        *,
        drop_keys: tuple[str, ...] = (),
        if_not_status: str | None = None,
    ) -> Any:
        current: dict[str, Any] = {}
        metadata = getattr(self.row, "metadata", None)
        if isinstance(metadata, dict) and isinstance(metadata.get("transcode"), dict):
            current = dict(metadata["transcode"])
        elif self.updates and isinstance(self.updates[-1].get("transcode"), dict):
            current = dict(self.updates[-1]["transcode"])
        if if_not_status is not None and current.get("status") == if_not_status:
            return None
        current.update(patch)
        for key in drop_keys:
            current.pop(key, None)
        merged = {"transcode": current}
        self.updates.append(merged)
        if hasattr(self.row, "metadata") and isinstance(self.row.metadata, dict):
            self.row.metadata = {**self.row.metadata, "transcode": current}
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
async def test_transcode_failure_preserves_mp4_key(monkeypatch: pytest.MonkeyPatch) -> None:
    row = SimpleNamespace(
        id="11111111-1111-1111-1111-111111111111",
        content_type="video/webm",
        r2_key="k",
        metadata={
            "transcode": {
                "status": "pending",
                "mp4_r2_key": "evidence/11111111-1111-1111-1111-111111111111/derived.mp4",
            }
        },
    )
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
        await job.process_evidence_transcode({}, evidence_id=row.id)
    assert repo.updates[-1]["transcode"]["status"] == "failed"
    assert repo.updates[-1]["transcode"]["mp4_r2_key"].endswith("/derived.mp4")


@pytest.mark.asyncio
async def test_transcode_skips_already_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    eid = "11111111-1111-1111-1111-111111111111"
    row = SimpleNamespace(
        id=eid,
        content_type="video/webm",
        r2_key=f"evidence/{eid}/committed/clip.webm",
        metadata={"transcode": {"status": "ready", "mp4_r2_key": f"evidence/{eid}/derived.mp4"}},
    )
    repo = _FakeRepo(row)
    storage = _FakeStorage(b"webm")

    async def _pool() -> object:
        return object()

    async def _ffmpeg(_source: bytes) -> bytes:
        raise AssertionError("already-ready must not run ffmpeg")

    monkeypatch.setattr(job, "get_pool", _pool)
    monkeypatch.setattr(job, "EvidenceRepo", lambda _pool: repo)
    monkeypatch.setattr(job, "build_storage_from_settings", lambda _s: storage)
    monkeypatch.setattr(job, "get_settings", lambda: object())
    monkeypatch.setattr(job, "_run_ffmpeg", _ffmpeg)

    result = await job.process_evidence_transcode({}, evidence_id=eid)
    assert result["status"] == "ready"
    assert result["reason"] == "already_ready"
    assert storage.uploads == []


@pytest.mark.asyncio
async def test_transcode_failure_does_not_clobber_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    eid = "11111111-1111-1111-1111-111111111111"
    mp4_key = f"evidence/{eid}/derived.mp4"
    row = SimpleNamespace(
        id=eid,
        content_type="video/webm",
        r2_key="k",
        metadata={"transcode": {"status": "pending"}},
    )
    repo = _FakeRepo(row)
    storage = _FakeStorage(b"webm")

    async def _pool() -> object:
        return object()

    async def _boom(_source: bytes) -> bytes:
        row.metadata = {"transcode": {"status": "ready", "mp4_r2_key": mp4_key}}
        raise RuntimeError("ffmpeg exploded")

    monkeypatch.setattr(job, "get_pool", _pool)
    monkeypatch.setattr(job, "EvidenceRepo", lambda _pool: repo)
    monkeypatch.setattr(job, "build_storage_from_settings", lambda _s: storage)
    monkeypatch.setattr(job, "get_settings", lambda: object())
    monkeypatch.setattr(job, "_run_ffmpeg", _boom)

    result = await job.process_evidence_transcode({}, evidence_id=eid)
    assert result["status"] == "ready"
    assert result["reason"] == "already_ready"
    assert row.metadata["transcode"]["status"] == "ready"
    assert row.metadata["transcode"]["mp4_r2_key"] == mp4_key
    assert "error" not in row.metadata["transcode"]
    assert repo.updates == []


@pytest.mark.asyncio
async def test_transcode_rejects_oversize_mp4(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.agent_workbench.config import get_agent_workbench_settings

    row = SimpleNamespace(id="x", content_type="video/webm", r2_key="k", metadata={})
    repo = _FakeRepo(row)
    storage = _FakeStorage(b"webm")

    async def _pool() -> object:
        return object()

    async def _huge(_source: bytes) -> bytes:
        return b"ftyp" + b"\x00" * 64

    monkeypatch.setenv("AGENT_WORKBENCH_MAX_PRESIGN_BYTES", "16")
    get_agent_workbench_settings.cache_clear()
    monkeypatch.setattr(job, "get_pool", _pool)
    monkeypatch.setattr(job, "EvidenceRepo", lambda _pool: repo)
    monkeypatch.setattr(job, "build_storage_from_settings", lambda _s: storage)
    monkeypatch.setattr(job, "get_settings", lambda: object())
    monkeypatch.setattr(job, "_run_ffmpeg", _huge)

    try:
        with pytest.raises(RuntimeError, match="playback cap"):
            await job.process_evidence_transcode({}, evidence_id="x")
        assert storage.uploads == []
        assert repo.updates[-1]["transcode"]["status"] == "failed"
    finally:
        get_agent_workbench_settings.cache_clear()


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
    assert "-vf" in argv
    vf = argv[argv.index("-vf") + 1]
    assert vf == "pad=ceil(iw/2)*2:ceil(ih/2)*2"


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
async def test_ffmpeg_timeout_kills_process(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    class _Proc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.killed = False
            self._done = asyncio.Event()

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9
            self._done.set()

        async def communicate(self) -> tuple[bytes, bytes]:
            await self._done.wait()
            return b"", b"killed"

    async def _exec(*_args: str, **_kwargs: Any) -> _Proc:
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _exec)
    monkeypatch.setattr(job, "_FFMPEG_TIMEOUT_S", 0.05)
    with pytest.raises(RuntimeError, match="timed out"):
        await job._run_ffmpeg(b"\x1aE\xdf\xa3webm")


@pytest.mark.asyncio
async def test_maybe_enqueue_transcode_records_outbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                content_type="video/webm",
                metadata={},
            )
            self.merges: list[dict[str, Any]] = []

        async def get(self, _evidence_id: str) -> Any:
            return self.row

        async def merge_transcode(
            self,
            evidence_id: str,
            patch: dict[str, Any],
            *,
            drop_keys: tuple[str, ...] = (),
        ) -> Any:
            existing = self.row.metadata.get("transcode")
            current = dict(existing) if isinstance(existing, dict) else {}
            current.update(patch)
            for key in drop_keys:
                current.pop(key, None)
            self.row.metadata = {"transcode": current}
            self.merges.append({"id": evidence_id, "transcode": current})
            return self.row

    async def _fail(*_a: object, **_k: object) -> tuple[str | None, str | None]:
        return None, "enqueue_failed"

    monkeypatch.setattr(wm, "_try_enqueue_job", _fail)
    repo = _Repo()
    queued = await wm._maybe_enqueue_transcode("video/webm", "eid-1", repo)  # type: ignore[arg-type]
    assert queued is False
    assert repo.merges[-1]["transcode"]["status"] == "pending"
    assert repo.merges[-1]["transcode"]["enqueue_error"] == "enqueue_failed"


@pytest.mark.asyncio
async def test_maybe_enqueue_skips_already_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.workbench import workbench_mcp as wm

    eid = "11111111-1111-1111-1111-111111111111"

    class _Repo:
        async def get(self, _evidence_id: str) -> Any:
            return SimpleNamespace(
                id=eid,
                content_type="video/webm",
                metadata={
                    "transcode": {
                        "status": "ready",
                        "mp4_r2_key": f"evidence/{eid}/derived.mp4",
                    }
                },
            )

        async def merge_transcode(self, *_a: object, **_k: object) -> None:
            raise AssertionError("ready transcode must not be rewritten")

    async def _boom(*_a: object, **_k: object) -> tuple[str | None, str | None]:
        raise AssertionError("ready transcode must not enqueue")

    monkeypatch.setattr(wm, "_try_enqueue_job", _boom)
    queued = await wm._maybe_enqueue_transcode("video/webm", eid, _Repo())  # type: ignore[arg-type]
    assert queued is False


@pytest.mark.asyncio
async def test_maybe_enqueue_skips_in_flight_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime

    from neura.workbench import workbench_mcp as wm

    class _Repo:
        async def get(self, _evidence_id: str) -> Any:
            return SimpleNamespace(
                id="eid-1",
                content_type="video/webm",
                metadata={
                    "transcode": {
                        "status": "pending",
                        "queued_at": datetime.now(UTC).isoformat(),
                    }
                },
            )

        async def merge_transcode(self, *_a: object, **_k: object) -> None:
            raise AssertionError("in-flight pending must not be rewritten")

    async def _boom(*_a: object, **_k: object) -> tuple[str | None, str | None]:
        raise AssertionError("in-flight pending must not enqueue again")

    monkeypatch.setattr(wm, "_try_enqueue_job", _boom)
    queued = await wm._maybe_enqueue_transcode("video/webm", "eid-1", _Repo())  # type: ignore[arg-type]
    assert queued is False


@pytest.mark.asyncio
async def test_maybe_enqueue_seeded_pending_enqueues(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                content_type="video/webm",
                metadata={"transcode": {"status": "pending"}},
            )
            self.merges: list[dict[str, Any]] = []

        async def get(self, _evidence_id: str) -> Any:
            return self.row

        async def merge_transcode(
            self,
            evidence_id: str,
            patch: dict[str, Any],
            *,
            drop_keys: tuple[str, ...] = (),
        ) -> Any:
            current = dict(self.row.metadata["transcode"])
            current.update(patch)
            for key in drop_keys:
                current.pop(key, None)
            self.row.metadata = {"transcode": current}
            self.merges.append({"id": evidence_id, "transcode": current})
            return self.row

    seen: list[str] = []

    async def _ok(*_a: object, **kwargs: object) -> tuple[str | None, str | None]:
        seen.append(str(kwargs.get("job_id")))
        return "job-1", None

    monkeypatch.setattr(wm, "_try_enqueue_job", _ok)
    queued = await wm._maybe_enqueue_transcode("video/webm", "eid-1", _Repo())  # type: ignore[arg-type]
    assert queued is True
    assert seen == ["evidence_transcode:eid-1"]


@pytest.mark.asyncio
async def test_maybe_enqueue_stale_pending_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime, timedelta

    from neura.workbench import workbench_mcp as wm

    stale = (datetime.now(UTC) - timedelta(minutes=20)).isoformat()

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                content_type="video/webm",
                metadata={"transcode": {"status": "pending", "queued_at": stale}},
            )

        async def get(self, _evidence_id: str) -> Any:
            return self.row

        async def merge_transcode(
            self,
            _evidence_id: str,
            patch: dict[str, Any],
            *,
            drop_keys: tuple[str, ...] = (),
        ) -> Any:
            current = dict(self.row.metadata["transcode"])
            current.update(patch)
            for key in drop_keys:
                current.pop(key, None)
            self.row.metadata = {"transcode": current}
            return self.row

    seen: list[str] = []

    async def _ok(*_a: object, **kwargs: object) -> tuple[str | None, str | None]:
        seen.append(str(kwargs.get("job_id")))
        return "job-retry", None

    monkeypatch.setattr(wm, "_try_enqueue_job", _ok)
    queued = await wm._maybe_enqueue_transcode("video/webm", "eid-1", _Repo())  # type: ignore[arg-type]
    assert queued is True
    assert seen == ["evidence_transcode:eid-1:retry"]


@pytest.mark.asyncio
async def test_maybe_enqueue_duplicate_does_not_clobber_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                content_type="video/webm",
                metadata={"transcode": {"status": "failed", "error": "ffmpeg exited 1"}},
            )

        async def get(self, _evidence_id: str) -> Any:
            return self.row

        async def merge_transcode(self, *_a: object, **_k: object) -> None:
            raise AssertionError("keep_result duplicate must not rewrite failed")

    seen: list[str] = []

    async def _dup(*_a: object, **kwargs: object) -> tuple[str | None, str | None]:
        seen.append(str(kwargs.get("job_id")))
        return None, None

    monkeypatch.setattr(wm, "_try_enqueue_job", _dup)
    repo = _Repo()
    queued = await wm._maybe_enqueue_transcode("video/webm", "eid-1", repo)  # type: ignore[arg-type]
    assert queued is False
    assert seen == ["evidence_transcode:eid-1:retry"]
    assert repo.row.metadata["transcode"]["status"] == "failed"


@pytest.mark.asyncio
async def test_reenqueue_pending_clears_error_and_returns_fresh_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                status="ready",
                content_type="video/webm",
                metadata={
                    "transcode": {
                        "status": "pending",
                        "enqueue_error": "enqueue_failed",
                        "mp4_r2_key": "evidence/eid-1/derived.mp4",
                    }
                },
            )

        async def get(self, _evidence_id: str) -> Any:
            return self.row

        async def merge_transcode(
            self,
            _evidence_id: str,
            patch: dict[str, Any],
            *,
            drop_keys: tuple[str, ...] = (),
        ) -> Any:
            current = dict(self.row.metadata["transcode"])
            current.update(patch)
            for key in drop_keys:
                current.pop(key, None)
            self.row.metadata = {"transcode": current}
            return self.row

    async def _ok(*_a: object, **_k: object) -> tuple[str | None, str | None]:
        return "job-1", None

    monkeypatch.setattr(wm, "_try_enqueue_job", _ok)
    repo = _Repo()
    updated = await wm._maybe_reenqueue_pending_transcode(repo.row, repo)  # type: ignore[arg-type]
    assert updated.metadata["transcode"]["status"] == "pending"
    assert "enqueue_error" not in updated.metadata["transcode"]
    assert updated.metadata["transcode"]["mp4_r2_key"].endswith("/derived.mp4")


@pytest.mark.asyncio
async def test_reenqueue_retries_seeded_pending_without_queued_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                status="ready",
                content_type="video/webm",
                metadata={"transcode": {"status": "pending"}},
            )

        async def get(self, *_a: object, **_k: object) -> Any:
            return self.row

        async def merge_transcode(
            self,
            _evidence_id: str,
            patch: dict[str, Any],
            *,
            drop_keys: tuple[str, ...] = (),
        ) -> Any:
            current = dict(self.row.metadata["transcode"])
            current.update(patch)
            for key in drop_keys:
                current.pop(key, None)
            self.row.metadata = {"transcode": current}
            return self.row

    queued: list[str] = []

    async def _ok(*_a: object, **kwargs: object) -> tuple[str | None, str | None]:
        queued.append(str(kwargs.get("job_id")))
        return "job-1", None

    monkeypatch.setattr(wm, "_try_enqueue_job", _ok)
    repo = _Repo()
    out = await wm._maybe_reenqueue_pending_transcode(repo.row, repo)  # type: ignore[arg-type]
    assert queued == ["evidence_transcode:eid-1"]
    assert out.metadata["transcode"]["status"] == "pending"
    assert "queued_at" in out.metadata["transcode"]


@pytest.mark.asyncio
async def test_reenqueue_skips_recent_queued_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from neura.workbench import workbench_mcp as wm

    class _Repo:
        def __init__(self) -> None:
            self.row = SimpleNamespace(
                id="eid-1",
                status="ready",
                content_type="video/webm",
                metadata={
                    "transcode": {
                        "status": "pending",
                        "queued_at": datetime.now(UTC).isoformat(),
                    }
                },
            )

        async def get(self, *_a: object, **_k: object) -> Any:
            raise AssertionError("no reenqueue when already queued")

        async def merge_transcode(self, *_a: object, **_k: object) -> None:
            raise AssertionError("no rewrite when already queued")

    async def _boom(*_a: object, **_k: object) -> tuple[str | None, str | None]:
        raise AssertionError("must not enqueue")

    monkeypatch.setattr(wm, "_try_enqueue_job", _boom)
    repo = _Repo()
    out = await wm._maybe_reenqueue_pending_transcode(repo.row, repo)  # type: ignore[arg-type]
    assert out is repo.row
