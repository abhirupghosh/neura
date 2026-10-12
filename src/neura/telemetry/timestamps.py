"""The daemon's epoch-0 placeholder timestamp, and how to keep it out of starts.

The code-telemetry daemon stamps a line that has no timestamp of its own
with the nearest timestamp in the same upload chunk, and with the unix epoch
(``1970-01-01T00:00:00Z``) when the chunk has none at all. Claude Code writes
several such lines (``mode``, ``permission-mode``, ``atis-latch``,
``bridge-session``, ``file-history-snapshot``, ``last-prompt``, ``ai-title``),
and at the start of a session they are often the whole first chunk, so most
Claude sessions ship a few epoch-0 events. Every Grok ``chat_history`` line
is one too.

Such an ``occurred_at`` says "unknown", never "1970". A session's
``started_at`` is the earliest *real* event time, so these values are left
out of it; :mod:`neura.telemetry.session_text_derivation` and
:mod:`neura.telemetry.productivity_derivation` already use the same floor.
"""

from __future__ import annotations

from datetime import UTC, datetime

#: Any ``occurred_at`` at or before this instant is the epoch-0 placeholder.
PLACEHOLDER_FLOOR = datetime(1970, 1, 2, tzinfo=UTC)

#: :data:`PLACEHOLDER_FLOOR` as a SQL literal (trusted, never caller input).
PLACEHOLDER_FLOOR_SQL = "timestamptz '1970-01-02 00:00:00+00'"

#: What the placeholder itself looks like; stored only where a NOT NULL
#: column has nothing better (``telemetry_fact_sessions.started_at``).
EPOCH_PLACEHOLDER = datetime(1970, 1, 1, tzinfo=UTC)


def is_real_time(at: datetime | None) -> bool:
    """True when ``at`` is an actual event time, not missing or the placeholder."""
    if at is None:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return at > PLACEHOLDER_FLOOR


def real_time_or_none(at: datetime | None) -> datetime | None:
    """``at`` when it is a real event time, else ``None``."""
    return at if is_real_time(at) else None
