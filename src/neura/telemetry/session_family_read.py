"""Bounded L1 family reads shared by digest and repository attribution consumers."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

READ_STATEMENT_TIMEOUT = "60s"
STATE_FAMILY_INDEX = "ix_telemetry_session_text_state_family"
MAX_FAMILY_UNITS = 8_000
UNIT_FETCH_CHARS = 6_000


@dataclass(frozen=True)
class FamilyTextUnit:
    session_id: str
    seq: int
    speaker: str
    occurred_at: datetime | None
    text: str
    is_root: bool


@dataclass(frozen=True)
class UnitWindow:
    units: tuple[FamilyTextUnit, ...]
    unloaded: int
    unloaded_at: int | None


class FamilyRef(Protocol):
    @property
    def root_id(self) -> str: ...


@asynccontextmanager
async def bounded_read(conn: Any) -> AsyncIterator[None]:
    """A read-only transaction with the existing per-statement timeout."""
    async with conn.transaction(readonly=True):
        await conn.execute(f"SET LOCAL statement_timeout = '{READ_STATEMENT_TIMEOUT}'")
        yield


async def family_index_ready(conn: Any) -> bool:
    """Whether the family-state index exists and is valid."""
    valid = await conn.fetchval(
        "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        "WHERE c.relname = $1",
        STATE_FAMILY_INDEX,
    )
    return valid is True


async def filter_caught_up[C: FamilyRef](conn: Any, candidates: Sequence[C]) -> list[C]:
    """Keep candidates whose every member is projected through its newest event."""
    if not candidates:
        return []
    async with bounded_read(conn):
        rows = await conn.fetch(
            "SELECT st.family_root_session_id::text AS root, bool_and(st.projected_seq >= "
            "coalesce((SELECT max(e.seq) FROM telemetry_events e "
            "WHERE e.session_id = st.session_id), -1)) AS caught_up "
            "FROM telemetry_session_text_state st "
            "WHERE st.family_root_session_id = ANY($1::uuid[]) GROUP BY 1",
            [c.root_id for c in candidates],
        )
    ready = {r["root"] for r in rows if r["caught_up"]}
    return [c for c in candidates if c.root_id in ready]


UNIT_COLUMNS = (
    "t.session_id::text AS session_id, t.seq, t.speaker, t.occurred_at, "
    f"CASE WHEN length(t.text) > {UNIT_FETCH_CHARS} "
    f"THEN left(t.text, {UNIT_FETCH_CHARS * 2 // 3}) || ' […] ' || "
    f"right(t.text, {UNIT_FETCH_CHARS // 3}) ELSE t.text END AS text"
)


async def load_units(conn: Any, root_id: str, total: int) -> UnitWindow:
    """Read a bounded head/tail window within the caller's read transaction.

    The omission count and insertion position preserve the gap between the
    head and tail. SQL pre-clipping and ordering are identical for both consumers.
    """
    order = "t.occurred_at, t.session_id, t.seq, t.unit_index"
    base = (
        f"SELECT {UNIT_COLUMNS} FROM telemetry_session_text t "
        "WHERE t.family_root_session_id = $1::uuid"
    )
    unloaded, unloaded_at = 0, None
    if total <= MAX_FAMILY_UNITS:
        rows = list(await conn.fetch(f"{base} ORDER BY {order}", root_id))
    else:
        half = MAX_FAMILY_UNITS // 2
        head = list(await conn.fetch(f"{base} ORDER BY {order} LIMIT $2", root_id, half))
        desc = order.replace(",", " DESC,") + " DESC"
        tail = list(await conn.fetch(f"{base} ORDER BY {desc} LIMIT $2", root_id, half))
        rows = head + tail[::-1]
        unloaded = max(0, total - len(rows))
        unloaded_at = len(head) if unloaded else None
    units = tuple(
        FamilyTextUnit(
            session_id=r["session_id"],
            seq=int(r["seq"]),
            speaker=r["speaker"],
            occurred_at=r["occurred_at"],
            text=r["text"],
            is_root=r["session_id"] == root_id,
        )
        for r in rows
    )
    return UnitWindow(units, unloaded, unloaded_at)
