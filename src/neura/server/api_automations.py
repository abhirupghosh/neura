"""FastAPI routes for the Automations primitive (project 014).

Routes:

* ``POST /automations/tick`` — Railway cron entry point. HMAC-auth via
  ``AUTOMATIONS_TICK_SECRET``. Selects due automations, enqueues runs.
* ``POST /api/automations`` — Create one automation (admin only for
  ``scope='org'``).
* ``GET  /api/automations`` — List with scope + paused filters.
* ``GET  /api/automations/{id}`` — Detail.
* ``PATCH /api/automations/{id}`` — Pause / unpause / edit inputs +
  schedule + model.
* ``POST /api/automations/{id}/run`` — "Run now" — synthesizes a run
  row with ``scheduled_for=now`` and enqueues it.
* ``GET  /api/automations/{id}/runs`` — Run history.
* ``GET  /api/automations/runs/{run_id}`` — Single run (carries
  ``chat_id`` for frontend deep-link).

Permissions per spec §Resolution of open questions item 7:

* Org-scope create → ``user.role == 'admin'``.
* Org-scope pause/edit → admin OR owner.
* User-scope → owner-only.

The tick endpoint is mounted at ``/automations/tick`` (no ``/api`` prefix,
no bearer auth — HMAC instead) so Railway cron can hit it directly. The
remaining surface lives at ``/api/automations`` with the standard
bearer-auth + per-key rate limit dependencies.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError, field_validator

from neura.automations import (
    KIND_REGISTRY,
    compute_next_run_at,
    default_model_config,
    default_tool_grants,
    effective_model_config,
    initial_next_run_at,
    resolve,
    resolve_fan_out,
)
from neura.config import get_settings
from neura.llm.models import BACKGROUND_MODEL, CHAT_MODELS, ReasoningEffort, is_supported_model
from neura.notion import NotionClient
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.authz import is_admin

log = structlog.get_logger(__name__)

# Public (HMAC-auth) router for the tick endpoint.
automations_tick_router = APIRouter(tags=["automations-tick"])

# Bearer-auth router for the rest of the surface.
automations_router = APIRouter(
    prefix="/api/automations",
    tags=["automations"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)
_INTERNAL_PENDING_ADOPTION_KIND = "managed_schedule_adoption"


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class ModelConfigPayload(BaseModel):
    """Pydantic mirror of ``ModelConfig`` for API request bodies.

    Kept as a separate class so the API model can evolve independently
    of the runtime one. ``model_id`` and ``fallback_model`` must be ids from
    the gateway model catalog (``neura.llm.models.CHAT_MODELS``); anything
    else is rejected with a 422.
    """

    provider: str = "openai"
    model_id: str = BACKGROUND_MODEL
    reasoning_effort: ReasoningEffort | None = "medium"
    max_output_tokens: int = 4096
    fallback_model: str | None = None

    @field_validator("model_id", "fallback_model")
    @classmethod
    def _model_in_catalog(cls, value: str | None) -> str | None:
        if value is not None and not is_supported_model(value):
            supported = ", ".join(CHAT_MODELS)
            raise ValueError(f"Unsupported model {value!r}; supported models: {supported}")
        return value


class ToolGrantsPayload(BaseModel):
    mcp_servers: list[str] = Field(default_factory=list)
    per_server_budget: dict[str, float] = Field(default_factory=dict)
    dollar_cap: float = 1.0


class AutomationCreate(BaseModel):
    kind: str
    kind_version: int = 1
    scope: str = "org"  # "org" or "user"
    name: str
    description: str | None = None
    schedule_cron: str | None = None
    schedule_tz: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict)
    model_config_payload: ModelConfigPayload | None = Field(
        default=None,
        alias="model_config",
    )
    tool_grants: ToolGrantsPayload | None = None
    fan_out: dict[str, Any] | None = None
    paused: bool = False


class AutomationPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    schedule_cron: str | None = None
    schedule_tz: str | None = None
    paused: bool | None = None
    inputs: dict[str, Any] | None = None
    model_config_payload: ModelConfigPayload | None = Field(
        default=None,
        alias="model_config",
    )
    tool_grants: ToolGrantsPayload | None = None


class AutomationResponse(BaseModel):
    id: str
    kind: str
    kind_version: int
    scope: str
    owner_user_id: str
    name: str
    description: str | None = None
    schedule_cron: str
    schedule_tz: str
    next_run_at: datetime
    paused: bool
    inputs: dict[str, Any]
    model_config_payload: dict[str, Any] = Field(alias="model_config")
    tool_grants: dict[str, Any]
    fan_out: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AutomationRunResponse(BaseModel):
    """Run row returned by the run-lookup + history endpoints.

    ``model`` is a convenience surface so the frontend run-pill can
    render "Model used" without a second lookup. The runner does not
    persist a per-run model column today (the run inherits the parent
    automation's ``model_config``) so we backfill from the run row's
    ``model_config`` blob when present and otherwise fall through to
    the parent ``automations.model_config.model_id`` at response-build
    time. The field is intentionally optional — older runs predate the
    backfill, and ``model_config`` may not be set for synthetic test
    rows.
    """

    id: str
    automation_id: str
    scheduled_for: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    status: str
    chat_id: int | None = None
    langfuse_trace_id: str | None = None
    cost_usd: float
    tokens_in: int
    tokens_out: int
    error: dict[str, Any] | None = None
    model: str | None = None


class TickResponse(BaseModel):
    """Outcome summary for one ``POST /automations/tick`` invocation.

    ``enqueued`` counts both leaf runs (non-fan-out automations) and
    fan-out *child* runs that landed on the queue.
    ``skipped_conflict`` counts both kinds of natural-key collisions
    (a competing tick beat us to the row). ``fan_out_parents`` counts
    fan-out parent runs (``fan_out_key='__parent__'``) the tick
    created — every fan-out automation contributes exactly one parent
    row even if zero children resolve, so this count is also "how many
    fan-out automations fired this tick."
    """

    enqueued: int
    skipped_conflict: int
    fan_out_parents: int = 0


class SiblingRunResponse(BaseModel):
    """One sibling under a fan-out parent run.

    Returned by ``GET /api/automations/runs/{run_id}/siblings``. Each
    entry carries the minimum the SiblingSwitcher needs to render a
    selector row + deep-link into the per-person chat.
    """

    run_id: str
    chat_id: int | None = None
    fan_out_context: dict[str, Any] | None = None
    status: str
    is_parent: bool = False


class RunNowResponse(BaseModel):
    run_id: str
    enqueued: bool


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _ensure_enabled() -> None:
    if not get_settings().AUTOMATIONS_ENABLED:
        raise HTTPException(503, "Automations are disabled")


def _automation_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "automation_repo", None)
    if repo is None:
        raise HTTPException(503, "Automations repo not available")
    return repo


def _run_repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "automation_run_repo", None)
    if repo is None:
        raise HTTPException(503, "Automation run repo not available")
    return repo


def _queue_manager(request: Request) -> Any:
    qm = getattr(_ctx(request), "queue_manager", None)
    if qm is None:
        raise HTTPException(503, "Queue manager not available")
    return qm


def _identity_repo(request: Request) -> Any | None:
    """Return the identity-link repo if Phase 4a's bootstrap wiring is live.

    Returns ``None`` when the repo is not configured — fan-out
    automations whose source is ``notion_people_in_db`` will then
    resolve to zero children (with a warning log). Non-fan-out
    automations are unaffected.
    """
    return getattr(_ctx(request), "user_identity_link_repo", None)


def _build_notion_client_for_tick() -> NotionClient | None:
    """Best-effort Notion client construction for fan-out resolution.

    Returns ``None`` when ``NOTION_TOKEN`` is empty so a misconfigured
    deploy degrades to "no fan-out children resolved" rather than
    crashing the tick endpoint.
    """
    token = get_settings().NOTION_TOKEN
    if not token:
        return None
    return NotionClient(token=token)


def _derive_per_child_cap(
    tool_grants: dict[str, Any] | None,
    fan_out: dict[str, Any] | None,
    *,
    resolved_count: int,
) -> float | None:
    """Compute the per-child dollar cap for a fan-out parent.

    Spec §Resolution of open questions item 1 (Phase 4b):
    ``per_child_cap = dollar_cap / max(1, len(resolved))`` unless the
    automation row pinned ``fan_out.per_child_cap_usd`` explicitly.
    Returns ``None`` when the parent has no cap to propagate (in which
    case the child inherits the runner's default tool-grant cap).
    """
    if isinstance(fan_out, dict):
        explicit = fan_out.get("per_child_cap_usd")
        if isinstance(explicit, int | float) and explicit > 0:
            return float(explicit)
    if isinstance(tool_grants, dict):
        cap = tool_grants.get("dollar_cap")
        if isinstance(cap, int | float) and cap > 0:
            denom = max(1, resolved_count)
            return float(cap) / denom
    return None


def _request_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Not authenticated")
    return user


def _user_attr(user: Any, key: str) -> Any:
    return getattr(user, key, None) if not isinstance(user, dict) else user.get(key)


def _is_admin(user: Any) -> bool:
    """Thin delegate to :func:`neura.server.authz.is_admin`.

    The role it reads is the stored ``users.role``, never the unsigned
    ``X-User-Role`` header (see that module's docstring).
    """
    return is_admin(user)


def _row_to_response(row: dict[str, Any]) -> AutomationResponse:
    return AutomationResponse.model_validate(
        {
            "id": row["id"],
            "kind": row["kind"],
            "kind_version": row["kind_version"],
            "scope": row["scope"],
            "owner_user_id": row["owner_user_id"],
            "name": row["name"],
            "description": row.get("description"),
            "schedule_cron": row["schedule_cron"],
            "schedule_tz": row["schedule_tz"],
            "next_run_at": row["next_run_at"],
            "paused": row["paused"],
            "inputs": row.get("inputs") or {},
            "model_config": effective_model_config(row.get("model_config")),
            "tool_grants": row.get("tool_grants") or {},
            "fan_out": row.get("fan_out"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        },
        by_alias=True,
    )


def _extract_model(
    run_row: dict[str, Any],
    automation_row: dict[str, Any] | None = None,
) -> str | None:
    """Surface the ``model_id`` the run actually used.

    Lookup order:

    1. Anything the runner persisted on the run row itself
       (``run.model_config.model_id`` or the legacy ``run.model`` key).
       The schema does not yet have a dedicated column, but the runner
       may attach a ``model_config`` blob alongside ``cost_usd`` /
       ``tokens_in`` once NEURA-614 ships — read it defensively.
    2. The parent automation's ``model_config.model_id``.

    Returns ``None`` if neither source carries a model id.
    """
    run_model_cfg = run_row.get("model_config") or {}
    if isinstance(run_model_cfg, dict):
        model_id = run_model_cfg.get("model_id")
        if model_id:
            return str(model_id)
    legacy = run_row.get("model")
    if legacy:
        return str(legacy)
    if automation_row is not None:
        auto_cfg = automation_row.get("model_config") or {}
        if isinstance(auto_cfg, dict):
            model_id = auto_cfg.get("model_id")
            if model_id:
                return str(model_id)
    return None


def _run_to_response(
    row: dict[str, Any],
    automation_row: dict[str, Any] | None = None,
) -> AutomationRunResponse:
    return AutomationRunResponse(
        id=str(row["id"]),
        automation_id=str(row["automation_id"]),
        scheduled_for=row["scheduled_for"],
        started_at=row.get("started_at"),
        finished_at=row.get("finished_at"),
        status=row["status"],
        chat_id=row.get("chat_id"),
        langfuse_trace_id=row.get("langfuse_trace_id"),
        cost_usd=float(row.get("cost_usd") or 0),
        tokens_in=int(row.get("tokens_in") or 0),
        tokens_out=int(row.get("tokens_out") or 0),
        error=row.get("error"),
        model=_extract_model(row, automation_row),
    )


def _validate_kind_inputs(kind: str, version: int, inputs: dict[str, Any]) -> None:
    try:
        kind_cls = resolve(kind, version)
    except KeyError as exc:
        raise HTTPException(400, f"Unknown kind: {(kind, version)!r}") from exc
    try:
        kind_cls.inputs_schema.model_validate(inputs)
    except ValidationError as exc:
        raise HTTPException(422, detail=exc.errors()) from exc


# ---------------------------------------------------------------------------
# Tick endpoint — HMAC-auth, mounted at /automations/tick
# ---------------------------------------------------------------------------


_TICK_SIG_HEADER = "x-automations-tick-signature"


async def _verify_tick_signature(request: Request) -> None:
    secret = get_settings().AUTOMATIONS_TICK_SECRET
    if not secret:
        raise HTTPException(503, "Tick endpoint is not configured")
    signature_header = request.headers.get(_TICK_SIG_HEADER)
    if not signature_header:
        raise HTTPException(401, "Missing tick signature")
    body = await request.body()
    expected_hex = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    expected = f"sha256={expected_hex}"
    if not hmac.compare_digest(expected, signature_header):
        raise HTTPException(401, "Invalid tick signature")


@automations_tick_router.post(
    "/automations/tick",
    response_model=TickResponse,
)
async def tick(request: Request) -> TickResponse:
    """Advance every due automation and enqueue ``automation_runs`` rows.

    Two execution paths:

    * **Leaf automation (``fan_out IS NULL``)** — one ``automation_runs``
      row with ``fan_out_key=''`` and ``inputs_resolved`` copied from
      the parent. Enqueued onto the worker queue directly.
    * **Fan-out automation (``fan_out IS NOT NULL``)** — one parent
      run row (``fan_out_key='__parent__'``, ``status='succeeded'`` —
      the parent is a join-point with no execution), followed by N
      child rows, one per identity-linked Notion person resolved via
      :func:`resolve_fan_out`. Each child carries
      ``parent_run_id=<parent.id>``,
      ``fan_out_key='person:<notion_person_uuid>'``,
      ``fan_out_context={person_id, user_id, person_name,
      person_email}``, and an ``inputs_resolved`` with
      ``dollar_cap = parent.tool_grants.dollar_cap / max(1, len(resolved))``
      (per spec §Resolution of open questions item 1 / Phase 4b
      cost-cap propagation).

    Returns a small JSON summary so a Railway-cron log line is useful
    by itself. Failures inside the loop are caught per-row so a single
    bad automation can't poison the whole tick.
    """
    _ensure_enabled()
    await _verify_tick_signature(request)

    repo = _automation_repo(request)
    run_repo = _run_repo(request)
    queue_manager = _queue_manager(request)
    identity_repo = _identity_repo(request)

    now = datetime.now(UTC)
    enqueued = 0
    skipped_conflict = 0
    fan_out_parents = 0

    def _advance(row: dict[str, Any]) -> Any:
        """Compute new next_run_at for one row; raise ValueError on bad cron."""
        return compute_next_run_at(
            row["schedule_cron"],
            row["schedule_tz"],
            base=now,
        )

    # Atomic claim: SELECT FOR UPDATE SKIP LOCKED + UPDATE next_run_at in
    # one transaction so concurrent tick endpoints can't double-enqueue
    # the same row. Per-row cron-parse failures inside _advance are
    # swallowed by the repo so one bad schedule can't poison the batch.
    claimed_rows = await repo.claim_due_and_advance(now, _advance)

    # Build the Notion client once per tick — every fan-out automation
    # in this batch shares it, which keeps connection reuse working.
    notion_client = _build_notion_client_for_tick()

    for row in claimed_rows:
        fan_out = row.get("fan_out")
        if fan_out is None:
            # ----- Leaf path -----
            run_row = await run_repo.create(
                automation_id=str(row["id"]),
                scheduled_for=now,
                inputs_resolved=row.get("inputs") or {},
            )
            if run_row is None:
                skipped_conflict += 1
                continue
            try:
                await queue_manager.enqueue_automation_run(str(run_row["id"]))
                enqueued += 1
            except Exception:  # noqa: BLE001 - boundary
                log.warning(
                    "automation.tick.enqueue_failed",
                    run_id=str(run_row["id"]),
                    exc_info=True,
                )
            continue

        # ----- Fan-out path -----
        # 1. Land the parent run row first so children can reference it.
        parent_row = await run_repo.create(
            automation_id=str(row["id"]),
            scheduled_for=now,
            fan_out_key="__parent__",
            inputs_resolved=row.get("inputs") or {},
        )
        if parent_row is None:
            # Lost the race to a competing tick — every child for this
            # (automation_id, scheduled_for) belongs to the other tick.
            skipped_conflict += 1
            continue
        parent_id = str(parent_row["id"])
        fan_out_parents += 1
        # Mark the parent terminal immediately — it's a join point,
        # never executed by the worker. The runner skips terminal rows
        # so even an accidental enqueue is harmless, but we don't
        # enqueue.
        try:
            await run_repo.update_status(
                parent_id,
                status="succeeded",
                started_at=now,
                finished_at=now,
            )
        except Exception:  # noqa: BLE001 - boundary
            log.warning(
                "automation.tick.parent_status_failed",
                run_id=parent_id,
                exc_info=True,
            )

        # 2. Resolve the fan-out target list. Identity-repo absence is
        #    a soft failure — the parent row stays as the audit trail.
        if identity_repo is None:
            log.warning(
                "automation.tick.identity_repo_missing",
                automation_id=str(row["id"]),
            )
            continue
        try:
            resolved = await resolve_fan_out(
                row,
                notion_client=notion_client,
                identity_repo=identity_repo,
            )
        except Exception:  # noqa: BLE001 - resolver boundary
            log.warning(
                "automation.tick.fan_out_resolve_failed",
                automation_id=str(row["id"]),
                exc_info=True,
            )
            continue

        # 3. Derive the per-child cap once for this fan-out.
        per_child_cap = _derive_per_child_cap(
            row.get("tool_grants"),
            fan_out,
            resolved_count=len(resolved),
        )

        # 4. Spawn one child per resolved person. Concurrency is bounded
        #    at the worker level (arq's concurrency setting); the tick
        #    spawns all children without throttling.
        base_inputs = row.get("inputs") or {}
        for person in resolved:
            child_inputs: dict[str, Any] = dict(base_inputs)
            if per_child_cap is not None:
                child_inputs["dollar_cap"] = per_child_cap
            child = await run_repo.create(
                automation_id=str(row["id"]),
                scheduled_for=now,
                fan_out_key=f"person:{person['person_id']}",
                parent_run_id=parent_id,
                fan_out_context={
                    "person_id": person["person_id"],
                    "user_id": person["user_id"],
                    "person_name": person.get("person_name"),
                    "person_email": person.get("person_email"),
                },
                inputs_resolved=child_inputs,
            )
            if child is None:
                skipped_conflict += 1
                continue
            try:
                await queue_manager.enqueue_automation_run(str(child["id"]))
                enqueued += 1
            except Exception:  # noqa: BLE001 - boundary
                log.warning(
                    "automation.tick.enqueue_failed",
                    run_id=str(child["id"]),
                    exc_info=True,
                )

    return TickResponse(
        enqueued=enqueued,
        skipped_conflict=skipped_conflict,
        fan_out_parents=fan_out_parents,
    )


# ---------------------------------------------------------------------------
# CRUD — bearer-auth
# ---------------------------------------------------------------------------


@automations_router.post("", response_model=AutomationResponse, status_code=201)
async def create_automation(
    request: Request,
    body: AutomationCreate,
) -> AutomationResponse:
    """Create a new automation row.

    Server validates ``body.inputs`` against the kind's ``inputs_schema``
    (defense in depth — the frontend builds its form from the same
    schema). Org-scope creates require admin per spec.
    """
    _ensure_enabled()
    user = _request_user(request)
    if body.scope == "org" and not _is_admin(user):
        raise HTTPException(403, "Org-scope automations require admin")
    if body.scope not in ("org", "user"):
        raise HTTPException(422, "scope must be 'org' or 'user'")

    _validate_kind_inputs(body.kind, body.kind_version, body.inputs)
    kind_cls = resolve(body.kind, body.kind_version)
    schedule_cron = body.schedule_cron or kind_cls.default_schedule_cron
    schedule_tz = body.schedule_tz or kind_cls.default_schedule_tz
    try:
        next_at = initial_next_run_at(schedule_cron, schedule_tz)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    model_config_value = (
        body.model_config_payload.model_dump() if body.model_config_payload else None
    ) or kind_cls.default_model_config.model_dump()
    tool_grants_value = (
        body.tool_grants.model_dump() if body.tool_grants else None
    ) or kind_cls.default_tool_grants.model_dump()

    owner_user_id = str(_user_attr(user, "id") or "")

    repo = _automation_repo(request)
    row = await repo.create(
        kind=body.kind,
        kind_version=body.kind_version,
        scope=body.scope,
        owner_user_id=owner_user_id,
        name=body.name,
        schedule_cron=schedule_cron,
        schedule_tz=schedule_tz,
        next_run_at=next_at,
        model_config=model_config_value,
        tool_grants=tool_grants_value,
        inputs=body.inputs,
        description=body.description,
        fan_out=body.fan_out,
        paused=body.paused,
    )
    return _row_to_response(row)


@automations_router.get("", response_model=list[AutomationResponse])
async def list_automations(
    request: Request,
    scope: str | None = Query(default=None),
    paused: bool | None = Query(default=None),
) -> list[AutomationResponse]:
    """List automations visible to the calling user.

    ``scope='org'`` rows are visible to every authenticated user.
    ``scope='user'`` rows are visible only to the owner. Non-admins
    therefore see (a) all org rows + (b) their own user rows; admins
    see everything.
    """
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    user_id = str(_user_attr(user, "id") or "")
    rows = await repo.list(
        scope=scope,
        owner_user_id=(None if _is_admin(user) else user_id) if scope == "user" else None,
        paused=paused,
    )
    rows = [r for r in rows if not _is_internal_schedule_adoption(r)]
    if not _is_admin(user):
        rows = [r for r in rows if r["scope"] == "org" or str(r["owner_user_id"]) == user_id]
    return [_row_to_response(r) for r in rows]


# ---------------------------------------------------------------------------
# Static introspection routes — MUST be declared before /{automation_id}
# so FastAPI's path matcher doesn't consume them as opaque ids.
# ---------------------------------------------------------------------------


# Re-export the global defaults for parity with the frontend prefill
# (not currently consumed but harmless to expose for diagnostics).
_GLOBAL_DEFAULT_MODEL = default_model_config()
_GLOBAL_DEFAULT_TOOL_GRANTS = default_tool_grants()


@automations_router.get(
    "/_kinds",
    summary="List registered kinds — debug only.",
)
async def list_kinds_endpoint() -> dict[str, Any]:
    """Surface the in-process registry for operator diagnostics.

    Not part of the spec'd surface — useful to confirm a newly shipped
    kind registered correctly without poking pgcli.
    """
    _ensure_enabled()
    return {
        "kinds": [
            {"name": name, "version": version} for (name, version) in sorted(KIND_REGISTRY.keys())
        ],
    }


@automations_router.get("/_defaults", summary="Return global defaults.")
async def global_defaults() -> dict[str, Any]:
    _ensure_enabled()
    return {
        "default_model_config": _GLOBAL_DEFAULT_MODEL.model_dump(),
        "default_tool_grants": _GLOBAL_DEFAULT_TOOL_GRANTS.model_dump(),
    }


@automations_router.get(
    "/_defaults/{kind}/{version}",
    summary="Return defaults for a kind so the create form can prefill.",
)
async def kind_defaults(kind: str, version: int) -> dict[str, Any]:
    """Return the kind's default model config + tool grants + cron.

    The frontend uses this on the create page to prefill the form
    without having to know the canonical defaults.
    """
    _ensure_enabled()
    try:
        kind_cls = resolve(kind, version)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "kind": kind,
        "version": version,
        "default_model_config": kind_cls.default_model_config.model_dump(),
        "default_tool_grants": kind_cls.default_tool_grants.model_dump(),
        "default_schedule_cron": kind_cls.default_schedule_cron,
        "default_schedule_tz": kind_cls.default_schedule_tz,
        "inputs_schema": kind_cls.inputs_schema.model_json_schema(),
    }


@automations_router.get("/{automation_id}", response_model=AutomationResponse)
async def get_automation(request: Request, automation_id: str) -> AutomationResponse:
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    row = await repo.get(automation_id)
    if not row:
        raise HTTPException(404, "Not found")
    if _is_internal_schedule_adoption(row):
        raise HTTPException(404, "Not found")
    _require_visibility(user, row)
    return _row_to_response(row)


@automations_router.patch("/{automation_id}", response_model=AutomationResponse)
async def patch_automation(
    request: Request,
    automation_id: str,
    body: AutomationPatch,
) -> AutomationResponse:
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    row = await repo.get(automation_id)
    if not row:
        raise HTTPException(404, "Not found")
    _require_edit(user, row)
    if _is_internal_schedule_adoption(row):
        raise HTTPException(403, "Adopted schedule rows are managed by schedule adoption controls")

    updates: dict[str, Any] = {}
    if body.name is not None:
        updates["name"] = body.name
    if body.description is not None:
        updates["description"] = body.description
    if body.paused is not None:
        updates["paused"] = body.paused
    if body.schedule_cron is not None:
        updates["schedule_cron"] = body.schedule_cron
    if body.schedule_tz is not None:
        updates["schedule_tz"] = body.schedule_tz
    if body.model_config_payload is not None:
        updates["model_config"] = body.model_config_payload.model_dump()
    if body.tool_grants is not None:
        updates["tool_grants"] = body.tool_grants.model_dump()
    if body.inputs is not None:
        _validate_kind_inputs(row["kind"], int(row["kind_version"]), body.inputs)
        updates["inputs"] = body.inputs

    # Recompute next_run_at when schedule changes.
    if "schedule_cron" in updates or "schedule_tz" in updates:
        try:
            updates["next_run_at"] = initial_next_run_at(
                updates.get("schedule_cron") or row["schedule_cron"],
                updates.get("schedule_tz") or row["schedule_tz"],
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    updated = await repo.update(automation_id, **updates)
    if updated is None:
        raise HTTPException(404, "Not found")
    return _row_to_response(updated)


@automations_router.post(
    "/{automation_id}/run",
    response_model=RunNowResponse,
    status_code=202,
)
async def run_now(request: Request, automation_id: str) -> RunNowResponse:
    """Synthesize an ``automation_runs`` row with ``scheduled_for=now`` and enqueue it.

    Permission posture matches edit (admin OR owner). The endpoint
    returns 202 because the run executes asynchronously; the caller
    polls ``GET /automations/runs/{run_id}`` for status.
    """
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    run_repo = _run_repo(request)
    queue_manager = _queue_manager(request)

    row = await repo.get(automation_id)
    if not row:
        raise HTTPException(404, "Not found")
    _require_edit(user, row)
    if _is_internal_schedule_adoption(row):
        raise HTTPException(
            403,
            "Adopted schedule rows are not runnable through the generic automation API",
        )

    now = datetime.now(UTC)
    run_row = await run_repo.create(
        automation_id=automation_id,
        scheduled_for=now,
        inputs_resolved=row.get("inputs") or {},
    )
    if run_row is None:
        # The natural key collision is unlikely on a manual click
        # (clock has minute-precision ties only) but possible — surface
        # a 409 so the UI can offer to retry next minute.
        raise HTTPException(
            409,
            "A run with that timestamp already exists — try again shortly.",
        )
    run_id = str(run_row["id"])
    enqueued = False
    try:
        await queue_manager.enqueue_automation_run(run_id)
        enqueued = True
    except Exception:  # noqa: BLE001 - boundary
        log.warning("automation.run_now.enqueue_failed", run_id=run_id, exc_info=True)
    return RunNowResponse(run_id=run_id, enqueued=enqueued)


def _is_internal_schedule_adoption(row: dict[str, Any]) -> bool:
    return str(row.get("kind") or "") == _INTERNAL_PENDING_ADOPTION_KIND


@automations_router.get(
    "/{automation_id}/runs",
    response_model=list[AutomationRunResponse],
)
async def list_runs(
    request: Request,
    automation_id: str,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[AutomationRunResponse]:
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    run_repo = _run_repo(request)

    automation = await repo.get(automation_id)
    if not automation:
        raise HTTPException(404, "Not found")
    if _is_internal_schedule_adoption(automation):
        raise HTTPException(404, "Not found")
    _require_visibility(user, automation)
    rows = await run_repo.list_for_automation(automation_id, limit=limit)
    return [_run_to_response(r, automation) for r in rows]


@automations_router.get(
    "/runs/{run_id}/siblings",
    response_model=list[SiblingRunResponse],
)
async def list_run_siblings(
    request: Request,
    run_id: str,
) -> list[SiblingRunResponse]:
    """Return the parent + sibling fan-out runs for a fan-out child.

    Phase 4b (NEURA-615): powers the admin-only ``SiblingSwitcher`` at
    the top of any fan-out chat. The selector lists the parent join
    point plus every sibling so the admin can switch between
    per-person briefs without leaving the chat view.

    Visibility uses the same rule as ``GET /runs/{run_id}``: org-scope
    runs are visible to every authenticated user, user-scope is owner
    or admin only. The component itself is hidden in the UI for
    non-admins; the route still enforces the parent automation's
    visibility so a curious client can't snoop on user-scope siblings.

    Returns ``[]`` for a leaf (non-fan-out) run — the SiblingSwitcher
    component never mounts in that case.
    """
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    run_repo = _run_repo(request)

    run = await run_repo.get(run_id)
    if not run:
        raise HTTPException(404, "Not found")
    automation = await repo.get(str(run["automation_id"]))
    if automation is not None:
        if _is_internal_schedule_adoption(automation):
            raise HTTPException(404, "Not found")
        _require_visibility(user, automation)

    rows = await run_repo.list_siblings(run_id)
    out: list[SiblingRunResponse] = []
    for r in rows:
        out.append(
            SiblingRunResponse(
                run_id=str(r["id"]),
                chat_id=r.get("chat_id"),
                fan_out_context=r.get("fan_out_context"),
                status=str(r["status"]),
                is_parent=r.get("parent_run_id") is None
                and str(r.get("fan_out_key") or "") == "__parent__",
            )
        )
    return out


@automations_router.get(
    "/runs/{run_id}",
    response_model=AutomationRunResponse,
)
async def get_run(request: Request, run_id: str) -> AutomationRunResponse:
    _ensure_enabled()
    user = _request_user(request)
    repo = _automation_repo(request)
    run_repo = _run_repo(request)

    run = await run_repo.get(run_id)
    if not run:
        raise HTTPException(404, "Not found")
    automation = await repo.get(str(run["automation_id"]))
    if automation is not None:
        if _is_internal_schedule_adoption(automation):
            raise HTTPException(404, "Not found")
        _require_visibility(user, automation)
    return _run_to_response(run, automation)


# ---------------------------------------------------------------------------
# Permission helpers
# ---------------------------------------------------------------------------


def _require_visibility(user: Any, row: dict[str, Any]) -> None:
    """Raise 403 if ``user`` cannot read ``row``."""
    if _is_admin(user):
        return
    if row["scope"] == "org":
        return
    if str(row["owner_user_id"]) == str(_user_attr(user, "id") or ""):
        return
    raise HTTPException(403, "Not authorized for this automation")


def _require_edit(user: Any, row: dict[str, Any]) -> None:
    """Raise 403 if ``user`` cannot mutate ``row``.

    Spec §Resolution of open questions item 7: org-scope edit needs
    admin OR owner; user-scope edit is owner-only.
    """
    is_admin = _is_admin(user)
    is_owner = str(row["owner_user_id"]) == str(_user_attr(user, "id") or "")
    if row["scope"] == "org" and (is_admin or is_owner):
        return
    if row["scope"] == "user" and is_owner:
        return
    raise HTTPException(403, "Not authorized to edit this automation")
