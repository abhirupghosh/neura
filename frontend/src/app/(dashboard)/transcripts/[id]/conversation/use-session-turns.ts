"use client";

import { useState } from "react";

import {
  useTelemetrySessionTurns,
  type TelemetrySessionTurn,
  type TelemetrySessionTurnsResponse,
} from "@/lib/api/telemetry";

import { TURN_PAGE_CAP, railTurns } from "./turn-rail-logic";

export interface HumanSessionTurns {
  turns: TelemetrySessionTurn[];
  isLoading: boolean;
  error: Error | undefined;
}

function pageSignature(page: TelemetrySessionTurnsResponse): string {
  const first = page.turns[0]?.seq ?? "";
  const last = page.turns.at(-1)?.seq ?? "";
  return `${page.turns.length}:${first}:${last}:${page.next_after_seq ?? ""}`;
}

/**
 * Every human turn in the session, paging `after_seq` until the cursor is
 * null. Stops after {@link TURN_PAGE_CAP} pages so a stuck cursor cannot
 * walk forever. `parent_agent` rows are dropped here, not rendered as ticks.
 * `live` re-fetches the current page so a prompt typed after the rail
 * loaded grows a tick.
 */
export function useHumanSessionTurns(
  sessionId: string | undefined,
  live = false,
): HumanSessionTurns {
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  const [pages, setPages] = useState<Map<string, TelemetrySessionTurnsResponse>>(
    () => new Map(),
  );
  const [seenNext, setSeenNext] = useState<ReadonlySet<number>>(() => new Set());
  const [seenSession, setSeenSession] = useState(sessionId);

  if (seenSession !== sessionId) {
    setSeenSession(sessionId);
    setAfterSeq(undefined);
    setPages(new Map());
    setSeenNext(new Set());
  }

  const { data, error, isLoading } = useTelemetrySessionTurns(sessionId, {
    ...(afterSeq === undefined ? {} : { afterSeq }),
    live,
  });

  const recording = seenSession === sessionId;
  const key = String(afterSeq ?? "");
  const stored = recording ? pages.get(key) : undefined;
  const stale =
    stored === undefined || (data !== undefined && pageSignature(stored) !== pageSignature(data));
  if (recording && data && stale) {
    setPages((current) => {
      const existing = current.get(key);
      if (existing && pageSignature(existing) === pageSignature(data)) return current;
      const next = new Map(current);
      next.set(key, data);
      return next;
    });
  }

  const cursor = recording && data ? data.next_after_seq : null;
  const sizeAfterStore = pages.size + (recording && data && stale ? 1 : 0);
  if (
    cursor != null &&
    sizeAfterStore < TURN_PAGE_CAP &&
    !seenNext.has(cursor) &&
    afterSeq !== cursor
  ) {
    const nextCursor = cursor;
    setSeenNext((current) => {
      if (current.has(nextCursor)) return current;
      const next = new Set(current);
      next.add(nextCursor);
      return next;
    });
    setAfterSeq(nextCursor);
  }

  const turns = railTurns(
    [...pages.values()].flatMap((page) => page.turns),
  );
  return {
    turns,
    isLoading: Boolean(isLoading) && turns.length === 0,
    error: recording ? error : undefined,
  };
}
