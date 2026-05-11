"""Bounded polling and backfill seam for Figma ingest."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.models import IngestEventDraft
from neura.server.adapters.figma import build_figma_ingest_event

FIGMA_API_BASE_URL = "https://api.figma.com/v1"
FIGMA_POLL_INTERVAL_SECONDS = 10 * 60


@dataclass(frozen=True)
class FigmaPollingScope:
    """Configured Figma access boundary for polling/backfill."""

    team_id: str
    project_ids: tuple[str, ...] = ()
    file_keys: tuple[str, ...] = ()
    include_comments: bool = True
    include_versions: bool = True

    @property
    def label(self) -> str:
        if self.file_keys:
            return f"team:{self.team_id}:files:{len(self.file_keys)}"
        return f"team:{self.team_id}:projects:{len(self.project_ids)}"

    def validate(self) -> None:
        if not self.team_id:
            raise ValueError("Figma polling requires team_id")
        if not self.project_ids and not self.file_keys:
            raise ValueError("Figma polling requires at least one project_id or file_key")


@dataclass(frozen=True)
class FigmaPollingSummary:
    """Summary returned by one bounded Figma poll/backfill run."""

    source: str = "figma"
    dry_run: bool = True
    interval_seconds: int = FIGMA_POLL_INTERVAL_SECONDS
    scopes: int = 0
    fetched_events: int = 0
    enqueued_events: int = 0
    event_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "dry_run": self.dry_run,
            "interval_seconds": self.interval_seconds,
            "scopes": self.scopes,
            "fetched_events": self.fetched_events,
            "enqueued_events": self.enqueued_events,
            "event_ids": self.event_ids,
        }


class FigmaPollingClient(Protocol):
    """Client contract consumed by :class:`FigmaPollingRunner`."""

    async def list_project_files(
        self,
        project_id: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def fetch_file(
        self,
        file_key: str,
    ) -> dict[str, Any]:
        pass

    async def fetch_comments(
        self,
        file_key: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def fetch_versions(
        self,
        file_key: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        pass

    async def aclose(self) -> None:
        pass


class FigmaRestPollingClient:
    """Small Figma REST client for the polling seam."""

    def __init__(
        self,
        *,
        access_token: str,
        base_url: str = FIGMA_API_BASE_URL,
        timeout: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=timeout,
            headers={"X-Figma-Token": access_token},
        )

    async def list_project_files(
        self,
        project_id: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        response = await self._client.get(f"{self._base_url}/projects/{project_id}/files")
        response.raise_for_status()
        files = response.json().get("files", [])
        if not isinstance(files, list):
            return []
        return [item for item in files if isinstance(item, dict)][: max(limit, 0)]

    async def fetch_file(self, file_key: str) -> dict[str, Any]:
        response = await self._client.get(f"{self._base_url}/files/{file_key}")
        response.raise_for_status()
        payload = response.json()
        return payload if isinstance(payload, dict) else {}

    async def fetch_comments(
        self,
        file_key: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        response = await self._client.get(f"{self._base_url}/files/{file_key}/comments")
        response.raise_for_status()
        comments = response.json().get("comments", [])
        if not isinstance(comments, list):
            return []
        return [item for item in comments if isinstance(item, dict)][: max(limit, 0)]

    async def fetch_versions(
        self,
        file_key: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        response = await self._client.get(f"{self._base_url}/files/{file_key}/versions")
        response.raise_for_status()
        versions = response.json().get("versions", [])
        if not isinstance(versions, list):
            return []
        return [item for item in versions if isinstance(item, dict)][: max(limit, 0)]

    async def aclose(self) -> None:
        await self._client.aclose()


class FigmaPollingRunner:
    """Fetch configured Figma resources and optionally enqueue ingest events."""

    def __init__(
        self,
        client: FigmaPollingClient,
        repository: Any | None = None,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        self._client = client
        self._repository = repository
        self._tenant_id = tenant_id

    async def run(
        self,
        scopes: Sequence[FigmaPollingScope],
        *,
        dry_run: bool = True,
        max_files_per_project: int = 100,
        max_comments_per_file: int = 100,
        max_versions_per_file: int = 25,
    ) -> FigmaPollingSummary:
        if not dry_run and self._repository is None:
            raise ValueError("repository is required when dry_run is false")

        drafts: list[IngestEventDraft] = []
        for scope in scopes:
            scope.validate()
            drafts.extend(
                await self._build_scope_drafts(
                    scope,
                    max_files_per_project=max_files_per_project,
                    max_comments_per_file=max_comments_per_file,
                    max_versions_per_file=max_versions_per_file,
                )
            )

        enqueued = 0
        if not dry_run and self._repository is not None:
            for draft in drafts:
                await self._repository.enqueue_event(draft)
                enqueued += 1

        return FigmaPollingSummary(
            dry_run=dry_run,
            scopes=len(scopes),
            fetched_events=len(drafts),
            enqueued_events=enqueued,
            event_ids=[draft.source_event_id for draft in drafts],
        )

    async def _build_scope_drafts(
        self,
        scope: FigmaPollingScope,
        *,
        max_files_per_project: int,
        max_comments_per_file: int,
        max_versions_per_file: int,
    ) -> list[IngestEventDraft]:
        drafts: list[IngestEventDraft] = []
        project_files = await self._discover_project_files(
            scope,
            max_files_per_project=max_files_per_project,
        )
        file_contexts = _merge_file_contexts(project_files, scope.file_keys)

        for file_key, project_id in file_contexts:
            file_event = await self._client.fetch_file(file_key)
            file_event = {**file_event, "key": file_key}
            drafts.append(
                build_figma_ingest_event(
                    file_event,
                    kind="update",
                    team_id=scope.team_id,
                    project_id=project_id,
                    file_key=file_key,
                    tenant_id=self._tenant_id,
                )
            )

            if scope.include_comments:
                comments = await self._client.fetch_comments(file_key, limit=max_comments_per_file)
                drafts.extend(
                    build_figma_ingest_event(
                        comment,
                        kind="comment",
                        team_id=scope.team_id,
                        project_id=project_id,
                        file_key=file_key,
                        tenant_id=self._tenant_id,
                    )
                    for comment in comments
                )

            if scope.include_versions:
                versions = await self._client.fetch_versions(file_key, limit=max_versions_per_file)
                drafts.extend(
                    build_figma_ingest_event(
                        version,
                        kind="version",
                        team_id=scope.team_id,
                        project_id=project_id,
                        file_key=file_key,
                        tenant_id=self._tenant_id,
                    )
                    for version in versions
                )

        return drafts

    async def _discover_project_files(
        self,
        scope: FigmaPollingScope,
        *,
        max_files_per_project: int,
    ) -> list[tuple[str, str]]:
        discovered: list[tuple[str, str]] = []
        for project_id in scope.project_ids:
            files = await self._client.list_project_files(project_id, limit=max_files_per_project)
            discovered.extend(
                (str(file["key"]), project_id)
                for file in files
                if file.get("key") not in (None, "")
            )
        return discovered


def _merge_file_contexts(
    discovered: Sequence[tuple[str, str]],
    explicit_file_keys: Sequence[str],
) -> list[tuple[str, str]]:
    contexts: list[tuple[str, str]] = []
    seen: set[str] = set()
    for file_key, project_id in discovered:
        if file_key in seen:
            continue
        seen.add(file_key)
        contexts.append((file_key, project_id))

    for file_key in explicit_file_keys:
        if not file_key or file_key in seen:
            continue
        seen.add(file_key)
        contexts.append((file_key, ""))

    return contexts
