"""Shotgun engine — launches and executes one batch of variant generations.

A "shotgun" turns one user request into N image variants, persists them
to ``prototype_runs`` and ``prototypes``, and reports status back to the
UI through the run row. The engine is intentionally minimal: no celery,
no redis queue, no external coordination. The HTTP handler that
launched the run schedules ``_execute`` via FastAPI ``BackgroundTasks``;
``_execute`` walks the lifecycle and writes status transitions inline.

State machine on ``prototype_runs.status``::

    pending  ←─── launch (inserts row)
       │
       ▼
    running  ←─── _execute marks status='running', started_at=now()
       │
       ├──── error from OpenAI / storage ──▶ failed (error=str(exc))
       │
       └──── all variants persisted        ──▶ completed

The engine is the single source of truth for the literal model name.
``DEFAULT_SHOTGUN_MODEL`` ships at exactly one place; the writer
persists it verbatim into ``prototype_runs.model`` and ``prototypes``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

import asyncpg

from neura.design_system.shotgun.openai_client import (
    OpenAIImageClient,
    ShotgunGenerationError,
)
from neura.design_system.shotgun.prompt import build_prompt_context, render_prompt
from neura.design_system.shotgun.storage import ImageStorage

if TYPE_CHECKING:
    from neura.config import Settings
    from neura.design_system.models import BlockKind

logger = logging.getLogger(__name__)


DEFAULT_SHOTGUN_MODEL = "gpt-image-2-2026-04-21"
"""The literal model name the engine sends to the Images API.

Pinned at one location: every persisted ``prototype_runs.model`` value
records this exact string so a future replay (or audit) can key on it.
Tests assert the persisted value matches this constant rather than
copy-pasting the literal."""


# ---------------------------------------------------------------------------
# SQL the engine drives directly.
#
# Rather than wire half-finished writer/repo classes for every column on
# prototype_runs / prototypes, the engine talks to Postgres with a handful
# of bespoke statements. The repositories module (separate writers /
# readers below) is the public surface for the rest of the codebase;
# the engine owns its own state-machine SQL because that SQL is
# implementation-private.
# ---------------------------------------------------------------------------


_INSERT_PROTOTYPE_RUN = """
INSERT INTO prototype_runs (
    target_kind, target_id, model, count, focus_prompt,
    prompt_context, status, parent_run_id, created_by
) VALUES (
    $1::block_kind, $2, $3, $4, $5,
    $6::jsonb, 'pending', $7, $8
)
RETURNING id, target_kind, target_id, model, count, focus_prompt,
          prompt_context, status, parent_run_id, error, created_by,
          created_at, started_at, completed_at
"""


_MARK_RUNNING = """
UPDATE prototype_runs
   SET status = 'running', started_at = now()
 WHERE id = $1
"""


_MARK_COMPLETED = """
UPDATE prototype_runs
   SET status = 'completed', completed_at = now()
 WHERE id = $1
"""


_MARK_FAILED = """
UPDATE prototype_runs
   SET status = 'failed', error = $2, completed_at = now()
 WHERE id = $1
"""


_INSERT_PROTOTYPE_VARIANT = """
INSERT INTO prototypes (
    target_kind, target_id, source, image_url, thumbnail_url, prompt,
    model, run_id, variant_index, created_by
) VALUES (
    $1::block_kind, $2, 'llm_generated'::prototype_source, $3, $4, $5,
    'other'::prototype_model, $6, $7, $8
)
RETURNING id, target_kind, target_id, source, image_url, thumbnail_url,
          prompt, model, run_id, variant_index, created_by, created_at
"""
# NOTE: ``prototypes.model`` is the legacy ``prototype_model`` enum which
# does NOT include OpenAI's image model names. We persist ``'other'``
# on the row and rely on ``prototype_runs.model`` (free-text) as the
# canonical record of which model produced the variant.


class ShotgunEngine:
    """Coordinates one shotgun run end-to-end.

    Construct once at app boot with the live storage backend, OpenAI
    client, asyncpg pool, and settings. Reuse across requests — the
    engine holds no per-run state.
    """

    def __init__(
        self,
        *,
        storage: ImageStorage,
        client: OpenAIImageClient,
        pool: asyncpg.Pool,
        settings: Settings,
    ) -> None:
        self._storage = storage
        self._client = client
        self._pool = pool
        self._settings = settings
        self._sem = asyncio.Semaphore(settings.shotgun_max_concurrent_variants)

    async def launch(
        self,
        *,
        target_kind: BlockKind,
        slug: str,
        count: int,
        focus_prompt: str | None,
        parent_run_id: UUID | None,
        created_by: str,
        image_size: str | None = None,
    ) -> dict[str, Any]:
        """Resolve the target, snapshot context, persist a pending run row.

        Does NOT generate images. The caller is expected to schedule
        :meth:`_execute` (via ``BackgroundTasks.add_task``) using the
        returned run id.
        """
        if count < 1 or count > 12:
            raise ValueError(f"count must be in 1..12, got {count}")
        target_id = await self._resolve_target_id(target_kind=target_kind, slug=slug)
        if target_id is None:
            raise LookupError(f"No {target_kind} found for slug={slug!r}.")

        context = await build_prompt_context(
            target_kind=target_kind, target_id=target_id, pool=self._pool
        )
        size = image_size or self._settings.shotgun_default_image_size
        # Stash the size on the context snapshot so a replay reproduces it.
        if isinstance(context, dict):
            context = {**context, "image_size": size}

        # Pool connections are shared across the design-system repo
        # codepaths, which register a ``jsonb`` codec that already
        # round-trips Python dicts ↔ JSON via ``json.dumps`` /
        # ``json.loads``. Passing a pre-serialised ``json.dumps(...)``
        # string here would double-encode (codec wraps an already-
        # stringified payload again), producing a JSONB scalar string
        # instead of the expected object — which then fails to validate
        # against ``PrototypeRun.prompt_context: dict``. Register the
        # same codec on every connection we acquire and hand asyncpg
        # the Python dict directly.
        async with self._pool.acquire() as conn:
            await _ensure_jsonb_codec(conn)
            row = await conn.fetchrow(
                _INSERT_PROTOTYPE_RUN,
                target_kind,
                target_id,
                DEFAULT_SHOTGUN_MODEL,
                count,
                focus_prompt,
                context,
                parent_run_id,
                created_by,
            )
        return dict(row)

    async def execute(self, run_id: UUID) -> None:
        """Public alias for :meth:`_execute` so ``BackgroundTasks`` can call it.

        Kept separate from ``launch`` so the HTTP handler can return the
        pending run row to the client immediately while the variants are
        still being generated in the background.
        """
        await self._execute(run_id)

    async def _execute(self, run_id: UUID) -> None:  # noqa: PLR0912 — state-machine flow
        """Run the full lifecycle for a single ``prototype_runs`` row.

        Catches any exception so a failure marks the run ``failed``
        rather than escaping to the FastAPI background task driver
        (which would silently swallow the traceback).
        """
        try:
            run = await self._fetch_run(run_id)
            if run is None:
                logger.warning("shotgun.execute.run_missing", extra={"run_id": str(run_id)})
                return

            async with self._pool.acquire() as conn:
                await conn.execute(_MARK_RUNNING, run_id)

            context = run.get("prompt_context") or {}
            if isinstance(context, str):
                # Defensive: very old runs may have a stringified payload.
                try:
                    context = json.loads(context)
                except json.JSONDecodeError:
                    context = {}
            size = (context.get("image_size") if isinstance(context, dict) else None) or (
                self._settings.shotgun_default_image_size
            )
            focus_prompt = run.get("focus_prompt")
            count = int(run.get("count", 1))

            await self._generate_variants(
                run_id=run_id,
                target_kind=str(run["target_kind"]),
                target_id=run["target_id"],
                count=count,
                context=context,
                focus_prompt=focus_prompt,
                size=size,
                created_by=run.get("created_by"),
            )

            async with self._pool.acquire() as conn:
                await conn.execute(_MARK_COMPLETED, run_id)
        except Exception as exc:  # noqa: BLE001 — surfaced to the run row
            logger.exception("shotgun.execute.failed", extra={"run_id": str(run_id)})
            try:
                async with self._pool.acquire() as conn:
                    await conn.execute(_MARK_FAILED, run_id, str(exc)[:2000])
            except Exception:  # noqa: BLE001 — final fallback
                logger.exception(
                    "shotgun.execute.mark_failed_failed",
                    extra={"run_id": str(run_id)},
                )

    async def _generate_variants(
        self,
        *,
        run_id: UUID,
        target_kind: str,
        target_id: UUID,
        count: int,
        context: dict[str, Any],
        focus_prompt: str | None,
        size: str,
        created_by: str | None,
    ) -> None:
        """Render N prompts, request N images in parallel, persist each."""
        prompts = [
            render_prompt(context=context, focus_prompt=focus_prompt, variant_seed=i)
            for i in range(count)
        ]

        async def _do_variant(idx: int, prompt: str) -> None:
            async with self._sem:
                images = await self._client.generate_image(
                    prompt=prompt, model=DEFAULT_SHOTGUN_MODEL, size=size, n=1
                )
                if not images:
                    raise ShotgunGenerationError(f"Variant {idx} returned no image bytes.")
                image_url, thumbnail_url = await self._storage.put(
                    run_id=run_id,
                    variant_index=idx,
                    content=images[0],
                    content_type="image/png",
                )
                async with self._pool.acquire() as conn:
                    await conn.execute(
                        _INSERT_PROTOTYPE_VARIANT,
                        target_kind,
                        target_id,
                        image_url,
                        thumbnail_url,
                        prompt,
                        run_id,
                        idx,
                        created_by,
                    )

        # asyncio.gather propagates the first exception, which is the
        # right semantics: a failed run is failed, period. Variant rows
        # already inserted before the failure stay — the UI surfaces
        # them as partial output and the user can re-launch.
        await asyncio.gather(*(_do_variant(i, prompt) for i, prompt in enumerate(prompts)))

    async def _resolve_target_id(self, *, target_kind: str, slug: str) -> UUID | None:
        """Look up the block id for ``(target_kind, slug)``; ``None`` on miss."""
        table = _TARGET_KIND_TO_TABLE.get(target_kind)
        if table is None:
            return None
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT id FROM {table} WHERE slug = $1",  # noqa: S608 — closed allow-list
                slug,
            )
        return row["id"] if row else None

    async def _fetch_run(self, run_id: UUID) -> dict[str, Any] | None:
        """Read one ``prototype_runs`` row as a dict."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT id, target_kind::text AS target_kind, target_id, model, "
                "count, focus_prompt, prompt_context, status, parent_run_id, "
                "error, created_by, created_at, started_at, completed_at "
                "FROM prototype_runs WHERE id = $1",
                run_id,
            )
        if row is None:
            return None
        data = dict(row)
        # asyncpg gives us jsonb already-decoded only when the codec is
        # registered on the connection. We don't rely on that — the
        # caller's _execute branch falls back on a JSON string too.
        return data


async def _ensure_jsonb_codec(conn: asyncpg.Connection) -> None:
    """Register the ``json.dumps`` / ``json.loads`` codec for ``jsonb``.

    Idempotent — asyncpg's ``set_type_codec`` happily accepts the same
    registration twice. Matches the codec
    :func:`neura.design_system.repositories._register_json_codec`
    installs on the read path so both sides round-trip the same way.
    """
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


_TARGET_KIND_TO_TABLE: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
}
"""Block kinds the shotgun is willing to render. Tokens / sequences are
metadata-only and don't have a visual rendition the model could draw."""
