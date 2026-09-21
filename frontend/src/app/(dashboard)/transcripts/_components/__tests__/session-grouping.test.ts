/**
 * Date-bucket boundaries for the recent-sessions list.
 *
 * Every case injects `now` — the whole reason the bucketing lives in its own
 * module is that "Yesterday" is a claim about the reader's clock, and a test
 * that reads the real one can only ever be flaky or vacuous.
 */

import { describe, expect, it } from "vitest";

import type { TelemetrySessionListRow } from "@/lib/api/telemetry";

import {
  groupSessionsByDate,
  sessionDateBucket,
} from "../session-grouping";

/** 2026-06-15 is a Monday; 14:00 local keeps every offset inside the day. */
const NOW = new Date(2026, 5, 15, 14, 0, 0);

function localIso(
  daysAgo: number,
  hour: number,
  minute = 0,
): string {
  const d = new Date(NOW.getTime());
  d.setDate(d.getDate() - daysAgo);
  d.setHours(hour, minute, 0, 0);
  return d.toISOString();
}

function row(
  id: string,
  lastEventAt: string | null,
): TelemetrySessionListRow {
  return {
    id,
    tool: "claude",
    external_session_id: `ext-${id}`,
    started_at: lastEventAt,
    last_event_at: lastEventAt,
    cwd: null,
    repo_owner: null,
    repo_name: null,
    branch: null,
  };
}

describe("sessionDateBucket — boundaries", () => {
  it("puts 00:01 this morning in Today", () => {
    expect(sessionDateBucket(localIso(0, 0, 1), NOW)).toBe("Today");
  });

  it("puts 23:59 last night in Yesterday, not Today", () => {
    // 14 hours ago by the clock, but a different calendar day — the whole
    // point of bucketing on days rather than 24h arithmetic.
    expect(sessionDateBucket(localIso(1, 23, 59), NOW)).toBe("Yesterday");
  });

  it("puts 00:01 yesterday in Yesterday", () => {
    expect(sessionDateBucket(localIso(1, 0, 1), NOW)).toBe("Yesterday");
  });

  it("puts 2 and 6 days ago in This week", () => {
    expect(sessionDateBucket(localIso(2, 9), NOW)).toBe("This week");
    expect(sessionDateBucket(localIso(6, 9), NOW)).toBe("This week");
  });

  it("puts 7 and 8 days ago in Earlier", () => {
    expect(sessionDateBucket(localIso(7, 9), NOW)).toBe("Earlier");
    expect(sessionDateBucket(localIso(8, 9), NOW)).toBe("Earlier");
  });

  it("puts a null last_event_at in Earlier", () => {
    expect(sessionDateBucket(null, NOW)).toBe("Earlier");
    expect(sessionDateBucket(undefined, NOW)).toBe("Earlier");
  });

  it("puts an unparseable timestamp in Earlier rather than throwing", () => {
    expect(sessionDateBucket("not-a-date", NOW)).toBe("Earlier");
  });

  it("treats a future timestamp (clock skew) as Today", () => {
    expect(sessionDateBucket(localIso(-1, 9), NOW)).toBe("Today");
  });
});

describe("groupSessionsByDate", () => {
  it("emits buckets in fixed order and drops the empty ones", () => {
    const groups = groupSessionsByDate(
      [
        row("a", localIso(0, 10)),
        row("b", localIso(8, 10)),
        row("c", localIso(1, 10)),
      ],
      NOW,
    );
    expect(groups.map((g) => g.bucket)).toEqual([
      "Today",
      "Yesterday",
      "Earlier",
    ]);
    // "This week" had no rows and is absent, never rendered empty.
    expect(groups.some((g) => g.bucket === "This week")).toBe(false);
  });

  it("preserves the server's ordering inside a bucket", () => {
    const groups = groupSessionsByDate(
      [
        row("newest", localIso(0, 13)),
        row("middle", localIso(0, 11)),
        row("oldest", localIso(0, 9)),
      ],
      NOW,
    );
    expect(groups).toHaveLength(1);
    expect(groups[0].sessions.map((s) => s.id)).toEqual([
      "newest",
      "middle",
      "oldest",
    ]);
  });

  it("collects null-dated rows into Earlier alongside genuinely old ones", () => {
    const groups = groupSessionsByDate(
      [row("old", localIso(9, 10)), row("undated", null)],
      NOW,
    );
    expect(groups.map((g) => g.bucket)).toEqual(["Earlier"]);
    expect(groups[0].sessions.map((s) => s.id)).toEqual(["old", "undated"]);
  });

  it("returns nothing at all for an empty list", () => {
    expect(groupSessionsByDate([], NOW)).toEqual([]);
  });
});
