"use client";

/**
 * Cross-session search results for `/transcripts`, one card per session
 * FAMILY — a root session and the subagent / workflow runs it spawned.
 *
 * The backend searches the redacted natural-language session text (prompts,
 * subagent briefs, assistant text, compaction summaries, reasoning) with
 * full-text ranking and rolls matches up to the family, so a decision made in
 * a subagent surfaces under the session a person actually started. Each card
 * names its owner (team scope is the default), its best-matching messages
 * with the matched words highlighted, and deep-links every message to its
 * own transcript at the matching event (`?seq=&q=`).
 */

import { useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { mutate as globalMutate } from "swr";
import { Activity, ArrowRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  messageSearchKey,
  useTelemetryMessageSearch,
  type SessionMessageSearchResponse,
  type TelemetryFamilyMatch,
  type TelemetryMessageSearchHit,
  type TelemetrySearchHighlight,
  type UseTelemetryMessageSearchOptions,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { sessionHref, toolBadgeClass } from "./session-chrome";
import { sessionRepoLabel, stripHarnessPrefix } from "./session-title";
import { speakerLabel } from "./speaker-labels";

/** Facets a search carries; the panel owns paging. */
export type FamilySearchFilters = Omit<UseTelemetryMessageSearchOptions, "cursor" | "limit">;

const PAGE_SIZE = 30;

/**
 * Render `text` with the backend's highlight spans marked.
 *
 * Spans are UTF-16 offsets — the unit `String.prototype.slice` indexes by —
 * so they apply directly. Overlapping or out-of-range spans are dropped
 * rather than trusted. With no spans (a backend predating them) it falls back
 * to marking the first literal occurrence of `query`.
 */
export function renderHighlights(
  text: string,
  spans: TelemetrySearchHighlight[] | undefined,
  query: string,
): ReactNode {
  const valid = (spans ?? [])
    .filter((s) => s.length > 0 && s.offset >= 0 && s.offset + s.length <= text.length)
    .sort((a, b) => a.offset - b.offset);
  if (valid.length === 0) {
    const needle = query.trim();
    const index = needle ? text.toLowerCase().indexOf(needle.toLowerCase()) : -1;
    if (index < 0) return text;
    valid.push({ offset: index, length: needle.length });
  }
  const parts: ReactNode[] = [];
  let cursor = 0;
  for (const span of valid) {
    if (span.offset < cursor) continue;
    if (span.offset > cursor) parts.push(text.slice(cursor, span.offset));
    parts.push(
      <mark
        key={span.offset}
        className="rounded-sm bg-primary/20 text-foreground"
        data-testid="search-highlight"
      >
        {text.slice(span.offset, span.offset + span.length)}
      </mark>,
    );
    cursor = span.offset + span.length;
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

function matchHref(match: TelemetryFamilyMatch, query: string): string {
  const base = sessionHref({
    id: match.session_id,
    kind: match.kind ?? null,
    parent_external_id: match.parent_external_id ?? null,
  });
  return `${base}?seq=${match.seq}&q=${encodeURIComponent(query)}`;
}

interface FamilySearchResultsProps {
  query: string;
  filters?: FamilySearchFilters;
  /** True when facets narrow the search, so an empty result can say so. */
  narrowed?: boolean;
}

export function FamilySearchResults(props: FamilySearchResultsProps) {
  // The body accumulates pages and holds the active cursor, so it is keyed on
  // the first page's request: any change to the query or a facet starts over
  // at page 1 instead of appending a page fetched under other filters. The
  // key is the request itself, so a facet the caller forgets to re-key on
  // cannot slip through — the caller's own `key` is not load-bearing.
  const bodyKey = messageSearchKey(props.query, {
    ...(props.filters ?? {}),
    limit: PAGE_SIZE,
  });
  return <FamilySearchResultsBody key={bodyKey ?? ""} {...props} />;
}

function FamilySearchResultsBody({
  query,
  filters = {},
  narrowed = false,
}: FamilySearchResultsProps) {
  const [pages, setPages] = useState<SessionMessageSearchResponse[]>([]);
  const [cursor, setCursor] = useState<string | undefined>(undefined);
  const { data, error, isLoading, mutate } = useTelemetryMessageSearch(query, {
    ...filters,
    cursor,
    limit: PAGE_SIZE,
  });

  const hits: TelemetryMessageSearchHit[] = useMemo(() => {
    const collected = pages.flatMap((page) => page.hits);
    const all =
      data && (pages.length === 0 || pages[pages.length - 1] !== data)
        ? [...collected, ...data.hits]
        : collected;
    return dedupeFamilies(all);
  }, [pages, data]);

  const nextCursor = data?.next_cursor ?? null;
  const total = pages[0]?.total ?? data?.total ?? 0;
  const scan = data?.body_scan ?? "complete";
  const timedOut = scan === "timed_out" || pages.some((p) => p.body_scan === "timed_out");
  // Sessions still being re-indexed under newer redaction rules were not
  // searched: a miss is not proof nobody did it.
  const staleSessions = Math.max(
    data?.stale_sessions ?? 0,
    ...pages.map((p) => p.stale_sessions ?? 0),
  );
  const incomplete =
    !timedOut && (scan === "partial" || pages.some((p) => p.body_scan === "partial"));

  function handleLoadMore() {
    if (!data || !data.next_cursor) return;
    setPages((prev) => [...prev, data]);
    setCursor(data.next_cursor);
  }

  /**
   * Retry goes back to page 1 and revalidates that key by name: `mutate` is
   * bound to the current cursor, and SWR's deduping window would otherwise
   * hand the same cached timeout straight back.
   */
  function handleRetry() {
    const firstPageKey = messageSearchKey(query, { ...filters, limit: PAGE_SIZE });
    if (firstPageKey) {
      void globalMutate(firstPageKey, undefined, { revalidate: true });
    }
    setPages([]);
    setCursor(undefined);
    if (cursor === undefined) void mutate(undefined, { revalidate: true });
  }

  let empty: ReactNode = null;
  if (hits.length === 0) {
    empty =
      scan === "skipped"
        ? `“${query}” is too common to search — add a more specific word.`
        : scan === "unavailable"
          ? "Session search is not available on this server yet."
          : timedOut
            ? "No results before the search timed out."
            : incomplete
              ? `No matches for “${query}” yet — some sessions are still being indexed.`
              : narrowed
                ? `No messages match “${query}” with these filters.`
                : `No messages match “${query}”.`;
  }

  return (
    <ScrollArea className="flex-1">
      {error ? (
        <ErrorState message={error.message} />
      ) : isLoading && hits.length === 0 ? (
        <ListSkeleton />
      ) : (
        <div className="space-y-2">
          {timedOut && <TimedOutNotice onRetry={handleRetry} />}
          {incomplete && <IndexingNotice staleSessions={staleSessions} />}
          {hits.length === 0 ? (
            <div
              className="py-12 text-center text-sm text-muted-foreground"
              data-testid="transcripts-message-search-empty"
            >
              {empty}
            </div>
          ) : (
            <>
              <p
                className="text-xs text-muted-foreground"
                data-testid="transcripts-message-search-count"
              >
                {Math.max(total, hits.length)}{" "}
                {Math.max(total, hits.length) === 1 ? "session" : "sessions"}
                {timedOut || incomplete ? " (partial)" : ""}
              </p>
              {hits.map((hit) => (
                <FamilyHitCard
                  key={hit.family_root_session_id ?? hit.session.id}
                  hit={hit}
                  query={query}
                />
              ))}
              {nextCursor && (
                <div className="flex justify-center pt-3">
                  <Button variant="outline" onClick={handleLoadMore}>
                    Load more
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </ScrollArea>
  );
}

/**
 * The query matched too much text to rank inside the backend's statement
 * timeout. Hits shown (if any) are real; the cure is a more specific query —
 * the GIN index makes specific queries fast, so narrowing is what works.
 */
function TimedOutNotice({ onRetry }: { onRetry: () => void }) {
  return (
    <div
      role="status"
      data-testid="transcripts-message-search-partial"
      data-partial="true"
      className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs text-surface-warning-foreground"
    >
      <p className="min-w-0 flex-1">
        The search timed out — this query matches too much text to rank. Add more
        specific words, quote a phrase, or narrow it with the filters.
      </p>
      <Button
        variant="outline"
        size="sm"
        onClick={onRetry}
        data-testid="transcripts-message-search-retry"
      >
        Retry
      </Button>
    </div>
  );
}

/**
 * Some sessions are still projected under older redaction rules: the backend
 * leaves them out until the hourly sweep re-indexes them, so the results may
 * be incomplete for a while after a rule change. Nothing to retry now.
 */
function IndexingNotice({ staleSessions }: { staleSessions: number }) {
  return (
    <div
      role="status"
      data-testid="transcripts-message-search-indexing"
      data-partial="true"
      className="rounded-lg border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs text-surface-warning-foreground"
    >
      Results may be incomplete while the index catches up
      {staleSessions > 0
        ? ` — ${staleSessions} session${staleSessions === 1 ? " is" : "s are"} still being re-indexed.`
        : "."}
    </div>
  );
}

/**
 * One card per family, first occurrence kept. Pages are offsets into a live
 * ranking (hourly projection and re-projection keep moving it), so a family
 * that slid across a page boundary comes back on the next page — and cards
 * are keyed by family.
 */
export function dedupeFamilies(
  hits: readonly TelemetryMessageSearchHit[],
): TelemetryMessageSearchHit[] {
  const seen = new Set<string>();
  const out: TelemetryMessageSearchHit[] = [];
  for (const hit of hits) {
    const key = hit.family_root_session_id ?? hit.session.id;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(hit);
  }
  return out;
}

/** A match's identity: one event can yield several matching units. */
export function matchKey(match: TelemetryFamilyMatch): string {
  return `${match.session_id}:${match.seq}:${match.unit_index ?? 0}`;
}

function FamilyHitCard({ hit, query }: { hit: TelemetryMessageSearchHit; query: string }) {
  const { session } = hit;
  const { title } = stripHarnessPrefix(session.first_prompt_preview);
  const lastEventAt = session.last_event_at ? new Date(session.last_event_at) : null;
  const matches: TelemetryFamilyMatch[] =
    hit.matches && hit.matches.length > 0
      ? hit.matches
      : [
          {
            session_id: session.id,
            seq: hit.seq,
            event_id: hit.event_id,
            speaker: hit.speaker ?? (hit.event_type === "assistant_message" ? "assistant" : "human"),
            occurred_at: hit.occurred_at,
            snippet: hit.snippet,
            highlights: hit.highlights,
            is_root: true,
            kind: session.kind ?? null,
            parent_external_id: session.parent_external_id ?? null,
          },
        ];
  // Sessions that MATCHED, the root among them only if it matched too — so
  // "count - 1 subagents" was off by one whenever only subagents matched.
  const matchedSessions = Math.max(1, hit.session_count ?? 1);
  const extraMatches = Math.max(0, hit.match_count - matches.length);

  return (
    <article
      className="rounded-lg border p-3 transition-colors hover:bg-accent/30"
      data-testid="transcripts-message-search-hit"
    >
      <div className="mb-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <Badge variant="outline" className={cn("text-xs capitalize", toolBadgeClass(session.tool))}>
          {session.tool}
        </Badge>
        {session.owner_name && (
          <span className="font-medium text-foreground/80" data-testid="search-hit-owner">
            {session.owner_name}
          </span>
        )}
        {lastEventAt && (
          <span className="tabular-nums" title={lastEventAt.toLocaleString()}>
            {formatRelative(lastEventAt)}
          </span>
        )}
        {hit.hostname && (
          <span className="truncate font-mono text-[10px]">{hit.hostname}</span>
        )}
        {matchedSessions > 1 && (
          <span data-testid="search-hit-sessions">matches in {matchedSessions} sessions</span>
        )}
        <span className="min-w-0 flex-1 truncate text-muted-foreground/70">
          {sessionRepoLabel(session)}
        </span>
      </div>
      <Link
        href={`${sessionHref(session)}?q=${encodeURIComponent(query)}`}
        className="block truncate text-sm font-medium text-foreground hover:underline"
        data-testid="search-hit-title"
      >
        {title || (
          <span className="font-normal italic text-muted-foreground">(no prompt captured)</span>
        )}
      </Link>
      <ul className="mt-2 space-y-1">
        {matches.map((match) => (
          <li key={matchKey(match)}>
            <Link
              href={matchHref(match, query)}
              className="group flex min-w-0 items-start gap-2 rounded-md px-1.5 py-1 text-sm hover:bg-accent/50"
              data-testid="search-hit-match"
            >
              <Badge variant="secondary" className="mt-0.5 shrink-0 text-[10px]">
                {speakerLabel(match.speaker)}
                {match.is_root === false ? " · subagent" : ""}
              </Badge>
              <span className="line-clamp-2 min-w-0 flex-1 break-words text-muted-foreground">
                {renderHighlights(match.snippet, match.highlights, query)}
              </span>
              <ArrowRight
                aria-hidden
                className="mt-1 size-3.5 shrink-0 text-muted-foreground opacity-0 group-hover:opacity-100"
              />
            </Link>
          </li>
        ))}
      </ul>
      {extraMatches > 0 && (
        <p className="mt-1 pl-1.5 text-[11px] text-muted-foreground">
          {extraMatches} more matching message{extraMatches === 1 ? "" : "s"} in this session
          {matchedSessions > 1 ? " family" : ""}
        </p>
      )}
    </article>
  );
}

function ListSkeleton() {
  return (
    <div className="space-y-2">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="rounded-lg border p-3">
          <div className="mb-1 flex items-center gap-2">
            <div className="h-5 w-14 animate-pulse rounded-full bg-muted" />
            <div className="h-4 w-24 animate-pulse rounded bg-muted" />
            <div className="h-4 w-32 animate-pulse rounded bg-muted" />
          </div>
          <div className="h-5 w-full max-w-md animate-pulse rounded bg-muted" />
          <div className="mt-2 h-10 w-full animate-pulse rounded bg-muted" />
        </div>
      ))}
    </div>
  );
}

function ErrorState({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Search failed</p>
      {/* One line, wrapped at word boundaries; `title` keeps the rest reachable. */}
      <p
        className="line-clamp-1 max-w-sm break-words text-xs text-muted-foreground"
        title={message}
      >
        {message}
      </p>
    </div>
  );
}
