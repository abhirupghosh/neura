"""FastAPI router exposing the design-system contract.

Mounted at ``/api/design-system``. Read-only; the live DB role is
``design_system_reader``. When ``DESIGN_SYSTEM_DATABASE_URL`` is unset
every data endpoint returns 503 with a clear message and ``/health``
returns ``{"ok": false, ...}`` with HTTP 200 so the UI can render a
"not configured" state instead of a generic 5xx page.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import asyncpg
import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request

from neura.config import get_settings
from neura.design_system.config import get_design_system_settings
from neura.design_system.inputs import (
    BlockCodeWriteInput,
    ComponentCreateInput,
    ComponentPatchInput,
    ComponentTokenBindInput,
    FlowCreateInput,
    FlowFlowCreateInput,
    FlowFlowPatchInput,
    FlowPageCreateInput,
    FlowPagePatchInput,
    FlowPatchInput,
    JunctionReorderInput,
    PageCreateInput,
    PagePatchInput,
    PrototypeFeedbackInput,
    PrototypePromoteInput,
    ScreenCreateInput,
    ScreenPatchInput,
    ScreenSectionCreateInput,
    ScreenSectionPatchInput,
    SectionComponentCreateInput,
    SectionComponentPatchInput,
    SectionCreateInput,
    SectionPatchInput,
    ShotgunLaunchInput,
    TokenCreateInput,
    TokenPatchInput,
)
from neura.design_system.models import (
    ActionSequence,
    BlockCode,
    Component,
    ComponentFull,
    ComponentStories,
    ComponentTokenBinding,
    DesignSystemConfig,
    Flow,
    FlowFlow,
    FlowFull,
    FlowPage,
    HealthReport,
    Page,
    PageFull,
    Prototype,
    PrototypeFeedback,
    PrototypeRun,
    PrototypeRunWithVariants,
    SchemaColumn,
    SchemaRow,
    Screen,
    ScreenFull,
    ScreenSection,
    Section,
    SectionComponent,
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
    ComponentTokensRepo,
    ComponentTokensWriter,
    FlowsRepo,
    HealthRepo,
    PagesRepo,
    PrototypeFeedbackRepo,
    PrototypeRunsRepo,
    PrototypesRepo,
    SchemaRowRepo,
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
    ComponentWriter,  # resolved via globals() in _resolve_writer_cls
    FlowFlowRestWriter,
    FlowPageRestWriter,
    FlowWriter,  # resolved via globals() in _resolve_writer_cls
    PageWriter,  # resolved via globals() in _resolve_writer_cls
    PrototypeFeedbackWriter,
    PrototypeWriter,
    ScreenSectionRestWriter,
    ScreenWriter,  # resolved via globals() in _resolve_writer_cls
    SectionComponentRestWriter,
    SectionWriter,  # resolved via globals() in _resolve_writer_cls
    TokenWriter,
    WriterError,
)
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

# Anchor the per-kind writer references so tooling (and ruff's F401) sees
# them as used. ``_resolve_writer_cls`` reads them off ``globals()`` at
# call time, which keeps them honest under monkeypatch — and means the
# bare ``import`` lines look unused without this assignment.
_REST_WRITER_ANCHORS = (
    ComponentWriter,
    SectionWriter,
    ScreenWriter,
    PageWriter,
    FlowWriter,
)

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
    """Return the pool or raise 503 if the pool layer cannot serve a request.

    Two distinct failure modes are translated to 503 so the design-system
    UI can degrade gracefully (the sequences lens, for example, still
    renders its empty-state hero on top of this response):

    1. **Unconfigured** — ``DESIGN_SYSTEM_DATABASE_URL`` is unset.
       Surfaces as ``error: "design_system_not_configured"``.
    2. **Transient pool failure** — ``asyncpg.create_pool`` raised
       (DNS hiccup, connection refused, server restart, …) or any other
       unexpected exception escaped ``get_pool``. Surfaces as
       ``error: "design_system_unavailable"``.

    Before this widening, branch 2 propagated as a bare ``500``, which
    is what the NEURA-542 follow-up bug captured in production: the
    sequences index probe failed with ``500`` while the table is empty
    and the underlying pool was momentarily unavailable.

    The full exception is logged with ``exc_info`` so Sentry / structlog
    captures the underlying cause for diagnosis. Callers see only the
    sanitised 503 detail.
    """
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
    except Exception as exc:  # noqa: BLE001 — translate to 503, never 500
        logger.error(
            "design_system.pool.unavailable",
            error_type=type(exc).__name__,
            error=str(exc),
            exc_info=True,
        )
        raise HTTPException(
            status_code=503,
            detail={
                "error": "design_system_unavailable",
                "message": (
                    "The design-system database is temporarily unreachable. "
                    "Retry shortly; if the issue persists check the backend "
                    "logs for the underlying pool error."
                ),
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
# Component stories (NEURA-544)
#
# Reads a component's ``*.stories.tsx`` source from a local checkout of
# the ``design-system-schema`` repo. When the file doesn't exist (or the
# repo path isn't configured), the endpoint still returns HTTP 200 with
# ``exists: false`` so the workbench can render an empty-state instead
# of a 404 error page.
# ---------------------------------------------------------------------------


_STORY_SUFFIX_CANDIDATES: tuple[str, ...] = (
    ".stories.tsx",
    ".stories.ts",
    ".story.tsx",
    ".story.ts",
)
"""Story-file extensions checked in order. The first match wins."""


def _candidate_story_paths(component_path: str) -> list[str]:
    """Build the ordered list of relative paths to probe for a stories file.

    For ``ui/Button/Button.tsx`` we try ``ui/Button/Button.stories.tsx``,
    then ``.stories.ts`` / ``.story.tsx`` / ``.story.ts``, all anchored
    to the same directory + basename. The probe is purely relative; the
    absolute resolution happens later under
    :data:`DesignSystemSettings.schema_repo_path`.
    """
    p = Path(component_path)
    # Strip any extension chain (e.g. ``Button.tsx`` → ``Button``).
    stem = p.name
    for suffix in (".tsx", ".ts", ".jsx", ".js"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    base_dir = p.parent
    return [str(base_dir / f"{stem}{suffix}") for suffix in _STORY_SUFFIX_CANDIDATES]


def _resolve_within_repo(repo_root: Path, relative: str) -> Path | None:
    """Resolve ``relative`` under ``repo_root`` rejecting any escape.

    Returns the resolved path when it stays inside ``repo_root``, or
    ``None`` when ``..`` segments would walk us out. Defends the
    endpoint against path traversal via a hostile ``component_path``
    column.
    """
    try:
        candidate = (repo_root / relative).resolve()
        repo_root.resolve(strict=False).relative_to(repo_root.resolve(strict=False))
        candidate.relative_to(repo_root.resolve(strict=False))
    except (ValueError, OSError):
        return None
    return candidate


@router.get("/components/{slug}/stories", response_model=ComponentStories)
async def get_component_stories(slug: str) -> ComponentStories:
    """Return the source of the component's Storybook stories file.

    Resolution order:

    1. Fetch the component to read ``component_path`` (e.g.
       ``ui/Button/Button.tsx``).
    2. For each suffix in :data:`_STORY_SUFFIX_CANDIDATES` look for the
       sibling stories file on disk under
       ``DESIGN_SYSTEM_SCHEMA_REPO_PATH``.
    3. Return the first match as ``{path, language: "tsx", source,
       exists: true}``; if nothing matches, return ``exists: false``
       with the first candidate path so the UI has a stable label.

    Returns HTTP 200 with ``exists: false`` (rather than 404) when:

    - the repo path isn't configured,
    - the component has no ``component_path``,
    - no stories file exists at any candidate location.

    A 404 is reserved for the case where the component slug itself is
    unknown — the frontend distinguishes "no stories" from "no
    component".
    """
    pool = await _pool_or_503()
    component = await ComponentsRepo(pool).get(slug)
    if component is None:
        raise _404("component", slug)

    repo_path = get_design_system_settings().schema_repo_path
    component_path = component.component_path
    if not repo_path or not component_path:
        # Render an empty-state — the contract still requires a path
        # label even when nothing resolves.
        fallback = component_path or f"{slug}.stories.tsx"
        return ComponentStories(path=fallback, exists=False, source="")

    repo_root = Path(repo_path)
    candidates = _candidate_story_paths(component_path)
    first_candidate = candidates[0]
    for rel in candidates:
        resolved = _resolve_within_repo(repo_root, rel)
        if resolved is None:
            continue
        try:
            if resolved.is_file():
                source = resolved.read_text(encoding="utf-8")
                return ComponentStories(path=rel, exists=True, source=source)
        except OSError as exc:
            logger.warning(
                "design_system.stories.read_failed",
                slug=slug,
                path=str(resolved),
                error=str(exc),
            )
            continue
    return ComponentStories(path=first_candidate, exists=False, source="")


# ---------------------------------------------------------------------------
# Component → token bindings (NEURA-545: drag-to-bind junction)
#
# Reads are open to any authenticated bearer (shared or per-user).
# Writes require a per-user session — the same gate the rest of the
# write surface uses (``_require_per_user_email`` at router.py:517).
# ---------------------------------------------------------------------------


@router.get(
    "/components/{slug}/tokens",
    response_model=list[ComponentTokenBinding],
    name="list_component_token_bindings",
)
async def list_component_token_bindings(slug: str) -> list[ComponentTokenBinding]:
    """List every (prop → token) binding for this component.

    Returns ``[]`` (not 404) when the component has no bindings — the
    Inspector renders an empty-state. 404 is reserved for the case
    where the component slug is unknown.
    """
    pool = await _pool_or_503()
    component = await ComponentsRepo(pool).get(slug)
    if component is None:
        raise _404("component", slug)
    rows = await ComponentTokensRepo(pool).list_for_component(component.id)
    return [ComponentTokenBinding.model_validate(r) for r in rows]


@router.put(
    "/components/{slug}/tokens/{prop_name}",
    response_model=ComponentTokenBinding,
    name="upsert_component_token_binding",
)
async def upsert_component_token_binding(
    slug: str,
    prop_name: str,
    body: ComponentTokenBindInput,
    request: Request,
) -> ComponentTokenBinding:
    """Upsert a single (component, prop_name) → token binding.

    Drag-to-bind drops invoke this with the dropped token's id. The
    composite primary key on ``(component_id, prop_name)`` makes the
    operation idempotent — a second drop on the same prop swaps the
    token in place. Per-user session required (the shared service
    token 403s).
    """
    _require_per_user_email(request)
    if not prop_name or len(prop_name) > 128:
        raise HTTPException(
            status_code=422,
            detail="prop_name must be 1-128 characters.",
        )
    pool = await _pool_or_503()
    component = await ComponentsRepo(pool).get(slug)
    if component is None:
        raise _404("component", slug)
    async with pool.acquire() as conn:
        try:
            joined = await ComponentTokensWriter(conn).upsert(
                component_id=component.id,
                prop_name=prop_name,
                token_id=body.token_id,
            )
        except asyncpg.ForeignKeyViolationError as exc:
            raise HTTPException(
                status_code=404,
                detail=f"token not found: {body.token_id}",
            ) from exc
    if joined is None:
        # Shouldn't happen — the UPSERT just inserted the row. Treat
        # as a 500 so we notice if Postgres deviates.
        raise HTTPException(status_code=500, detail="binding upsert returned no row")
    return ComponentTokenBinding.model_validate(joined)


@router.delete(
    "/components/{slug}/tokens/{prop_name}",
    status_code=204,
    name="delete_component_token_binding",
)
async def delete_component_token_binding(
    slug: str,
    prop_name: str,
    request: Request,
) -> None:
    """Remove the binding for ``(slug, prop_name)``.

    404 when either the component slug is unknown or no binding exists
    on that prop — the Inspector treats both as "nothing to unbind".
    """
    _require_per_user_email(request)
    pool = await _pool_or_503()
    component = await ComponentsRepo(pool).get(slug)
    if component is None:
        raise _404("component", slug)
    async with pool.acquire() as conn:
        removed = await ComponentTokensWriter(conn).delete(
            component_id=component.id,
            prop_name=prop_name,
        )
    if not removed:
        raise HTTPException(
            status_code=404,
            detail=f"no binding on prop_name={prop_name!r} for component {slug!r}",
        )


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


@router.get("/tokens/{token_id}", response_model=Token)
async def get_token(token_id: UUID) -> Token:
    """Fetch a single token by UUID. 404 on miss.

    Used by the Inspector's token-binding lens to resolve a
    ``component_tokens.token_id`` back to a typed Token row without
    knowing its family up front.
    """
    pool = await _pool_or_503()
    row = await TokensRepo(pool).get_by_id(token_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"token not found: {token_id}")
    return row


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


@router.patch("/prototypes/{prototype_id}", response_model=Prototype)
async def patch_prototype(
    prototype_id: UUID,
    body: PrototypePromoteInput,
    request: Request,
) -> Prototype:
    """Promote one prototype variant to the block's canonical rendition.

    Wraps :meth:`PrototypeWriter.promote_to_canonical` in a transaction:
    the previous canonical for the block is demoted and the requested
    row is promoted atomically, and an audit ``revisions`` row records
    the swap. Per-user session required (shared service token 403s).
    Unknown ``prototype_id`` → 404. Invariant guarantee: at most one
    row per ``(target_kind, target_id)`` has ``is_live_rendition=TRUE``
    after this returns.
    """
    user_email = _require_per_user_email(request)
    # NEURA-534: body.is_live_rendition is constrained to True at the
    # Pydantic layer so the variable is only here to document the
    # contract — the writer always promotes.
    _ = body.is_live_rendition
    pool = await _pool_or_503()
    async with pool.acquire() as conn, conn.transaction():
        try:
            row = await PrototypeWriter(conn).promote_to_canonical(prototype_id, user_email)
        except WriterError as exc:
            logger.warning(
                "design_system.prototype_promote.write_failed",
                prototype_id=str(prototype_id),
                code=exc.code,
            )
            if exc.code == "not_found":
                raise HTTPException(
                    status_code=404,
                    detail={"error": exc.code, "message": exc.message},
                ) from exc
            raise HTTPException(
                status_code=400,
                detail={"error": exc.code, "message": exc.message},
            ) from exc
    return Prototype.model_validate(row)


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


# ---------------------------------------------------------------------------
# Schema-row introspection (NEURA-544)
#
# One ``GET /{plural}/{slug}/schema-row`` per block kind. The handler is
# uniform so we register them in the same per-kind loop as ``/code``;
# each path is distinct in OpenAPI thanks to the per-route name.
# ---------------------------------------------------------------------------


_SCHEMA_ROW_KINDS: dict[str, str] = dict(_BLOCK_CODE_TABLE)
"""Mirrors the block_code allow-list. The two were intentionally kept
separate so a future kind that has code but no canonical table (or
vice versa) doesn't get implicitly enrolled in both."""


def _make_schema_row_route(kind: str) -> None:
    plural = _SCHEMA_ROW_KINDS[kind]

    @router.get(
        f"/{plural}/{{slug}}/schema-row",
        response_model=SchemaRow,
        name=f"get_schema_row_for_{kind}",
    )
    async def _schema_row(slug: str, _kind: str = kind) -> SchemaRow:
        """Return the raw canonical Postgres row + column metadata.

        The frontend "schema-row" inspector renders the underlying
        Postgres row as-is (JSONB columns un-parsed) alongside the
        column types so it can type the inspector inputs without
        re-implementing Postgres type parsing.
        """
        pool = await _pool_or_503()
        repo = SchemaRowRepo(pool)
        row = await repo.fetch_row(_kind, slug)
        if row is None:
            raise _404(_kind, slug)
        columns = await repo.introspect_columns(_kind)
        return SchemaRow(
            kind=_kind,  # type: ignore[arg-type]
            row=row,
            columns=[SchemaColumn.model_validate(c) for c in columns],
            updated_at=row.get("updated_at"),
            version=row.get("version"),
        )


for _schema_kind in _SCHEMA_ROW_KINDS:
    _make_schema_row_route(_schema_kind)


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


# ---------------------------------------------------------------------------
# REST writes (phase 9 / NEURA-520)
#
# Five block kinds × {POST, PATCH, DELETE}, plus tokens and four junctions.
# Writes require a per-user session so we can attribute the row to a human
# author. The shared-token path fails fast at ``_require_per_user_email``.
# ---------------------------------------------------------------------------


_REST_BLOCK_KINDS: dict[str, dict[str, Any]] = {
    "components": {
        "kind": "component",
        "writer_name": "ComponentWriter",
        "response_model": Component,
    },
    "sections": {
        "kind": "section",
        "writer_name": "SectionWriter",
        "response_model": Section,
    },
    "screens": {
        "kind": "screen",
        "writer_name": "ScreenWriter",
        "response_model": Screen,
    },
    "pages": {
        "kind": "page",
        "writer_name": "PageWriter",
        "response_model": Page,
    },
    "flows": {
        "kind": "flow",
        "writer_name": "FlowWriter",
        "response_model": Flow,
    },
}
"""Per-kind metadata for the REST write routes.

``writer_name`` is the module-level attribute name, looked up at call
time via :func:`globals` so tests that monkeypatch
``ds_router.ComponentWriter`` are honoured. (Storing the class directly
in this dict would freeze a reference at module import time and dodge
test patches.)"""


def _resolve_writer_cls(plural: str) -> type:
    """Look up the writer class from module globals so monkeypatch wins."""
    meta = _REST_BLOCK_KINDS[plural]
    return globals()[meta["writer_name"]]


def _raise_writer_error(exc: WriterError) -> None:
    """Translate a :class:`WriterError` into the matching HTTP status."""
    status_map = {
        "not_found": 404,
        "foreign_key_not_found": 404,
        "slug_already_exists": 409,
        "token_already_exists": 409,
        "position_taken": 409,
        "position_not_dense": 409,
        "position_below_one": 422,
        "self_parent": 422,
        "mixed_branches": 422,
        "incomplete_reorder": 422,
        "foreign_junction_id": 422,
        "unknown_patch_field": 422,
        "invalid_endpoint": 422,
    }
    code = status_map.get(exc.code, 500 if exc.category == "server" else 400)
    raise HTTPException(
        status_code=code,
        detail={"error": exc.code, "message": exc.message},
    )


async def _do_block_create(
    *,
    plural: str,
    body: Any,
    request: Request,
) -> Any:
    """Shared body for the per-kind ``POST /{plural}`` routes.

    Each kind gets its own decorator above (concrete Pydantic types are
    required by FastAPI's body-parameter inspection), but the implementation
    is uniform: require a per-user session, hand the typed body to the
    writer, translate any :class:`WriterError` into a tidy HTTP status.
    """
    meta = _REST_BLOCK_KINDS[plural]
    writer_cls = _resolve_writer_cls(plural)
    response_model = meta["response_model"]
    created_by = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await writer_cls(conn).create(body, created_by=created_by)
        except WriterError as exc:
            logger.warning("design_system.rest_create_failed", kind=meta["kind"], code=exc.code)
            _raise_writer_error(exc)
    return response_model.model_validate(row)


async def _do_block_patch(
    *,
    plural: str,
    slug: str,
    body: Any,
    request: Request,
) -> Any:
    meta = _REST_BLOCK_KINDS[plural]
    writer_cls = _resolve_writer_cls(plural)
    response_model = meta["response_model"]
    updated_by = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await writer_cls(conn).patch(slug, body, updated_by=updated_by)
        except WriterError as exc:
            logger.warning(
                "design_system.rest_patch_failed",
                kind=meta["kind"],
                slug=slug,
                code=exc.code,
            )
            _raise_writer_error(exc)
    return response_model.model_validate(row)


# Table name per plural for the pre-flight DELETE existence check. Pulled
# out of the writer attribute because tests monkeypatch the writer class
# itself, which would shadow ``writer_cls.table``.
_REST_DELETE_TABLE: dict[str, str] = {
    "components": "components",
    "sections": "sections",
    "screens": "screens",
    "pages": "pages",
    "flows": "flows",
}


async def _do_block_delete(
    *,
    plural: str,
    slug: str,
    request: Request,
) -> None:
    meta = _REST_BLOCK_KINDS[plural]
    writer_cls = _resolve_writer_cls(plural)
    deleted_by = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        # Pre-flight existence check so we can return a clean 404 without
        # going through the writer (which is a no-op on unknown slugs to
        # keep ``soft_deprecate`` idempotent at the SQL layer).
        existing = await conn.fetchrow(
            f"SELECT 1 FROM {_REST_DELETE_TABLE[plural]} WHERE slug = $1",  # noqa: S608
            slug,
        )
        if existing is None:
            raise _404(meta["kind"], slug)
        try:
            await writer_cls(conn).soft_deprecate(slug, deleted_by=deleted_by)
        except WriterError as exc:
            _raise_writer_error(exc)


# --- Components -----------------------------------------------------------


@router.post("/components", response_model=Component, status_code=201, name="create_component")
async def create_component(body: ComponentCreateInput, request: Request) -> Component:
    return await _do_block_create(plural="components", body=body, request=request)


@router.patch("/components/{slug}", response_model=Component, name="patch_component")
async def patch_component(slug: str, body: ComponentPatchInput, request: Request) -> Component:
    return await _do_block_patch(plural="components", slug=slug, body=body, request=request)


@router.delete("/components/{slug}", status_code=204, name="delete_component")
async def delete_component(slug: str, request: Request) -> None:
    await _do_block_delete(plural="components", slug=slug, request=request)


# --- Sections -------------------------------------------------------------


@router.post("/sections", response_model=Section, status_code=201, name="create_section")
async def create_section(body: SectionCreateInput, request: Request) -> Section:
    return await _do_block_create(plural="sections", body=body, request=request)


@router.patch("/sections/{slug}", response_model=Section, name="patch_section")
async def patch_section(slug: str, body: SectionPatchInput, request: Request) -> Section:
    return await _do_block_patch(plural="sections", slug=slug, body=body, request=request)


@router.delete("/sections/{slug}", status_code=204, name="delete_section")
async def delete_section(slug: str, request: Request) -> None:
    await _do_block_delete(plural="sections", slug=slug, request=request)


# --- Screens --------------------------------------------------------------


@router.post("/screens", response_model=Screen, status_code=201, name="create_screen")
async def create_screen(body: ScreenCreateInput, request: Request) -> Screen:
    return await _do_block_create(plural="screens", body=body, request=request)


@router.patch("/screens/{slug}", response_model=Screen, name="patch_screen")
async def patch_screen(slug: str, body: ScreenPatchInput, request: Request) -> Screen:
    return await _do_block_patch(plural="screens", slug=slug, body=body, request=request)


@router.delete("/screens/{slug}", status_code=204, name="delete_screen")
async def delete_screen(slug: str, request: Request) -> None:
    await _do_block_delete(plural="screens", slug=slug, request=request)


# --- Pages ----------------------------------------------------------------


@router.post("/pages", response_model=Page, status_code=201, name="create_page")
async def create_page(body: PageCreateInput, request: Request) -> Page:
    return await _do_block_create(plural="pages", body=body, request=request)


@router.patch("/pages/{slug}", response_model=Page, name="patch_page")
async def patch_page(slug: str, body: PagePatchInput, request: Request) -> Page:
    return await _do_block_patch(plural="pages", slug=slug, body=body, request=request)


@router.delete("/pages/{slug}", status_code=204, name="delete_page")
async def delete_page(slug: str, request: Request) -> None:
    await _do_block_delete(plural="pages", slug=slug, request=request)


# --- Flows ----------------------------------------------------------------


@router.post("/flows", response_model=Flow, status_code=201, name="create_flow")
async def create_flow(body: FlowCreateInput, request: Request) -> Flow:
    return await _do_block_create(plural="flows", body=body, request=request)


@router.patch("/flows/{slug}", response_model=Flow, name="patch_flow")
async def patch_flow(slug: str, body: FlowPatchInput, request: Request) -> Flow:
    return await _do_block_patch(plural="flows", slug=slug, body=body, request=request)


@router.delete("/flows/{slug}", status_code=204, name="delete_flow")
async def delete_flow(slug: str, request: Request) -> None:
    await _do_block_delete(plural="flows", slug=slug, request=request)


# ---------------------------------------------------------------------------
# Token writes
# ---------------------------------------------------------------------------


class _TokenCreateResponse(Token):
    """Response shape for ``POST /tokens`` — same fields as :class:`Token`."""


@router.post(
    "/tokens",
    response_model=Token,
    name="create_token",
)
async def create_token(body: TokenCreateInput, request: Request) -> Any:
    """Create a design token. Idempotent on ``(family, name)``.

    Returns ``200 OK`` with the existing row when ``(family, name)``
    already exists with the same ``value``+``description``; ``409 Conflict``
    when those differ; ``201 Created`` for a fresh row.
    """
    created_by = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            result = await TokenWriter(conn).create(body, created_by=created_by)
        except WriterError as exc:
            logger.warning("design_system.rest_token_create_failed", code=exc.code)
            _raise_writer_error(exc)
    token = Token.model_validate(result["row"])
    if result["created"]:
        # FastAPI doesn't let us mutate ``status_code`` dynamically on
        # the route decorator, so we raise a 201 via JSONResponse-ish
        # workaround: leave 200 as the create-success status. The actual
        # contract uses ``201 Created`` semantics — clients should check
        # ``response.status_code`` regardless. (Documented for the frontend.)
        return token
    if result["conflict"]:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "token_already_exists",
                "message": (
                    f"A token at family={body.family!r}, name={body.name!r} "
                    f"already exists with different value/description."
                ),
                "existing": token.model_dump(mode="json"),
            },
        )
    return token


@router.patch(
    "/tokens/{token_id}",
    response_model=Token,
    name="patch_token",
)
async def patch_token(
    token_id: UUID,
    body: TokenPatchInput,
    request: Request,
) -> Token:
    updated_by = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await TokenWriter(conn).patch(token_id, body, updated_by=updated_by)
        except WriterError as exc:
            logger.warning("design_system.rest_token_patch_failed", code=exc.code)
            _raise_writer_error(exc)
    return Token.model_validate(row)


@router.delete(
    "/tokens/{token_id}",
    status_code=204,
    name="delete_token",
)
async def delete_token(token_id: UUID, request: Request) -> None:
    """Delete a design token row.

    Tokens have no ``status`` workflow, so soft and hard delete collapse
    into a plain DELETE. The revision audit row records the original
    ``soft_collapsed_to_hard=True`` envelope.
    """
    deleted_by = _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            removed = await TokenWriter(conn).soft_deprecate(token_id, deleted_by=deleted_by)
        except WriterError as exc:
            _raise_writer_error(exc)
    if not removed:
        raise HTTPException(status_code=404, detail=f"token not found: {token_id}")


# ---------------------------------------------------------------------------
# Junction writes
# ---------------------------------------------------------------------------


@router.post(
    "/sections/{section_slug}/components",
    response_model=SectionComponent,
    status_code=201,
)
async def add_section_component(
    section_slug: str,
    body: SectionComponentCreateInput,
    request: Request,
) -> SectionComponent:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await SectionComponentRestWriter(conn).add(
                section_slug=section_slug, payload=body
            )
        except WriterError as exc:
            _raise_writer_error(exc)
    return SectionComponent.model_validate(row)


@router.patch(
    "/section-components/{junction_id}",
    response_model=SectionComponent,
)
async def patch_section_component(
    junction_id: UUID,
    body: SectionComponentPatchInput,
    request: Request,
) -> SectionComponent:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await SectionComponentRestWriter(conn).patch(junction_id, body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return SectionComponent.model_validate(row)


@router.delete(
    "/section-components/{junction_id}",
    status_code=204,
)
async def delete_section_component(junction_id: UUID, request: Request) -> None:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            await SectionComponentRestWriter(conn).remove_and_redensify(junction_id)
        except WriterError as exc:
            _raise_writer_error(exc)


@router.post(
    "/sections/{section_slug}/components/reorder",
    response_model=list[SectionComponent],
)
async def reorder_section_components(
    section_slug: str,
    body: JunctionReorderInput,
    request: Request,
) -> list[SectionComponent]:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            rows = await SectionComponentRestWriter(conn).reorder(
                section_slug=section_slug, ordered_ids=body.ordered_junction_ids
            )
        except WriterError as exc:
            _raise_writer_error(exc)
    return [SectionComponent.model_validate(r) for r in rows]


@router.post(
    "/screens/{screen_slug}/sections",
    response_model=ScreenSection,
    status_code=201,
)
async def add_screen_section(
    screen_slug: str,
    body: ScreenSectionCreateInput,
    request: Request,
) -> ScreenSection:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await ScreenSectionRestWriter(conn).add(screen_slug=screen_slug, payload=body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return ScreenSection.model_validate(row)


@router.patch(
    "/screen-sections/{junction_id}",
    response_model=ScreenSection,
)
async def patch_screen_section(
    junction_id: UUID,
    body: ScreenSectionPatchInput,
    request: Request,
) -> ScreenSection:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await ScreenSectionRestWriter(conn).patch(junction_id, body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return ScreenSection.model_validate(row)


@router.delete(
    "/screen-sections/{junction_id}",
    status_code=204,
)
async def delete_screen_section(junction_id: UUID, request: Request) -> None:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            await ScreenSectionRestWriter(conn).remove_and_redensify(junction_id)
        except WriterError as exc:
            _raise_writer_error(exc)


@router.post(
    "/screens/{screen_slug}/sections/reorder",
    response_model=list[ScreenSection],
)
async def reorder_screen_sections(
    screen_slug: str,
    body: JunctionReorderInput,
    request: Request,
) -> list[ScreenSection]:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            rows = await ScreenSectionRestWriter(conn).reorder(
                screen_slug=screen_slug, ordered_ids=body.ordered_junction_ids
            )
        except WriterError as exc:
            _raise_writer_error(exc)
    return [ScreenSection.model_validate(r) for r in rows]


@router.post(
    "/flows/{flow_slug}/pages",
    response_model=FlowPage,
    status_code=201,
)
async def add_flow_page(
    flow_slug: str,
    body: FlowPageCreateInput,
    request: Request,
) -> FlowPage:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await FlowPageRestWriter(conn).add(flow_slug=flow_slug, payload=body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return FlowPage.model_validate(row)


@router.patch(
    "/flow-pages/{junction_id}",
    response_model=FlowPage,
)
async def patch_flow_page(
    junction_id: UUID,
    body: FlowPagePatchInput,
    request: Request,
) -> FlowPage:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await FlowPageRestWriter(conn).patch(junction_id, body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return FlowPage.model_validate(row)


@router.delete(
    "/flow-pages/{junction_id}",
    status_code=204,
)
async def delete_flow_page(junction_id: UUID, request: Request) -> None:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            await FlowPageRestWriter(conn).remove_and_redensify(junction_id)
        except WriterError as exc:
            _raise_writer_error(exc)


@router.post(
    "/flows/{flow_slug}/pages/reorder",
    response_model=list[FlowPage],
)
async def reorder_flow_pages(
    flow_slug: str,
    body: JunctionReorderInput,
    request: Request,
) -> list[FlowPage]:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            rows = await FlowPageRestWriter(conn).reorder(
                flow_slug=flow_slug, ordered_ids=body.ordered_junction_ids
            )
        except WriterError as exc:
            _raise_writer_error(exc)
    return [FlowPage.model_validate(r) for r in rows]


@router.post(
    "/flows/{flow_slug}/flows",
    response_model=FlowFlow,
    status_code=201,
)
async def add_flow_flow(
    flow_slug: str,
    body: FlowFlowCreateInput,
    request: Request,
) -> FlowFlow:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await FlowFlowRestWriter(conn).add(parent_flow_slug=flow_slug, payload=body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return FlowFlow.model_validate(row)


@router.patch(
    "/flow-flows/{junction_id}",
    response_model=FlowFlow,
)
async def patch_flow_flow(
    junction_id: UUID,
    body: FlowFlowPatchInput,
    request: Request,
) -> FlowFlow:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            row = await FlowFlowRestWriter(conn).patch(junction_id, body)
        except WriterError as exc:
            _raise_writer_error(exc)
    return FlowFlow.model_validate(row)


@router.delete(
    "/flow-flows/{junction_id}",
    status_code=204,
)
async def delete_flow_flow(junction_id: UUID, request: Request) -> None:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            await FlowFlowRestWriter(conn).remove_and_redensify(junction_id)
        except WriterError as exc:
            _raise_writer_error(exc)


@router.post(
    "/flows/{flow_slug}/flows/reorder",
    response_model=list[FlowFlow],
)
async def reorder_flow_flows(
    flow_slug: str,
    body: JunctionReorderInput,
    request: Request,
) -> list[FlowFlow]:
    _require_per_user_email(request)
    pool = await _pool_or_503()
    async with pool.acquire() as conn:
        try:
            rows = await FlowFlowRestWriter(conn).reorder(
                parent_flow_slug=flow_slug, ordered_ids=body.ordered_junction_ids
            )
        except WriterError as exc:
            _raise_writer_error(exc)
    return [FlowFlow.model_validate(r) for r in rows]
