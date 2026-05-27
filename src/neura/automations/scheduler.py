"""Cron advancement helpers for the automation tick endpoint.

Spec §Resolution of open questions item 6: per-automation
``schedule_tz`` is an IANA-tz string. ``next_run_at`` is always stored
as UTC; we compute the next instant in the automation's local timezone
via ``croniter`` and convert back to UTC for persistence.

The tick endpoint loop itself lives in
:mod:`neura.server.api_automations` — this module exposes the pure
helpers so they can be unit-tested without a FastAPI client.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import structlog

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterable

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


__all__: Iterable[str] = (
    "compute_next_run_at",
    "initial_next_run_at",
)
