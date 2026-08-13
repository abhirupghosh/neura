"""Async WebM → MP4 transcode for generic evidence (plan PR 2).

``process_evidence_transcode`` downloads the original WebM, runs ffmpeg,
uploads ``evidence/{id}/derived.mp4``, and merges ``metadata.transcode``.
Failures set ``transcode.status=failed`` and leave the original in place.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import tempfile
from pathlib import Path
from typing import Any

import structlog

from neura.agent_workbench.config import get_agent_workbench_settings
from neura.agent_workbench.pool import AgentWorkbenchNotConfiguredError, get_pool
from neura.agent_workbench.storage import (
    build_storage_from_settings,
    derived_mp4_key,
)
from neura.config import get_settings
from neura.workbench.evidence_repo import EvidenceRepo

logger = structlog.get_logger(__name__)

_FFMPEG_TIMEOUT_S = 15 * 60


async def process_evidence_transcode(
    ctx: dict[str, Any],
    *,
    evidence_id: str,
) -> dict[str, Any]:
    """Transcode one WebM evidence row to H.264 MP4.

    ``ctx`` is unused (arq contract); settings/pool are resolved live so
    unit tests can monkeypatch those entry points without a worker ctx.
    """
    del ctx
    try:
        pool = await get_pool()
    except AgentWorkbenchNotConfiguredError as exc:
        logger.warning("evidence.transcode.pool_missing", evidence_id=evidence_id)
        return {"status": "skipped", "reason": str(exc)}

    repo = EvidenceRepo(pool)
    row = await repo.get(evidence_id)
    if row is None:
        return {"status": "skipped", "reason": "not_found"}
    if row.content_type.split(";", 1)[0].strip().lower() != "video/webm":
        return {"status": "skipped", "reason": "not_webm"}

    mp4_key = derived_mp4_key(row.id)
    if _is_ready_transcode(row, mp4_key):
        return {"status": "ready", "reason": "already_ready", "mp4_r2_key": mp4_key}

    storage = build_storage_from_settings(get_settings())
    try:
        source = await storage.download(row.r2_key)
        mp4_bytes = await _run_ffmpeg(source)
        max_bytes = get_agent_workbench_settings().max_presign_bytes
        if len(mp4_bytes) > max_bytes:
            raise RuntimeError(
                f"derived mp4 {len(mp4_bytes)} bytes exceeds {max_bytes}-byte playback cap"
            )
        await storage.upload_bytes(
            key=mp4_key,
            data=mp4_bytes,
            content_type="video/mp4",
            public=False,
        )
    except Exception as exc:
        logger.warning(
            "evidence.transcode.failed",
            evidence_id=evidence_id,
            error=str(exc),
            error_type=type(exc).__name__,
        )
        updated = await repo.merge_transcode(
            evidence_id,
            {"status": "failed", "error": str(exc)[:500]},
            if_not_status="ready",
        )
        if updated is None:
            current = await repo.get(evidence_id)
            if _is_ready_transcode(current, mp4_key):
                return {"status": "ready", "reason": "already_ready", "mp4_r2_key": mp4_key}
        # Re-raise so arq retries transient ffmpeg/storage failures.
        raise

    await repo.merge_transcode(
        evidence_id,
        {
            "status": "ready",
            "mp4_r2_key": mp4_key,
            "mp4_size_bytes": len(mp4_bytes),
            "mp4_sha256": hashlib.sha256(mp4_bytes).hexdigest(),
        },
        drop_keys=("error", "enqueue_error"),
    )
    return {"status": "ready", "mp4_r2_key": mp4_key, "mp4_size_bytes": len(mp4_bytes)}


async def _run_ffmpeg(source: bytes) -> bytes:
    """Run ffmpeg on ``source`` bytes; tests monkeypatch this function."""
    with tempfile.TemporaryDirectory(prefix="neura-evidence-") as tmp:
        src_path = Path(tmp) / "in.webm"
        dst_path = Path(tmp) / "out.mp4"
        src_path.write_bytes(source)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-i",
            str(src_path),
            "-vf",
            # Pad-only: odd browser recordings become even for yuv420p/libx264
            # without scale-to-zero on 1px dimensions.
            "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(dst_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=_FFMPEG_TIMEOUT_S)
        except TimeoutError:
            await _kill_ffmpeg(proc)
            raise RuntimeError(f"ffmpeg timed out after {_FFMPEG_TIMEOUT_S}s") from None
        if proc.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace")[-800:]
            raise RuntimeError(f"ffmpeg exited {proc.returncode}: {detail}")
        if not dst_path.is_file():
            raise RuntimeError("ffmpeg produced no output file")
        data = dst_path.read_bytes()
        _assert_playable_mp4(data)
        return data


_MIN_MP4_BYTES = 32


def _is_ready_transcode(row: Any, mp4_key: str) -> bool:
    """True when a concurrent winner already committed ``derived.mp4``."""
    if row is None:
        return False
    metadata = row.metadata if isinstance(getattr(row, "metadata", None), dict) else {}
    transcode = metadata.get("transcode") if isinstance(metadata, dict) else None
    return (
        isinstance(transcode, dict)
        and transcode.get("status") == "ready"
        and transcode.get("mp4_r2_key") == mp4_key
    )


async def _kill_ffmpeg(proc: asyncio.subprocess.Process) -> None:
    """SIGKILL a timed-out ffmpeg so arq retries do not stack processes."""
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        proc.kill()
    with contextlib.suppress(ProcessLookupError, TimeoutError):
        await asyncio.wait_for(proc.communicate(), timeout=5)


def _assert_playable_mp4(data: bytes) -> None:
    """Reject header-only or corrupt ffmpeg output before it replaces WebM."""
    if len(data) < _MIN_MP4_BYTES:
        raise RuntimeError(f"ffmpeg output too small ({len(data)} bytes)")
    if b"ftyp" not in data[:64]:
        raise RuntimeError("ffmpeg output missing ftyp box")


__all__ = ["process_evidence_transcode"]
