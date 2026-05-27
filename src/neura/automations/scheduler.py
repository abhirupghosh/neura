"""Cron advancement + fan-out resolution helpers for the automation tick.

Spec §Resolution of open questions item 6: per-automation
``schedule_tz`` is an IANA-tz string. ``next_run_at`` is always stored
as UTC; we compute the next instant in the automation's local timezone
via ``croniter`` and convert back to UTC for persistence.

Spec §Resolution of open questions item 1 (Phase 4b, NEURA-615): fan-out
resolution turns an automation's ``fan_out`` JSONB column into a list
of ``(person_id, user_id, person_name, person_email)`` tuples. The
resolver is pure-ish — it queries Notion + the identity link repo and
returns the resolved entries; row creation is the tick endpoint's job.
Bounded concurrency (default semaphore = 8) is enforced at the worker
level (arq concurrency control); the tick endpoint enqueues every
child without throttling.

The tick endpoint loop itself lives in
:mod:`neura.server.api_automations` — this module exposes the pure
helpers so they can be unit-tested without a FastAPI client.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterable

    from neura.db.repositories.user_identity_link_repo import UserIdentityLinkRepository
    from neura.notion.client import NotionClient

log = structlog.get_logger(__name__)


def _to_aware_utc(value: datetime) -> datetime:
    """Return ``value`` as a UTC-aware datetime (naive inputs are assumed UTC)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def compute_next_run_at(
    schedule_cron: str,
    schedule_tz: str,
    *,
    base: datetime,
) -> datetime:
    """Advance ``base`` to the next cron-matching instant in ``schedule_tz``.

    ``base`` is the "now" used to anchor the search — typically the
    current wall-clock at tick time. The returned datetime is timezone-
    aware UTC.

    DST handling follows ``croniter``'s default behaviour: a daily-9am
    schedule whose 9am falls into a non-existent DST hour picks the
    next valid instant. The spec calls this out under §Resolution of
    open questions item 6.

    Raises :class:`ValueError` for an unparseable cron string or an
    unknown IANA tz. Callers (the tick endpoint) catch + skip the row
    rather than crashing the whole tick.
    """
    # Local imports — both are stdlib-or-direct-dependency but we keep
    # them lazy so this module's import cost stays near zero.
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from croniter import croniter

    try:
        tz = ZoneInfo(schedule_tz)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown IANA timezone: {schedule_tz!r}") from exc

    base_aware = _to_aware_utc(base)
    base_local = base_aware.astimezone(tz)

    # croniter returns naive datetimes in the base's tz; re-attach the
    # tz before converting back to UTC for storage.
    try:
        iterator = croniter(schedule_cron, base_local)
    except Exception as exc:  # croniter raises various ValueErrors
        raise ValueError(f"Invalid cron expression: {schedule_cron!r}") from exc

    next_local_naive: datetime = iterator.get_next(datetime)
    if next_local_naive.tzinfo is None:
        next_local = next_local_naive.replace(tzinfo=tz)
    else:
        next_local = next_local_naive.astimezone(tz)
    return next_local.astimezone(UTC)


def initial_next_run_at(
    schedule_cron: str,
    schedule_tz: str,
    *,
    now: datetime | None = None,
) -> datetime:
    """Compute the first ``next_run_at`` for a newly-created automation.

    The contract is "fire on the next matching instant after now," not
    "fire now even if the cron also matches the current minute." Using
    ``compute_next_run_at`` directly already has this property — croniter's
    ``get_next`` is strict greater-than — so this is just a named alias
    that defaults ``now`` to wall-clock UTC.
    """
    return compute_next_run_at(
        schedule_cron,
        schedule_tz,
        base=now or datetime.now(UTC),
    )


# ---------------------------------------------------------------------------
# Fan-out resolver (Phase 4b — NEURA-615)
# ---------------------------------------------------------------------------


# Notion's ``databases.query`` page-size cap is 100; we drive pagination
# manually through ``next_cursor``. ``_FANOUT_DB_PAGE_SIZE`` is the
# per-page request size; ``_FANOUT_DB_MAX_PAGES`` is a defensive bound
# that lets the resolver bail before a misconfigured DB drags the tick
# endpoint into a runaway scan. A real "Product Meetings" database is
# O(10²) rows in the lookback window — this gives multi-orders-of-mag
# headroom while still terminating.
_FANOUT_DB_PAGE_SIZE = 100
_FANOUT_DB_MAX_PAGES = 50


def _strategy(fan_out: dict[str, Any]) -> str:
    """Return ``fan_out['strategy']`` with a sensible default."""
    return str(fan_out.get("strategy") or "for_each")


def _source(fan_out: dict[str, Any]) -> str:
    """Return ``fan_out['source']`` for the resolver dispatch."""
    return str(fan_out.get("source") or "notion_people_in_db")


def _extract_people_from_page(page: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract the People property of a single Notion DB page.

    Notion's API returns the ``People`` property as
    ``properties[<name>] = {"type": "people", "people": [{"id", "name", ...}]}``.
    The property name is configurable per database — we scan all
    properties and return every value whose ``type == 'people'``. This
    is robust against renames ("Attendees", "Participants", "People")
    without a kind-level config knob.

    Returns a list of ``{id, name, email}`` dicts. Bots (no ``type ==
    'person'``) are filtered out so the resolver never tries to look
    them up in the identity-link table.
    """
    out: list[dict[str, Any]] = []
    properties = page.get("properties") or {}
    if not isinstance(properties, dict):
        return out
    for prop in properties.values():
        if not isinstance(prop, dict):
            continue
        if prop.get("type") != "people":
            continue
        for person in prop.get("people") or []:
            if not isinstance(person, dict):
                continue
            if person.get("type") and person["type"] != "person":
                # Bots have type='bot' and no email. Skip — the resolver
                # only fan-outs to humans with a Neura identity link.
                continue
            entry = {
                "id": str(person.get("id") or ""),
                "name": person.get("name"),
                "email": _person_email(person),
            }
            if entry["id"]:
                out.append(entry)
    return out


def _person_email(person: dict[str, Any]) -> str | None:
    """Pull ``person.email`` from a Notion People entry if present."""
    payload = person.get("person")
    if isinstance(payload, dict):
        email = payload.get("email")
        if isinstance(email, str) and email:
            return email
    # Trimmed clients (our :func:`neura.notion.client._trim_user`) put
    # the email at the top level. Accept either shape.
    top_email = person.get("email")
    if isinstance(top_email, str) and top_email:
        return top_email
    return None


async def _resolve_notion_people_in_db(
    *,
    meetings_db_id: str,
    notion_client: NotionClient,
) -> list[dict[str, Any]]:
    """Walk one Notion database and return the union of People properties.

    The Phase 4b ``MeetingBrief`` kind passes
    ``inputs['meetings_db_id']`` here. We query the database without
    a filter (the per-person filter happens inside the kind) and dedup
    on Notion person UUID. Pagination is bounded by
    :data:`_FANOUT_DB_MAX_PAGES` per the resolver's tick-time budget.
    """
    seen: dict[str, dict[str, Any]] = {}
    # ``NotionClient.query_database`` returns trimmed rows that drop
    # the ``properties`` payload. For fan-out we need the People
    # property values, which means we fall back to the raw client
    # request. The trimmed-payload API is the right surface for the
    # chat tool layer; resolver-internal needs the full row.
    cursor: str | None = None
    for _ in range(_FANOUT_DB_MAX_PAGES):
        body: dict[str, Any] = {"page_size": _FANOUT_DB_PAGE_SIZE}
        if cursor:
            body["start_cursor"] = cursor
        raw = await notion_client._request(  # noqa: SLF001 - intentional reuse
            "POST",
            f"/databases/{meetings_db_id}/query",
            json=body,
        )
        for page in raw.get("results", []) or []:
            if not isinstance(page, dict):
                continue
            for person in _extract_people_from_page(page):
                pid = person["id"]
                if pid in seen:
                    # Keep the first occurrence's name/email — they're
                    # stable per-person across pages.
                    continue
                seen[pid] = person
        if not raw.get("has_more"):
            break
        cursor = raw.get("next_cursor")
        if not cursor:
            break
    return list(seen.values())


def _resolve_static_list(fan_out: dict[str, Any]) -> list[dict[str, Any]]:
    """Materialize an inline static list of Notion person entries.

    Used for tests / smoke runs where the fan-out source is hard-coded.
    Each entry must carry at minimum an ``id``; ``name`` and ``email``
    are optional. Unknown shapes are dropped silently.
    """
    raw = fan_out.get("static_list") or []
    out: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        pid = item.get("id")
        if not isinstance(pid, str) or not pid:
            continue
        out.append(
            {
                "id": pid,
                "name": item.get("name"),
                "email": item.get("email"),
            }
        )
    return out


async def resolve_fan_out(
    automation_row: dict[str, Any],
    *,
    notion_client: NotionClient | None,
    identity_repo: UserIdentityLinkRepository,
) -> list[dict[str, Any]]:
    """Resolve an automation's ``fan_out`` to a list of identity-linked persons.

    Returns one dict per resolved child run::

        {
            "person_id": str,        # Notion person UUID
            "user_id": str,          # Neura user UUID (via identity link)
            "person_name": str|None,
            "person_email": str|None,
        }

    Persons present in the source but lacking a Neura identity link are
    skipped with an ``automation.fanout.unlinked`` ``log.info``. The
    resolver never raises on "no match" — that's the empty-list signal
    the tick endpoint uses to land a parent row with zero children
    (a parent-only fan-out is still a valid run-history pin).

    Supported strategies:

    * ``strategy='for_each'`` (default), ``source='notion_people_in_db'``
      — queries the database at ``automation_row['inputs']['meetings_db_id']``
      and extracts the People-property union.
    * ``strategy='for_each'``, ``source='static_list'`` — uses
      ``automation_row['fan_out']['static_list']`` verbatim. Test path.

    Any other shape returns ``[]`` with a warning log.
    """
    fan_out = automation_row.get("fan_out")
    if not isinstance(fan_out, dict):
        return []

    strategy = _strategy(fan_out)
    if strategy != "for_each":
        log.warning(
            "automation.fanout.unsupported_strategy",
            automation_id=automation_row.get("id"),
            strategy=strategy,
        )
        return []

    source = _source(fan_out)
    if source == "static_list":
        raw_people = _resolve_static_list(fan_out)
    elif source == "notion_people_in_db":
        if notion_client is None:
            log.warning(
                "automation.fanout.notion_client_unavailable",
                automation_id=automation_row.get("id"),
            )
            return []
        meetings_db_id = (
            (automation_row.get("inputs") or {}).get("meetings_db_id")
            if isinstance(automation_row.get("inputs"), dict)
            else None
        )
        if not isinstance(meetings_db_id, str) or not meetings_db_id:
            log.warning(
                "automation.fanout.missing_meetings_db_id",
                automation_id=automation_row.get("id"),
            )
            return []
        raw_people = await _resolve_notion_people_in_db(
            meetings_db_id=meetings_db_id,
            notion_client=notion_client,
        )
    else:
        log.warning(
            "automation.fanout.unsupported_source",
            automation_id=automation_row.get("id"),
            source=source,
        )
        return []

    resolved: list[dict[str, Any]] = []
    for person in raw_people:
        person_id = person["id"]
        link = await identity_repo.lookup_by_external("notion", person_id)
        if not link:
            log.info(
                "automation.fanout.unlinked",
                automation_id=automation_row.get("id"),
                provider="notion",
                external_id=person_id,
            )
            continue
        resolved.append(
            {
                "person_id": person_id,
                "user_id": str(link["user_id"]),
                "person_name": person.get("name") or link.get("external_email"),
                "person_email": person.get("email") or link.get("external_email"),
            }
        )
    return resolved


__all__: Iterable[str] = (
    "compute_next_run_at",
    "initial_next_run_at",
    "resolve_fan_out",
)
