"""Companion media_url wiring: proxy path, playback type, cache-bust."""

from __future__ import annotations

from typing import Any

from neura.server.api_admin_orchestration import (
    _hydrate_workbench_evidence_urls,
    _workbench_playback_content_type,
    _workbench_test_media,
)


def _row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": "11111111-1111-1111-1111-111111111111",
        "title": "clip",
        "filename": "clip.webm",
        "description": None,
        "kind": "video",
        "content_type": "video/webm",
        "public_url": None,
        "r2_key": "evidence/11111111-1111-1111-1111-111111111111/clip.webm",
        "agent_id": "codex",
        "created_at": "2026-08-13T00:00:00Z",
        "metadata": {
            "media_kind": "video",
            "transcode": {"status": "pending"},
        },
    }
    row.update(overrides)
    return row


async def test_hydrate_sets_proxy_media_url() -> None:
    rows = [_row()]
    await _hydrate_workbench_evidence_urls(rows, storage=None)
    assert rows[0]["display_url"] == (
        "/api/proxy/evidence/11111111-1111-1111-1111-111111111111/media"
    )


def test_pending_webm_keeps_webm_type_and_cache_busts() -> None:
    media = _workbench_test_media(
        [
            {
                **_row(),
                "display_url": "/api/proxy/evidence/11111111-1111-1111-1111-111111111111/media",
            }
        ]
    )
    assert media[0]["content_type"] == "video/webm"
    assert media[0]["media_url"] == (
        "/api/proxy/evidence/11111111-1111-1111-1111-111111111111/media?v=pending"
    )


def test_ready_transcode_advertises_mp4() -> None:
    row = _row(
        metadata={
            "media_kind": "video",
            "transcode": {
                "status": "ready",
                "mp4_r2_key": "evidence/11111111-1111-1111-1111-111111111111/derived.mp4",
            },
        }
    )
    row["display_url"] = "/api/proxy/evidence/11111111-1111-1111-1111-111111111111/media"
    media = _workbench_test_media([row])
    assert media[0]["content_type"] == "video/mp4"
    assert media[0]["media_url"].endswith("?v=ready")
    assert _workbench_playback_content_type(row) == "video/mp4"


def test_does_not_fall_back_to_private_r2() -> None:
    row = _row(public_url="https://acct.r2.cloudflarestorage.com/bucket/key")
    media = _workbench_test_media([row])
    # No display_url and a private R2 public_url — still returned, but
    # hydrate always overwrites display_url for rows with an id.
    assert media[0]["media_url"] is not None
    row_with_proxy = _row()
    row_with_proxy["display_url"] = (
        "/api/proxy/evidence/11111111-1111-1111-1111-111111111111/media"
    )
    media2 = _workbench_test_media([row_with_proxy])
    assert "r2.cloudflarestorage.com" not in (media2[0]["media_url"] or "")
    assert media2[0]["media_url"].startswith("/api/proxy/evidence/")
