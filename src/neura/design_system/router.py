"""FastAPI router exposing the design-system contract.

Mounted at ``/api/design-system``. Read-only; the live DB role is
``design_system_reader``. When ``DESIGN_SYSTEM_DATABASE_URL`` is unset
every data endpoint returns 503 with a clear message and ``/health``
returns ``{"ok": false, ...}`` with HTTP 200 so the UI can render a
"not configured" state instead of a generic 5xx page.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

import asyncpg
import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from neura.config import get_settings
from neura.design_system.config import get_design_system_settings
from neura.design_system.inputs import (
    BlockCodeWriteInput,
    PrototypeFeedbackInput,
    ShotgunLaunchInput,
)
from neura.design_system.models import (
    ActionSequence,
    BlockCode,
    Component,
    ComponentFull,
    DesignSystemConfig,
    Flow,
    FlowFull,
    HealthReport,
    Page,
    PageFull,
    Prototype,
    PrototypeFeedback,
    PrototypeRun,
    PrototypeRunWithVariants,
    Screen,
    ScreenFull,
    Section,
    SectionFull,
    SequenceStep,
    Token,
)
from neura.design_system.pool import (
    DesignSystemNotConfiguredError,
    get_pool,
    pool_status,
)
from neura.design_system.repositories import (
    BlockCodeRepo,
    ComponentsRepo,
    FlowsRepo,
    HealthRepo,
    PagesRepo,
    PrototypeFeedbackRepo,
    PrototypeRunsRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
)
from neura.design_system.shotgun import (
    LocalFilesystemImageStorage,
    OpenAIImageClient,
    ShotgunEngine,
)
from neura.design_system.writers import (
    BlockCodeWriter,
    PrototypeFeedbackWriter,
    WriterError,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

logger = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/design-system",
    tags=["design-system"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _pool_or_503() -> asyncpg.Pool:
    """Return the pool or raise 503 if the module isn't configured."""
    try:
        return await get_pool()
    except DesignSystemNotConfiguredError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "design_system_not_configured",
                "message": str(exc),
            },
        ) from exc


def _404(kind: str, slug: str) -> HTTPException:
    return HTTPException(status_code=404, detail=f"{kind} not found: {slug}")


# ---------------------------------------------------------------------------
# Health + config (never 5xx — the UI uses these to decide what to render)
# ---------------------------------------------------------------------------


@router.get("/health", response_model=HealthReport)
async def health() -> HealthReport:
    """Liveness probe.

    Returns ``ok: false`` (still HTTP 200) when the DB is unreachable or the
    module is unconfigured, so the frontend can show a friendly setup notice
    rather than an error page.
    """
    settings = get_design_system_settings()
    if not settings.database_url:
        return HealthReport(
            ok=False,
            pool_status=pool_status(),
            error=(
                "DESIGN_SYSTEM_DATABASE_URL is not configured on the backend. "
                "Set it to the asyncpg DSN of the design-system Postgres."
            ),
        )
    try:
        pool = await get_pool()
        counts = await HealthRepo(pool).row_counts()
    except Exception as exc:  # noqa: BLE001 — surfaced to UI
        logger.warning("design_system.health.failed", error=str(exc))
        return HealthReport(
            ok=False,
            pool_status=pool_status(),
            error=f"{type(exc).__name__}: {exc}",
        )
    return HealthReport(ok=True, row_counts=counts, pool_status=pool_status())


@router.get("/config", response_model=DesignSystemConfig)
async def config() -> DesignSystemConfig:
    """Public, non-secret config the frontend can iframe Storybook against."""
    settings = get_design_system_settings()
    return DesignSystemConfig(storybook_url=settings.storybook_url)


# ---------------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------------


@router.get("/components", response_model=list[Component])
async def list_components(
    status: str | None = Query(default=None, description="Filter by block_status"),
    category: str | None = Query(default=None, description="Filter by component_category"),
    search: str | None = Query(default=None, description="ILIKE search across name/slug/prose"),
) -> list[Component]:
    pool = await _pool_or_503()
    return await ComponentsRepo(pool).list(status=status, category=category, search=search)


@router.get("/components/{slug}", response_model=Component)
async def get_component(slug: str) -> Component:
    pool = await _pool_or_503()
    row = await ComponentsRepo(pool).get(slug)
    if row is None:
        raise _404("component", slug)
    return row


@router.get("/components/{slug}/full", response_model=ComponentFull)
async def get_component_full(slug: str) -> ComponentFull:
    pool = await _pool_or_503()
    row = await ComponentsRepo(pool).full(slug)
    if row is None:
        raise _404("component_full", slug)
    return row


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


@router.get("/sections", response_model=list[Section])
async def list_sections(
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> list[Section]:
    pool = await _pool_or_503()
    return await SectionsRepo(pool).list(status=status, search=search)


@router.get("/sections/{slug}", response_model=Section)
async def get_section(slug: str) -> Section:
    pool = await _pool_or_503()
    row = await SectionsRepo(pool).get(slug)
    if row is None:
        raise _404("section", slug)
    return row


@router.get("/sections/{slug}/full", response_model=SectionFull)
async def get_section_full(slug: str) -> SectionFull:
    pool = await _pool_or_503()
    row = await SectionsRepo(pool).full(slug)
    if row is None:
        raise _404("section_full", slug)
    return row


# ---------------------------------------------------------------------------
# Screens
# ---------------------------------------------------------------------------


@router.get("/screens", response_model=list[Screen])
async def list_screens(
    status: str | None = Query(default=None),
    surface: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> list[Screen]:
    pool = await _pool_or_503()
    return await ScreensRepo(pool).list(status=status, surface=surface, search=search)


@router.get("/screens/{slug}", response_model=Screen)
async def get_screen(slug: str) -> Screen:
    pool = await _pool_or_503()
    row = await ScreensRepo(pool).get(slug)
    if row is None:
        raise _404("screen", slug)
    return row


@router.get("/screens/{slug}/full", response_model=ScreenFull)
async def get_screen_full(slug: str) -> ScreenFull:
    pool = await _pool_or_503()
    row = await ScreensRepo(pool).full(slug)
    if row is None:
        raise _404("screen_full", slug)
    return row


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


@router.get("/pages", response_model=list[Page])
async def list_pages(
    status: str | None = Query(default=None),
    surface: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> list[Page]:
    pool = await _pool_or_503()
    return await PagesRepo(pool).list(status=status, surface=surface, search=search)


@router.get("/pages/{slug}", response_model=Page)
async def get_page(slug: str) -> Page:
    pool = await _pool_or_503()
    row = await PagesRepo(pool).get(slug)
    if row is None:
        raise _404("page", slug)
    return row


@router.get("/pages/{slug}/full", response_model=PageFull)
async def get_page_full(slug: str) -> PageFull:
    pool = await _pool_or_503()
    row = await PagesRepo(pool).full(slug)
    if row is None:
        raise _404("page_full", slug)
    return row


# ---------------------------------------------------------------------------
# Flows
# ---------------------------------------------------------------------------


@router.get("/flows", response_model=list[Flow])
async def list_flows(
    status: str | None = Query(default=None),
    surface: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> list[Flow]:
    pool = await _pool_or_503()
    return await FlowsRepo(pool).list(status=status, surface=surface, search=search)


@router.get("/flows/{slug}", response_model=Flow)
async def get_flow(slug: str) -> Flow:
    pool = await _pool_or_503()
    row = await FlowsRepo(pool).get(slug)
    if row is None:
        raise _404("flow", slug)
    return row


@router.get("/flows/{slug}/full", response_model=FlowFull)
async def get_flow_full(slug: str) -> FlowFull:
    pool = await _pool_or_503()
    row = await FlowsRepo(pool).full(slug)
    if row is None:
        raise _404("flow_full", slug)
    return row


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------


@router.get("/tokens/families", response_model=list[str])
async def list_token_families() -> list[str]:
    pool = await _pool_or_503()
    return await TokensRepo(pool).list_families()


@router.get("/tokens/families/{family}", response_model=list[Token])
async def list_tokens_by_family(family: str) -> list[Token]:
    pool = await _pool_or_503()
    return await TokensRepo(pool).list_by_family(family)


# ---------------------------------------------------------------------------
# Sequences
# ---------------------------------------------------------------------------


class _SequenceWithSteps(ActionSequence):
    """Sequence row plus its step tree (flat list, ordered)."""

    steps: list[SequenceStep] = []


@router.get("/sequences", response_model=list[ActionSequence])
async def list_sequences(
    status: str | None = Query(default=None),
) -> list[ActionSequence]:
    pool = await _pool_or_503()
    return await SequencesRepo(pool).list(status=status)


@router.get("/sequences/{slug}", response_model=_SequenceWithSteps)
async def get_sequence(slug: str) -> _SequenceWithSteps:
    pool = await _pool_or_503()
    repo = SequencesRepo(pool)
    seq = await repo.get(slug)
    if seq is None:
        raise _404("sequence", slug)
    steps = await repo.steps(seq.id)
    data: dict[str, Any] = seq.model_dump()
    data["steps"] = [s.model_dump() for s in steps]
    return _SequenceWithSteps.model_validate(data)


# ---------------------------------------------------------------------------
# Prototypes
# ---------------------------------------------------------------------------


@router.get("/prototypes", response_model=list[Prototype])
async def list_prototypes_for(
    target_kind: Annotated[str, Query(description="block_kind enum value")],
    target_id: Annotated[UUID, Query(description="UUID of the block")],
) -> list[Prototype]:
    pool = await _pool_or_503()
    return await PrototypesRepo(pool).list_for(target_kind, target_id)


# ---------------------------------------------------------------------------
# Block code (migration 007)
#
# Five hierarchy kinds carry source code: component / section / screen /
# page / flow. Each kind gets its own per-slug ``/code`` routes so the URL
# shape mirrors ``/{kind}/{slug}/full`` already exposed above.
#
# Reads are open to any authenticated bearer (shared or per-user).
# The write route (``PUT``) requires a per-user session — we cannot stamp
# ``created_by`` from the shared service token, and approval lifecycles
# need a human-attributable author.
# ---------------------------------------------------------------------------


_BLOCK_CODE_TABLE: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
}
"""Slug→UUID lookup for the five kinds that carry code. Tokens / animations
/ sequences are intentionally excluded — they don't have a source-code
implementation, only metadata."""


async def _resolve_target_id(pool: asyncpg.Pool, target_kind: str, slug: str) -> UUID:
    """Resolve ``(kind, slug)`` to a block UUID or raise 404."""
    table = _BLOCK_CODE_TABLE.get(target_kind)
    if table is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"target_kind {target_kind!r} does not carry code. "
                f"Use one of: {sorted(_BLOCK_CODE_TABLE)}."
            ),
        )
    async with pool.acquire() as conn:
        row = await conn.fetchrow(f"SELECT id FROM {table} WHERE slug = $1", slug)
    if row is None:
        raise _404(target_kind, slug)
    return row["id"]


def _require_per_user_email(request: Request) -> str:
    """Return the email of the per-user session, or raise 403.

    Mirrors :func:`neura.server.api_me._require_per_user_session` but
    also lifts the email out — the writer stamps it onto ``created_by``.
    Shared-token callers fail at this gate: there's no human author to
    attribute the version to.
    """
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(
            status_code=403,
            detail=(
                "Writing block_code requires a per-user session. "
                "Mint a personal API token at /settings/api-keys."
            ),
        )
    email: str | None = (
        user.get("email") if isinstance(user, dict) else getattr(user, "email", None)
    )
    if not email:
        raise HTTPException(
            status_code=403,
            detail="Per-user session is missing an email — cannot stamp created_by.",
        )
    return str(email)


def _make_block_code_routes(kind: str) -> None:
    """Register the four code routes for one block kind.

    Done in a loop below so we don't repeat the same four function bodies
    five times. Each handler is registered with a distinct path so the
    OpenAPI schema shows them individually.
    """

    plural = _BLOCK_CODE_TABLE[kind]
    # Use the plural form in the URL to match how the rest of the router
    # is wired (``/components/{slug}/full`` → ``/components/{slug}/code``).
    base = f"/{plural}/{{slug}}/code"

    @router.get(
        base,
        response_model=list[BlockCode],
        name=f"list_block_code_current_for_{kind}",
    )
    async def _list_current(slug: str, _kind: str = kind) -> list[BlockCode]:
        """Current code rows (one per language) for this block."""
        pool = await _pool_or_503()
        target_id = await _resolve_target_id(pool, _kind, slug)
        return await BlockCodeRepo(pool).list_current_for_block(_kind, target_id)

    @router.get(
        f"{base}/history",
        response_model=list[BlockCode],
        name=f"list_block_code_history_for_{kind}",
    )
    async def _list_history(
        slug: str,
        language: str | None = Query(default=None, description="Filter to one language."),
        _kind: str = kind,
    ) -> list[BlockCode]:
        """All versions, optionally scoped to one language."""
        pool = await _pool_or_503()
        target_id = await _resolve_target_id(pool, _kind, slug)
        return await BlockCodeRepo(pool).list_for(_kind, target_id, language)

    @router.put(
        f"{base}/{{language}}",
        response_model=BlockCode,
        name=f"put_block_code_for_{kind}",
    )
    async def _put_code(
        slug: str,
        language: str,
        body: BlockCodeWriteInput,
        request: Request,
        _kind: str = kind,
    ) -> BlockCode:
        """Upsert a new current version of (block, language) code.

        Requires a per-user session — see :func:`_require_per_user_email`.
        """
        if language not in ("react_tsx", "html", "css", "tailwind"):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unsupported language {language!r}. Allowed: react_tsx, html, css, tailwind."
                ),
            )
        created_by = _require_per_user_email(request)
        pool = await _pool_or_503()
        target_id = await _resolve_target_id(pool, _kind, slug)
        async with pool.acquire() as conn:
            try:
                row = await BlockCodeWriter(conn).upsert_from_input(
                    target_kind=_kind,
                    target_id=target_id,
                    language=language,
                    payload=body,
                    created_by=created_by,
                )
            except WriterError as exc:
                logger.warning(
                    "design_system.block_code.write_failed",
                    kind=_kind,
                    slug=slug,
                    language=language,
                    code=exc.code,
                )
                raise HTTPException(
                    status_code=500 if exc.category == "server" else 400,
                    detail={"error": exc.code, "message": exc.message},
                ) from exc
        return BlockCode.model_validate(row)


for _kind in _BLOCK_CODE_TABLE:
    _make_block_code_routes(_kind)


@router.get("/code/{code_id}", response_model=BlockCode)
async def get_block_code_by_id(code_id: UUID) -> BlockCode:
    """Return a single ``block_code`` row by uuid. 404 on miss."""
    pool = await _pool_or_503()
    row = await BlockCodeRepo(pool).get_by_id(code_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"block_code not found: {code_id}")
    return row


# ---------------------------------------------------------------------------
# Prototype shotgun (migration 008)
#
# Five routes:
#
#   POST /design-system/{kind}/{slug}/shotgun        — launch a run
#   GET  /design-system/shotgun/{run_id}             — read run + variants
#   GET  /design-system/{kind}/{slug}/shotgun-runs   — list runs for a block
#   POST /design-system/prototypes/{id}/feedback     — upsert verdict
#   GET  /design-system/prototypes/{id}/feedback     — read verdicts
#
# Launch + feedback writes require a per-user session because the row
# records ``created_by`` / ``user_id``. Reads are open to any
# authenticated bearer.
# ---------------------------------------------------------------------------


def _build_shotgun_engine(pool: asyncpg.Pool) -> ShotgunEngine:
    """Construct an engine wired against the shared pool and settings.

    Returns a fresh engine per call — the engine is stateless aside
    from its semaphore, which is fine to re-create for a single launch
    invocation. A long-lived production app could hoist this to
    ``app.state`` if the per-call cost shows up in profiles.
    """
    settings = get_settings()
    if not settings.openai_api_key:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "openai_api_key_missing",
                "message": (
                    "OPENAI_API_KEY is not configured; the shotgun cannot "
                    "generate images. Set it in the backend env."
                ),
            },
        )
    storage = LocalFilesystemImageStorage(
        root=settings.prototype_asset_dir,
        url_prefix=settings.prototype_asset_url_prefix,
    )
    client = OpenAIImageClient(api_key=settings.openai_api_key)
    return ShotgunEngine(storage=storage, client=client, pool=pool, settings=settings)


_SHOTGUN_BLOCK_KINDS: dict[str, str] = {
    "component": "components",
    "section": "sections",
    "screen": "screens",
    "page": "pages",
    "flow": "flows",
}


def _make_shotgun_launch_route(kind: str) -> None:
    """Register ``POST /{plural}/{slug}/shotgun`` for one block kind."""
    plural = _SHOTGUN_BLOCK_KINDS[kind]

    @router.post(
        f"/{plural}/{{slug}}/shotgun",
        response_model=PrototypeRun,
        name=f"launch_shotgun_for_{kind}",
    )
    async def _launch(
        slug: str,
        body: ShotgunLaunchInput,
        request: Request,
        background_tasks: BackgroundTasks,
        _kind: str = kind,
    ) -> PrototypeRun:
        """Launch a shotgun run for this block.

        Returns the pending run row immediately; the variants are
        generated in a FastAPI background task. Poll
        ``GET /design-system/shotgun/{run_id}`` for status.
        """
        created_by = _require_per_user_email(request)
        pool = await _pool_or_503()
        engine = _build_shotgun_engine(pool)
        try:
            row = await engine.launch(
                target_kind=_kind,  # type: ignore[arg-type]
                slug=slug,
                count=body.count,
                focus_prompt=body.focus_prompt,
                parent_run_id=body.parent_run_id,
                created_by=created_by,
                image_size=body.image_size,
            )
        except LookupError as exc:
            raise _404(_kind, slug) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_input", "message": str(exc)},
            ) from exc
        run = PrototypeRun.model_validate(row)
        background_tasks.add_task(engine.execute, run.id)
        return run

    @router.get(
        f"/{plural}/{{slug}}/shotgun-runs",
        response_model=list[PrototypeRun],
        name=f"list_shotgun_runs_for_{kind}",
    )
    async def _list(slug: str, _kind: str = kind) -> list[PrototypeRun]:
        """All shotgun runs targeting this block, newest first."""
        pool = await _pool_or_503()
        target_id = await _resolve_target_id(pool, _kind, slug)
        return await PrototypeRunsRepo(pool).list_for_block(_kind, target_id)


for _shotgun_kind in _SHOTGUN_BLOCK_KINDS:
    _make_shotgun_launch_route(_shotgun_kind)


@router.get(
    "/shotgun/{run_id}",
    response_model=PrototypeRunWithVariants,
)
async def get_shotgun_run(run_id: UUID) -> PrototypeRunWithVariants:
    """Return one run plus its variants and feedback. 404 on miss."""
    pool = await _pool_or_503()
    row = await PrototypeRunsRepo(pool).get_with_variants(run_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"shotgun run not found: {run_id}")
    return row


@router.post(
    "/prototypes/{prototype_id}/feedback",
    response_model=PrototypeFeedback,
)
async def submit_prototype_feedback(
    prototype_id: UUID,
    body: PrototypeFeedbackInput,
    request: Request,
) -> PrototypeFeedback:
    """Upsert the calling user's verdict on one variant."""
    user_id = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await PrototypeFeedbackWriter(conn).upsert(
                prototype_id=prototype_id,
                user_id=user_id,
                vote=body.vote,
                rank=body.rank,
                comment=body.comment,
            )
        except WriterError as exc:
            logger.warning(
                "design_system.prototype_feedback.write_failed",
                prototype_id=str(prototype_id),
                code=exc.code,
            )
            raise HTTPException(
                status_code=404 if exc.code == "foreign_key_not_found" else 400,
                detail={"error": exc.code, "message": exc.message},
            ) from exc
    return PrototypeFeedback.model_validate(row)


@router.get(
    "/prototypes/{prototype_id}/feedback",
    response_model=list[PrototypeFeedback],
)
async def list_prototype_feedback(prototype_id: UUID) -> list[PrototypeFeedback]:
    """Every reviewer's verdict on one variant, oldest first."""
    pool = await _pool_or_503()
    return await PrototypeFeedbackRepo(pool).get_for_prototype(prototype_id)
