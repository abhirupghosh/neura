"""Tests for :mod:`neura.automations.scheduler`.

Covers the cron-advancement helpers used by the tick endpoint per spec
§Resolution of open questions item 6.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from neura.automations.scheduler import compute_next_run_at, initial_next_run_at


class TestComputeNextRunAtUTC:
    def test_daily_9am_in_utc(self) -> None:
        """``0 9 * * *`` UTC from 08:59 UTC → 09:00 UTC same day."""
        base = datetime(2026, 5, 27, 8, 59, tzinfo=UTC)
        next_at = compute_next_run_at("0 9 * * *", "UTC", base=base)
        assert next_at == datetime(2026, 5, 27, 9, 0, tzinfo=UTC)

    def test_strictly_greater_than_base(self) -> None:
        """At exactly 09:00 UTC the next fire is the following day."""
        base = datetime(2026, 5, 27, 9, 0, tzinfo=UTC)
        next_at = compute_next_run_at("0 9 * * *", "UTC", base=base)
        # croniter get_next is strict — must move to *next* matching instant.
        assert next_at > base
        assert next_at == datetime(2026, 5, 28, 9, 0, tzinfo=UTC)

    def test_naive_base_is_treated_as_utc(self) -> None:
        base = datetime(2026, 5, 27, 8, 59)  # naive
        next_at = compute_next_run_at("0 9 * * *", "UTC", base=base)
        assert next_at == datetime(2026, 5, 27, 9, 0, tzinfo=UTC)


class TestComputeNextRunAtTimezone:
    def test_la_local_9am_during_pdt(self) -> None:
        """``0 9 * * *`` in America/Los_Angeles from 16:00 UTC (≈9am PDT).

        On 2026-05-27 LA is in PDT (UTC-7), so 9am LA local = 16:00 UTC.
        Anchoring slightly before that instant means the next fire is
        the SAME LA-local 9am, i.e. 16:00 UTC.
        """
        # Anchor at 15:59 UTC (== 08:59 LA-local on a PDT day).
        base = datetime(2026, 5, 27, 15, 59, tzinfo=UTC)
        next_at = compute_next_run_at("0 9 * * *", "America/Los_Angeles", base=base)
        # 09:00 LA local == 16:00 UTC during PDT.
        assert next_at == datetime(2026, 5, 27, 16, 0, tzinfo=UTC)

    def test_returns_utc_aware_datetime(self) -> None:
        base = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
        next_at = compute_next_run_at("0 9 * * *", "America/New_York", base=base)
        assert next_at.tzinfo is not None
        # UTC offset must be exactly zero — the helper returns UTC even
        # though the schedule was tz-local.
        assert next_at.utcoffset() == timedelta(0)


class TestComputeNextRunAtDST:
    def test_walks_past_spring_forward(self) -> None:
        """DST jump: 2026-03-08 02:00 NY skips ahead to 03:00 — daily
        9am must still land on 09:00 NY local (== 13:00 UTC after DST,
        14:00 before).
        """
        # Anchor a few minutes before the transition (just before 7am UTC = 2am NY).
        # We want the next 09:00 NY local. After spring-forward that is
        # 09:00 EDT = 13:00 UTC.
        base = datetime(2026, 3, 8, 6, 59, tzinfo=UTC)
        next_at = compute_next_run_at("0 9 * * *", "America/New_York", base=base)
        # Should land on 13:00 UTC (EDT 9am) the same day.
        assert next_at == datetime(2026, 3, 8, 13, 0, tzinfo=UTC)

    def test_fall_back_is_handled(self) -> None:
        """At fall-back the 01:00–02:00 hour repeats — croniter picks one valid instant."""
        # 2026-11-01 is the US fall-back day.
        base = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
        next_at = compute_next_run_at("0 9 * * *", "America/New_York", base=base)
        # 09:00 NY local on the fall-back day is EST (UTC-5) since the
        # transition is at 2am, well before 9am. So 09:00 EST = 14:00 UTC.
        assert next_at == datetime(2026, 11, 1, 14, 0, tzinfo=UTC)


class TestInitialNextRunAt:
    def test_honours_explicit_now(self) -> None:
        explicit_now = datetime(2026, 5, 27, 8, 59, tzinfo=UTC)
        next_at = initial_next_run_at("0 9 * * *", "UTC", now=explicit_now)
        assert next_at == datetime(2026, 5, 27, 9, 0, tzinfo=UTC)

    def test_defaults_now_to_wall_clock(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Sanity-check the default-arg path runs and returns a UTC-aware
        # future datetime.
        next_at = initial_next_run_at("* * * * *", "UTC")
        assert next_at.tzinfo is not None
        # Must be in the future (or current minute) — never before now.
        assert next_at >= datetime.now(UTC) - timedelta(seconds=1)

    def test_tz_arg_threaded_through(self) -> None:
        explicit_now = datetime(2026, 5, 27, 15, 59, tzinfo=UTC)
        next_at = initial_next_run_at("0 9 * * *", "America/Los_Angeles", now=explicit_now)
        # Sanity-check the result is actually 9am in LA.
        la = next_at.astimezone(ZoneInfo("America/Los_Angeles"))
        assert (la.hour, la.minute) == (9, 0)


class TestErrors:
    def test_invalid_cron_raises_value_error(self) -> None:
        base = datetime(2026, 5, 27, 9, 0, tzinfo=UTC)
        with pytest.raises(ValueError, match="Invalid cron expression"):
            compute_next_run_at("not a cron string", "UTC", base=base)

    def test_unknown_tz_raises_value_error(self) -> None:
        base = datetime(2026, 5, 27, 9, 0, tzinfo=UTC)
        with pytest.raises(ValueError, match="Unknown IANA timezone"):
            compute_next_run_at("0 9 * * *", "Not/A_Real_Zone", base=base)
