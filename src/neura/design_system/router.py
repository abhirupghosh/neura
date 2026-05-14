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
from fastapi import APIRouter, Depends, HTTPException, Query

from neura.design_system.config import get_design_system_settings
from neura.design_system.models import (
    ActionSequence,
    Component,
    ComponentFull,
    DesignSystemConfig,
    Flow,
    FlowFull,
    HealthReport,
    Page,
    PageFull,
    Prototype,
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
    ComponentsRepo,
    FlowsRepo,
    HealthRepo,
    PagesRepo,
    PrototypesRepo,
    ScreensRepo,
    SectionsRepo,
    SequencesRepo,
    TokensRepo,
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
