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
 * search box that drives the session-wide `SessionSearchPanel`.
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
  type Ref,
} from "react";

import { Button } from "@/components/ui/button";
import { SearchField } from "@/components/ui/search-field";
import {
  useTelemetrySession,
  useTelemetrySessionTree,
  type TelemetrySession,
} from "@/lib/api/telemetry";

import { SessionSearchPanel } from "../../_components/session-search-panel";

import { TextBlockView, ThinkingBlockView } from "./block-views";
import { ConversationList } from "./conversation-list";
import { InlineMarker, RewindGroup } from "./markers";
import {
  buildConversation,
  flattenConversation,
  type ConversationBlock,
  type ConversationRewindBlock,
  type ConversationRow,
} from "./model";
import { PromptCard } from "./prompt-card";
import { SessionHeader } from "./session-header";
import { SubagentCard, ToolCard } from "./tool-card";
import { isSessionLive } from "../page";
import { useSessionEvents } from "./use-session-events";

/** The imperative surface callers drive to land on a seq they already know. */
export interface ConversationViewHandle {
  scrollToSeq: (seq: number) => void;
}

/** How long the landed-on row stays tinted. Long enough to find, short enough to forget. */
const HIGHLIGHT_MS = 2000;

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
    loadedSeqs,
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
  const [expandedRewinds, setExpandedRewinds] = useState<Record<string, boolean>>({});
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
  const { rows, rowIndexBySeq } = useMemo(
    () => flattenConversation(model, { showPlumbing }),
    [model, showPlumbing],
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
    setJump({ seq, nonce: nonceRef.current });
  }, []);
  useImperativeHandle(handleRef, () => ({ scrollToSeq }), [scrollToSeq]);

  // A jump outranks `?seq=`: the URL is where the reader arrived, the jump is
  // where they have since asked to go.
  const targetSeq = jump?.seq ?? initialSeq;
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
    if (rowIndexBySeq.has(targetSeq)) return;
    if (targetFetched.current === targetKey) return;
    targetFetched.current = targetKey;
    jumpTo(targetSeq);
  }, [targetSeq, targetKey, events, rowIndexBySeq, jumpTo]);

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
  // The endpoint short-circuits under two characters; asking anyway would only
  // buy an empty round-trip.
  const searchReady = debouncedQuery.length >= 2;

  const renderRow = useCallback(
    (row: ConversationRow, index: number) => {
      const body =
        row.kind === "prompt" ? (
          <PromptCard turn={row.turn} />
        ) : row.block.kind === "rewind" ? (
          <RewindRow
            block={row.block}
            expanded={expandedRewinds[row.block.id] ?? false}
            onToggle={() => {
              const id = (row.block as ConversationRewindBlock).id;
              setExpandedRewinds((current) => ({
                ...current,
                [id]: !(current[id] ?? false),
              }));
            }}
          />
        ) : (
          <BlockView block={row.block} />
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
    [expandedRewinds, highlightIndex],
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
    <div className="flex h-full min-h-0 flex-col gap-3" data-testid="transcripts-conversation">
      {header}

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
            onClick={() => {
              // The target is what put us in this window; dropping it with the
              // window keeps the two from disagreeing about where we are.
              setJump(null);
              reset();
            }}
            data-testid="transcripts-window-anchor-reset"
          >
            Back to start
          </Button>
        </div>
      ) : null}

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        <Button
          type="button"
          variant={showPlumbing ? "secondary" : "outline"}
          size="sm"
          className="h-8 px-3 text-xs"
          onClick={() => setShowPlumbing((value) => !value)}
          data-testid="transcripts-show-plumbing"
        >
          {showPlumbing
            ? "Hide plumbing"
            : `Show plumbing${model.counts.plumbing ? ` (${model.counts.plumbing})` : ""}`}
        </Button>
        <SearchField
          ref={searchRef}
          aria-label="Search this session"
          placeholder="Search this session… (⌘F)"
          value={query}
          onValueChange={setQuery}
          data-testid="transcripts-conversation-search"
          className="w-full max-w-sm"
          type="search"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              setQuery("");
            }
          }}
        />
      </div>

      {/*
        Server-side, over the UNTRUNCATED payloads — the events in the browser
        carry 500-char summaries, so a match past the cut or on a page nobody
        loaded is invisible to any in-page filter. Keyed by the query so a new
        search starts with a fresh page accumulator instead of appending to the
        old one.
      */}
      {searchReady && sessionId ? (
        <SessionSearchPanel
          key={debouncedQuery}
          sessionId={sessionId}
          query={debouncedQuery}
          loadedSeqs={loadedSeqs}
          onJump={scrollToSeq}
        />
      ) : null}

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
      ) : (
        <>
          <ConversationList
            rows={rows}
            renderRow={renderRow}
            scrollToIndex={targetIndex ?? null}
            scrollNonce={jump?.nonce ?? 0}
            viewportHeight={viewportHeight}
            data-testid="transcripts-conversation-list"
          />
          {nextAfterSeq !== null && (
            <div className="flex shrink-0 justify-center pt-1">
              <Button variant="outline" onClick={loadMore}>
                Load more
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/**
 * A rewound run, expanded: the abandoned EVENTS, not folded blocks. The
 * builder deliberately keeps them raw — nothing in an undone run was ever
 * rendered as conversation, and folding it into blocks would present it as
 * though it had been.
 */
function RewindRow({
  block,
  expanded,
  onToggle,
}: {
  block: ConversationRewindBlock;
  expanded: boolean;
  onToggle: () => void;
}) {
  return (
    <RewindGroup block={block} expanded={expanded} onToggle={onToggle}>
      <ul className="space-y-0.5">
        {block.events.map((event) => (
          <li key={event.id} className="truncate text-[11px] text-muted-foreground">
            #{event.seq} {event.type.replace(/_/g, " ")}
          </li>
        ))}
      </ul>
    </RewindGroup>
  );
}

function BlockView({ block }: { block: ConversationBlock }) {
  if (block.kind === "text") return <TextBlockView block={block} />;
  if (block.kind === "thinking") return <ThinkingBlockView block={block} />;
  if (block.kind === "tool") return <ToolCard block={block} />;
  if (block.kind === "subagent") return <SubagentCard block={block} />;
  if (block.kind === "marker") return <InlineMarker block={block} />;
  return null;
}
