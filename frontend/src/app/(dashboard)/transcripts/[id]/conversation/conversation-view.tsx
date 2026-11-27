"use client";

/**
 * `/transcripts/[id]` read as a conversation (Project 031, L2-2).
 *
 * The Events view answers "what did the daemon ship?"; this one answers "what
 * happened?". Same loader (`useSessionEvents`), same classification, same
 * pagination — a different projection and a different reading contract.
 *
 * Deliberately thin. The folding lives in `buildConversation`, the row shapes
 * in the block components, the windowing in `ConversationList`. What is left
 * here is the state that is genuinely this view's: `showPlumbing`, the
 * expansion of rewind groups, the one-shot scroll request, and (L2-3) the
 * search box that drives the floating find bar.
 *
 * `initialSeq` is the `?seq=` deep link, resolved here rather than in the
 * route component so the "wait for the first page, then refetch a window
 * around it" sequence can see the loaded events; `scrollToSeq` also goes out
 * through `handleRef` for callers that already know the seq.
 */

import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type Ref,
} from "react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  useTelemetrySession,
  useTelemetrySessionTree,
  type TelemetrySession,
} from "@/lib/api/telemetry";

import { sessionHref } from "../../_components/session-chrome";

import { TextBlockView, ThinkingBlockView } from "./block-views";
import { ConversationList } from "./conversation-list";
import { DisclosureProvider } from "./disclosure";
import { FindBar } from "./find-bar";
import {
  READING_LENSES,
  applyReadingLens,
  emptyLensCopy,
  readingLensCounts,
  type ReadingLens,
} from "./reading-lens";
import { InlineMarker, RewindGroup } from "./markers";
import {
  buildConversation,
  collapseMarkerRuns,
  flattenConversation,
  type CollapsedBlock,
  type ConversationBlock,
  type ConversationModel,
  type ConversationRewindBlock,
  type ConversationRow,
  type ConversationSubagentBlock,
} from "./model";
import { PromptCard } from "./prompt-card";
import { SessionDigestPanel } from "./session-digest-panel";
import { SessionHeader } from "./session-header";
import { SubagentCard, ToolCard, type SubagentChildSummary } from "./tool-card";
import { ToolWallRow } from "./tool-wall";
import { TurnRail } from "./turn-rail";
import { isSessionLive } from "../page";
import { useSessionEvents } from "./use-session-events";
import { useHumanSessionTurns } from "./use-session-turns";

/** The imperative surface callers drive to land on a seq they already know. */
export interface ConversationViewHandle {
  scrollToSeq: (seq: number) => void;
}

/** How long the landed-on row stays tinted. Long enough to find, short enough to forget. */
const HIGHLIGHT_MS = 2000;

/**
 * How long a scroll-driven page request may go unanswered before the manual
 * "Load more" comes back. Paging normally lands in well under a second; two
 * seconds of nothing means the automatic path did not work in this browser,
 * and a reader parked at the bottom of a session needs a way forward that
 * does not depend on it.
 */
const PAGE_STALL_MS = 2000;

/**
 * How long after a spawn a child session may start and still be taken as
 * THAT spawn's child. See `subagentHrefByBlockId`.
 */
const SUBAGENT_LINK_WINDOW_MS = 120_000;

/** `IntersectionObserver` support is a fact about the build, not a subscription. */
const subscribeNever = () => () => {};

/**
 * Match `subagent` blocks to the child sessions in the tree.
 *
 * There is no id to join on, so this is two passes, strongest evidence
 * first:
 *
 *  1. BY NAME. `TelemetrySession.nick` is derived server-side from the
 *     child's own `description`/`subagent_type` (`nick_from_payload`,
 *     `src/neura/telemetry/chat_network.py`) — the same two fields the spawn
 *     block carries. An exact match on either is a join, not a guess, and it
 *     is what makes parallel spawns work at all.
 *  2. BY TIME, for whatever is left: greedy nearest-after, each child
 *     claimable once, nothing linked outside a two-minute window. Marked
 *     `inferred` and rendered as a best match, because with several agents
 *     launched in ONE assistant message — the normal multi-agent shape this
 *     product exists to read — every spawn shares an `occurred_at` and the
 *     order the hosts happened to register in carries no information. Up to
 *     two links in three were simply wrong, and nothing on screen said so.
 *
 * FAILURE MODE, accepted: a child whose `started_at` precedes its spawn
 * event's `occurred_at` — clock skew between the harness and the child's own
 * host, or a spawn logged after the fact — gets no link at all, and so does
 * any spawn whose child took longer than the window to register. That is the
 * side to fail on: a missing link costs the reader one click through the
 * child chips in the header.
 */
export interface SubagentLink {
  href: string;
  /** What the child session's own timestamps say about it. */
  child: SubagentChildSummary;
  /** Matched by TIME, not by name — the label says so. */
  inferred: boolean;
}

/** Comparable form of a spawn's or a child's name. */
function normalizeNick(value: string | null | undefined): string | null {
  const text = value?.trim().toLowerCase() ?? "";
  return text ? text : null;
}

function subagentHrefByBlockId(
  model: ConversationModel,
  children: { session: TelemetrySession }[],
): Map<string, SubagentLink> {
  const hrefs = new Map<string, SubagentLink>();
  if (children.length === 0) return hrefs;

  const spawns: ConversationSubagentBlock[] = [];
  for (const turn of model.turns) {
    // Top-level blocks only, so the spawns nested inside a `rewind` are left
    // out: that work was undone, and pairing it with a surviving child would
    // be a guess on top of a guess.
    for (const block of turn.blocks) {
      if (block.kind === "subagent") spawns.push(block);
    }
  }
  if (spawns.length === 0) return hrefs;
  spawns.sort((a, b) => a.seq - b.seq);

  const candidates = children
    .map((child) => ({ session: child.session, at: Date.parse(child.session.started_at ?? "") }))
    .filter((child) => Number.isFinite(child.at))
    .sort((a, b) => a.at - b.at);
  const claimed = new Set<number>();

  const link = (spawn: ConversationSubagentBlock, index: number, inferred: boolean) => {
    claimed.add(index);
    const session = candidates[index].session;
    const ms = Date.parse(session.last_event_at ?? "") - Date.parse(session.started_at ?? "");
    hrefs.set(spawn.id, {
      href: sessionHref(session),
      child: {
        // Elapsed time is not evidence of COMPLETION — every session that
        // produced one event has some — so this asks the same question the
        // live poll asks: has anything arrived recently? A subagent whose
        // last event was seconds ago is still working, however long it has
        // been going.
        status: isSessionLive(session) ? "running" : "done",
        duration: Number.isFinite(ms) && ms > 0 ? formatChildDuration(ms) : null,
      },
      inferred,
    });
  };

  // Pass 1 — by name. A spawn whose description or agent type IS a child's
  // nick is joined to it outright, in any order and at any distance.
  const remaining: ConversationSubagentBlock[] = [];
  for (const spawn of spawns) {
    const names = [normalizeNick(spawn.description), normalizeNick(spawn.subagentType)].filter(
      (name): name is string => name !== null,
    );
    const index = candidates.findIndex((candidate, position) => {
      if (claimed.has(position)) return false;
      const nick = normalizeNick(candidate.session.nick);
      return nick !== null && names.includes(nick);
    });
    if (index === -1) remaining.push(spawn);
    else link(spawn, index, false);
  }

  // Pass 2 — by time, for the spawns no name could place.
  for (const spawn of remaining) {
    const spawnedAt = Date.parse(spawn.event.occurred_at ?? "");
    if (!Number.isFinite(spawnedAt)) continue;
    for (let index = 0; index < candidates.length; index += 1) {
      const delta = candidates[index].at - spawnedAt;
      if (delta < 0) continue;
      // Ascending by `started_at`, so the first one past the window means
      // every remaining candidate is too.
      if (delta > SUBAGENT_LINK_WINDOW_MS) break;
      if (claimed.has(index)) continue;
      link(spawn, index, true);
      break;
    }
  }
  return hrefs;
}

/** `2m 5s`, `45s` — a spawn's length, at the precision a scan needs. */
function formatChildDuration(ms: number): string {
  if (ms < 60_000) return `${Math.max(1, Math.round(ms / 1000))}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return seconds > 0 ? `${minutes}m ${seconds}s` : `${minutes}m`;
}

export function ConversationView({
  sessionId,
  initialSeq = null,
  initialQuery = "",
  handleRef,
  /** Tests pin the virtual viewport; the browser measures it. */
  viewportHeight,
}: {
  sessionId: string | undefined;
  initialSeq?: number | null;
  /** `?q=` — the term a cross-session search hit arrived carrying. */
  initialQuery?: string;
  handleRef?: Ref<ConversationViewHandle>;
  viewportHeight?: number;
}) {
  const {
    data: sessionData,
    error: sessionError,
    mutate: retrySession,
  } = useTelemetrySession(sessionId);
  const session: TelemetrySession | null = sessionData ?? null;
  const { data: tree } = useTelemetrySessionTree(sessionId);

  const {
    events,
    nextAfterSeq,
    branching,
    isLoading,
    error,
    retryEvents,
    loadMore,
    reset,
    jumpTo,
    windowAnchor,
  } = useSessionEvents(sessionId, { live: isSessionLive(session) });

  const [showPlumbing, setShowPlumbing] = useState(false);
  const [lens, setLens] = useState<ReadingLens>("all");
  const [expandedRewinds, setExpandedRewinds] = useState<Record<string, boolean>>({});
  const [expandedWalls, setExpandedWalls] = useState<Record<string, boolean>>({});
  const toggleWall = useCallback((id: string) => {
    setExpandedWalls((current) => ({ ...current, [id]: !(current[id] ?? false) }));
  }, []);
  const { turns: humanTurns } = useHumanSessionTurns(sessionId, isSessionLive(session));
  const [visibleSeq, setVisibleSeq] = useState<number | null>(null);
  const onVisibleSeq = useCallback((seq: number | null) => {
    setVisibleSeq((current) => (current === seq ? current : seq));
  }, []);
  const listRef = useRef<HTMLDivElement>(null);
  const onRailWheel = useCallback((event: WheelEvent) => {
    const list = listRef.current;
    if (!list) return;
    list.scrollTop += event.deltaY;
  }, []);
  /*
   * Which marker disclosures are open, by block id — lifted here for exactly
   * the reason `expandedRewinds` is. The list is virtualized, so a row the
   * reader scrolls past is UNMOUNTED; state kept inside `InlineMarker` was
   * state they lost by scrolling down to compare a payload with something
   * later and scrolling back.
   */
  const [expandedMarkers, setExpandedMarkers] = useState<Record<string, boolean>>({});
  const toggleMarker = useCallback((id: string) => {
    setExpandedMarkers((current) => ({ ...current, [id]: !(current[id] ?? false) }));
  }, []);
  /*
   * The seq the reader asked to land on, and nothing else: the row index and
   * the highlight are both DERIVED from it.
   *
   * That is what makes a target past the loaded pages work. The index does not
   * exist when the ask is made; it appears when the right page lands, and a
   * derived index simply becomes a number at that moment. Stored as an index,
   * it would have had to be re-resolved from an effect on every page.
   *
   * The nonce is bumped on every DELIBERATE ask, so re-clicking the hit the
   * list is already parked on still re-scrolls and re-tints.
   */
  const [jump, setJump] = useState<{ seq: number; nonce: number } | null>(null);
  /*
   * "Back to start" CLEARED the target, which is not the same as never having
   * had one. Clearing `jump` alone re-activated the still-set `?seq=` from
   * the URL, and the fetch guard still held the jumped-to key — so the view
   * reloaded the original deep-link window instead of the top of the session.
   */
  const [targetCleared, setTargetCleared] = useState(false);
  // The `(seq, nonce)` whose tint has already faded. Not a boolean: a new ask
  // has a new key, so it starts lit without an effect to reset anything.
  const [fadedKey, setFadedKey] = useState<string | null>(null);

  const tool = session?.tool ?? "unknown";
  // Same rule as the Events view: a walk that failed, or a tool with no parent
  // chain at all, means every event stays inline and nothing is grouped away.
  const groupRewinds = branching !== "unavailable" && branching !== "degraded";

  // The expensive pass. Keyed on the events and the classification ONLY —
  // toggling plumbing must not re-fold the session, it only re-flattens it.
  const model = useMemo(
    () => buildConversation(events, { tool, groupRewinds }),
    [events, tool, groupRewinds],
  );
  const flat = useMemo(
    () => flattenConversation(model, { showPlumbing }),
    [model, showPlumbing],
  );
  const lensed = useMemo(() => applyReadingLens(flat.rows, lens), [flat.rows, lens]);
  const rows = lensed.rows;
  const rowIndexBySeq = lensed.rowIndexBySeq;
  // Filtering must not look like a missing page. The refetch below asks
  // whether the seq was loaded at all, not whether the lens is hiding it.
  const loadedIndex = flat.rowIndexBySeq;
  const lensCounts = useMemo(() => readingLensCounts(model), [model]);

  const subagentHrefs = useMemo(
    () => subagentHrefByBlockId(model, tree?.children ?? []),
    [model, tree],
  );

  /**
   * Ask to land on a seq. Both callers — a server search hit and the
   * imperative handle — go through here, and neither has to know whether the
   * event is loaded: if it is, the derived index below scrolls to it this
   * render; if it is not, the effect fetches its window and the index appears
   * when that page lands.
   */
  // Monotonic across the view's whole life, deliberately: derived from
  // `jump` it would restart at 1 after "Back to start" cleared the ask, and
  // the re-clicked hit would collide with the key its first click was
  // recorded under — the exact case the nonce exists to distinguish.
  const nonceRef = useRef(0);
  const scrollToSeq = useCallback((seq: number) => {
    nonceRef.current += 1;
    setTargetCleared(false);
    setJump({ seq, nonce: nonceRef.current });
  }, []);
  useImperativeHandle(handleRef, () => ({ scrollToSeq }), [scrollToSeq]);

  // A jump outranks `?seq=`: the URL is where the reader arrived, the jump is
  // where they have since asked to go.
  const targetSeq = jump?.seq ?? (targetCleared ? null : initialSeq);
  const targetKey = targetSeq === null ? null : `${targetSeq}:${jump?.nonce ?? 0}`;
  const targetIndex = targetSeq === null ? undefined : rowIndexBySeq.get(targetSeq);
  // The tint is a pointer, not a state: it says "here", then gets out of the
  // way. Only lit once the row actually exists — a target still being fetched
  // has nothing to point at.
  const highlightIndex =
    targetIndex !== undefined && fadedKey !== targetKey ? targetIndex : null;

  useEffect(() => {
    if (targetKey === null || targetIndex === undefined) return;
    const handle = window.setTimeout(() => setFadedKey(targetKey), HIGHLIGHT_MS);
    return () => window.clearTimeout(handle);
  }, [targetKey, targetIndex]);

  /*
   * The one thing a target CANNOT resolve by derivation: an event that is not
   * in the loaded pages at all. Same sequence the Events view runs (page.tsx)
   * — wait for the first page, because before it lands nothing is "missing",
   * then refetch a window anchored ~50 events before the target.
   *
   * Ref-guarded on the ASK — `(seq, nonce)` — because the refetch changes
   * `events` and so re-runs this effect: without a guard a seq that is not in
   * the session at all would refetch forever. Guarding on the bare seq would
   * over-guard instead: after "Back to start" drops the window that held it,
   * re-clicking the same search hit bumps the nonce but would find the seq
   * already marked fetched, and the hit would be silently dead.
   */
  const targetFetched = useRef<string | null>(null);
  useEffect(() => {
    if (targetSeq === null || targetKey === null) return;
    if (events.length === 0) return;
    if (loadedIndex.has(targetSeq)) return;
    if (targetFetched.current === targetKey) return;
    targetFetched.current = targetKey;
    jumpTo(targetSeq);
  }, [targetSeq, targetKey, events, loadedIndex, jumpTo]);

  /*
   * ⌘F / Ctrl+F focuses the session search rather than the browser's own
   * find-in-page, which over a virtualized list can only search the ~60 rows
   * currently mounted. Escape hatch: inside an inspector-like surface the
   * native find is the right tool, so the handler stands down there — same
   * rule, same testid, as the Events view.
   */
  const searchRef = useRef<HTMLInputElement>(null);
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

  // Seeded, not controlled: `?q=` is where the reader arrived from (the
  // cross-session search on /transcripts links here carrying it), and after
  // that the box is theirs. The Events view seeds its own box the same way —
  // dropping the term on the way in was the whole hit, discarded silently.
  const [query, setQuery] = useState(initialQuery);
  const normalizedQuery = query.trim();
  // The panel is the thing that costs a scan: each distinct query is a new SWR
  // key and an unindexed `payload::text ILIKE` over the whole session under a
  // 5s statement timeout. Typing a 14-character word un-debounced fires 13 of
  // them, none aborted on key change. 250ms mirrors the Events view and the
  // cross-session search on the transcripts index.
  const [debouncedQuery, setDebouncedQuery] = useState(normalizedQuery);
  useEffect(() => {
    const handle = window.setTimeout(() => setDebouncedQuery(normalizedQuery), 250);
    return () => window.clearTimeout(handle);
  }, [normalizedQuery]);

  /*
   * Paging is scroll-driven (`ConversationList` fires `onReachEnd` within 20
   * rows of the end), so there is normally no button here at all — a reader
   * following a conversation should not have to ask for the rest of it.
   *
   * The button survives only as a fallback, for the two ways the automatic
   * path can fail to move: a request that fired and changed nothing within
   * `PAGE_STALL_MS`, and an environment with no `IntersectionObserver`, which
   * is the cheapest proxy for "this browser is too old for the observer-based
   * machinery the virtualizer needs". Without it, such a reader is simply
   * stuck at the end of page one with no way forward.
   *
   * Support is READ, never stored through an effect: the server has no
   * `IntersectionObserver` and would otherwise render a button the client
   * immediately removes. The server snapshot says "supported" so the SSR HTML
   * matches what every real browser paints; the one environment that does not
   * is the one the fallback is for, and it corrects itself on hydration.
   */
  const scrollPagingSupported = useSyncExternalStore(
    subscribeNever,
    () => typeof IntersectionObserver !== "undefined",
    () => true,
  );

  const rowCount = rows.length;
  /*
   * The row count a page was asked at, recorded only once the stall window
   * elapsed with that count unchanged. Comparing it back to the CURRENT count
   * is what retires the fallback: a page that lands moves the count, so the
   * button goes away without anything having to clear a flag.
   */
  const [stalledAtRowCount, setStalledAtRowCount] = useState<number | null>(null);
  /*
   * `!isLoading` is load-bearing, not belt-and-braces. `useTelemetryEvents`
   * has no `keepPreviousData`, so `data` is `undefined` for the whole duration
   * of every page fetch and the row count cannot move while one is in flight —
   * which means a page that merely takes longer than `PAGE_STALL_MS` looks
   * exactly like a page that never fired. Worse, `loadMore` begins
   * `if (!data …) return`, so the button the stall reveals would be a
   * guaranteed no-op for as long as the request it is complaining about is
   * still running. A fallback is only honest once nothing is in flight.
   */
  const pagingStalled = !isLoading && stalledAtRowCount !== null && stalledAtRowCount === rowCount;

  // The timer fires long after the render that armed it, so it reads the row
  // count through a ref rather than the closure it was created in.
  const rowCountRef = useRef(rowCount);
  useEffect(() => {
    rowCountRef.current = rowCount;
  }, [rowCount]);

  const stallTimerRef = useRef<number | null>(null);
  const clearStallTimer = useCallback(() => {
    if (stallTimerRef.current === null) return;
    window.clearTimeout(stallTimerRef.current);
    stallTimerRef.current = null;
  }, []);

  const handleReachEnd = useCallback(() => {
    if (nextAfterSeq === null) return;
    const requestedAt = rowCount;
    clearStallTimer();
    // A request is in flight again, so a verdict from the last one — or one
    // left over from a row count this list happens to have returned to after
    // "Back to start" — is no longer about anything.
    setStalledAtRowCount(null);
    stallTimerRef.current = window.setTimeout(() => {
      stallTimerRef.current = null;
      if (rowCountRef.current === requestedAt) setStalledAtRowCount(requestedAt);
    }, PAGE_STALL_MS);
    loadMore();
  }, [clearStallTimer, loadMore, nextAfterSeq, rowCount]);

  useEffect(() => clearStallTimer, [clearStallTimer]);

  const renderRow = useCallback(
    (row: ConversationRow, index: number) => {
      const renderWallEntry = (entry: CollapsedBlock) => (
        <BlockView
          block={entry.block}
          childLink={subagentHrefs.get(entry.block.id) ?? null}
          expandedMarkers={expandedMarkers}
          onToggleMarker={toggleMarker}
        />
      );
      const body =
        row.kind === "prompt" ? (
          <PromptCard turn={row.turn} />
        ) : row.kind === "wall" ? (
          <ToolWallRow
            wall={row.wall}
            expanded={expandedWalls[row.wall.id] ?? false}
            onToggle={() => toggleWall(row.wall.id)}
            renderEntry={renderWallEntry}
          />
        ) : row.block.kind === "rewind" ? (
          <RewindRow
            block={row.block}
            showPlumbing={showPlumbing}
            expanded={expandedRewinds[row.block.id] ?? false}
            onToggle={() => {
              const id = (row.block as ConversationRewindBlock).id;
              setExpandedRewinds((current) => ({
                ...current,
                [id]: !(current[id] ?? false),
              }));
            }}
            expandedMarkers={expandedMarkers}
            onToggleMarker={toggleMarker}
          />
        ) : (
          <BlockView
            block={row.block}
            childLink={subagentHrefs.get(row.block.id) ?? null}
            expandedMarkers={expandedMarkers}
            onToggleMarker={toggleMarker}
          />
        );
      if (index !== highlightIndex) return body;
      // The tint wraps the row rather than colouring the card, so it reads the
      // same over a prompt, a tool card and a one-line marker.
      return (
        <div
          className="rounded-md bg-primary/10 ring-1 ring-primary/20"
          data-testid="conversation-row-highlight"
        >
          {body}
        </div>
      );
    },
    [
      expandedMarkers,
      expandedRewinds,
      expandedWalls,
      highlightIndex,
      showPlumbing,
      subagentHrefs,
      toggleMarker,
      toggleWall,
    ],
  );

  const header = (
    <SessionHeader
      session={session}
      sessionId={sessionId ?? ""}
      tree={tree}
      view="conversation"
    />
  );

  return (
    /*
      A definite height at every width. `h-full` does not resolve: below `md`
      the shell is only `min-h-dvh`, and above `md` this sits in a stretched
      flex `main` whose percentage height also does not resolve. Either way
      the virtualizer's absolute rows collapse the scrollport (a blank pane
      on a laptop, or a list that pages forever on a phone).

      `5.5rem` is the mobile chrome this sits under: the `h-14` top bar plus
      `main`'s vertical padding. On a laptop that leaves a small gap.
    */
    <DisclosureProvider>
      <div
        className="flex h-[calc(100dvh-5.5rem)] min-h-0 w-full min-w-0 max-w-full flex-col gap-2 md:gap-3"
        data-testid="transcripts-conversation"
      >
      {header}

      {sessionId ? <SessionDigestPanel sessionId={sessionId} /> : null}

      {sessionError && sessionError.status !== 404 ? (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-2 text-sm text-destructive"
          data-testid="transcripts-session-error"
        >
          <span>{sessionError.message}</span>
          <Button
            variant="outline"
            size="xs"
            onClick={() => void retrySession()}
            data-testid="transcripts-session-error-retry"
          >
            <span className="text-xs">Retry</span>
          </Button>
        </div>
      ) : null}

      {windowAnchor !== null ? (
        <div
          className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/40 px-3 py-1.5 text-xs text-muted-foreground"
          data-testid="transcripts-window-anchor"
        >
          <span>Showing events around #{windowAnchor}</span>
          <Button
            variant="outline"
            size="xs"
            className="h-6"
            onClick={() => {
              // The target is what put us in this window; dropping it with the
              // window keeps the two from disagreeing about where we are.
              setJump(null);
              setTargetCleared(true);
              reset();
            }}
            data-testid="transcripts-window-anchor-reset"
          >
            <span className="text-2xs">Back to start</span>
          </Button>
        </div>
      ) : null}

      <div className="flex min-w-0 shrink-0 items-center gap-1.5">
        <div
          role="group"
          aria-label="Show in this session"
          data-testid="transcripts-reading-lens"
          className="inline-flex h-9 min-w-0 flex-1 flex-nowrap items-center overflow-x-auto rounded-md border p-0.5 md:h-8 md:flex-none"
        >
          {READING_LENSES.map((option) => {
            const active = lens === option.id;
            const count = option.id === "all" ? null : lensCounts[option.id];
            return (
              <button
                key={option.id}
                type="button"
                aria-pressed={active}
                data-testid={`transcripts-reading-lens-${option.id}`}
                onClick={() => setLens(option.id)}
                className={cn(
                  "h-8 rounded px-1.5 text-xs font-medium whitespace-nowrap tabular-nums transition-ink-bg duration-150 ease-out md:h-full md:px-2.5 md:text-sm",
                  active
                    ? "bg-accent text-sidebar-accent-foreground"
                    : "text-foreground/80 hover:bg-accent hover:text-foreground",
                )}
              >
                {option.label}
                {count != null ? <span className="ml-1 hidden text-xs md:inline">{count}</span> : null}
              </button>
            );
          })}
        </div>
        <Button
          type="button"
          variant={showPlumbing ? "secondary" : "outline"}
          size="sm"
          className="h-8 shrink-0"
          onClick={() => setShowPlumbing((value) => !value)}
          data-testid="transcripts-show-plumbing"
        >
          {/*
            The count stays in BOTH states. Dropped on the way in, the label
            stopped saying how much the toggle is about — a reader who has
            shown the plumbing can no longer tell whether they are looking at
            seven hidden rows or seventy.
          */}
          <span className="text-xs md:hidden">
            {`Plumbing${model.counts.plumbing ? ` (${model.counts.plumbing})` : ""}`}
          </span>
          <span className="hidden text-xs md:inline">
            {`${showPlumbing ? "Hide" : "Show"} plumbing${
              model.counts.plumbing ? ` (${model.counts.plumbing})` : ""
            }`}
          </span>
        </Button>
      </div>

      <div className="flex min-h-0 flex-1 flex-col">
        {/*
          Server-side, over the UNTRUNCATED payloads. The bar steps through
          hits; it does not replace the transcript with a result list.
          It sits in the column so a wrapped field cannot cover the first turn.
        */}
        <FindBar
          sessionId={sessionId}
          query={query}
          debouncedQuery={debouncedQuery}
          onQueryChange={setQuery}
          onJump={(seq) => {
            // A hit can sit outside the lens. Show the whole session, then land.
            setLens("all");
            scrollToSeq(seq);
          }}
          inputRef={searchRef}
          className="relative z-30 mb-1 w-full max-w-full shrink-0 shadow-none"
        />

        {error ? (
          <div className="flex flex-col items-center gap-3 py-12 text-center text-sm text-destructive">
            <p>{error.message}</p>
            <Button
              variant="outline"
              size="sm"
              onClick={retryEvents}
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
        ) : lens !== "all" && rows.length === 0 ? (
          <p
            className="px-1 py-12 text-center text-sm text-muted-foreground"
            data-testid="transcripts-reading-lens-empty"
          >
            {emptyLensCopy(lens, lensCounts)}
          </p>
        ) : (
          <div className="relative flex min-h-0 flex-1 flex-col">
            {(lens === "all" || lens === "human") && humanTurns.length >= 2 ? (
              <TurnRail
                turns={humanTurns}
                visibleSeq={visibleSeq}
                onSelect={scrollToSeq}
                onWheel={onRailWheel}
              />
            ) : null}
            <ConversationList
              rows={rows}
              renderRow={renderRow}
              scrollToIndex={targetIndex ?? null}
              scrollNonce={jump?.nonce ?? 0}
              onReachEnd={handleReachEnd}
              // The window is what identifies the current row list: `reset()`
              // and `jumpTo()` are the only two things that REPLACE it rather
              // than appending, and both move this.
              pagingToken={windowAnchor}
              viewportHeight={viewportHeight}
              scrollerRef={listRef}
              onVisibleSeq={onVisibleSeq}
              className={
                (lens === "all" || lens === "human") && humanTurns.length >= 2
                  ? "pt-14 pl-8"
                  : "pt-14"
              }
              data-testid="transcripts-conversation-list"
            />
            {nextAfterSeq !== null && (pagingStalled || !scrollPagingSupported) ? (
              <div className="flex shrink-0 justify-center pt-1">
                <Button
                  variant="outline"
                  onClick={handleReachEnd}
                  // `loadMore` early-returns while a page is in flight, so an
                  // enabled button there would be a control that does nothing.
                  disabled={isLoading}
                  data-testid="transcripts-conversation-load-more-fallback"
                >
                  Load more
                </Button>
              </div>
            ) : null}
          </div>
        )}
      </div>
      </div>
    </DisclosureProvider>
  );
}

/**
 * A rewound run, expanded: the work that was tried and undone, folded and
 * rendered exactly like work that stuck.
 *
 * Opening this disclosure IS the question "what was tried before this was
 * undone", and a list of raw event types — `#28 assistant message`, `#30 tool
 * result` — cannot answer it. What keeps it honest is the treatment, not the
 * fidelity: dimmed, inside the dashed group, with the tool titles struck
 * through, under a line saying these events are not part of the final
 * conversation.
 *
 * The raw list survives as the fallback for a run that folded to nothing.
 */
function RewindRow({
  block,
  showPlumbing,
  expanded,
  onToggle,
  expandedMarkers,
  onToggleMarker,
}: {
  block: ConversationRewindBlock;
  /** The reader's toggle, applied INSIDE the disclosure exactly as outside it. */
  showPlumbing: boolean;
  expanded: boolean;
  onToggle: () => void;
  expandedMarkers: Record<string, boolean>;
  onToggleMarker: (id: string) => void;
}) {
  /*
   * `foldRewoundRun` runs the whole builder over the abandoned run, so its
   * blocks carry plumbing markers like any other stretch of conversation —
   * and a real rewound branch is mostly `token_usage` / `session_meta`.
   * Rendered raw they reappeared under a reader who had explicitly hidden
   * them, un-merged, as a run of bare `System` lines. Same pipeline as the
   * top level, so the toggle and the grouping mean the same thing in both.
   */
  const inner = useMemo(
    () => collapseMarkerRuns(block.blocks, { showPlumbing }),
    [block.blocks, showPlumbing],
  );

  return (
    <RewindGroup block={block} expanded={expanded} onToggle={onToggle}>
      {inner.length > 0 ? (
        <div
          className="space-y-2 opacity-60 [&_[data-testid=conversation-tool-card]_span.truncate]:line-through"
          data-testid="conversation-rewind-body"
        >
          {inner.map((entry) => (
            <BlockView
              key={entry.members[0].id}
              block={entry.block}
              expandedMarkers={expandedMarkers}
              onToggleMarker={onToggleMarker}
            />
          ))}
        </div>
      ) : (
        <ul className="space-y-0.5" data-testid="conversation-rewind-body">
          {block.events.map((event) => (
            <li key={event.id} className="truncate text-2xs text-muted-foreground">
              #{event.seq} {event.type.replace(/_/g, " ")}
            </li>
          ))}
        </ul>
      )}
    </RewindGroup>
  );
}

function BlockView({
  block,
  /** Resolved by `subagentHrefByBlockId`; null whenever the match was not safe. */
  childLink = null,
  expandedMarkers,
  onToggleMarker,
}: {
  block: ConversationBlock;
  childLink?: SubagentLink | null;
  /** Marker disclosure state, held by the view — see `expandedMarkers` there. */
  expandedMarkers: Record<string, boolean>;
  onToggleMarker: (id: string) => void;
}) {
  if (block.kind === "text") return <TextBlockView block={block} />;
  if (block.kind === "thinking") return <ThinkingBlockView block={block} />;
  if (block.kind === "tool") return <ToolCard block={block} />;
  if (block.kind === "subagent") {
    return (
      <SubagentCard
        block={block}
        childHref={childLink?.href ?? null}
        child={childLink?.child ?? null}
        inferred={childLink?.inferred ?? false}
      />
    );
  }
  if (block.kind === "marker") {
    return (
      <InlineMarker
        block={block}
        expanded={expandedMarkers[block.id] ?? false}
        onToggle={() => onToggleMarker(block.id)}
      />
    );
  }
  return null;
}
