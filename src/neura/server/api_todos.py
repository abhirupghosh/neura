"""FastAPI routes for the web to-do list (project 016 — Neura To-Do Layer).

The Slack confirm loop and the hosted to-do MCP write surface already live
elsewhere (``server/todo_confirm.py`` + ``todo/todo_mcp.py``). This module adds
the thin **HTTP read/write surface the web dashboard talks to** through the
Next.js ``/api/proxy/*`` shim: the owner's open commitments (with due dates +
source backlinks) and the handful of mutations the list UI needs (create,
complete, snooze, set-due, dismiss).

Owner-scoping (spec premise #5) is non-negotiable and enforced at the
repository layer: every call resolves the caller via
:func:`get_current_user_id` and threads that id into the owner-gated
``TodoRepository`` methods. There is no un-scoped read or write path — a
caller can only ever touch their own rows, so one user's list can never
surface or mutate another user's commitments. A mutation against an
unknown-or-foreign id returns ``404`` (the repo no-ops and returns ``None``),
never a leak.

Routes (all under ``/api/todos``, bearer-auth + rate-limited):

* ``GET    /api/todos``                  — list the owner's open to-dos.
* ``POST   /api/todos``                  — create a manual to-do.
* ``GET    /api/todos/{todo_id}``        — one to-do + its source backlinks.
* ``POST   /api/todos/{todo_id}/complete`` — mark done.
* ``POST   /api/todos/{todo_id}/snooze``   — defer until a timestamp.
* ``POST   /api/todos/{todo_id}/due``      — set/clear the due date.
* ``POST   /api/todos/{todo_id}/dismiss``  — dismiss.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.dependencies import get_current_user_id

log = structlog.get_logger(__name__)

todos_router = APIRouter(
    prefix="/api/todos",
    tags=["todos"],
    dependencies=[Depends(rate_limit_dependency), Depends(api_auth_dependency)],
)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class TodoSourceResponse(BaseModel):
    """One provenance row — the deep-link backlink the web list renders.

    ``source_ref`` is the deep link back to the origin (e.g. a Slack
    permalink) that the list UI turns into a clickable "open source" pill.
    """

    id: str
    source_type: str
    source_ref: str | None = None
    raw_excerpt: str | None = None
    captured_via: str | None = None
    captured_at: datetime


class TodoResponse(BaseModel):
    """A single to-do, flattened for the web list.

    ``priority_score`` is the repository's read-time fold over
    ``todo_priority_factors`` (``None`` when the item has no factors) and is
    surfaced as a float so the browser never has to parse a Decimal.
    ``sources`` is populated on the detail route and on list rows so the UI
    can render source backlinks without a second round-trip.
    """

    id: str
    title: str
    notes: str | None = None
    status: str
    due_at: datetime | None = None
    due_is_inferred: bool = False
    defer_until: datetime | None = None
    priority_score: float | None = None
    confidence: float | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    sources: list[TodoSourceResponse] = Field(default_factory=list)


class TodoCreate(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    notes: str | None = None
    due_at: datetime | None = None


class TodoSnooze(BaseModel):
    defer_until: datetime


class TodoSetDue(BaseModel):
    """Set the due date.

    ``due_at`` is required (non-nullable): the repo records an ``edited``
    event whose payload carries the new timestamp, so there is no
    "clear the due date" path in v1 — the UI only POSTs here when the user
    picks a concrete date.
    """

    due_at: datetime


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _todo_repo(request: Request) -> Any:
    repo = getattr(getattr(request.app.state, "ctx", None), "todo_repo", None)
    if repo is None:
        raise HTTPException(503, "To-do storage is not configured")
    return repo


def _as_float(value: Any) -> float | None:
    """Normalize a ``Decimal``/int/float/``None`` to ``float | None``.

    Booleans are rejected so a stray ``True`` never reads as ``1.0`` — the
    same guard the brief kind applies when folding ``priority_score``.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal | int | float):
        return float(value)
    return None


def _source_to_response(row: dict[str, Any]) -> TodoSourceResponse:
    return TodoSourceResponse(
        id=str(row.get("id") or ""),
        source_type=str(row.get("source_type") or ""),
        source_ref=row.get("source_ref"),
        raw_excerpt=row.get("raw_excerpt"),
        captured_via=row.get("captured_via"),
        captured_at=row["captured_at"],
    )


def _todo_to_response(
    row: dict[str, Any], *, sources: list[dict[str, Any]] | None = None
) -> TodoResponse:
    return TodoResponse(
        id=str(row.get("id") or ""),
        title=str(row.get("title") or ""),
        notes=row.get("notes"),
        status=str(row.get("status") or ""),
        due_at=row.get("due_at"),
        due_is_inferred=bool(row.get("due_is_inferred")),
        defer_until=row.get("defer_until"),
        priority_score=_as_float(row.get("priority_score")),
        confidence=_as_float(row.get("confidence")),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        completed_at=row.get("completed_at"),
        sources=[_source_to_response(s) for s in (sources or [])],
    )


async def _require_owned(repo: Any, todo_id: str, owner_user_id: str) -> dict[str, Any]:
    """Return the owned to-do or raise 404.

    The repo's owner-scoped ``get`` returns ``None`` for both an unknown id
    and a foreign-owned row, so the 404 never distinguishes the two (no
    existence oracle across owners).
    """
    row = await repo.get(todo_id, owner_user_id=owner_user_id)
    if row is None:
        raise HTTPException(404, "To-do not found")
    return row


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@todos_router.get("", response_model=list[TodoResponse])
async def list_todos(
    request: Request,
    status: str | None = Query(default=None),
    include_terminal: bool = Query(default=False),
) -> list[TodoResponse]:
    """List the calling owner's to-dos, newest first, priority-folded.

    Terminal rows (``done`` / ``dismissed``) are excluded unless
    ``include_terminal`` is set or an explicit terminal ``status`` is asked
    for — the repository owns that rule. Each row carries its source
    backlinks so the list can render "open source" pills inline.
    """
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    rows = await repo.list_todos(
        owner_user_id=owner_user_id,
        status=status,
        include_terminal=include_terminal,
    )
    out: list[TodoResponse] = []
    for row in rows:
        sources = await repo.list_sources(str(row["id"]), owner_user_id=owner_user_id)
        out.append(_todo_to_response(row, sources=sources))
    return out


@todos_router.post("", response_model=TodoResponse, status_code=201)
async def create_todo(request: Request, body: TodoCreate) -> TodoResponse:
    """Create a manual to-do (genesis ``captured`` event → ``active``)."""
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    row = await repo.create_todo(
        owner_user_id=owner_user_id,
        title=body.title,
        event_kind="captured",
        actor="user",
        actor_user_id=owner_user_id,
        notes=body.notes,
        due_at=body.due_at,
        source={"source_type": "manual", "captured_via": "web"},
    )
    sources = await repo.list_sources(str(row["id"]), owner_user_id=owner_user_id)
    return _todo_to_response(row, sources=sources)


@todos_router.get("/{todo_id}", response_model=TodoResponse)
async def get_todo(request: Request, todo_id: str) -> TodoResponse:
    """Return one owned to-do plus its source backlinks."""
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    row = await _require_owned(repo, todo_id, owner_user_id)
    sources = await repo.list_sources(todo_id, owner_user_id=owner_user_id)
    return _todo_to_response(row, sources=sources)


@todos_router.post("/{todo_id}/complete", response_model=TodoResponse)
async def complete_todo(request: Request, todo_id: str) -> TodoResponse:
    """Mark an owned to-do done (``completed`` event, actor=user)."""
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    row = await repo.complete(
        todo_id, owner_user_id=owner_user_id, actor="user", actor_user_id=owner_user_id
    )
    if row is None:
        raise HTTPException(404, "To-do not found")
    sources = await repo.list_sources(todo_id, owner_user_id=owner_user_id)
    return _todo_to_response(row, sources=sources)


@todos_router.post("/{todo_id}/snooze", response_model=TodoResponse)
async def snooze_todo(request: Request, todo_id: str, body: TodoSnooze) -> TodoResponse:
    """Defer an owned to-do until ``defer_until`` (``snoozed`` event)."""
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    row = await repo.snooze(
        todo_id,
        owner_user_id=owner_user_id,
        actor_user_id=owner_user_id,
        defer_until=body.defer_until,
    )
    if row is None:
        raise HTTPException(404, "To-do not found")
    sources = await repo.list_sources(todo_id, owner_user_id=owner_user_id)
    return _todo_to_response(row, sources=sources)


@todos_router.post("/{todo_id}/due", response_model=TodoResponse)
async def set_due(request: Request, todo_id: str, body: TodoSetDue) -> TodoResponse:
    """Set the owner-supplied due date (``edited`` event, authoritative)."""
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    row = await repo.edit_due(
        todo_id,
        owner_user_id=owner_user_id,
        actor_user_id=owner_user_id,
        due_at=body.due_at,
    )
    if row is None:
        raise HTTPException(404, "To-do not found")
    sources = await repo.list_sources(todo_id, owner_user_id=owner_user_id)
    return _todo_to_response(row, sources=sources)


@todos_router.post("/{todo_id}/dismiss", response_model=TodoResponse)
async def dismiss_todo(request: Request, todo_id: str) -> TodoResponse:
    """Dismiss an owned to-do (``dismissed`` event, actor=user)."""
    owner_user_id = get_current_user_id(request)
    repo = _todo_repo(request)
    row = await repo.dismiss(
        todo_id, owner_user_id=owner_user_id, actor="user", actor_user_id=owner_user_id
    )
    if row is None:
        raise HTTPException(404, "To-do not found")
    sources = await repo.list_sources(todo_id, owner_user_id=owner_user_id)
    return _todo_to_response(row, sources=sources)


def register_todos_api(app: Any) -> None:
    """Mount the to-do HTTP read/write router on the app."""
    app.include_router(todos_router)
