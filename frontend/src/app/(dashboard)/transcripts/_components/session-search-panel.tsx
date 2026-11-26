"use client";

/**
 * Server-backed in-session search results (Project 031, B3).
 *
 * The reader's ⌘F filters the events already in the browser, and those events
 * carry 500-char *summary* payloads — so a match living past the truncation
 * point, or in a page nobody scrolled to, is simply invisible. This panel sits
 * next to that instant filter and answers the other question: what matches
 * anywhere in this session's untruncated payloads?
 *
 * Two honesty rules drive the markup:
 *
 *  - Counts say what they cover. The panel says "in the full session"; the
 *    in-page counter next to the field says "in loaded events".
 *  - A `scan: "timed_out"` result set is partial. It renders a notice with a
 *    Retry, never a bare "no more matches".
 *  - So is any page that hands back a cursor (`next_after_seq`): the scan
 *    stopped at its batch or time bound (`scan: "partial"`) or the page
 *    filled. The count then says "so far", never "in the full session" over
 *    events nobody scanned.
 *
 * Highlighting trusts `snippet_offset` from the backend rather than
 * re-searching the snippet: a snippet is a window cut out of a much larger
 * payload, so a re-search can highlight a different occurrence (or none).
 */

import { useMemo, useState, type ReactNode } from "react";
import { mutate as globalMutate } from "swr";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  sessionEventSearchKey,
  useTelemetrySessionEventSearch,
  type SessionEventSearchHit,
  type SessionEventSearchResponse,
} from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import { humanizeType } from "./event-stream";

export interface SessionSearchPanelProps {
  sessionId: string;
  /** Already trimmed by the caller; <2 chars renders nothing. */
  query: string;
  /** `seq`s currently in the reader's loaded window, for the "in view" hint. */
  loadedSeqs: Set<number>;
  onJump: (seq: number) => void;
}

export function SessionSearchPanel({
  sessionId,
  query,
  loadedSeqs,
  onJump,
}: SessionSearchPanelProps) {
  // Pages are accumulated client-side exactly like the event stream: the SWR
  // key is the `after_seq` watermark so each page caches independently. The
  // caller keys this component by `query`, which resets the accumulator.
  const [pages, setPages] = useState<SessionEventSearchResponse[]>([]);
  const [afterSeq, setAfterSeq] = useState<number | undefined>(undefined);
  const { data, error, isLoading, mutate } = useTelemetrySessionEventSearch(
    sessionId,
    query,
    { afterSeq, limit: 50 },
  );

  const hits: SessionEventSearchHit[] = useMemo(() => {
    const collected = pages.flatMap((page) => page.hits);
    if (data && (pages.length === 0 || pages[pages.length - 1] !== data)) {
      return [...collected, ...data.hits];
    }
    return collected;
  }, [pages, data]);

  // Mirrors the backend's `" ".join(query.split())`: the fallback length for
  // a response that carries no `match_length`.
  const collapsedQueryLength = useMemo(
    () => query.trim().split(/\s+/).join(" ").length,
    [query],
  );

  const nextAfterSeq = data?.next_after_seq ?? null;
  // Once any page timed out the whole accumulated set is partial, so the
  // notice stays up across "Load more".
  const timedOut =
    data?.scan === "timed_out" || pages.some((page) => page.scan === "timed_out");
  // The next page in flight: its key has no data yet, so `data` says nothing
  // about how far the scan got.
  const loadingMore = pages.length > 0 && data === undefined && !error;
  // Coverage, separately: events left behind a cursor (or a page still
  // loading) have not been scanned, so the count cannot claim the full
  // session — even on a zero-hit page.
  const partial =
    timedOut || loadingMore || data?.scan === "partial" || nextAfterSeq !== null;

  function handleLoadMore() {
    if (!data || data.next_after_seq == null) return;
    setPages((prev) => [...prev, data]);
    setAfterSeq(data.next_after_seq);
  }

  /**
   * Retry has to be KEY-AWARE, and fetch page 1 exactly once.
   *
   * On page 1 already, no re-key is coming, so this hook's own `mutate` is
   * the one that fires — and the only one: revalidating the same key by name
   * as well would start a second scan of the session.
   *
   * Further in, the reset re-keys this hook, so the `mutate` captured above is
   * still bound to the page-N key we are walking away from: calling it would
   * revalidate a key nothing renders while page 1 is served from cache, and
   * `dedupingInterval: 8000` means a page 1 fetched inside that window is not
   * refetched either. The timeout notice would clear with nothing re-scanned.
   * So: drop the page-1 cache entry by key, then reset. Nothing renders that
   * key yet, so `revalidate: true` fetches nothing itself — it clears SWR's
   * in-flight marker, and the re-key fetches once.
   */
  function handleRetry() {
    if (afterSeq === undefined) {
      void mutate(undefined, { revalidate: true });
      return;
    }
    const firstPageKey = sessionEventSearchKey(sessionId, query, { limit: 50 });
    if (firstPageKey) {
      void globalMutate(firstPageKey, undefined, { revalidate: true });
    }
    setPages([]);
    setAfterSeq(undefined);
  }

  if (query.length < 2) return null;

  return (
    <section
      className="flex max-h-64 min-h-0 flex-col gap-2 overflow-auto rounded-md border bg-card/40 p-2"
      aria-label="Session-wide search results"
      data-testid="transcripts-session-search-panel"
    >
      {timedOut ? (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-sm border border-surface-warning-border bg-surface-warning px-2 py-1.5 text-xs text-surface-warning-foreground"
          data-testid="transcripts-session-search-timeout"
        >
          <span>Scanning stopped early — narrow your search.</span>
          <Button
            variant="outline"
            size="xs"
            className="h-6"
            onClick={handleRetry}
            data-testid="transcripts-session-search-retry"
          >
            <span className="text-2xs">Retry</span>
          </Button>
        </div>
      ) : null}

      {error ? (
        <div className="flex flex-wrap items-center justify-between gap-2 px-1 py-2 text-xs text-destructive">
          <span>{error.message}</span>
          <Button
            variant="outline"
            size="xs"
            className="h-6"
            onClick={handleRetry}
            data-testid="transcripts-session-search-error-retry"
          >
            <span className="text-2xs">Retry</span>
          </Button>
        </div>
      ) : isLoading && hits.length === 0 ? (
        <p className="px-1 py-2 text-xs text-muted-foreground">
          Searching the full session…
        </p>
      ) : (
        <>
          <p
            className="px-1 text-xs text-muted-foreground"
            data-testid="transcripts-session-search-count"
            aria-live="polite"
          >
            {hits.length} match{hits.length === 1 ? "" : "es"} in the full session
            {partial ? " so far" : ""}
          </p>
          {hits.map((hit) => (
            <SessionSearchHitRow
              key={hit.event_id}
              hit={hit}
              // Server-reported, in the same UTF-16 code units as
              // `snippet_offset`. `query.length` is wrong whenever the query
              // carries a run of whitespace: the snippet is collapsed before
              // the match is located, so "foo  bar" matches the 7-unit run
              // "foo bar" and marking 8 swallows the next character. The
              // fallback covers a response that predates the field.
              matchLength={hit.match_length || collapsedQueryLength}
              loaded={loadedSeqs.has(hit.seq)}
              onJump={onJump}
            />
          ))}
          {loadingMore ? (
            <div className="flex justify-center pt-1">
              <Button
                variant="outline"
                size="xs"
                disabled
                data-testid="transcripts-session-search-loading-more"
              >
                <span className="text-xs">Loading…</span>
              </Button>
            </div>
          ) : nextAfterSeq !== null ? (
            <div className="flex justify-center pt-1">
              <Button
                variant="outline"
                size="xs"
                onClick={handleLoadMore}
                data-testid="transcripts-session-search-load-more"
              >
                <span className="text-xs">Load more</span>
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}

function SessionSearchHitRow({
  hit,
  matchLength,
  loaded,
  onJump,
}: {
  hit: SessionEventSearchHit;
  /** Length of the marked run — a substring match is exactly the query. */
  matchLength: number;
  loaded: boolean;
  onJump: (seq: number) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onJump(hit.seq)}
      className={cn(
        "flex w-full flex-col items-start gap-1 rounded-sm px-2 py-1.5 text-left",
        "hover:bg-accent/60 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
      )}
      data-testid="transcripts-session-search-hit"
      data-seq={hit.seq}
      data-loaded={loaded ? "true" : "false"}
    >
      <span className="flex items-center gap-1.5 text-2xs text-muted-foreground">
        <span className="font-mono">#{hit.seq}</span>
        <Badge variant="outline" size="tight">
          <span className="text-3xs font-normal">{humanizeType(hit.type)}</span>
        </Badge>
      </span>
      <span className="line-clamp-2 text-xs text-foreground/90">
        {highlightAtOffset(hit.snippet, hit.snippet_offset, matchLength)}
      </span>
    </button>
  );
}

/**
 * Mark `length` characters starting at `offset`. A negative offset (the
 * backend's "no offset available" sentinel) or an offset past the end of the
 * snippet renders the snippet unmarked rather than guessing.
 */
export function highlightAtOffset(
  snippet: string,
  offset: number,
  length: number,
): ReactNode {
  if (offset < 0 || offset >= snippet.length || length <= 0) return snippet;
  const end = Math.min(snippet.length, offset + length);
  return (
    <>
      {snippet.slice(0, offset)}
      <mark className="rounded-sm bg-primary/20 text-foreground">
        {snippet.slice(offset, end)}
      </mark>
      {snippet.slice(end)}
    </>
  );
}
