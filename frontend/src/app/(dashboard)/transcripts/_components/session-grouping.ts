/**
 * Date bucketing for the recent-sessions list.
 *
 * Lives in its own module (rather than inside `sessions-list`) because the
 * landing page, the list and the fixture page all need the same buckets, and
 * because the boundaries are the kind of thing that is only ever correct if a
 * unit test can inject `now`.
 *
 * Buckets are *calendar* days in the reader's local timezone, never 24-hour
 * arithmetic: a session that ended at 23:59 last night is "Yesterday" at 00:30
 * this morning, not "Today minus 31 minutes".
 */

import type { TelemetrySessionListRow } from "@/lib/api/telemetry";

export type SessionDateBucket = "Today" | "Yesterday" | "This week" | "Earlier";

export interface SessionDateGroup {
  bucket: SessionDateBucket;
  sessions: TelemetrySessionListRow[];
}

/** Render order. Buckets with no rows are dropped, never rendered empty. */
const BUCKET_ORDER: readonly SessionDateBucket[] = [
  "Today",
  "Yesterday",
  "This week",
  "Earlier",
] as const;

const DAY_MS = 24 * 60 * 60 * 1000;

function startOfLocalDay(date: Date): number {
  const copy = new Date(date.getTime());
  copy.setHours(0, 0, 0, 0);
  return copy.getTime();
}

/**
 * Whole calendar days between `date` and `now`, local time. `Math.round`
 * rather than `Math.floor` so the one-hour DST shift inside a day can't push
 * a boundary case into the neighbouring bucket.
 */
function calendarDaysAgo(date: Date, now: Date): number {
  return Math.round((startOfLocalDay(now) - startOfLocalDay(date)) / DAY_MS);
}

/**
 * Which bucket one timestamp belongs to. A null or unparseable
 * `last_event_at` lands in "Earlier": we can't claim recency we never
 * observed, and a row with no time is the least recent thing we know about.
 */
export function sessionDateBucket(
  isoDate: string | null | undefined,
  now: Date = new Date(),
): SessionDateBucket {
  if (!isoDate) return "Earlier";
  const date = new Date(isoDate);
  if (Number.isNaN(date.getTime())) return "Earlier";
  const daysAgo = calendarDaysAgo(date, now);
  // Clock skew can hand us a future timestamp; it is still "Today".
  if (daysAgo <= 0) return "Today";
  if (daysAgo === 1) return "Yesterday";
  if (daysAgo <= 6) return "This week";
  return "Earlier";
}

/**
 * Bucket rows by `last_event_at`, preserving the server's ordering inside
 * each bucket (the list is already newest-first) and dropping empty buckets.
 */
export function groupSessionsByDate(
  rows: TelemetrySessionListRow[],
  now: Date = new Date(),
): SessionDateGroup[] {
  const byBucket = new Map<SessionDateBucket, TelemetrySessionListRow[]>();
  for (const row of rows) {
    const bucket = sessionDateBucket(row.last_event_at, now);
    const existing = byBucket.get(bucket);
    if (existing) existing.push(row);
    else byBucket.set(bucket, [row]);
  }
  return BUCKET_ORDER.filter((bucket) => byBucket.has(bucket)).map((bucket) => ({
    bucket,
    sessions: byBucket.get(bucket)!,
  }));
}
