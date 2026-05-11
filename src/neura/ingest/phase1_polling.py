"""Runtime wiring for Phase 1 polling ingests."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import Any

from neura.config import Settings
from neura.figma.polling import FIGMA_POLL_INTERVAL_SECONDS, FigmaPollingScope
from neura.ingest.models import IngestEventRecord
from neura.railway.polling import DEFAULT_RAILWAY_POLL_INTERVAL, RailwayPollingPartition

logger = logging.getLogger(__name__)


def start_phase1_polling_tasks(ctx: Any, settings: Settings) -> list[asyncio.Task[None]]:
    """Start configured Phase 1 pollers and return tasks for shutdown cancellation."""
    if not settings.PHASE1_POLLING_ENABLED:
        logger.info("phase1_polling.disabled reason=%s", "PHASE1_POLLING_ENABLED=false")
        return []

    repository = _get_ingest_repository(ctx)
    if repository is None:
        logger.info("phase1_polling.disabled reason=%s", "no ingest repository")
        return []
    repository = _materializing_repository(ctx, repository)

    tasks: list[asyncio.Task[None]] = []
    figma_scopes = figma_scopes_from_settings(settings)
    if settings.FIGMA_ACCESS_TOKEN and figma_scopes:
        tasks.append(
            asyncio.create_task(
                _figma_poll_loop(settings, repository, figma_scopes),
                name="phase1-figma-poller",
            )
        )
    else:
        logger.info("phase1_polling.figma_disabled reason=%s", "missing token or scopes")

    railway_partitions = railway_partitions_from_settings(settings)
    if settings.RAILWAY_API_TOKEN and railway_partitions:
        tasks.append(
            asyncio.create_task(
                _railway_poll_loop(settings, repository, railway_partitions),
                name="phase1-railway-poller",
            )
        )
    else:
        logger.info("phase1_polling.railway_disabled reason=%s", "missing token or partitions")

    return tasks


def figma_scopes_from_settings(settings: Settings) -> tuple[FigmaPollingScope, ...]:
    team_id = settings.FIGMA_TEAM_ID.strip()
    if not team_id:
        return ()
    project_ids = _csv(settings.FIGMA_PROJECT_IDS)
    file_keys = _csv(settings.FIGMA_FILE_KEYS)
    if not project_ids and not file_keys:
        return ()
    return (FigmaPollingScope(team_id=team_id, project_ids=project_ids, file_keys=file_keys),)


def railway_partitions_from_settings(settings: Settings) -> tuple[RailwayPollingPartition, ...]:
    project_id = settings.RAILWAY_PROJECT_ID.strip()
    environment_id = settings.RAILWAY_ENVIRONMENT_ID.strip()
    if not project_id or not environment_id:
        return ()
    service_ids = _csv(settings.RAILWAY_SERVICE_IDS)
    if not service_ids:
        return (RailwayPollingPartition(project_id=project_id, environment_id=environment_id),)
    return tuple(
        RailwayPollingPartition(
            project_id=project_id,
            environment_id=environment_id,
            service_id=service_id,
        )
        for service_id in service_ids
    )


async def stop_phase1_polling_tasks(tasks: Iterable[asyncio.Task[None]]) -> None:
    task_list = list(tasks)
    for task in task_list:
        task.cancel()
    await asyncio.gather(*task_list, return_exceptions=True)


async def _figma_poll_loop(
    settings: Settings,
    repository: Any,
    scopes: tuple[FigmaPollingScope, ...],
) -> None:
    from neura.figma.polling import FigmaPollingRunner, FigmaRestPollingClient

    client = FigmaRestPollingClient(access_token=settings.FIGMA_ACCESS_TOKEN)
    runner = FigmaPollingRunner(client, repository)
    try:
        while True:
            try:
                summary = await runner.run(scopes, dry_run=False)
                logger.info("phase1_polling.figma_completed summary=%s", summary.to_dict())
            except Exception:
                logger.warning("phase1_polling.figma_failed", exc_info=True)
            await asyncio.sleep(FIGMA_POLL_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise
    finally:
        await client.aclose()


async def _railway_poll_loop(
    settings: Settings,
    repository: Any,
    partitions: tuple[RailwayPollingPartition, ...],
) -> None:
    from neura.railway.client import RailwayGraphQLDeployClient
    from neura.railway.polling import RailwayDeployPoller

    client = RailwayGraphQLDeployClient(api_token=settings.RAILWAY_API_TOKEN)
    poller = RailwayDeployPoller(client, repository)
    try:
        while True:
            try:
                summary = await poller.run_once(partitions, dry_run=False)
                logger.info("phase1_polling.railway_completed summary=%s", summary.to_dict())
            except Exception:
                logger.warning("phase1_polling.railway_failed", exc_info=True)
            await asyncio.sleep(DEFAULT_RAILWAY_POLL_INTERVAL.total_seconds())
    except asyncio.CancelledError:
        raise
    finally:
        await client.aclose()


def _get_ingest_repository(ctx: Any) -> Any | None:
    repository = getattr(ctx, "ingest_event_repo", None)
    if repository is not None:
        return repository
    db_pool = getattr(ctx, "db_pool", None)
    if db_pool is None:
        return None
    from neura.ingest.repository import IngestEventRepository

    return IngestEventRepository(db_pool)


def _materializing_repository(ctx: Any, repository: Any) -> Any:
    db_pool = getattr(ctx, "db_pool", None) or getattr(repository, "_db", None)
    if db_pool is None:
        return repository

    from neura.ingest.materializer import SourceEventMaterializer

    return _MaterializingIngestRepository(repository, SourceEventMaterializer(db_pool))


class _MaterializingIngestRepository:
    def __init__(self, repository: Any, materializer: Any) -> None:
        self._repository = repository
        self._materializer = materializer

    async def enqueue_event(self, event: Any) -> Any:
        stored_event = await self._repository.enqueue_event(event)
        if not isinstance(stored_event, IngestEventRecord):
            return stored_event
        try:
            await self._materializer.materialize(stored_event)
        except Exception:
            logger.warning(
                "phase1_polling.materialization_failed",
                extra={"source": stored_event.source, "event_type": stored_event.event_type},
                exc_info=True,
            )
        return stored_event


def _csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())
