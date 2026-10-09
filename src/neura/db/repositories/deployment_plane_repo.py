"""Project-bound append-only deployment history using the main Postgres pool."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import UUID, uuid4

from neura.db.models.deployment_plane import DeploymentRelease
from neura.db.repositories.base import BaseRepository
from neura.deployment_plane.models import (
    ConfigRecord,
    DeploymentPlaneConfig,
    EvidenceTarget,
    ObservationInput,
    ObservationPage,
    ObservationRecord,
    ProducerIdentity,
    ReleaseInput,
    ReleaseManifest,
    ReleasePage,
    ReleaseRecord,
    ShadowPayload,
    canonical_json,
)


class PlaneAccessDeniedError(Exception):
    pass


class PlaneNotFoundError(Exception):
    pass


class ReceiptConflictError(Exception):
    pass


def _json(value: str | dict) -> dict:
    return json.loads(value) if isinstance(value, str) else value


def _release(row: dict) -> ReleaseRecord:
    mirror = DeploymentRelease(
        **(row | {"manifest": ReleaseManifest.model_validate(_json(row["manifest"]))})
    )
    return ReleaseRecord.model_validate({k: v for k, v in asdict(mirror).items() if k != "seq"})


def _observation(row: dict) -> ObservationRecord:
    target = (
        None
        if row["release_id"] is None
        else EvidenceTarget(
            repository=row["repository"],
            commit_sha=row["commit_sha"],
            service=row["service"],
            environment=row["environment"],
        )
    )
    return ObservationRecord(
        id=row["id"],
        project_id=row["project_id"],
        receipt=ObservationInput(
            release_id=row["release_id"],
            target=target,
            source_id=row["source_id"],
            source_event_id=row["source_event_id"],
            observed_at=row["observed_at"],
            payload=_json(row["payload"]),
        ),
        producer=ProducerIdentity(
            producer_id=row["producer_id"], trust=row["trust"], actor_user_id=row["actor_user_id"]
        ),
        idempotency_key=row["idempotency_key"],
        content_hash=row["content_hash"],
        ingested_at=row["ingested_at"],
        expires_at=row["expires_at"],
    )


def _config(row: dict) -> ConfigRecord:
    return ConfigRecord(
        id=row["id"],
        project_id=row["project_id"],
        created_by=row["created_by"],
        ingested_at=row["ingested_at"],
        config=DeploymentPlaneConfig.model_validate(_json(row["config"])),
    )


def _page_bounds(limit: int, before: int | None) -> None:
    if not 1 <= limit <= 100 or (before is not None and before < 1):
        raise ValueError("Invalid pagination bounds")


def _time(value: datetime | None) -> datetime:
    value = value or datetime.now(UTC)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Temporal boundary needs a timezone")
    return value.astimezone(UTC)


class DeploymentPlaneRepository(BaseRepository):
    async def authorize(self, project_id: str, actor_user_id: str, *, write: bool = False) -> None:
        rows = await self._execute(
            "SELECT m.role::text AS project_role, u.role AS user_role "
            "FROM project_members m JOIN users u ON u.id = m.user_id "
            "WHERE m.project_id = %s AND m.user_id = %s AND u.is_active = TRUE",
            (project_id, actor_user_id),
        )
        if not rows or (
            write and rows[0]["project_role"] != "owner" and rows[0]["user_role"] != "admin"
        ):
            raise PlaneAccessDeniedError

    async def create_release(
        self,
        project_id: str,
        actor_user_id: str,
        release: ReleaseInput,
    ) -> ReleaseRecord:
        await self.authorize(project_id, actor_user_id, write=True)
        async with self._transaction() as (_, cur):
            await cur.execute(
                "INSERT INTO deployment_plane_releases "
                "(id, project_id, name, manifest_hash, manifest, created_by) "
                "VALUES (%s,%s,%s,%s,%s::jsonb,%s) "
                "ON CONFLICT (project_id, manifest_hash) DO NOTHING RETURNING *",
                (
                    uuid4(),
                    project_id,
                    release.name,
                    release.manifest.digest(),
                    release.manifest.canonical_json(),
                    actor_user_id,
                ),
            )
            row = await cur.fetchone()
            if row is None:
                await cur.execute(
                    "SELECT * FROM deployment_plane_releases "
                    "WHERE project_id = %s AND manifest_hash = %s",
                    (project_id, release.manifest.digest()),
                )
                row = await cur.fetchone()
            else:
                for target in release.manifest.services:
                    await cur.execute(
                        "INSERT INTO deployment_plane_targets "
                        "(project_id, release_id, repository, commit_sha, environment, service) "
                        "VALUES (%s,%s,%s,%s,%s,%s)",
                        (
                            project_id,
                            row["id"],
                            target.repository,
                            target.commit_sha,
                            target.environment,
                            target.service,
                        ),
                    )
        return _release(row)

    async def get_release(
        self,
        project_id: str,
        actor_user_id: str,
        release_id: UUID,
        *,
        known_at: datetime | None = None,
    ) -> ReleaseRecord:
        await self.authorize(project_id, actor_user_id)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_releases "
            "WHERE project_id = %s AND id = %s AND created_at <= %s",
            (project_id, release_id, _time(known_at)),
        )
        if not rows:
            raise PlaneNotFoundError
        return _release(rows[0])

    async def list_releases(
        self,
        project_id: str,
        actor_user_id: str,
        *,
        limit: int = 50,
        before: int | None = None,
        known_at: datetime | None = None,
    ) -> ReleasePage:
        await self.authorize(project_id, actor_user_id)
        _page_bounds(limit, before)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_releases WHERE project_id = %s "
            "AND (%s::bigint IS NULL OR seq < %s) AND created_at <= %s "
            "ORDER BY seq DESC LIMIT %s",
            (project_id, before, before, _time(known_at), limit + 1),
        )
        return ReleasePage(
            items=tuple(_release(r) for r in rows[:limit]),
            next_before=rows[limit - 1]["seq"] if len(rows) > limit else None,
        )

    async def append_config(
        self,
        project_id: str,
        actor_user_id: str,
        config: DeploymentPlaneConfig,
    ) -> ConfigRecord:
        await self.authorize(project_id, actor_user_id, write=True)
        if len(config.model_dump_json().encode()) > 65536:
            raise ValueError("Config exceeds 64 KiB")
        rows = await self._execute(
            "INSERT INTO deployment_plane_configs (id,project_id,config,created_by) "
            "VALUES (%s,%s,%s::jsonb,%s) RETURNING *",
            (uuid4(), project_id, config.model_dump_json(), actor_user_id),
        )
        return _config(rows[0])

    async def get_config(
        self,
        project_id: str,
        actor_user_id: str,
        *,
        known_at: datetime | None = None,
    ) -> ConfigRecord:
        await self.authorize(project_id, actor_user_id)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_configs WHERE project_id = %s "
            "AND ingested_at <= %s ORDER BY seq DESC LIMIT 1",
            (project_id, _time(known_at)),
        )
        return (
            _config(rows[0])
            if rows
            else ConfigRecord(project_id=project_id, config=DeploymentPlaneConfig())
        )

    async def append_observation(
        self,
        project_id: str,
        actor_user_id: str,
        receipt: ObservationInput,
        *,
        producer: ProducerIdentity,
    ) -> ObservationRecord:
        await self.authorize(project_id, actor_user_id, write=True)
        if producer.actor_user_id != actor_user_id:
            raise PlaneAccessDeniedError
        config = (await self.get_config(project_id, actor_user_id)).config
        target = receipt.target
        if receipt.release_id:
            release = await self.get_release(project_id, actor_user_id, receipt.release_id)
            if target not in release.manifest.services:
                raise ValueError("Observation target is not in the exact release manifest")
        if isinstance(receipt.payload, ShadowPayload):
            evidence_ids = {eid for rule in receipt.payload.rules for eid in rule.evidence_ids}
            if evidence_ids:
                if not target:
                    raise ValueError("Derived evidence must bind to an exact release target")
                matched = await self._execute(
                    "SELECT id FROM deployment_plane_observations WHERE project_id = %s "
                    "AND release_id = %s AND repository = %s AND commit_sha = %s "
                    "AND environment = %s AND service = %s AND id = ANY(%s::uuid[]) "
                    "AND observed_at <= %s AND expires_at > clock_timestamp()",
                    (
                        project_id,
                        receipt.release_id,
                        target.repository,
                        target.commit_sha,
                        target.environment,
                        target.service,
                        list(evidence_ids),
                        receipt.observed_at,
                    ),
                )
                if {r["id"] for r in matched} != evidence_ids:
                    raise ValueError("Rule evidence does not match the exact release target")
        value = receipt.model_dump(mode="json")
        value["observed_at"] = receipt.observed_at.astimezone(UTC).isoformat()
        content = canonical_json({"receipt": value, "producer": producer.model_dump(mode="json")})
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        identity = {
            k: value[k]
            for k in ("release_id", "target", "source_id", "source_event_id", "observed_at")
        }
        identity.update(
            project_id=project_id, producer_id=producer.producer_id, kind=receipt.payload.kind
        )
        key = hashlib.sha256(canonical_json(identity).encode()).hexdigest()
        rows = await self._execute(
            "INSERT INTO deployment_plane_observations "
            "(id,project_id,release_id,repository,commit_sha,environment,service,kind,"
            "source_id,source_event_id,producer_id,trust,actor_user_id,observed_at,expires_at,"
            "payload,idempotency_key,content_hash) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,"
            "clock_timestamp() + (%s * interval '1 day'),%s::jsonb,%s,%s) "
            "ON CONFLICT (project_id,idempotency_key) DO NOTHING RETURNING *",
            (
                uuid4(),
                project_id,
                receipt.release_id,
                target.repository if target else None,
                target.commit_sha if target else None,
                target.environment if target else None,
                target.service if target else None,
                receipt.payload.kind,
                receipt.source_id,
                receipt.source_event_id,
                producer.producer_id,
                producer.trust,
                actor_user_id,
                receipt.observed_at,
                config.observation_retention_days,
                receipt.payload.model_dump_json(),
                key,
                content_hash,
            ),
        )
        if not rows:
            rows = await self._execute(
                "SELECT * FROM deployment_plane_observations "
                "WHERE project_id = %s AND idempotency_key = %s",
                (project_id, key),
            )
        if not rows or rows[0]["content_hash"] != content_hash:
            raise ReceiptConflictError
        return _observation(rows[0])

    async def list_observations(
        self,
        project_id: str,
        actor_user_id: str,
        *,
        release_id: UUID | None = None,
        limit: int = 50,
        before: int | None = None,
        as_of: datetime | None = None,
        known_at: datetime | None = None,
    ) -> ObservationPage:
        await self.authorize(project_id, actor_user_id)
        _page_bounds(limit, before)
        if release_id:
            await self.get_release(project_id, actor_user_id, release_id, known_at=known_at)
        rows = await self._execute(
            "SELECT * FROM deployment_plane_observations WHERE project_id = %s "
            "AND (%s::uuid IS NULL OR release_id = %s) "
            "AND (%s::bigint IS NULL OR seq < %s) AND observed_at <= %s "
            "AND ingested_at <= %s AND expires_at > clock_timestamp() "
            "ORDER BY seq DESC LIMIT %s",
            (
                project_id,
                release_id,
                release_id,
                before,
                before,
                _time(as_of),
                _time(known_at),
                limit + 1,
            ),
        )
        return ObservationPage(
            items=tuple(_observation(r) for r in rows[:limit]),
            next_before=rows[limit - 1]["seq"] if len(rows) > limit else None,
        )

    async def prune_expired(
        self,
        project_id: str,
        actor_user_id: str,
        *,
        limit: int = 100,
    ) -> int:
        await self.authorize(project_id, actor_user_id, write=True)
        _page_bounds(limit, None)
        rows = await self._execute(
            "DELETE FROM deployment_plane_observations WHERE project_id = %s AND id IN "
            "(SELECT id FROM deployment_plane_observations WHERE project_id = %s "
            "AND expires_at <= clock_timestamp() ORDER BY expires_at LIMIT %s) RETURNING id",
            (project_id, project_id, limit),
        )
        return len(rows)
