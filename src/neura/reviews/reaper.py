"""Delete leaked review sandboxes (LIVE-CONTRACT 1.4).

Every review sandbox is labelled ``neura-review=1`` and deleted in a
``finally`` by the runner; the reaper is the backstop for crashes. Every
``REVIEW_REAPER_INTERVAL_S`` (600) the worker lists sandboxes with that label
and deletes those older than ``REVIEW_REAPER_MAX_AGE_S`` (2700, 45 minutes).
It only ever touches sandboxes carrying the label, never the app sandbox.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.reviews.runner_bridge import SANDBOX_LABEL

log = structlog.get_logger(__name__)

MAX_AGE = timedelta(minutes=45)
INTERVAL_S = 600


def _created_at(sandbox: Any) -> datetime | None:
    raw = getattr(sandbox, "created_at", None)
    if raw is None and isinstance(sandbox, dict):
        raw = sandbox.get("created_at")
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _labels(sandbox: Any) -> dict[str, str]:
    labels = getattr(sandbox, "labels", None)
    if labels is None and isinstance(sandbox, dict):
        labels = sandbox.get("labels")
    return dict(labels or {})


def _items(listing: Any) -> Iterable[Any]:
    items = getattr(listing, "items", None)
    return items if items is not None else (listing or [])


def _label_query() -> Any:
    try:
        from daytona import ListSandboxesQuery
    except ImportError:  # tests pass a fake client
        return {"labels": {SANDBOX_LABEL: "1"}}
    return ListSandboxesQuery(labels={SANDBOX_LABEL: "1"})


def default_client() -> Any:
    from neura_review.runner.credentials import load_daytona_key
    from neura_review.runner.daytona import DaytonaSettings, default_client_factory

    settings = DaytonaSettings()
    return default_client_factory(load_daytona_key(settings.api_key_env_file), settings)


@dataclass
class SandboxReaper:
    client_factory: Callable[[], Any] = default_client
    max_age: timedelta = MAX_AGE
    now: Callable[[], datetime] = field(default_factory=lambda: lambda: datetime.now(UTC))
    _client: Any = None

    def _client_once(self) -> Any:
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    def reap_sync(self) -> list[str]:
        client = self._client_once()
        deleted: list[str] = []
        cutoff = self.now() - self.max_age
        for sandbox in _items(client.list(_label_query())):
            if _labels(sandbox).get(SANDBOX_LABEL) != "1":
                continue  # never trust the server-side filter alone
            created = _created_at(sandbox)
            if created is None or created > cutoff:
                continue
            sid = str(getattr(sandbox, "id", None) or _labels(sandbox).get("job") or "?")
            try:
                client.delete(sandbox, timeout=120, wait=True)
                deleted.append(sid)
            except Exception:
                log.warning("reviews.reaper_delete_failed", sandbox_id=sid, exc_info=True)
        if deleted:
            log.info("reviews.reaper_deleted", count=len(deleted), sandbox_ids=deleted)
        return deleted

    async def reap(self) -> list[str]:
        try:
            return await asyncio.to_thread(self.reap_sync)
        except Exception:
            log.warning("reviews.reaper_failed", exc_info=True)
            return []
