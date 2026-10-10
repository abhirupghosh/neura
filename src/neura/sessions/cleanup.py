"""Reclaim version-two native-session objects that no snapshot will ever reference.

Two sweeps, both scoped strictly to ``employee-sessions/`` keys that match the
artifact grammar (``object_store.parse_artifact_key``), both idempotent and bounded:

**Abandoned uploads** (hourly). Candidates are upload rows that expired more than
``UPLOAD_GRACE_SECONDS`` ago AND that no snapshot row references: uploads the client
abandoned, uploads whose finalize failed (finalize retires those immediately by
expiring them), and finalized uploads that lost the duplicate-snapshot race (their
snapshot already existed under another upload). Rows are taken with
``FOR UPDATE SKIP LOCKED`` so concurrent runs get disjoint batches; while the row lock
is held the upload's objects are listed by their exact upload prefix and deleted,
then the row is deleted in the same transaction with the no-reference predicate
re-checked. A failed object delete keeps the row for the next run.

The grace exceeds the presigned PUT lifetime: a URL can only be minted while the
upload is unexpired, so no write can land after its objects are reclaimed.

**Orphans** (daily). Objects whose upload ID has neither an upload row nor a snapshot
reference, and whose last modification is older than ``ORPHAN_MIN_AGE`` (7 days, far
beyond the 24 h upload lifetime). The listing resumes from a stored cursor so a large
prefix is covered across runs. Keys that do not match the grammar are never deleted.

Snapshots referenced by a snapshot row are never touched: snapshot rows are immutable
and cannot be deleted (trigger), and both sweeps exclude any upload ID they reference.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from neura.sessions.object_store import (
    PRESIGN_TTL_SECONDS,
    NativeObjectStore,
    artifact_key,
    parse_artifact_key,
)
from neura.sessions.repository import EmployeeSessionRepository

UPLOAD_GRACE_SECONDS = 60 * 60
ORPHAN_MIN_AGE = timedelta(days=7)
UPLOAD_BATCH_SIZE = 5
MAX_UPLOADS_PER_RUN = 200
MAX_OBJECT_DELETES_PER_RUN = 20_000
ORPHAN_PAGES_PER_RUN = 20
# The grace must outlive every presigned PUT minted before expiry (tested).
_MIN_GRACE_SECONDS = PRESIGN_TTL_SECONDS


@dataclass
class CleanupReport:
    uploads_removed: int = 0
    objects_deleted: int = 0
    orphans_deleted: int = 0
    keys_scanned: int = 0
    unknown_keys_skipped: int = 0
    failures: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def _owner_has_keys(owner_user_id: str, upload_id: UUID) -> bool:
    """False when no object key could ever have been minted for this owner."""
    try:
        return parse_artifact_key(artifact_key(owner_user_id, upload_id, 0)) is not None
    except ValueError:
        return False


async def clean_abandoned_uploads(
    repo: EmployeeSessionRepository,
    store: NativeObjectStore,
    *,
    grace_seconds: int = UPLOAD_GRACE_SECONDS,
    batch_size: int = UPLOAD_BATCH_SIZE,
    max_uploads: int = MAX_UPLOADS_PER_RUN,
    max_objects: int = MAX_OBJECT_DELETES_PER_RUN,
) -> CleanupReport:
    if grace_seconds <= _MIN_GRACE_SECONDS:
        raise ValueError("Cleanup grace must exceed the presigned URL lifetime")
    report = CleanupReport()
    failed: set[UUID] = set()
    handled = 0
    while handled < max_uploads and report.objects_deleted < max_objects:
        limit = min(batch_size, max_uploads - handled)
        async with repo.abandoned_uploads(
            grace_seconds=grace_seconds, limit=limit, exclude=failed
        ) as batch:
            for upload in batch.uploads:
                handled += 1
                keys: list[str] = []
                ok = True
                try:
                    if _owner_has_keys(upload.owner_user_id, upload.id):
                        keys = await store.list_upload_objects(upload.owner_user_id, upload.id)
                    undeleted = await store.delete_artifacts(keys) if keys else []
                    report.objects_deleted += len(keys) - len(undeleted)
                    ok = not undeleted
                except Exception:
                    ok = False
                if not ok:
                    # Keep the row: the next run lists the prefix again.
                    failed.add(upload.id)
                    report.failures += 1
                    continue
                if await batch.remove(upload.id):
                    report.uploads_removed += 1
            exhausted = len(batch.uploads) < limit
        if exhausted:
            break
    return report


async def sweep_orphans(
    repo: EmployeeSessionRepository,
    store: NativeObjectStore,
    *,
    now: datetime,
    start_after: str | None = None,
    min_age: timedelta = ORPHAN_MIN_AGE,
    max_pages: int = ORPHAN_PAGES_PER_RUN,
) -> tuple[CleanupReport, str | None]:
    """Delete aged objects whose upload ID is unknown; return the resume cursor.

    The cursor is ``None`` once the listing reached the end (next run starts over).
    """
    report = CleanupReport()
    cursor = start_after
    cutoff = now - min_age
    for _ in range(max_pages):
        page = await store.list_artifacts_page(start_after=cursor)
        report.keys_scanned += len(page.artifacts) + len(page.unknown)
        report.unknown_keys_skipped += len(page.unknown)
        aged = [item for item in page.artifacts if item.last_modified < cutoff]
        if aged:
            known = await repo.known_upload_ids({item.key.upload_id for item in aged})
            doomed = [item.storage_key for item in aged if item.key.upload_id not in known]
            if doomed:
                try:
                    undeleted = await store.delete_artifacts(doomed)
                except Exception:
                    undeleted = doomed
                report.orphans_deleted += len(doomed) - len(undeleted)
                report.failures += len(undeleted)
        if page.last_key is None or not page.more:
            return report, None
        cursor = page.last_key
    return report, cursor


def report_payload(status: str, report: CleanupReport, **extra: Any) -> dict[str, Any]:
    return {"status": status, **report.as_dict(), **extra}
