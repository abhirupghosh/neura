"use client";

import { useState } from "react";

import {
  useTelemetrySessionEventSearch,
  type SessionEventSearchHit,
  type SessionEventSearchResponse,
  type TelemetryTextSpeaker,
} from "@/lib/api/telemetry";

/** Same ceiling as the turn rail: a find bar must not scan without a bound. */
export const FIND_PAGE_CAP = 20;

export interface SessionFindHits {
  hits: SessionEventSearchHit[];
  isLoading: boolean;
  error: Error | undefined;
  /** A page reported that the scan stopped early. The count is not final. */
  timedOut: boolean;
}

function pageSignature(page: SessionEventSearchResponse): string {
  const first = page.hits[0]?.event_id ?? "";
  const last = page.hits.at(-1)?.event_id ?? "";
  return `${page.hits.length}:${first}:${last}:${page.next_after_seq ?? ""}:${page.scan}`;
}

/**
 * In-session search hits for the find bar.
 *
 * Pages on `after_seq` until `next_after_seq` is null, and stops after
 * {@link FIND_PAGE_CAP} pages. `speakers` is omitted entirely when unset, so
 * the All scope keeps today's SWR key. A query under two characters does not
 * read whatever the hook happens to be holding.
 */
export function useSessionFindHits(
  sessionId: string | undefined,
  query: string,
  speakers: TelemetryTextSpeaker[] | undefined,
): SessionFindHits {
  const ready = query.trim().length >= 2;
  const scopeKey = speakers?.join("\0") ?? "";
  const identity = `${sessionId ?? ""}|${query}|${scopeKey}`;
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  const [pages, setPages] = useState<Map<string, SessionEventSearchResponse>>(() => new Map());
  const [seenNext, setSeenNext] = useState<ReadonlySet<number>>(() => new Set());
  const [seenIdentity, setSeenIdentity] = useState(identity);

  if (seenIdentity !== identity) {
    setSeenIdentity(identity);
    setAfterSeq(undefined);
    setPages(new Map());
    setSeenNext(new Set());
  }

  const { data, error, isLoading } = useTelemetrySessionEventSearch(sessionId, query, {
    ...(afterSeq === undefined ? {} : { afterSeq }),
    limit: 50,
    ...(speakers && speakers.length > 0 ? { speakers } : {}),
  });

  const recording = seenIdentity === identity && ready;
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
    sizeAfterStore < FIND_PAGE_CAP &&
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

  const visible = recording ? [...pages.values()] : [];
  return {
    hits: visible.flatMap((page) => page.hits),
    isLoading: Boolean(isLoading) && recording && visible.length === 0,
    error: recording ? error : undefined,
    timedOut: visible.some((page) => page.scan === "timed_out"),
  };
}
