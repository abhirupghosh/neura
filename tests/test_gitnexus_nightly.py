"""Nightly GitNexus worker job stays off until the indexer is wired."""

from __future__ import annotations

from neura.config import get_settings
from neura.queue.worker import process_gitnexus_nightly


async def test_gitnexus_nightly_disabled_by_default(settings: object) -> None:
    get_settings.cache_clear()
    out = await process_gitnexus_nightly({})
    assert out["status"] == "disabled"
