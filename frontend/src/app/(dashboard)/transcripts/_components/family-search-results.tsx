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

import { ToolMark, toolMarkLabel } from "@/components/tool-mark";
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

import { DigestOutcomeBadge } from "./digest-outcome";
import { kindLabel, sessionHref, toolBadgeClass } from "./session-chrome";
import { ORPHAN_LABEL, ORPHAN_TITLE } from "./session-row";
import { sessionDisplayTitle, sessionRepoLabel } from "./session-title";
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

/**
 * The `q` a deep link to a match carries: the words it highlighted.
 *
 * The transcript's find reads `q` as plain words, all required, never as the
 * search's `or` / `-exclude`: `redis -wip` would ask for "wip" too and
 * `redis or valkey` for both words, missing the very message the link opens.
 * The highlighted words are in that message by construction. With no usable
 * spans (an older backend) it falls back to the query.
 */
export function linkQuery(
  match: Pick<TelemetryFamilyMatch, "snippet" | "highlights">,
  query: string,
): string {
  const words = new Map<string, string>();
  for (const span of match.highlights ?? []) {
    if (span.length <= 0 || span.offset < 0) continue;
    if (span.offset + span.length > match.snippet.length) continue;
    const word = match.snippet.slice(span.offset, span.offset + span.length);
    if (!words.has(word.toLowerCase())) words.set(word.toLowerCase(), word);
  }
  return words.size > 0 ? [...words.values()].join(" ") : query;
}

function matchHref(match: TelemetryFamilyMatch, query: string): string {
  const base = sessionHref({
    id: match.session_id,
    kind: match.kind ?? null,
    parent_external_id: match.parent_external_id ?? null,
  });
  return `${base}?seq=${match.seq}&q=${encodeURIComponent(linkQuery(match, query))}`;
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
  const responses = data ? [...pages, data] : pages;
  // What the search could not see: a miss is not proof nobody did it.
  const coverage: SearchCoverage = {
    staleSessions: Math.max(0, ...responses.map((p) => p.stale_sessions ?? 0)),
    pendingSessions: Math.max(0, ...responses.map((p) => p.pending_sessions ?? 0)),
    staleDigests: Math.max(0, ...responses.map((p) => p.stale_digests ?? 0)),
    capped: responses.some((p) => p.capped === true),
    indexedThrough: responses.find((p) => p.indexed_through)?.indexed_through ?? null,
  };
  const incomplete =
    !timedOut && (scan === "partial" || pages.some((p) => p.body_scan === "partial"));
  // A later page in flight (`data` is undefined while its key loads) or failed:
  // the pages already shown stay up either way.
  const loadingMore = pages.length > 0 && data === undefined && !error;
  const loadMoreFailed = pages.length > 0 && Boolean(error);

  function handleLoadMore() {
    if (!data || !data.next_cursor) return;
    setPages((prev) => [...prev, data]);
    setCursor(data.next_cursor);
  }

  /**
   * Retry goes back to page 1, and fetches it exactly once.
   *
   * On page 1 already, only the bound `mutate` fires: also revalidating the
   * same key by name would start a second, equally expensive search. Further
   * in, `mutate` is bound to the page-N key being left, so page 1 is
   * invalidated by name instead. Nothing renders that key at that moment, so
   * `revalidate: true` fetches nothing — it drops SWR's in-flight marker,
   * and the re-key to page 1 then fetches once rather than being deduped
   * onto the cached timeout.
   */
  function handleRetry() {
    if (cursor === undefined) {
      void mutate(undefined, { revalidate: true });
      return;
    }
    const firstPageKey = messageSearchKey(query, { ...filters, limit: PAGE_SIZE });
    if (firstPageKey) {
      void globalMutate(firstPageKey, undefined, { revalidate: true });
    }
    setPages([]);
    setCursor(undefined);
  }

  /** Re-fetch the page that failed, keeping the pages already shown. */
  function handleRetryPage() {
    void mutate(undefined, { revalidate: true });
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
              ? coverage.capped
                ? `No matches for “${query}” among the messages ranked — add a word to narrow it.`
                : coverage.staleSessions === 0 &&
                    coverage.pendingSessions === 0 &&
                    coverage.staleDigests > 0
                  ? `No matches for “${query}” yet — some session digests are being re-redacted under newer rules.`
                  : `No matches for “${query}” yet — some sessions are not indexed yet.`
              : narrowed
                ? `No messages match “${query}” with these filters.`
                : `No messages match “${query}”.`;
  }

  return (
    <ScrollArea className="flex-1">
      {error && !loadMoreFailed ? (
        <ErrorState message={error.message} onRetry={handleRetry} />
      ) : isLoading && hits.length === 0 ? (
        <ListSkeleton />
      ) : (
        <div className="space-y-2">
          {timedOut && <TimedOutNotice onRetry={handleRetry} />}
          {incomplete && <IndexingNotice coverage={coverage} />}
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
              {loadMoreFailed ? (
                <div
                  role="alert"
                  className="flex flex-wrap items-center justify-center gap-2 pt-3 text-xs text-destructive"
                  data-testid="transcripts-message-search-page-error"
                >
                  <span className="line-clamp-1 max-w-sm break-words" title={error?.message}>
                    Couldn’t load more results{error?.message ? `: ${error.message}` : "."}
                  </span>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleRetryPage}
                    data-testid="transcripts-message-search-page-retry"
                  >
                    Retry
                  </Button>
                </div>
              ) : loadingMore ? (
                <div className="flex justify-center pt-3">
                  <Button variant="outline" disabled>
                    Loading…
                  </Button>
                </div>
              ) : nextCursor ? (
                <div className="flex justify-center pt-3">
                  <Button variant="outline" onClick={handleLoadMore}>
                    Load more
                  </Button>
                </div>
              ) : null}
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

/** What a partial search could not see (see `SessionMessageSearchResponse`). */
interface SearchCoverage {
  staleSessions: number;
  pendingSessions: number;
  staleDigests: number;
  capped: boolean;
  indexedThrough: string | null;
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/**
 * The search could not see everything in its scope: sessions re-indexing
 * under newer redaction rules, sessions with activity the hourly indexing has
 * not reached (or never indexed), session digests awaiting re-redaction, or
 * more matches than one search ranks.
 * Hits shown are real; a miss is not proof of absence.
 */
function IndexingNotice({ coverage }: { coverage: SearchCoverage }) {
  const reasons: string[] = [];
  if (coverage.capped) {
    reasons.push("this query matches more messages than one search ranks — add a word to narrow it");
  }
  if (coverage.staleSessions > 0) {
    reasons.push(
      `${plural(coverage.staleSessions, "session is", "sessions are")} being re-indexed under newer redaction rules`,
    );
  }
  if (coverage.pendingSessions > 0) {
    reasons.push(
      `${plural(coverage.pendingSessions, "session has", "sessions have")} activity not indexed yet`,
    );
  }
  if (coverage.staleDigests > 0) {
    reasons.push(
      `${plural(coverage.staleDigests, "session digest is", "session digests are")} being re-redacted under newer rules`,
    );
  }
  const indexedAt = coverage.indexedThrough ? new Date(coverage.indexedThrough) : null;
  return (
    <div
      role="status"
      data-testid="transcripts-message-search-indexing"
      data-partial="true"
      className="rounded-lg border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs text-surface-warning-foreground"
    >
      Results may be incomplete
      {reasons.length > 0 ? ` — ${reasons.join("; ")}.` : "."}
      {indexedAt && !Number.isNaN(indexedAt.getTime()) ? (
        <span title={indexedAt.toLocaleString()}>
          {" "}
          Indexed through {formatRelative(indexedAt)}; new activity is indexed hourly.
        </span>
      ) : null}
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

/**
 * A hit that matched by its family's digest alone: no matching message, so
 * no event to link to. The backend marks it with `event_type: "digest"` (and
 * `seq: -1`) and `digest.matched`; the digest's snippet may still be null.
 */
export function isDigestOnlyHit(hit: TelemetryMessageSearchHit): boolean {
  return (
    (hit.matches?.length ?? 0) === 0 &&
    (hit.event_type === "digest" || hit.digest?.matched === true)
  );
}

/**
 * Which child of the family a match is in. A hit in an agent run surfaces
 * under the session that started it, so the match itself has to say where it
 * came from: the run's agent name when it has one, else its kind. A Claude
 * subagent transcript is stored with `kind: human_root`, which says nothing
 * here, so it reads as "subagent".
 */
export function childMatchLabel(match: Pick<TelemetryFamilyMatch, "nick" | "kind">): string {
  const nick = match.nick?.trim();
  if (nick) return nick;
  if (match.kind && match.kind !== "human_root") return kindLabel(match.kind);
  return "subagent";
}

/** A match's identity: one event can yield several matching units. */
export function matchKey(match: TelemetryFamilyMatch): string {
  return `${match.session_id}:${match.seq}:${match.unit_index ?? 0}`;
}

function FamilyHitCard({ hit, query }: { hit: TelemetryMessageSearchHit; query: string }) {
  const { session } = hit;
  const { title, fromDigest, prompt } = sessionDisplayTitle(session);
  const lastEventAt = session.last_event_at ? new Date(session.last_event_at) : null;
  // The digest matched the query: show its snippet when it has one. A family
  // can match by its digest alone (no matching message, flagged by the
  // backend's digest marker — not by the snippet, which may be absent), and
  // then there is no event to jump to.
  const digestMatch = hit.digest?.matched && hit.digest.snippet ? hit.digest : null;
  const digestOnly = isDigestOnlyHit(hit);
  const matches: TelemetryFamilyMatch[] =
    hit.matches && hit.matches.length > 0
      ? hit.matches
      : digestOnly
        ? []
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
  // The title and the digest row open the root: carry its best match's
  // words. A digest-only hit has no match, so it carries the digest's words.
  const lead: Pick<TelemetryFamilyMatch, "snippet" | "highlights"> | undefined =
    matches.find((m) => m.is_root) ??
    matches[0] ??
    (digestMatch
      ? { snippet: digestMatch.snippet ?? "", highlights: digestMatch.highlights }
      : undefined);
  const sessionQuery = lead ? linkQuery(lead, query) : query;

  return (
    <article
      className="rounded-lg border p-3 transition-colors hover:bg-accent/30"
      data-testid="transcripts-message-search-hit"
    >
      <div className="mb-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
        <Badge
          variant="outline"
          aria-label={toolMarkLabel(session.tool)}
          className={cn("h-5 px-1", toolBadgeClass(session.tool))}
        >
          <ToolMark tool={session.tool} />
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
        {session.orphan_reason && (
          <span title={ORPHAN_TITLE[session.orphan_reason]} data-testid="search-hit-orphan">
            {ORPHAN_LABEL[session.orphan_reason]}
          </span>
        )}
        <span className="min-w-0 flex-1 truncate text-muted-foreground/70">
          {sessionRepoLabel(session)}
        </span>
      </div>
      <div className="flex min-w-0 items-center gap-2">
        <Link
          href={`${sessionHref(session)}?q=${encodeURIComponent(sessionQuery)}`}
          className="block min-w-0 truncate text-sm font-medium text-foreground hover:underline"
          title={fromDigest && prompt ? `Prompt: ${prompt}` : undefined}
          data-testid="search-hit-title"
        >
          {title || (
            <span className="font-normal italic text-muted-foreground">(no prompt captured)</span>
          )}
        </Link>
        {fromDigest && session.digest_outcome && (
          <DigestOutcomeBadge outcome={session.digest_outcome} />
        )}
      </div>
      {digestMatch && (
        <Link
          href={`${sessionHref(session)}?q=${encodeURIComponent(sessionQuery)}`}
          className="mt-2 flex min-w-0 items-start gap-2 rounded-md px-1.5 py-1 text-sm hover:bg-accent/50"
          data-testid="search-hit-digest"
        >
          <Badge variant="secondary" className="mt-0.5 shrink-0 text-[10px]">
            Digest
          </Badge>
          <span className="line-clamp-2 min-w-0 flex-1 break-words text-muted-foreground">
            {renderHighlights(digestMatch.snippet ?? "", digestMatch.highlights, query)}
          </span>
        </Link>
      )}
      {matches.length > 0 && (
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
                {match.is_root === false ? ` · ${childMatchLabel(match)}` : ""}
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
      )}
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

function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center gap-2 py-16 text-center"
      data-testid="transcripts-message-search-error"
    >
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Search failed</p>
      {/* One line, wrapped at word boundaries; `title` keeps the rest reachable. */}
      <p
        className="line-clamp-1 max-w-sm break-words text-xs text-muted-foreground"
        title={message}
      >
        {message}
      </p>
      <Button
        variant="outline"
        size="sm"
        onClick={onRetry}
        data-testid="transcripts-message-search-error-retry"
      >
        Retry
      </Button>
    </div>
  );
}
