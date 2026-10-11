"""Abandoned/orphaned native-session object cleanup and its arq jobs.

The real NativeObjectStore runs over an in-memory S3 double, so key grammar, prefix
scoping and listing are exercised; repository SQL is covered by the opt-in
Postgres integration tests.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from neura.queue.jobs import native_session_cleanup as jobs
from neura.queue.worker import WorkerSettings
from neura.sessions import cleanup
from neura.sessions.object_store import (
    PRESIGN_TTL_SECONDS,
    NativeObjectStore,
    artifact_key,
    parse_artifact_key,
    upload_prefix,
)
from neura.sessions.repository import AbandonedUpload
from neura.storage.s3 import ListedObject

NOW = datetime(2026, 10, 10, 12, tzinfo=UTC)
OWNER = "Owner_AbC0123456789"


class MemoryS3:
    """Lexicographically ordered in-memory bucket with S3 list/delete semantics."""

    def __init__(self) -> None:
        self.objects: dict[str, datetime] = {}
        self.deleted: list[str] = []
        self.fail_delete: set[str] = set()
        self.list_calls = 0

    def put(self, key: str, *, age: timedelta = timedelta(0)) -> None:
        self.objects[key] = NOW - age

    async def list_page(self, prefix, *, start_after=None, max_keys=1000):
        self.list_calls += 1
        keys = sorted(k for k in self.objects if k.startswith(prefix))
        if start_after:
            keys = [k for k in keys if k > start_after]
        page = keys[:max_keys]
        return [ListedObject(k, 1, self.objects[k]) for k in page], len(keys) > len(page)

    async def delete_many(self, keys, *, concurrency=8):
        failed = []
        for key in keys:
            if key in self.fail_delete:
                failed.append(key)
                continue
            self.deleted.append(key)
            self.objects.pop(key, None)
        return failed


class Batch:
    def __init__(self, repo: CleanupRepo, uploads: list[AbandonedUpload]) -> None:
        self.repo = repo
        self.uploads = uploads

    async def remove(self, upload_id: UUID) -> bool:
        if upload_id in self.repo.referenced:
            return False
        return self.repo.rows.pop(upload_id, None) is not None


class CleanupRepo:
    """Mirrors the SQL predicates: expired past grace, unreferenced, not excluded."""

    def __init__(self) -> None:
        self.rows: dict[UUID, dict] = {}
        self.referenced: set[UUID] = set()
        self.locked: set[UUID] = set()

    def add(self, *, status="pending", expired_ago=timedelta(hours=2), owner=OWNER) -> UUID:
        upload_id = uuid4()
        self.rows[upload_id] = {
            "owner": owner,
            "status": status,
            "expires_at": NOW - expired_ago,
        }
        return upload_id

    @asynccontextmanager
    async def abandoned_uploads(self, *, grace_seconds, limit, exclude=()):
        cutoff = NOW - timedelta(seconds=grace_seconds)
        excluded = set(exclude)
        picked = [
            AbandonedUpload(upload_id, row["owner"], row["status"])
            for upload_id, row in sorted(self.rows.items(), key=lambda i: i[1]["expires_at"])
            if row["expires_at"] < cutoff
            and upload_id not in self.referenced
            and upload_id not in excluded
            and upload_id not in self.locked
        ][:limit]
        self.locked |= {item.id for item in picked}
        try:
            yield Batch(self, picked)
        finally:
            self.locked -= {item.id for item in picked}

    async def known_upload_ids(self, upload_ids):
        return {i for i in upload_ids if i in self.rows or i in self.referenced}


def stage_objects(s3: MemoryS3, upload_id: UUID, count: int, **kwargs) -> list[str]:
    keys = [artifact_key(OWNER, upload_id, index) for index in range(count)]
    for key in keys:
        s3.put(key, **kwargs)
    return keys


@pytest.fixture
def env():
    s3 = MemoryS3()
    return SimpleNamespace(s3=s3, store=NativeObjectStore(s3), repo=CleanupRepo())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Key grammar and scoping
# ---------------------------------------------------------------------------


def test_key_grammar_round_trips_and_rejects_everything_else() -> None:
    upload_id = uuid4()
    key = artifact_key(OWNER, upload_id, 7)
    assert parse_artifact_key(key) == cleanup.parse_artifact_key(key)
    parsed = parse_artifact_key(key)
    assert parsed and (parsed.owner_user_id, parsed.upload_id, parsed.index) == (
        OWNER,
        upload_id,
        7,
    )
    assert upload_prefix(OWNER, upload_id) == key.rsplit("/", 1)[0] + "/"
    for bad in (
        "evidence/x/0000",
        f"employee-sessions/{OWNER}/{upload_id}/2048",
        f"employee-sessions/{OWNER}/{upload_id}/00a1",
        f"employee-sessions/{OWNER}/{upload_id}/١٢٣٤",
        f"employee-sessions/{OWNER}/{str(upload_id).upper()}/0000",
        f"employee-sessions/{OWNER}/{upload_id}/0000/extra",
        f"employee-sessions/../{upload_id}/0000",
        f"other/employee-sessions/{OWNER}/{upload_id}/0000",
    ):
        assert parse_artifact_key(bad) is None, bad


async def test_store_refuses_to_delete_outside_the_grammar(env) -> None:
    env.s3.put("evidence/ab/original.webm")
    with pytest.raises(ValueError):
        await env.store.delete_artifacts(["evidence/ab/original.webm"])
    assert "evidence/ab/original.webm" in env.s3.objects


def test_grace_outlives_presigned_urls() -> None:
    assert cleanup.UPLOAD_GRACE_SECONDS > PRESIGN_TTL_SECONDS
    assert timedelta(hours=25) < cleanup.ORPHAN_MIN_AGE


# ---------------------------------------------------------------------------
# Abandoned uploads
# ---------------------------------------------------------------------------


async def test_abandoned_and_failed_uploads_are_reclaimed(env) -> None:
    abandoned = env.repo.add(status="pending")
    failed = env.repo.add(status="failed")
    stuck = env.repo.add(status="finalizing")
    keys = [stage_objects(env.s3, upload, 3) for upload in (abandoned, failed, stuck)]
    report = await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert report.uploads_removed == 3 and report.objects_deleted == 9
    assert not env.repo.rows
    assert sorted(env.s3.deleted) == sorted(k for group in keys for k in group)


async def test_live_uploads_and_uploads_within_grace_are_untouched(env) -> None:
    live = env.repo.add(expired_ago=-timedelta(hours=3))  # expires in the future
    fresh = env.repo.add(expired_ago=timedelta(minutes=30))  # inside the 1 h grace
    stage_objects(env.s3, live, 2)
    stage_objects(env.s3, fresh, 2)
    report = await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert report.uploads_removed == 0 and env.s3.deleted == []
    assert set(env.repo.rows) == {live, fresh}


async def test_objects_of_a_finalized_snapshot_are_never_deleted(env) -> None:
    referenced = env.repo.add(status="finalized", expired_ago=timedelta(days=30))
    env.repo.referenced.add(referenced)
    lost_race = env.repo.add(status="finalized", expired_ago=timedelta(days=30))
    kept = stage_objects(env.s3, referenced, 4)
    garbage = stage_objects(env.s3, lost_race, 4)
    await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert all(key in env.s3.objects for key in kept)
    assert all(key not in env.s3.objects for key in garbage)
    assert referenced in env.repo.rows and lost_race not in env.repo.rows


async def test_failed_delete_keeps_row_and_rerun_is_idempotent(env) -> None:
    upload = env.repo.add()
    keys = stage_objects(env.s3, upload, 3)
    env.s3.fail_delete = {keys[1]}
    first = await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert first.failures == 1 and first.uploads_removed == 0
    assert upload in env.repo.rows and list(env.s3.objects) == [keys[1]]
    env.s3.fail_delete = set()
    second = await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert second.uploads_removed == 1 and not env.s3.objects
    third = await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert third.as_dict() == cleanup.CleanupReport().as_dict()


async def test_owner_outside_key_grammar_has_no_objects_and_row_is_removed(env) -> None:
    upload = env.repo.add(owner="bad owner!")
    report = await cleanup.clean_abandoned_uploads(env.repo, env.store)
    assert report.uploads_removed == 1 and env.s3.list_calls == 0 and upload not in env.repo.rows


async def test_run_is_bounded(env) -> None:
    for _ in range(12):
        stage_objects(env.s3, env.repo.add(), 2)
    report = await cleanup.clean_abandoned_uploads(env.repo, env.store, batch_size=5, max_uploads=7)
    assert report.uploads_removed == 7 and len(env.repo.rows) == 5
    capped = await cleanup.clean_abandoned_uploads(env.repo, env.store, batch_size=1, max_objects=3)
    assert capped.objects_deleted == 4  # stops after the upload that crossed the cap


async def test_concurrent_runs_take_disjoint_batches(env) -> None:
    uploads = [env.repo.add() for _ in range(4)]
    for upload in uploads:
        stage_objects(env.s3, upload, 1)
    async with env.repo.abandoned_uploads(grace_seconds=3600, limit=2) as held:
        report = await cleanup.clean_abandoned_uploads(env.repo, env.store)
        assert report.uploads_removed == 2
        assert {u.id for u in held.uploads} <= set(env.repo.rows)
    assert len(env.repo.rows) == 2


async def test_grace_must_exceed_presign_lifetime(env) -> None:
    with pytest.raises(ValueError):
        await cleanup.clean_abandoned_uploads(
            env.repo, env.store, grace_seconds=PRESIGN_TTL_SECONDS
        )


# ---------------------------------------------------------------------------
# Orphans
# ---------------------------------------------------------------------------


async def test_orphan_sweep_is_conservative(env) -> None:
    orphan = stage_objects(env.s3, uuid4(), 2, age=timedelta(days=8))
    young_orphan = stage_objects(env.s3, uuid4(), 1, age=timedelta(days=2))
    pending_row = env.repo.add(expired_ago=-timedelta(hours=1))
    with_row = stage_objects(env.s3, pending_row, 1, age=timedelta(days=8))
    referenced = uuid4()
    env.repo.referenced.add(referenced)
    finalized = stage_objects(env.s3, referenced, 2, age=timedelta(days=90))
    stray = "employee-sessions/notes.txt"
    env.s3.put(stray, age=timedelta(days=90))
    env.s3.put("evidence/a/original.webm", age=timedelta(days=90))
    report, cursor = await cleanup.sweep_orphans(env.repo, env.store, now=NOW)
    assert cursor is None
    assert sorted(env.s3.deleted) == sorted(orphan)
    assert report.orphans_deleted == 2 and report.unknown_keys_skipped == 1
    for key in (*young_orphan, *with_row, *finalized, stray, "evidence/a/original.webm"):
        assert key in env.s3.objects


async def test_orphan_sweep_resumes_from_cursor_and_wraps(env, monkeypatch) -> None:
    orphans = [stage_objects(env.s3, uuid4(), 1, age=timedelta(days=9))[0] for _ in range(5)]

    async def small_pages(*, start_after=None, max_keys=1000):
        return await NativeObjectStore.list_artifacts_page(
            env.store, start_after=start_after, max_keys=2
        )

    monkeypatch.setattr(env.store, "list_artifacts_page", small_pages)
    first, cursor = await cleanup.sweep_orphans(env.repo, env.store, now=NOW, max_pages=1)
    assert first.orphans_deleted == 2 and cursor == sorted(orphans)[1]
    second, cursor = await cleanup.sweep_orphans(
        env.repo, env.store, now=NOW, start_after=cursor, max_pages=10
    )
    assert second.orphans_deleted == 3 and cursor is None and not env.s3.objects


# ---------------------------------------------------------------------------
# arq jobs
# ---------------------------------------------------------------------------


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key):
        value = self.values.get(key)
        return value.encode() if value is not None else None

    async def set(self, key, value, ex=None):
        self.values[key] = value

    async def delete(self, key):
        self.values.pop(key, None)


def settings(**overrides):
    base = {"SESSION_OBJECT_CLEANUP_ENABLED": True}
    return SimpleNamespace(**(base | overrides))


@pytest.mark.parametrize(
    "job", [jobs.process_native_session_upload_cleanup, jobs.process_native_session_orphan_sweep]
)
async def test_jobs_are_gated(monkeypatch, job) -> None:
    monkeypatch.setattr(
        jobs, "get_settings", lambda: settings(SESSION_OBJECT_CLEANUP_ENABLED=False)
    )
    assert await job({"db_pool": object()}) == {"status": "disabled"}
    monkeypatch.setattr(jobs, "get_settings", lambda: settings())
    monkeypatch.setattr(jobs, "build_native_object_store", lambda s: None)
    assert (await job({"db_pool": object()}))["reason"] == "object_storage_unconfigured"
    monkeypatch.setattr(jobs, "build_native_object_store", lambda s: object())
    assert (await job({}))["reason"] == "db_pool_missing"


async def test_orphan_job_persists_and_validates_cursor(monkeypatch, env) -> None:
    monkeypatch.setattr(jobs, "get_settings", lambda: settings())
    monkeypatch.setattr(jobs, "build_native_object_store", lambda s: env.store)
    monkeypatch.setattr(jobs, "EmployeeSessionRepository", lambda pool: env.repo)
    calls = []

    async def fake_sweep(repo, store, *, now, start_after=None):
        calls.append(start_after)
        return cleanup.CleanupReport(keys_scanned=3), "employee-sessions/next"

    monkeypatch.setattr(jobs, "sweep_orphans", fake_sweep)
    redis = FakeRedis()
    redis.values[jobs._cursor_key()] = "evidence/not-ours"
    result = await jobs.process_native_session_orphan_sweep({"db_pool": object(), "redis": redis})
    assert calls == [None]  # a cursor outside the prefix is ignored
    assert result["status"] == "completed" and result["resumes"] is True
    assert redis.values[jobs._cursor_key()] == "employee-sessions/next"
    await jobs.process_native_session_orphan_sweep({"db_pool": object(), "redis": redis})
    assert calls[-1] == "employee-sessions/next"


async def test_upload_cleanup_job_runs_the_sweep(monkeypatch, env) -> None:
    monkeypatch.setattr(jobs, "get_settings", lambda: settings())
    monkeypatch.setattr(jobs, "build_native_object_store", lambda s: env.store)
    monkeypatch.setattr(jobs, "EmployeeSessionRepository", lambda pool: env.repo)
    stage_objects(env.s3, env.repo.add(), 2)
    result = await jobs.process_native_session_upload_cleanup({"db_pool": object()})
    assert result["status"] == "completed" and result["objects_deleted"] == 2


def test_worker_registers_cleanup_crons_and_finalize_job() -> None:
    from neura.queue.jobs.native_session_finalize import process_native_session_finalize

    names = {getattr(f, "coroutine", f).__name__ for f in WorkerSettings.functions}
    assert {
        "process_native_session_upload_cleanup",
        "process_native_session_orphan_sweep",
        "process_native_session_finalize",
    } <= names
    crons = {job.coroutine: job for job in WorkerSettings.cron_jobs}
    upload = crons[jobs.process_native_session_upload_cleanup]
    orphan = crons[jobs.process_native_session_orphan_sweep]
    assert upload.minute == {22} and upload.hour is None
    assert orphan.hour == {3} and orphan.minute == {52}
    assert process_native_session_finalize not in crons
