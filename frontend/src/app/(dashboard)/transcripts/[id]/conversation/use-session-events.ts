"use client";

/**
 * Event loading for one telemetry session: pagination, the whole-session
 * branch map, and the re-stamp that reconciles the two.
 *
 * Lifted verbatim out of `/transcripts/[id]/page.tsx` when the conversation
 * view needed the same loader. None of it is view state — the Events view and
 * the Conversation view disagree about almost everything they render and
 * agree completely about which events exist and how they are classified — so
 * this hook owns the page accumulator, the `after_seq` watermark, the jumped-to
 * window anchor, and nothing else. Selection, focus, expansion, filters and
 * search stay with whichever view is asking.
 *
 * The backend already returns events ordered by `seq` ascending. The
 * "Load more" pagination collects pages client-side; the SWR key is the
 * `after_seq` watermark so each page is cached independently.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  useTelemetryEvents,
  useTelemetrySessionBranches,
  type EventListResponse,
  type TelemetryEvent,
  type TelemetryToolClass,
} from "@/lib/api/telemetry";

/**
 * Structural mirror of telemetry.ts's module-private `TelemetryApiError`.
 * The class is not exported; every consumer only ever reads `.message` and
 * `.status`, which is exactly what this names.
 */
export type TelemetryApiError = Error & { status: number };

export interface SessionEventsState {
  events: TelemetryEvent[];
  nextAfterSeq: number | null;
  loadedSeqs: Set<number>;
  branching: "computed" | "unavailable" | "degraded" | undefined;
  /** The classification actually applied to `events`; "" when the map is not authoritative. */
  appliedBranchVersion: string;
  isLoading: boolean;
  error: TelemetryApiError | undefined;
  retryEvents: () => void;
  loadMore: () => void;
  /** Drop the page accumulator and stream from the top again. */
  reset: () => void;
  /** Refetch a window anchored ~50 events before `seq`. */
  jumpTo: (seq: number) => void;
  windowAnchor: number | null;
}

export interface UseSessionEventsOptions {
  toolClass?: TelemetryToolClass;
  /**
   * Whether the session is still producing events. Computed by the caller
   * (`isSessionLive` in page.tsx) because it is a property of the session row,
   * which this hook deliberately does not fetch.
   */
  live: boolean;
}

export function useSessionEvents(
  sessionId: string | undefined,
  opts: UseSessionEventsOptions,
): SessionEventsState {
  const { toolClass, live } = opts;

  const [pages, setPages] = useState<EventListResponse[]>([]);
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  // The anchor of the window we refetched for a jump past the loaded pages.
  // `windowAnchor` is what makes the "Showing events around #N" banner and
  // its "Back to start" escape hatch appear.
  const [windowAnchor, setWindowAnchor] = useState<number | null>(null);

  const {
    data,
    error,
    isLoading,
    mutate: mutateEvents,
  } = useTelemetryEvents(sessionId, {
    afterSeq,
    limit: 200,
    payloadMode: "summary",
    toolClass,
  });

  /*
   * Branch classification is whole-session state, but `pages` accumulates the
   * stamps that were current when each page landed. The map OVERRIDES every
   * retained stamp — otherwise the newest page describes the post-rewind
   * session while everything above it still describes the one that no longer
   * exists, until a full reload.
   *
   * Its liveness is its OWN, not the events page's. Polling while the session
   * is still producing events is the only thing that notices a rewind on a
   * session small enough to arrive in a single page — there is no "Load more"
   * button to press, `useTelemetryEvents` does not revalidate on focus and has
   * no refresh interval, so nothing else would ever ask again.
   */
  const { data: branchMap, mutate: refreshBranchMap } = useTelemetrySessionBranches(
    sessionId,
    { live },
  );
  /*
   * ...and an event page reporting a classification the map has not caught up
   * to is a second, immediate cue — worth acting on rather than waiting out a
   * poll tick. Read from the in-flight page or, while one is in flight, the
   * last page retained: `useTelemetryEvents` has no `keepPreviousData`, so
   * `data` is `undefined` for the whole duration of every "Load more".
   *
   * `requestedVersionRef` is what keeps this from looping: it fires at most
   * once per PAIR of versions, so a backend still serving the cached (older)
   * classification is asked once, not on every resulting re-render — while a
   * refresh that does move the map, without landing on the page's version,
   * still earns one more attempt rather than being locked out forever.
   */
  const stampSource = data ?? pages[pages.length - 1];
  const pageBranchVersion = stampSource?.branch_version ?? "";
  const pageClassifiedAt = stampSource?.branch_classified_at ?? 0;
  const mappedVersion = branchMap?.branch_version ?? "";
  const requestedVersionRef = useRef<string | null>(null);
  useEffect(() => {
    if (!pageBranchVersion) return;
    if (mappedVersion === pageBranchVersion) return;
    const attempt = `${pageBranchVersion}|${mappedVersion}`;
    if (requestedVersionRef.current === attempt) return;
    requestedVersionRef.current = attempt;
    void refreshBranchMap();
  }, [pageBranchVersion, mappedVersion, refreshBranchMap]);
  /*
   * Is the map the authority for the rows on screen? Two things have to hold,
   * and neither is implied by the map merely having loaded.
   *
   * 1. Its own walk succeeded. The route's degrade path is a 200 carrying
   *    `branching:"unavailable"`, an EMPTY `abandoned` list and
   *    `truncated:false` — byte-for-byte what a healthy walk over a session
   *    with nothing abandoned returns. Applied as though it were that, it
   *    does not just fail to help: it CLEARS correct stamps, and re-presents
   *    discarded turns as ordinary conversation with no fork frame and no
   *    disclosure. "We could not tell" is not "nothing is abandoned".
   * 2. It is not OLDER than the stamps it would overwrite. The version is a
   *    digest — it says the two differ, never which came first — and the map
   *    can legitimately be behind the page (two processes, two 30s
   *    classification caches, one of them holding the pre-rewind answer).
   *    `branch_classified_at` is the ordering. Equal versions need no
   *    comparison, and a backend that sends neither timestamp leaves both at
   *    0, which is the old map-always-wins behaviour.
   */
  const branchMapAuthoritative =
    branchMap?.branching === "computed" &&
    (mappedVersion === pageBranchVersion ||
      (branchMap.branch_classified_at ?? 0) >= pageClassifiedAt);
  const abandonedBySeq = useMemo(
    () =>
      new Map<number, string | null>(
        branchMap?.abandoned?.map((a) => [a.seq, a.fork_id ?? null]) ?? [],
      ),
    [branchMap],
  );

  const events: TelemetryEvent[] = useMemo(() => {
    const collected = pages.flatMap((p) => p.events);
    const all =
      data && (pages.length === 0 || pages[pages.length - 1] !== data)
        ? [...collected, ...data.events]
        : collected;
    // No authoritative map — not loaded yet, a 404, an error, a walk that
    // produced no knowledge, or one older than these stamps. The per-page
    // stamps stay the best answer available; a map that cannot improve on
    // them must never blank or reshuffle the stream.
    if (!branchMap || !branchMapAuthoritative) return all;
    // Re-stamping happens HERE, before `matchedEvents`, `streamItemsAll`,
    // `loadedSeqs` and the Gantt read it, so every consumer sees one
    // classification. Unchanged events keep their object identity so React
    // does not see a new row on every page fetch.
    const truncated = branchMap.truncated === true;
    return all.map((event) => {
      if (abandonedBySeq.has(event.seq)) {
        const forkId = abandonedBySeq.get(event.seq) ?? null;
        if (event.branch === "abandoned" && (event.fork_id ?? null) === forkId) {
          return event;
        }
        return { ...event, branch: "abandoned" as const, fork_id: forkId };
      }
      // Absence means active only because the map is sparse-but-complete. Once
      // it was clipped, absence means nothing: apply the positive marks and
      // leave the rest as the server stamped them.
      if (truncated) return event;
      if ((event.branch ?? "active") === "active" && (event.fork_id ?? null) === null) {
        return event;
      }
      return { ...event, branch: "active" as const, fork_id: null };
    });
  }, [pages, data, branchMap, branchMapAuthoritative, abandonedBySeq]);

  // Sourced from whichever classification the rows are actually carrying, so
  // `groupForks` and the degraded banner agree with them: the whole-session
  // map when it is the authority, the pages otherwise (Lane A repeats the
  // inventory on every page). Taking it from the map unconditionally is how a
  // failed map turned into a missing fork frame around rows still correctly
  // stamped abandoned — the walk that failed was the map's, not the page's.
  // The LAST RETAINED page, not just `data` — `data` is `undefined` for the
  // duration of every "Load more", and letting this go undefined there makes
  // fork groups dissolve and re-form mid-fetch. `degraded` means the walk
  // failed: keep every event inline and say so.
  const branching = branchMapAuthoritative
    ? branchMap?.branching
    : (data?.branching ?? pages[pages.length - 1]?.branching);

  const nextAfterSeq = data?.next_after_seq ?? null;

  // `seq`s in the browser right now, so a server hit can say whether clicking
  // it scrolls (cheap) or reloads a window (a fetch).
  const loadedSeqs = useMemo(
    () => new Set(events.map((event) => event.seq)),
    [events],
  );

  const appliedBranchVersion = branchMapAuthoritative ? mappedVersion : "";

  const loadMore = useCallback(() => {
    if (!data || data.next_after_seq == null) return;
    setPages((prev) => [...prev, data]);
    setAfterSeq(data.next_after_seq);
  }, [data]);

  const reset = useCallback(() => {
    setPages([]);
    setAfterSeq(undefined);
    setWindowAnchor(null);
  }, []);

  /*
   * Jump to a `seq` that is NOT in the loaded window. The reader cannot page
   * forward 40k events one "Load more" at a time, so we drop the page
   * accumulator and refetch a window that starts ~50 events *before* the hit —
   * enough preceding context to read it in.
   */
  const jumpTo = useCallback((seq: number) => {
    setWindowAnchor(seq);
    setPages([]);
    setAfterSeq(Math.max(-1, seq - 51));
  }, []);

  const retryEvents = useCallback(() => {
    void mutateEvents();
  }, [mutateEvents]);

  return {
    events,
    nextAfterSeq,
    loadedSeqs,
    branching,
    appliedBranchVersion,
    isLoading,
    error,
    retryEvents,
    loadMore,
    reset,
    jumpTo,
    windowAnchor,
  };
}
