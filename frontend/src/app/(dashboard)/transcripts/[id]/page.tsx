"use client";

/**
 * `/transcripts/[id]`, event timeline for one telemetry session
 * (NEURA-651). The header surfaces session-level metadata; the body is a
 * chronological stream of the events the daemon shipped, rendered with a
 * permissive type-aware fallback so even unknown shapes are inspectable.
 * The filter strip searches the loaded summaries in-page (⌘/Ctrl+F).
 *
 * The backend already returns events ordered by `seq` ascending. The
 * "Load more" pagination collects pages client-side; the SWR key is the
 * `after_seq` watermark so each page is cached independently.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type Ref,
  type ReactNode,
  type RefObject,
} from "react";
import Link from "next/link";
import { useParams, usePathname, useSearchParams } from "next/navigation";
import {
  ArrowLeft,
  Boxes,
  Bot,
  ChevronDown,
  FileText,
  GitBranch,
  Globe,
  Monitor,
  Network,
  Pencil,
  Search,
  Terminal,
  Users,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SearchField } from "@/components/ui/search-field";
import {
  useTelemetryEvents,
  useTelemetrySession,
  useTelemetrySessionBranches,
  type EventListResponse,
  type TelemetryEvent,
  type TelemetrySession,
  type TelemetryTool,
  type TelemetryToolClass,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { GanttChart, type GanttEventInput } from "../_components/charts/gantt";
import { EventListVirtual } from "../_components/event-list-virtual";
import {
  compressEventStream,
  eventDisplayType,
  flattenStreamItems,
  forkGroupLabel,
  humanizeType,
  isPlumbingEvent,
  isSentinelDate,
  plumbingGroupLabel,
  type StreamGroupItem,
  type StreamItem,
  type VirtualStreamItem,
} from "../_components/event-stream";
import { SessionSearchPanel } from "../_components/session-search-panel";
import { EventInspector, SessionNetworkChrome } from "../_components/session-chrome";

export default function TranscriptDetailPage() {
  const params = useParams<{ id: string }>();
  const sessionId = params?.id;
  // App Router reuses this client page across family/agent links. Key the
  // body so pagination, filters, and EventInspector cannot leak across ids.
  return <TranscriptDetailBody key={sessionId ?? ""} sessionId={sessionId} />;
}

function TranscriptDetailBody({ sessionId }: { sessionId: string | undefined }) {
  const pathname = usePathname() ?? "";
  const searchParams = useSearchParams();
  const graphHref = pathname.includes("/agents/")
    ? `/transcripts/agents/${sessionId}/graph`
    : `/transcripts/${sessionId}/graph`;
  // Pull the session row from the list endpoint and pluck the match.
  // Use the exact lookup route so deep sessions are not missed when
  // they are outside the first list page.
  const {
    data: sessionData,
    error: sessionError,
    mutate: retrySession,
  } = useTelemetrySession(sessionId);
  const session: TelemetrySession | null = sessionData ?? null;

  const [pages, setPages] = useState<EventListResponse[]>([]);
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  const [selectedEvent, setSelectedEvent] = useState<TelemetryEvent | null>(null);
  // `?seq=` seeds the inspector until the reader picks something else or
  // closes it; tracked separately so "close" is not re-opened by the URL.
  const [deepLinkDismissed, setDeepLinkDismissed] = useState(false);
  // Seq the reader asked to jump to from a server search hit, and — when that
  // seq was past the loaded pages — the anchor of the window we refetched for
  // it. `windowAnchor` is what makes the "Showing events around #N" banner and
  // its "Back to start" escape hatch appear.
  const [jumpSeq, setJumpSeq] = useState<number | null>(null);
  const [windowAnchor, setWindowAnchor] = useState<number | null>(null);
  const [focusedIndex, setFocusedIndex] = useState<number | null>(null);
  // Bumped on every *deliberate* scroll request so re-asking for the index the
  // list is already parked on still re-scrolls. Without it, clicking a search
  // hit you have scrolled away from is a no-op: same `focusedIndex`, no state
  // change, no effect.
  const [scrollNonce, setScrollNonce] = useState(0);
  const [showPlumbing, setShowPlumbing] = useState(false);
  const [showForks, setShowForks] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [toolClassFilter, setToolClassFilter] = useState<TelemetryToolClass | "all">(
    "all",
  );
  const [eventQuery, setEventQuery] = useState(
    () => searchParams?.get("q") ?? "",
  );
  const deepLinkSeq = useMemo(() => {
    const raw = searchParams?.get("seq");
    if (!raw || !/^\d+$/.test(raw)) return null;
    return Number(raw);
  }, [searchParams]);
  const searchRef = useRef<HTMLInputElement>(null);
  const {
    data,
    error,
    isLoading,
    mutate: retryEvents,
  } = useTelemetryEvents(sessionId, {
    afterSeq,
    limit: 200,
    payloadMode: "summary",
    toolClass: toolClassFilter === "all" ? undefined : toolClassFilter,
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
  const sessionLive = isSessionLive(session);
  const { data: branchMap, mutate: refreshBranchMap } = useTelemetrySessionBranches(
    sessionId,
    { live: sessionLive },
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

  const tool = session?.tool ?? "unknown";
  const normalizedQuery = eventQuery.trim();
  // Following a server search hit SUSPENDS the in-page filter. The two share
  // one input box but not one corpus: the filter matches the 500-char summary
  // payload the reader fetched, while the server searched the untruncated
  // payload. So a perfectly good hit — the whole reason the server endpoint
  // exists — can be one the local filter rejects, and leaving the filter on
  // would drop the jump target out of the stream after its window arrived:
  // no scroll, no inspector, no explanation. Same reasoning as the tool-class
  // reset in `handleJumpToSeq`: following a hit means showing that hit.
  // Stored as the query it was suspended FOR, not a boolean, so editing the
  // query resumes filtering without an effect to reset it.
  const [filterSuspendedFor, setFilterSuspendedFor] = useState<string | null>(null);
  const searching = normalizedQuery.length > 0 && filterSuspendedFor !== normalizedQuery;

  // The in-page filter runs on every keystroke — it is a local array filter.
  // The session-wide panel must NOT: each distinct query is a new SWR key and
  // an unindexed `payload::text ILIKE` scan over the whole session under a 5s
  // statement timeout. Typing a 14-character word un-debounced fires 13 of
  // them, none aborted on key change, holding 13 pool connections for up to 5s
  // each. 250ms mirrors the cross-session search on the transcripts index.
  const [debouncedQuery, setDebouncedQuery] = useState(normalizedQuery);
  useEffect(() => {
    const handle = window.setTimeout(() => setDebouncedQuery(normalizedQuery), 250);
    return () => window.clearTimeout(handle);
  }, [normalizedQuery]);

  // The server search endpoint short-circuits under two characters, so that is
  // also the point at which the in-page counter must stop implying it covers
  // the whole session. This one is deliberately NOT debounced: the counter
  // beside the field is describing what it is already showing, and a 250ms
  // window where it over-claims coverage is exactly the dishonesty the scope
  // label exists to prevent.
  const serverSearchActive = normalizedQuery.length >= 2;
  // The panel itself IS debounced — it is the thing that costs a scan.
  const serverSearchReady = debouncedQuery.length >= 2;
  const toolClassCounts = useMemo(
    () => buildToolClassCounts(events, tool),
    [events, tool],
  );
  const matchedEvents = useMemo(() => {
    if (!searching) return events;
    return events.filter((event) => eventMatchesQuery(event, normalizedQuery, tool));
  }, [events, searching, normalizedQuery, tool]);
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
  const groupForks = branching !== "unavailable" && branching !== "degraded";
  const streamItemsAll = useMemo(
    () => compressEventStream(events, { showPlumbing, groupForks }),
    [events, showPlumbing, groupForks],
  );
  // A group of pure plumbing renders nothing while the toggle is off. Under
  // virtualization "renders nothing" has to mean "is not an item" — a null row
  // would still reserve its estimated height and leave a gap.
  //
  // `unfilteredItems` is the stream with the in-page text filter OFF. It is
  // what the list shows when nobody is filtering, and it is also the stream a
  // search-hit jump resolves against, because that jump suspends the filter.
  const unfilteredItems = useMemo(
    () =>
      streamItemsAll.filter(
        (item) =>
          item.kind !== "group" || showPlumbing || !item.events.every(isPlumbingEvent),
      ),
    [streamItemsAll, showPlumbing],
  );
  const visibleItems = useMemo(
    () =>
      searching
        ? compressEventStream(matchedEvents, { showPlumbing: true, groupForks })
        : unfilteredItems,
    [searching, matchedEvents, unfilteredItems, groupForks],
  );
  const forkItemCount = useMemo(
    () => streamItemsAll.reduce((sum, item) => sum + (item.kind === "fork" ? 1 : 0), 0),
    [streamItemsAll],
  );
  const hiddenPlumbingCount = useMemo(
    () =>
      showPlumbing
        ? 0
        : streamItemsAll.reduce((sum, item) => {
            if (item.kind !== "group") return sum;
            if (!item.events.every(isPlumbingEvent)) return sum;
            return sum + item.events.length;
          }, 0),
    [showPlumbing, streamItemsAll],
  );
  const nextAfterSeq = data?.next_after_seq ?? null;

  // `seq`s in the browser right now, so a server hit can say whether clicking
  // it scrolls (cheap) or reloads a window (a fetch).
  const loadedSeqs = useMemo(
    () => new Set(events.map((event) => event.seq)),
    [events],
  );

  // One resolution path for both ways a reader names an event: `?seq=` in the
  // URL and a click on a server search hit. Derived, never stored in an
  // effect: the target keeps pointing at the event until the reader selects
  // another row or closes the inspector, and a target that is not in the
  // window yet simply resolves once the right page arrives.
  const targetSeq = jumpSeq ?? deepLinkSeq;
  // Resolved against the GROUPED stream, before flattening: a group auto-opens
  // because it CONTAINS the target, and that has to be decided by identity
  // rather than by an index which the flattening pass is about to change.
  const targetGroupId = useMemo(
    () => groupIdForSeq(visibleItems, targetSeq),
    [visibleItems, targetSeq],
  );
  /*
   * Which groups are open. `expandedGroups` is the reader's explicit answer;
   * everything else is the default, and the two kinds have different ones — a
   * plumbing run opens while searching or when it holds the jump target, a
   * rewind additionally opens under the "Expand branches" toggle.
   *
   * Parameterised on `searching`/`groupId` because `handleJumpToSeq` has to
   * resolve an index against the stream that is about to exist (filter
   * suspended, target group open), not the one on screen.
   */
  const expansionFor = useCallback(
    (searchingNow: boolean, groupId: string | null) =>
      (item: StreamGroupItem): boolean =>
        expandedGroups[item.id] ??
        (item.kind === "fork"
          ? showForks || searchingNow || item.id === groupId
          : searchingNow || item.id === groupId),
    [expandedGroups, showForks],
  );
  const isGroupExpanded = useMemo(
    () => expansionFor(searching, targetGroupId),
    [expansionFor, searching, targetGroupId],
  );
  // One virtual row per event in an OPEN group, so expanding a 400-event
  // rewind stays windowed, and `bySeq` points every seq at the row that is
  // actually on screen for it (its own, or its collapsed header's).
  const { items: virtualItems, bySeq } = useMemo(
    () => flattenStreamItems(visibleItems, isGroupExpanded),
    [visibleItems, isGroupExpanded],
  );
  const deepLink = useMemo(
    () => (targetSeq == null ? null : (bySeq.get(targetSeq) ?? null)),
    [bySeq, targetSeq],
  );
  // Resolved against the UNFILTERED accumulated events, so a target the
  // current display filter hides is still openable. `deepLink` (the stream
  // lookup) is what carries a scroll index; this only has to carry the event,
  // because opening the inspector with no scroll beats a click that silently
  // does nothing.
  const targetEvent = useMemo(
    () =>
      targetSeq == null ? null : (events.find((event) => event.seq === targetSeq) ?? null),
    [events, targetSeq],
  );
  const activeEvent =
    selectedEvent ?? (deepLinkDismissed ? null : (deepLink?.event ?? targetEvent));
  const scrollToIndex = focusedIndex ?? deepLink?.index ?? null;
  // The row the reader is on: the one they moved to, or — until they touch
  // anything — the one the link named. Naming it is what puts `aria-selected`
  // and `aria-activedescendant` on the target row itself rather than leaving
  // the listbox claiming nothing is current while it scrolls somewhere.
  const activeIndex = deepLinkDismissed ? focusedIndex : scrollToIndex;

  function selectEvent(event: TelemetryEvent, index?: number) {
    setSelectedEvent(event);
    setDeepLinkDismissed(true);
    if (index !== undefined) {
      setFocusedIndex(index);
      setScrollNonce((value) => value + 1);
    }
  }

  /**
   * Jump to `seq` from a server search hit.
   *
   * In the loaded window this is a pure scroll + select. Past it, the reader
   * cannot page forward 40k events one "Load more" at a time, so we drop the
   * page accumulator and refetch a window that starts ~50 events *before* the
   * hit — enough preceding context to read it in — then let the derived
   * `targetSeq` above open and scroll to it when the page lands.
   */
  function handleJumpToSeq(seq: number) {
    // "Loaded" is a property of the accumulated `events`, not of what the
    // in-page filter currently shows: a hit can be loaded and still filtered
    // out of the stream, in which case we open it without a scroll target
    // rather than refetching a window that is already in memory.
    // Suspend the in-page text filter for this query either way: the server
    // matched the untruncated payload, the filter only sees the 500-char
    // summary, so the hit can be one the filter rejects. Leaving it on hides
    // the very event we are jumping to.
    setFilterSuspendedFor(normalizedQuery);
    const loadedEvent = events.find((event) => event.seq === seq);
    if (loadedEvent) {
      setJumpSeq(seq);
      // Resolved against the stream the *suspended* filter produces, which is
      // `unfilteredItems` — `visibleItems` here still reflects the filter that
      // is about to lift, so it would miss a summary-invisible hit. Flattened
      // with `searching: false` for the same reason: that is the state the next
      // render is in, and an index resolved against any other one is wrong.
      const groupId = groupIdForSeq(unfilteredItems, seq);
      const resolved = flattenStreamItems(
        unfilteredItems,
        expansionFor(false, groupId),
      ).bySeq.get(seq);
      selectEvent(loadedEvent, resolved?.index);
      return;
    }
    setJumpSeq(seq);
    setWindowAnchor(seq);
    setPages([]);
    setAfterSeq(Math.max(-1, seq - 51));
    setSelectedEvent(null);
    setDeepLinkDismissed(false);
    setFocusedIndex(null);
    setExpandedGroups({});
    // The search endpoint has no tool-class parameter, so a hit can name an
    // event the current filter excludes. Keeping the filter would refetch the
    // window with `tool_class=…`, the hit would not come back in it, and the
    // click would do nothing visible except lose the reader's scroll position.
    // Following a hit means showing that hit.
    setToolClassFilter("all");
  }

  /** Leave a jumped-to window and stream from the top again. */
  function handleBackToStart() {
    setJumpSeq(null);
    setWindowAnchor(null);
    setPages([]);
    setAfterSeq(undefined);
    setSelectedEvent(null);
    setDeepLinkDismissed(true);
    setFocusedIndex(null);
    setExpandedGroups({});
    setFilterSuspendedFor(null);
  }

  /*
   * A `?seq=` deep link outside the loaded window takes the SAME load-around
   * path a search-hit click takes.
   *
   * Resolving it against the events already in the browser only — what this
   * used to do — makes `/transcripts/<id>?seq=4200` on a 20k-event session a
   * silent no-op: the first page covers 0..199, the lookup misses, and the
   * reader lands at the top of the stream with no inspector and no hint that
   * the link named anything. The only way through was 21 "Load more" clicks.
   * The same seq reached via a search hit already worked, which is the tell
   * that this was an omission rather than a decision.
   *
   * Guarded by a ref keyed on the seq so it fires once per URL target: the
   * refetch changes `events`, which re-runs this effect, and without the guard
   * a seq that does not exist at all would refetch forever.
   */
  const deepLinkFetched = useRef<number | null>(null);
  useEffect(() => {
    if (deepLinkSeq == null || deepLinkDismissed) return;
    // A hit click owns the target while it is set; do not race it.
    if (jumpSeq != null) return;
    // Wait for the first page — before it lands, nothing is "missing".
    if (events.length === 0) return;
    if (deepLinkFetched.current === deepLinkSeq) return;
    if (events.some((event) => event.seq === deepLinkSeq)) return;
    deepLinkFetched.current = deepLinkSeq;
    handleJumpToSeq(deepLinkSeq);
    // `handleJumpToSeq` is redefined every render and reads current state; the
    // ref above is what makes this fire once, not the dependency list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deepLinkSeq, deepLinkDismissed, jumpSeq, events]);

  /*
   * DOM focus is moved IMPERATIVELY, from the arrow-key handler only.
   *
   * The declarative version this replaced lived in the row (`useEffect(() => {
   * if (focused) ref.current?.focus() }, [focused])`), which meant it fired on
   * MOUNT whenever the row happened to be the focused index — and under
   * virtualization rows mount constantly. The visible symptom: click a row to
   * set `focusedIndex`, then type in the search field. The first keystroke
   * re-derives the stream, the item kind at that index changes, React remounts
   * the child, and the effect yanks focus off the input onto the row — so the
   * rest of the word is lost and a Space in it opens the inspector.
   *
   * Registering by index is safe because the ref callback identity is stable:
   * React only re-invokes it on real mount/unmount, and `pendingFocus` is
   * non-null only between an arrow key and the target row mounting.
   */
  const rowNodes = useRef(new Map<number, HTMLElement>());
  const pendingFocus = useRef<number | null>(null);
  const registerRow = useCallback((index: number, node: HTMLElement | null) => {
    if (!node) {
      rowNodes.current.delete(index);
      return;
    }
    rowNodes.current.set(index, node);
    if (pendingFocus.current === index) {
      pendingFocus.current = null;
      node.focus();
    }
  }, []);
  const focusRow = useCallback((index: number) => {
    const node = rowNodes.current.get(index);
    if (node) {
      pendingFocus.current = null;
      node.focus();
      return;
    }
    // Not mounted yet: `scrollToIndex` will bring it in, and `registerRow`
    // hands it the focus as it mounts.
    pendingFocus.current = index;
  }, []);
  // Ref callbacks have to be STABLE per index. An inline arrow would be a new
  // function on every render, so React would detach (`null`) and re-attach the
  // ref on every row on every render.
  const rowRefCallbacks = useRef(new Map<number, (node: HTMLElement | null) => void>());
  const rowRefFor = useCallback(
    (index: number) => {
      const cached = rowRefCallbacks.current.get(index);
      if (cached) return cached;
      const callback = (node: HTMLElement | null) => registerRow(index, node);
      rowRefCallbacks.current.set(index, callback);
      return callback;
    },
    [registerRow],
  );

  // Roving-tabindex navigation across the *virtual* rows. Arrow keys move the
  // focused index, which both focuses the row and asks the virtualizer to
  // scroll it into view; Enter/Space is handled by the row itself.
  const handleListKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLDivElement>) => {
      // Over the VIRTUAL rows, so arrow keys step into an expanded group's
      // members instead of hopping over the whole run.
      const last = virtualItems.length - 1;
      if (last < 0) return;
      const current = focusedIndex ?? -1;
      let next: number | null = null;
      if (event.key === "ArrowDown") next = Math.min(current + 1, last);
      else if (event.key === "ArrowUp") next = Math.max(current - 1, 0);
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = last;
      if (next === null) return;
      event.preventDefault();
      setFocusedIndex(next);
      setScrollNonce((value) => value + 1);
      focusRow(next);
    },
    [focusedIndex, virtualItems.length, focusRow],
  );

  // `focusedIndex` is an index into `virtualItems`, so it is meaningless the
  // moment the stream is re-derived. Every other reset lives next to the state
  // change that reshapes the stream (tool-class filter, plumbing toggle, fork
  // toggle, jump); the query was one that got missed, and it is the one that
  // changes on every keystroke.
  //
  // A re-stamp is the other one, and it is the only reshape with no state
  // change to sit beside — it arrives from a poll, on its own schedule, with
  // the reader's hands on the keyboard. Reclassified rows ABOVE the cursor
  // collapse into (or out of) a fork header, so every index after them moves:
  // the roving tabindex and `aria-selected` slide onto an unrelated event, or
  // — when the stream shrinks past the cursor — onto nothing at all, leaving
  // no tabbable row and an arrow key that has to be pressed twice before it
  // does anything. Keyed on the classification that is actually APPLIED, so
  // a map the reader is ignoring (older, or its own walk failed) does not
  // move the cursor either.
  //
  // Adjusted during render rather than in an effect: React re-runs this pass
  // before committing, so the stale index never reaches the DOM. An effect
  // would paint one frame with the focus pointing at the wrong row.
  const appliedBranchVersion = branchMapAuthoritative ? mappedVersion : "";
  const [queryAtFocus, setQueryAtFocus] = useState(normalizedQuery);
  const [stampAtFocus, setStampAtFocus] = useState(appliedBranchVersion);
  if (queryAtFocus !== normalizedQuery) {
    setQueryAtFocus(normalizedQuery);
    setFocusedIndex(null);
  }
  if (stampAtFocus !== appliedBranchVersion) {
    setStampAtFocus(appliedBranchVersion);
    setFocusedIndex(null);
  }
  // Drop any focus still queued for a row that has not mounted yet: after a
  // re-derive that index means something else, and honouring it would be the
  // same focus theft by a slower route. Refs cannot be touched during render,
  // so this is the one thing that stays in an effect.
  useEffect(() => {
    pendingFocus.current = null;
  }, [normalizedQuery, appliedBranchVersion]);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "f") {
        return;
      }
      const target = event.target;
      if (
        target instanceof Element &&
        target.closest("[data-testid='transcripts-event-inspector']")
      ) {
        return;
      }
      event.preventDefault();
      searchRef.current?.focus();
      searchRef.current?.select();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  function handleLoadMore() {
    if (!data || data.next_after_seq == null) return;
    setPages((prev) => [...prev, data]);
    setAfterSeq(data.next_after_seq);
  }

  function handleToolClassFilterChange(next: TelemetryToolClass | "all") {
    if (next === toolClassFilter) return;
    setPages([]);
    setAfterSeq(undefined);
    setToolClassFilter(next);
    setExpandedGroups({});
    setFocusedIndex(null);
    // The filter restarts the stream from seq 0, so a jumped-to window and its
    // banner no longer describe what is on screen.
    setJumpSeq(null);
    setWindowAnchor(null);
  }

  // 404: session belongs to a different user (or doesn't exist).
  if (sessionError?.status === 404 || error?.status === 404) {
    return <NotFoundState />;
  }

  return (
    <div className="flex h-full flex-col gap-4">
      <div className="flex items-center justify-between gap-3">
        <Link
          href="/transcripts"
          className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="size-3" />
          Back to transcripts
        </Link>
        <Button asChild variant="outline" size="sm" className="h-8 gap-1.5">
          <Link href={graphHref} data-testid="open-session-graph">
            <Boxes className="size-3.5" />
            Graph
          </Link>
        </Button>
      </div>

      {sessionError && sessionError.status !== 404 ? (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
          data-testid="transcripts-session-error"
        >
          <span>{sessionError.message}</span>
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2 text-xs"
            onClick={() => void retrySession()}
            data-testid="transcripts-session-error-retry"
          >
            Retry
          </Button>
        </div>
      ) : null}

      <SessionNetworkChrome session={session} sessionId={sessionId ?? ""} />

      <SessionGantt events={events} loading={isLoading && events.length === 0} />

      <ToolClassFilterBar
        value={toolClassFilter}
        counts={toolClassCounts}
        totalCount={events.length}
        onChange={handleToolClassFilterChange}
        hiddenPlumbingCount={hiddenPlumbingCount}
        showPlumbing={showPlumbing}
        onTogglePlumbing={() => {
          setShowPlumbing((value) => !value);
          setExpandedGroups({});
          setFocusedIndex(null);
        }}
        /*
          Count what is on screen, not the whole-session inventory.

          `forks` is deliberately whole-session (the backend classifies the
          full lineage), but the events are filtered and paged — so a session
          whose only rewind sits past the current page, or whose fork events
          are all excluded by the tool-class filter, would render "2 rewound
          branches hidden" with no `Expand` toggle (that is gated on
          `hasForks`) and no dashed group anywhere to expand. Telling the
          reader work is hidden while giving them nothing to reveal is worse
          than staying quiet.
        */
        forkCount={groupForks ? forkItemCount : 0}
        hasForks={forkItemCount > 0}
        showForks={showForks}
        onToggleForks={() => {
          setShowForks((value) => !value);
          setExpandedGroups({});
          setFocusedIndex(null);
        }}
        branchingDegraded={branching === "degraded"}
        query={eventQuery}
        onQueryChange={setEventQuery}
        searchRef={searchRef}
        matchCount={matchedEvents.length}
        searching={searching}
        hasMore={nextAfterSeq !== null}
        serverSearchActive={serverSearchActive}
      />

      {/*
        Two answers side by side: the strip above counts matches in the events
        already in the browser (instant, and only as deep as the 500-char
        summaries go), this panel counts matches in the whole session's
        untruncated payloads. Keyed by the query so a new search starts with a
        fresh page accumulator instead of appending to the old one.
      */}
      {serverSearchReady && sessionId ? (
        <SessionSearchPanel
          key={debouncedQuery}
          sessionId={sessionId}
          query={debouncedQuery}
          loadedSeqs={loadedSeqs}
          onJump={handleJumpToSeq}
        />
      ) : null}

      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          {windowAnchor !== null ? (
            <div
              className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/40 px-3 py-1.5 text-xs text-muted-foreground"
              data-testid="transcripts-window-anchor"
            >
              <span>Showing events around #{windowAnchor}</span>
              <Button
                variant="outline"
                size="sm"
                className="h-6 px-2 text-[11px]"
                onClick={handleBackToStart}
                data-testid="transcripts-window-anchor-reset"
              >
                Back to start
              </Button>
            </div>
          ) : null}
          {error ? (
            <div className="flex flex-col items-center gap-3 py-12 text-center text-sm text-destructive">
              <p>{error.message}</p>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void retryEvents()}
                data-testid="transcripts-events-error-retry"
              >
                Retry
              </Button>
            </div>
          ) : isLoading && events.length === 0 ? (
            <div className="py-12 text-center text-sm text-muted-foreground">
              Loading events…
            </div>
          ) : events.length === 0 ? (
            <div className="py-12 text-center text-sm text-muted-foreground">
              No events recorded yet.
            </div>
          ) : searching && matchedEvents.length === 0 ? (
            <div className="space-y-3">
              <div
                className="py-12 text-center text-sm text-muted-foreground"
                data-testid="transcripts-event-search-empty"
              >
                No events match “{normalizedQuery}”.
                {nextAfterSeq !== null ? " Load more to search further." : ""}
              </div>
              {nextAfterSeq !== null && (
                <div className="flex justify-center">
                  <Button variant="outline" onClick={handleLoadMore}>
                    Load more
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <>
              <EventListVirtual
                items={virtualItems}
                scrollToIndex={scrollToIndex}
                scrollNonce={scrollNonce}
                activeIndex={activeIndex}
                onKeyDown={handleListKeyDown}
                aria-label="Event stream"
                data-testid="transcripts-event-list"
                renderItem={(item, index, meta) => {
                  // Roving tabindex: exactly one top-level row is tabbable.
                  // With no focused row the anchor is the first *mounted* row,
                  // not index 0 — after any real scroll index 0 is unmounted,
                  // and anchoring to it would leave the tab order pointing at
                  // an element that does not exist. (The list container is a
                  // tab stop in its own right, so there is always a way in.)
                  const tabbable =
                    focusedIndex === null ? meta.isFirstRendered : focusedIndex === index;
                  if (item.kind === "group-header") {
                    // Inverting the CURRENT state, defaults included — a group
                    // the reader has never touched is open or closed by the
                    // same rule the flattening pass used, so the first click
                    // always does the visible thing.
                    const onToggle = () => {
                      setFocusedIndex(index);
                      setExpandedGroups((current) => ({
                        ...current,
                        [item.id]: !item.expanded,
                      }));
                    };
                    const common = {
                      expanded: item.expanded,
                      tabIndex: tabbable ? 0 : -1,
                      rowRef: rowRefFor(index),
                      onToggle,
                    };
                    return item.groupKind === "fork" ? (
                      <ForkGroupHeader item={item} {...common} />
                    ) : (
                      <PlumbingGroupHeader item={item} hidden={false} {...common} />
                    );
                  }
                  if (item.kind === "group-member") {
                    return (
                      <GroupMemberRow
                        item={item}
                        tool={tool}
                        selected={activeEvent?.id === item.event.id}
                        query={normalizedQuery}
                        tabIndex={tabbable ? 0 : -1}
                        rowRef={rowRefFor(index)}
                        // Passing the index is what makes a member — not its
                        // header — the scroll and focus target.
                        onSelect={() => selectEvent(item.event, index)}
                      />
                    );
                  }
                  return (
                    <EventRow
                      event={item.event}
                      tool={tool === "unknown" ? inferTool(item.event) : tool}
                      selected={activeEvent?.id === item.event.id}
                      query={normalizedQuery}
                      tabIndex={tabbable ? 0 : -1}
                      rowRef={rowRefFor(index)}
                      onSelect={() => selectEvent(item.event, index)}
                    />
                  );
                }}
              />
              {nextAfterSeq !== null && (
                <div className="flex shrink-0 justify-center pt-1">
                  <Button variant="outline" onClick={handleLoadMore}>
                    Load more
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
        {activeEvent && activeEvent.session_id === sessionId && (
          <EventInspector
            event={activeEvent}
            onClose={() => {
              setSelectedEvent(null);
              setDeepLinkDismissed(true);
            }}
          />
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Session Gantt, NEURA-652 commit G
//
// The Gantt receives the accumulated `events` array (built from
// paginated fetches) and derives subagent nesting from
// `payload.isSidechain` (membership), walking `payload.parentUuid` only
// to count nested spawns. We render it as a collapsible card so a
// reader who only wants the event stream can hide it.
// ---------------------------------------------------------------------------

function SessionGantt({
  events,
  loading,
}: {
  events: TelemetryEvent[];
  loading: boolean;
}) {
  const [collapsed, setCollapsed] = useState(true);

  const ganttEvents: GanttEventInput[] = useMemo(
    () =>
      events.map((e) => ({
        id: e.id,
        seq: e.seq,
        type: e.type,
        occurred_at: e.occurred_at,
        payload: e.payload,
      })),
    [events],
  );

  if (loading && events.length === 0) return null;
  if (events.length === 0) return null;

  return (
    <section
      className="rounded-xl border bg-card/40 p-3 shadow-[0_1px_2px_-1px_oklch(0_0_0/0.06)]"
      aria-label="Session timeline"
    >
      <header className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-medium [text-wrap:balance]">
          Session timeline
        </h2>
        <Button
          variant="ghost"
          size="sm"
          className="h-8 gap-1 active:scale-[0.96]"
          style={{ transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)" }}
          onClick={() => setCollapsed((v) => !v)}
        >
          <ChevronDown
            aria-hidden
            className="size-3.5"
            style={{
              transform: collapsed ? "rotate(-90deg)" : "rotate(0deg)",
              transitionProperty: "transform",
              transitionDuration: "150ms",
              transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
            }}
          />
          {collapsed ? "Show" : "Hide"}
        </Button>
      </header>
      {!collapsed ? <GanttChart events={ganttEvents} /> : null}
    </section>
  );
}

// ---------------------------------------------------------------------------
// Event row
// ---------------------------------------------------------------------------

const SPEAKER_LABEL: Record<string, string> = {
  human: "human",
  parent_agent: "A2A",
  teammate: "teammate",
  injected: "injected",
  system: "system",
  tool_result: "tool",
  unknown: "unknown",
};

function speakerBadgeLabel(event: TelemetryEvent): string | null {
  if (event.type !== "user_message" && eventDisplayType(event) !== "user_message") {
    return null;
  }
  const speaker = event.speaker;
  if (!speaker) return null;
  return SPEAKER_LABEL[speaker] ?? speaker;
}

const EVENT_TYPE_LABEL: Record<string, string> = {
  user_message: "user",
  assistant_message: "assistant",
  system_message: "system",
  tool_call: "tool_call",
  tool_result: "tool_result",
  subagent_spawn: "subagent",
  permission_mode_change: "permission",
  plan_update: "plan",
  interruption: "interrupt",
  agent_question: "question",
  hook_event: "hook",
  tool_denial: "denial",
  session_meta: "session",
  turn_context: "context",
  mcp_call: "mcp",
  attachment: "attachment",
  response_item: "response",
  event_msg: "event",
  exec_command_begin: "exec begin",
  exec_command_end: "exec end",
  patch_apply: "patch",
  reasoning: "reasoning",
  token_usage: "tokens",
};

/*
 * The three top-level row kinds take a `rowRef` from the parent instead of
 * focusing themselves.
 *
 * What used to live here was `useRovingFocus(focused)`: an effect keyed on
 * `focused` that called `.focus()`. Under virtualization that effect is a
 * focus thief — it runs on MOUNT as well as on change, and rows mount
 * constantly (scrolling back into overscan, or the stream being re-derived by
 * a filter or a keystroke). The parent now owns the move and makes it only in
 * response to an arrow key; see `registerRow` / `focusRow` there.
 */

function EventRow({
  event,
  tool,
  selected,
  query,
  tabIndex,
  rowRef,
  onSelect,
}: {
  event: TelemetryEvent;
  tool: TelemetryTool | "unknown";
  selected?: boolean;
  query?: string;
  tabIndex?: number;
  /** Registered with the parent so it can focus this row on an arrow key. */
  rowRef?: Ref<HTMLButtonElement>;
  onSelect?: () => void;
}) {
  const occurredAt = new Date(event.occurred_at);
  const displayType = eventDisplayType(event);
  const summary = compactEventSummary(event, tool);
  return (
    <button
      ref={rowRef}
      type="button"
      className={cn(
        "flex w-full cursor-pointer items-center gap-2 rounded-md border px-2 py-1.5 text-left",
        selected && "border-foreground/40 ring-1 ring-foreground/20",
      )}
      data-testid="transcripts-event-row"
      tabIndex={tabIndex ?? 0}
      onClick={onSelect}
      onKeyDown={(e) => {
        // Handled explicitly rather than relying on the button's implicit
        // click: `preventDefault` also stops the browser synthesising one, so
        // the handler runs exactly once.
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect?.();
        }
      }}
    >
      <Badge variant="secondary" className="shrink-0 text-[10px]">
        {EVENT_TYPE_LABEL[displayType] ?? EVENT_TYPE_LABEL[event.type] ?? humanizeType(displayType)}
      </Badge>
      {speakerBadgeLabel(event) ? (
        <Badge
          variant="outline"
          className="shrink-0 text-[10px]"
          data-testid="transcripts-speaker-badge"
        >
          {speakerBadgeLabel(event)}
        </Badge>
      ) : null}
      <span className="min-w-0 flex-1 truncate text-sm">
        {summary ? (
          highlightMatch(summary, query)
        ) : (
          <span className="text-muted-foreground">Inspect payload</span>
        )}
      </span>
      <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
        #{event.seq}
      </span>
      {!isSentinelDate(occurredAt) && (
        <span
          className="hidden shrink-0 text-[10px] text-muted-foreground sm:inline"
          title={occurredAt.toLocaleString()}
        >
          {formatRelative(occurredAt)}
        </span>
      )}
    </button>
  );
}

type GroupHeaderItem = Extract<VirtualStreamItem, { kind: "group-header" }>;
type GroupMemberItem = Extract<VirtualStreamItem, { kind: "group-member" }>;

/**
 * Chrome only.
 *
 * A group's members are their own virtual rows (`GroupMemberRow`), so this
 * renders the toggle and nothing else — the alternative, mapping `item.events`
 * here, put an unbounded number of DOM rows inside ONE virtual item and made
 * expanding a long run bypass windowing entirely.
 */
function PlumbingGroupHeader({
  item,
  hidden,
  expanded,
  tabIndex,
  rowRef,
  onToggle,
}: {
  item: GroupHeaderItem;
  hidden: boolean;
  expanded: boolean;
  tabIndex?: number;
  /** Registered with the parent so it can focus this row on an arrow key. */
  rowRef?: Ref<HTMLButtonElement>;
  onToggle: () => void;
}) {
  return (
    <div className="rounded-md border border-dashed bg-muted/20" data-testid="transcripts-plumbing-group">
      <button
        ref={rowRef}
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs text-muted-foreground hover:text-foreground"
        tabIndex={tabIndex ?? 0}
        onClick={onToggle}
        data-testid="transcripts-plumbing-group-toggle"
      >
        <ChevronDown
          aria-hidden
          className="size-3.5 shrink-0"
          style={{ transform: expanded ? "rotate(0deg)" : "rotate(-90deg)" }}
        />
        <span className="min-w-0 truncate">
          {plumbingGroupLabel(item.counts, { hidden })}
        </span>
        <span className="ml-auto font-mono text-[10px]">
          #{item.events[0].seq}–{item.events[item.events.length - 1].seq}
        </span>
      </button>
    </div>
  );
}

const FORK_EXPLANATION =
  "These events were undone by a rewind and are not part of the final conversation.";

/**
 * A rewound subtree. Collapsed by default and explicitly labelled so nobody
 * reads abandoned work as work that happened — expanding renders the same
 * `EventRow`s, so nothing is ever dropped from the stream.
 */
function ForkGroupHeader({
  item,
  expanded,
  tabIndex,
  rowRef,
  onToggle,
}: {
  item: GroupHeaderItem;
  expanded: boolean;
  tabIndex?: number;
  /** Registered with the parent so it can focus this row on an arrow key. */
  rowRef?: Ref<HTMLButtonElement>;
  onToggle: () => void;
}) {
  return (
    <div
      className="rounded-md border border-dashed border-muted-foreground/40 bg-muted/10"
      data-testid="transcripts-fork-group"
      title={FORK_EXPLANATION}
    >
      <button
        ref={rowRef}
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-xs text-muted-foreground hover:text-foreground"
        tabIndex={tabIndex ?? 0}
        onClick={onToggle}
        aria-label={`${forkGroupLabel(item.events, item.counts)}. ${FORK_EXPLANATION}`}
        data-testid="transcripts-fork-group-toggle"
      >
        <ChevronDown
          aria-hidden
          className="size-3.5 shrink-0"
          style={{ transform: expanded ? "rotate(0deg)" : "rotate(-90deg)" }}
        />
        <GitBranch aria-hidden className="size-3.5 shrink-0" />
        <span className="min-w-0 truncate">
          {forkGroupLabel(item.events, item.counts)}
        </span>
      </button>
    </div>
  );
}

/**
 * One member of an expanded group, as its own virtual row.
 *
 * The dashed left border is what keeps a run reading as one block now that the
 * members are siblings of their header rather than its children; the row itself
 * is an ordinary `EventRow`, so an event inside a rewind or a plumbing run is
 * as selectable, focusable and inspectable as any other.
 */
function GroupMemberRow({
  item,
  tool,
  selected,
  query,
  tabIndex,
  rowRef,
  onSelect,
}: {
  item: GroupMemberItem;
  tool: TelemetryTool | "unknown";
  selected?: boolean;
  query?: string;
  tabIndex?: number;
  rowRef?: Ref<HTMLButtonElement>;
  onSelect: () => void;
}) {
  const fork = item.groupKind === "fork";
  return (
    <div
      className={cn(
        "border-l border-dashed px-1",
        fork ? "border-muted-foreground/40 bg-muted/10" : "bg-muted/20",
        item.isLast && "rounded-b-md border-b pb-1",
      )}
      data-testid={
        fork ? "transcripts-fork-group-member" : "transcripts-plumbing-group-member"
      }
      title={fork ? FORK_EXPLANATION : undefined}
    >
      {/* Said once per run, on the first member, exactly as it was said once
          per expanded group before the flattening. */}
      {fork && item.isFirst ? (
        <p className="px-1 pb-1 text-[10px] text-muted-foreground">{FORK_EXPLANATION}</p>
      ) : null}
      <EventRow
        event={item.event}
        tool={tool === "unknown" ? inferTool(item.event) : tool}
        selected={selected}
        query={query}
        tabIndex={tabIndex}
        rowRef={rowRef}
        onSelect={onSelect}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Payload extractors
// ---------------------------------------------------------------------------

type ToolClassKey =
  TelemetryToolClass;

type ToolClassCounts = Record<ToolClassKey, number>;

interface ToolClassInfo {
  key: ToolClassKey;
  label: string;
  Icon: LucideIcon;
  className: string;
}

const TOOL_CLASSES: Record<ToolClassKey, ToolClassInfo> = {
  shell: {
    key: "shell",
    label: "Shell",
    Icon: Terminal,
    className:
      "border-surface-success-border bg-surface-success text-surface-success-foreground",
  },
  file_read: {
    key: "file_read",
    label: "File read",
    Icon: FileText,
    className:
      "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  file_edit: {
    key: "file_edit",
    label: "File edit",
    Icon: Pencil,
    className:
      "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  },
  file_write: {
    key: "file_write",
    label: "File write",
    Icon: Pencil,
    className:
      "border-surface-error-border bg-surface-error text-surface-error-foreground",
  },
  search: {
    key: "search",
    label: "Search",
    Icon: Search,
    className:
      "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  subagent: {
    key: "subagent",
    label: "Subagent",
    Icon: Users,
    className:
      "border-border bg-muted text-muted-foreground",
  },
  plan: {
    key: "plan",
    label: "Plan",
    Icon: Bot,
    className:
      "border-border bg-muted text-muted-foreground",
  },
  mcp: {
    key: "mcp",
    label: "MCP",
    Icon: Network,
    className:
      "border-border bg-muted text-muted-foreground",
  },
  browser: {
    key: "browser",
    label: "Browser",
    Icon: Monitor,
    className:
      "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  network: {
    key: "network",
    label: "Network",
    Icon: Globe,
    className:
      "border-border/50 bg-accent/40 text-brand-accent",
  },
  other: {
    key: "other",
    label: "Other",
    Icon: Wrench,
    className:
      "border-border bg-muted text-muted-foreground",
  },
};

const FILTER_TOOL_CLASS_KEYS: readonly Exclude<ToolClassKey, "other">[] = [
  "shell",
  "file_read",
  "file_edit",
  "file_write",
  "search",
  "subagent",
  "plan",
  "mcp",
  "browser",
  "network",
];

const EMPTY_TOOL_CLASS_COUNTS: ToolClassCounts = {
  shell: 0,
  file_read: 0,
  file_edit: 0,
  file_write: 0,
  search: 0,
  subagent: 0,
  plan: 0,
  mcp: 0,
  browser: 0,
  network: 0,
  other: 0,
};

function ToolClassFilterBar({
  value,
  counts,
  totalCount,
  onChange,
  hiddenPlumbingCount,
  showPlumbing,
  onTogglePlumbing,
  forkCount,
  hasForks,
  showForks,
  onToggleForks,
  branchingDegraded,
  query,
  onQueryChange,
  searchRef,
  matchCount,
  searching,
  hasMore,
  serverSearchActive,
}: {
  value: TelemetryToolClass | "all";
  counts: ToolClassCounts;
  totalCount: number;
  onChange: (value: TelemetryToolClass | "all") => void;
  hiddenPlumbingCount: number;
  showPlumbing: boolean;
  onTogglePlumbing: () => void;
  forkCount: number;
  hasForks: boolean;
  showForks: boolean;
  onToggleForks: () => void;
  branchingDegraded: boolean;
  query: string;
  onQueryChange: (value: string) => void;
  searchRef: RefObject<HTMLInputElement | null>;
  matchCount: number;
  searching: boolean;
  hasMore: boolean;
  /** Whether the session-wide panel is mounted and owns the honest total. */
  serverSearchActive: boolean;
}) {
  // This counter only ever covered the loaded, summary-truncated events. Say
  // so whenever the session-wide panel is up to carry the real number, instead
  // of letting a bare "3 matches" read as "three matches in this session".
  const matchLabel =
    matchCount === 0
      ? "No matches"
      : `${matchCount} match${matchCount === 1 ? "" : "es"}`;
  const matchScope = serverSearchActive || hasMore ? " in loaded events" : "";
  return (
    <div className="space-y-2 border-b pb-3">
      <div
        className="flex flex-wrap items-center gap-2"
        aria-label="Filter events by tool class"
      >
        <Button
          type="button"
          variant={value === "all" ? "secondary" : "outline"}
          size="sm"
          className="h-8 gap-1.5 px-3 text-xs"
          onClick={() => onChange("all")}
        >
          <span>All</span>
          <span className="min-w-4 rounded bg-muted px-1 font-mono text-[10px] text-muted-foreground">
            {totalCount}
          </span>
        </Button>
        {FILTER_TOOL_CLASS_KEYS.map((key) => {
          const toolClass = TOOL_CLASSES[key];
          const Icon = toolClass.Icon;
          const count = counts[key];
          return (
            <Button
              key={key}
              type="button"
              variant={value === key ? "secondary" : "outline"}
              size="sm"
              className={cn(
                "h-8 gap-1.5 px-2.5 text-xs",
                value === key && toolClass.className,
              )}
              onClick={() => onChange(key)}
            >
              <Icon className="size-3" aria-hidden />
              <span>{toolClass.label}</span>
              <span className="min-w-4 rounded bg-muted px-1 font-mono text-[10px] text-muted-foreground">
                {count}
              </span>
            </Button>
          );
        })}
        <Button
          type="button"
          variant={showPlumbing ? "secondary" : "outline"}
          size="sm"
          className="ml-auto h-8 px-3 text-xs"
          onClick={onTogglePlumbing}
          data-testid="transcripts-show-plumbing"
        >
          {showPlumbing ? "Hide plumbing" : `Show plumbing${hiddenPlumbingCount ? ` (${hiddenPlumbingCount})` : ""}`}
        </Button>
        {hasForks ? (
          <Button
            type="button"
            variant={showForks ? "secondary" : "outline"}
            size="sm"
            className="h-8 px-3 text-xs"
            onClick={onToggleForks}
            data-testid="transcripts-show-forks"
          >
            {showForks ? "Collapse rewound branches" : "Expand rewound branches"}
          </Button>
        ) : null}
      </div>
      {branchingDegraded ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="transcripts-branching-degraded"
        >
          Branch detection unavailable for this session
        </p>
      ) : null}
      {forkCount > 0 ? (
        <p
          className="text-xs text-muted-foreground"
          data-testid="transcripts-fork-summary"
        >
          {forkCount} rewound branch{forkCount === 1 ? "" : "es"}{" "}
          {showForks ? "expanded" : "hidden"}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2" role="search">
        <SearchField
          ref={searchRef}
          aria-label="Search events"
          placeholder="Search events…"
          value={query}
          onValueChange={onQueryChange}
          data-testid="transcripts-event-search"
          className="w-full max-w-sm"
          type="search"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              onQueryChange("");
            }
          }}
        />
        {searching ? (
          <span
            className="text-xs text-muted-foreground"
            data-testid="transcripts-event-search-count"
            aria-live="polite"
          >
            {matchLabel}
            {matchScope}
          </span>
        ) : null}
      </div>
    </div>
  );
}

function classifyToolName(name: string | null): ToolClassInfo {
  if (!name) return TOOL_CLASSES.other;
  const raw = name.trim();
  const lower = raw.toLowerCase();

  if (
    raw === "Bash" ||
    lower === "bash" ||
    lower === "exec_command" ||
    lower === "exec" ||
    lower === "run_terminal_command" ||
    lower === "write_stdin" ||
    lower === "send_input"
  ) {
    return TOOL_CLASSES.shell;
  }
  if (lower === "read" || lower === "read_file" || lower === "view_image") {
    return TOOL_CLASSES.file_read;
  }
  if (
    lower === "edit" ||
    lower === "multiedit" ||
    lower === "apply_patch" ||
    lower === "str_replace" ||
    lower === "search_replace" ||
    lower === "insert"
  ) {
    return TOOL_CLASSES.file_edit;
  }
  if (lower === "write" || lower === "create_file") return TOOL_CLASSES.file_write;
  if (
    lower === "grep" ||
    lower === "glob" ||
    lower === "tool_search" ||
    lower === "search_query" ||
    lower === "image_query"
  ) {
    return TOOL_CLASSES.search;
  }
  if (
    lower === "task" ||
    lower === "taskcreate" ||
    lower.includes("agent") ||
    lower === "wait_agent" ||
    lower === "close_agent"
  ) {
    return TOOL_CLASSES.subagent;
  }
  if (
    lower === "todowrite" ||
    lower === "enterplanmode" ||
    lower === "exitplanmode" ||
    lower === "update_plan"
  ) {
    return TOOL_CLASSES.plan;
  }
  if (lower.startsWith("mcp__") || lower.includes("mcp_") || lower === "mcp_call") {
    return TOOL_CLASSES.mcp;
  }
  if (lower.startsWith("browser_") || lower.includes("playwright")) {
    return TOOL_CLASSES.browser;
  }
  if (
    lower === "webfetch" ||
    lower === "websearch" ||
    lower === "web" ||
    lower === "weather" ||
    lower === "finance" ||
    lower === "sports"
  ) {
    return TOOL_CLASSES.network;
  }
  return TOOL_CLASSES.other;
}

function classifyEventToolClass(
  event: TelemetryEvent,
  tool: TelemetryTool | "unknown",
): ToolClassInfo {
  if (event.type === "tool_call") {
    return classifyToolName(extractToolCall(event.payload, tool).name);
  }
  if (
    event.type === "mcp_call" ||
    event.type === "exec_command_begin" ||
    event.type === "exec_command_end" ||
    event.type === "patch_apply"
  ) {
    return classifyToolName(extractMetaLabel(event.payload, tool) ?? event.type);
  }
  return TOOL_CLASSES.other;
}

function buildToolClassCounts(
  events: TelemetryEvent[],
  tool: TelemetryTool | "unknown",
): ToolClassCounts {
  const counts = { ...EMPTY_TOOL_CLASS_COUNTS };
  for (const event of events) {
    counts[classifyEventToolClass(event, tool).key] += 1;
  }
  return counts;
}

function normalizeToolInput(input: unknown): unknown {
  if (typeof input !== "string") return input;
  const trimmed = input.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return input;
  try {
    return JSON.parse(trimmed);
  } catch {
    return input;
  }
}

function summarizeToolInput(input: unknown, key: ToolClassKey): string | null {
  const record = asRecord(input);
  if (!record) {
    return typeof input === "string" ? truncateInline(input, 180) : null;
  }

  if (key === "shell") {
    return readString(record, "command", "cmd", "chars");
  }
  if (key === "file_read" || key === "file_edit" || key === "file_write") {
    const path = readString(record, "file_path", "path", "filename", "target_file", "file");
    const oldString = readString(record, "old_string");
    const newString = readString(record, "new_string", "content");
    if (path && oldString && newString) {
      return `${path} · ${truncateInline(oldString, 64)} -> ${truncateInline(newString, 64)}`;
    }
    if (path) return path;
  }
  if (key === "search") {
    const query = readString(record, "query", "pattern", "q");
    const path = readString(record, "path", "include", "glob");
    if (query && path) return `${query} · ${path}`;
    return query ?? path;
  }
  if (key === "subagent") {
    return readString(record, "description", "prompt", "message", "target");
  }
  if (key === "plan") {
    const plan = record.plan;
    if (Array.isArray(plan)) return `${plan.length} plan items`;
    return readString(record, "step", "status");
  }
  if (key === "mcp") {
    return readString(record, "server", "tool", "resource", "uri", "query");
  }
  if (key === "browser" || key === "network") {
    return readString(record, "url", "location", "q", "query", "ref_id");
  }
  return readString(record, "name", "type", "id");
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function readString(
  record: Record<string, unknown>,
  ...keys: string[]
): string | null {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) {
      return truncateInline(value.trim(), 180);
    }
    if (typeof value === "number" || typeof value === "boolean") {
      return String(value);
    }
  }
  return null;
}

/**
 * Payload keys the in-page filter must not see.
 *
 * Machine identity, not content: summary mode carries them for the Gantt and
 * no row ever renders them. Left in the haystack, a short hex query (`fe`,
 * `cafe`) hits a pair of UUIDs with probability ≈22%, so roughly one row in
 * five is reported as a match with nothing highlighted in it — and the
 * "N matches in loaded events" counter over-reports to match.
 */
const LINEAGE_ONLY_PAYLOAD_KEYS = new Set(["uuid", "parentUuid", "isSidechain"]);

function eventMatchesQuery(
  event: TelemetryEvent,
  query: string,
  tool: TelemetryTool | "unknown",
): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  // Top level only, so a `uuid` that is genuinely part of a tool's arguments
  // stays searchable.
  const payload = Object.fromEntries(
    Object.entries(event.payload ?? {}).filter(
      ([key]) => !LINEAGE_ONLY_PAYLOAD_KEYS.has(key),
    ),
  );
  let payloadBlob = "";
  try {
    payloadBlob = JSON.stringify(payload);
  } catch {
    payloadBlob = "";
  }
  const haystack = [
    event.type,
    eventDisplayType(event),
    EVENT_TYPE_LABEL[event.type] ?? "",
    humanizeType(eventDisplayType(event)),
    String(event.seq),
    `#${event.seq}`,
    event.speaker ?? "",
    speakerBadgeLabel(event) ?? "",
    compactEventSummary(event, tool) ?? "",
    payloadBlob,
  ]
    .join("\n")
    .toLowerCase();
  return haystack.includes(needle);
}

function highlightMatch(text: string, query: string | undefined): ReactNode {
  const needle = query?.trim() ?? "";
  if (!needle) return text;
  const index = text.toLowerCase().indexOf(needle.toLowerCase());
  if (index < 0) return text;
  return (
    <>
      {text.slice(0, index)}
      <mark className="rounded-sm bg-primary/20 text-foreground">
        {text.slice(index, index + needle.length)}
      </mark>
      {text.slice(index + needle.length)}
    </>
  );
}

function compactEventSummary(
  event: TelemetryEvent,
  tool: TelemetryTool | "unknown",
): string | null {
  const { type, payload } = event;
  const display = eventDisplayType(event);
  if (
    type === "user_message" ||
    type === "assistant_message" ||
    type === "system_message" ||
    display === "user_message" ||
    display === "assistant_message"
  ) {
    return extractMessageText(payload, tool);
  }
  if (type === "tool_call" || display === "tool_call") {
    const { name, input } = extractToolCall(payload, tool);
    const displayInput = normalizeToolInput(input);
    const toolClass = classifyToolName(name);
    const summary = summarizeToolInput(displayInput, toolClass.key);
    return [name, summary].filter(Boolean).join(" · ") || null;
  }
  if (type === "tool_result" || display === "tool_result") {
    const text = extractToolResult(payload, tool);
    return text ? truncateInline(text.replace(/\s+/g, " "), 160) : null;
  }
  if (
    type === "mcp_call" ||
    type === "exec_command_begin" ||
    type === "exec_command_end" ||
    type === "patch_apply" ||
    type === "subagent_spawn"
  ) {
    return extractMetaLabel(payload, tool);
  }
  return (
    extractMessageText(payload, tool) ??
    extractMetaLabel(payload, tool) ??
    (typeof payload.input_summary === "string" ? payload.input_summary : null)
  );
}

/**
 * How recently a session must have produced an event to count as still
 * running. There is no `ended_at` on the session row — `last_event_at` is the
 * only liveness signal the read API carries — so this is a heuristic, and it
 * is deliberately a generous one: the cost of being wrong is one cached 30s
 * poll of a session that has actually finished.
 */
const LIVE_SESSION_WINDOW_MS = 15 * 60 * 1000;

export function isSessionLive(
  session: Pick<TelemetrySession, "last_event_at"> | null | undefined,
  now: number = Date.now(),
): boolean {
  // No timestamp at all: a session with events still arriving is far more
  // likely than one that ended without ever recording when, and the poll is
  // the cheaper direction to be wrong in.
  if (!session) return false;
  if (!session.last_event_at) return true;
  const last = new Date(session.last_event_at).getTime();
  if (!Number.isFinite(last)) return true;
  return now - last < LIVE_SESSION_WINDOW_MS;
}

function inferTool(event: TelemetryEvent): TelemetryTool | "unknown" {
  const p = event.payload as Record<string, unknown>;
  // Claude JSONL lines carry top-level `sessionId` + `uuid`; Codex wraps
  // its semantic body in an inner `payload`.
  if (typeof p.sessionId === "string" || typeof p.uuid === "string") {
    return "claude";
  }
  if (p.git_remotes || p.hunkId || p.tool_calls) return "grok";
  if (p.payload && typeof p.payload === "object") return "codex";
  return "unknown";
}

/**
 * Pull rendered text out of message events. Claude's `message.content` is
 * either a string or a block array (`{type:"text"|"tool_use"|"tool_result"}`);
 * Codex stashes the user/assistant text inside `payload.payload.*`.
 */
function extractMessageText(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (isSummaryPayload(payload)) {
    return readString(payload, "text", "message", "content");
  }
  if (tool === "claude" || tool === "unknown") {
    const message = (payload as { message?: unknown }).message;
    if (message && typeof message === "object") {
      const content = (message as { content?: unknown }).content;
      if (typeof content === "string") return content;
      if (Array.isArray(content)) {
        const parts: string[] = [];
        for (const block of content) {
          if (!block || typeof block !== "object") continue;
          const b = block as Record<string, unknown>;
          if (b.type === "text" && typeof b.text === "string") {
            parts.push(b.text);
          } else if (b.type === "tool_use" && typeof b.name === "string") {
            parts.push(
              `[tool_use ${b.name}] ${truncateInline(JSON.stringify(b.input ?? {}))}`,
            );
          } else if (b.type === "tool_result") {
            const inner =
              typeof b.content === "string"
                ? b.content
                : JSON.stringify(b.content ?? "");
            parts.push(`[tool_result] ${truncateInline(inner)}`);
          }
        }
        if (parts.length > 0) return parts.join("\n\n");
      }
    }
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const i = inner as Record<string, unknown>;
      if (typeof i.text === "string") return i.text;
      if (typeof i.message === "string") return i.message;
      if (typeof i.content === "string") return i.content;
    }
  }
  if (tool === "grok" || tool === "unknown") {
    const content = payload.content;
    if (typeof content === "string") return content;
    if (Array.isArray(content)) {
      const texts = content
        .filter((block): block is { type?: string; text?: string } =>
          Boolean(block && typeof block === "object"),
        )
        .map((block) => block.text)
        .filter((text): text is string => typeof text === "string");
      if (texts.length) return texts.join("\n\n");
    }
  }
  return null;
}

function extractToolCall(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): { name: string | null; input: unknown } {
  if (isSummaryPayload(payload)) {
    return {
      name: readString(payload, "name", "tool", "tool_name"),
      input: payload.input_summary,
    };
  }
  // Claude tool_use blocks live inside `message.content`; older Claude
  // lines also expose them at the top level for `tool_call` events.
  if (tool === "claude" || tool === "unknown") {
    const message = (payload as { message?: unknown }).message;
    if (message && typeof message === "object") {
      const content = (message as { content?: unknown }).content;
      if (Array.isArray(content)) {
        for (const block of content) {
          if (block && typeof block === "object") {
            const b = block as Record<string, unknown>;
            if (b.type === "tool_use") {
              return {
                name: typeof b.name === "string" ? b.name : null,
                input: b.input,
              };
            }
          }
        }
      }
    }
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const i = inner as Record<string, unknown>;
      const name =
        typeof i.name === "string"
          ? i.name
          : typeof i.tool === "string"
            ? i.tool
            : null;
      const input =
        i.arguments !== undefined
          ? i.arguments
          : i.input !== undefined
            ? i.input
            : i.params;
      return { name, input };
    }
  }
  if (tool === "grok" || tool === "unknown") {
    const calls = payload.tool_calls;
    if (Array.isArray(calls) && calls[0] && typeof calls[0] === "object") {
      const call = calls[0] as Record<string, unknown>;
      return {
        name: typeof call.name === "string" ? call.name : null,
        input: normalizeToolInput(call.arguments ?? call.input),
      };
    }
    if (typeof payload.tool_name === "string") {
      return {
        name: payload.tool_name,
        input: normalizeToolInput(payload.arguments ?? payload.input),
      };
    }
  }
  return { name: null, input: undefined };
}

function extractToolResult(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (isSummaryPayload(payload)) {
    return readString(payload, "text", "output", "content");
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const i = inner as Record<string, unknown>;
      if (typeof i.output === "string") return i.output;
      if (typeof i.stdout === "string" || typeof i.stderr === "string") {
        return [
          typeof i.stdout === "string" ? i.stdout : "",
          typeof i.stderr === "string" ? `\n[stderr]\n${i.stderr}` : "",
        ].join("");
      }
    }
  }
  if (tool === "grok" || tool === "unknown") {
    const grokOut = readString(payload, "output", "content", "result", "text");
    if (grokOut) return grokOut;
  }
  if (tool === "claude" || tool === "unknown") {
    // Claude ships tool_result as a user_message; the type was assigned at
    // ingestion. If this is somehow a real tool_result event, dig into
    // `message.content` for the tool_result block.
    const message = (payload as { message?: unknown }).message;
    if (message && typeof message === "object") {
      const content = (message as { content?: unknown }).content;
      if (typeof content === "string") return content;
      if (Array.isArray(content)) {
        for (const block of content) {
          if (block && typeof block === "object") {
            const b = block as Record<string, unknown>;
            if (b.type === "tool_result") {
              if (typeof b.content === "string") return b.content;
              if (Array.isArray(b.content)) {
                return b.content
                  .map((x) =>
                    typeof x === "object" && x && "text" in x
                      ? String((x as { text?: unknown }).text ?? "")
                      : JSON.stringify(x),
                  )
                  .join("\n");
              }
            }
          }
        }
      }
    }
  }
  return null;
}

function extractMetaLabel(
  payload: Record<string, unknown>,
  tool: TelemetryTool | "unknown",
): string | null {
  if (isSummaryPayload(payload)) {
    return readString(payload, "type", "name", "status");
  }
  if (tool === "claude" || tool === "unknown") {
    const att = (payload as { attachment?: unknown }).attachment;
    if (att && typeof att === "object") {
      const t = (att as { type?: unknown }).type;
      if (typeof t === "string") return t;
    }
  }
  if (tool === "codex" || tool === "unknown") {
    const inner = (payload as { payload?: unknown }).payload;
    if (inner && typeof inner === "object") {
      const t = (inner as { type?: unknown }).type;
      if (typeof t === "string") return t;
    }
  }
  if (tool === "grok" || tool === "unknown") {
    return readString(payload, "name", "tool_name", "subtype", "type");
  }
  return null;
}

function isSummaryPayload(payload: Record<string, unknown>): boolean {
  return payload._summary === true;
}

function NotFoundState() {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-3 py-16 text-center">
      <h2 className="text-lg font-semibold">Session not found</h2>
      <p className="max-w-sm text-sm text-muted-foreground">
        This transcript either doesn&apos;t exist or belongs to a different
        user. Telemetry is scoped per-user, only the daemon&apos;s
        authenticated owner can read it.
      </p>
      <Link
        href="/transcripts"
        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
      >
        Back to transcripts
      </Link>
    </div>
  );
}

/**
 * Which GROUP — if any — holds `seq`, in the grouped (pre-flattening) stream.
 *
 * That group has to open for the reader to be scrolled to the event itself,
 * and the answer must be an identity: the index of a group stops meaning
 * anything the moment its members become rows of their own.
 */
function groupIdForSeq(items: StreamItem[], seq: number | null): string | null {
  if (seq == null) return null;
  for (const item of items) {
    if (item.kind === "event") continue;
    if (item.events.some((event) => event.seq === seq)) return item.id;
  }
  return null;
}

function truncateInline(s: string, max = 120): string {
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}
