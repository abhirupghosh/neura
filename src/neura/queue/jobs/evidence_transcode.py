"""Async WebM → MP4 transcode for generic evidence (plan PR 2).

``process_evidence_transcode`` downloads the original WebM, runs ffmpeg,
uploads ``evidence/{id}/derived.mp4``, and merges ``metadata.transcode``.
Failures set ``transcode.status=failed`` and leave the original in place.
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from pathlib import Path
from typing import Any

import structlog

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

    storage = build_storage_from_settings(get_settings())
    mp4_key = derived_mp4_key(row.id)
    try:
        source = await storage.download(row.r2_key)
        mp4_bytes = await _run_ffmpeg(source)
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
        await repo.update_metadata(
            evidence_id,
            {"transcode": {"status": "failed", "error": str(exc)[:500]}},
        )
        # Re-raise so arq retries transient ffmpeg/storage failures.
        raise

    await repo.update_metadata(
        evidence_id,
        {
            "transcode": {
                "status": "ready",
                "mp4_r2_key": mp4_key,
                "mp4_size_bytes": len(mp4_bytes),
                "mp4_sha256": hashlib.sha256(mp4_bytes).hexdigest(),
            }
        },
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
        _stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=_FFMPEG_TIMEOUT_S)
        if proc.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace")[-800:]
            raise RuntimeError(f"ffmpeg exited {proc.returncode}: {detail}")
        if not dst_path.is_file():
            raise RuntimeError("ffmpeg produced no output file")
        data = dst_path.read_bytes()
        _assert_playable_mp4(data)
        return data


_MIN_MP4_BYTES = 32


def _assert_playable_mp4(data: bytes) -> None:
    """Reject header-only or corrupt ffmpeg output before it replaces WebM."""
    if len(data) < _MIN_MP4_BYTES:
        raise RuntimeError(f"ffmpeg output too small ({len(data)} bytes)")
    if b"ftyp" not in data[:64]:
        raise RuntimeError("ffmpeg output missing ftyp box")


__all__ = ["process_evidence_transcode"]
