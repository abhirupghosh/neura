"use client";

/**
 * `/transcripts` — the recent-sessions landing (Project 031, lane A).
 *
 * Reversed from the repo-grid it replaced: the first thing on screen is the
 * reader's own sessions, newest first, grouped by calendar day. Repos moved
 * from a grid of cards into one facet of the rail on the left, because a repo
 * was never the thing someone came here to find — a session was.
 *
 * The rail is rendered in every state, including message-search mode (where
 * it is disabled), so switching modes never reflows the page under the
 * reader's cursor.
 *
 * `/transcripts/all` keeps the table view; the header links to it as
 * "Open as table".
 */

import { useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { mutate as globalMutate } from "swr";
import { Activity, ArrowRight } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SearchField } from "@/components/ui/search-field";
import {
  messageSearchKey,
  useTelemetryMessageSearch,
  useTelemetryRepos,
  type SessionMessageSearchResponse,
  type TelemetryMessageSearchHit,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import {
  countActiveFacets,
  defaultSessionFacets,
  DEFAULT_SINCE_DAYS,
  isNarrowed,
  SessionFacets,
  type SessionFacetValue,
} from "./_components/session-facets";
import { sessionHref, toolBadgeClass } from "./_components/session-chrome";
import { SessionsList } from "./_components/sessions-list";
import { TranscriptsTabs } from "./_components/transcripts-tabs";

export default function TranscriptsPage() {
  const { data, error, mutate } = useTelemetryRepos();
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  // Seeded once, at mount: recomputing `since` every render would re-key the
  // sessions SWR fetch on every keystroke elsewhere on the page.
  const [facets, setFacets] = useState<SessionFacetValue>(() =>
    defaultSessionFacets(),
  );

  useEffect(() => {
    const handle = window.setTimeout(() => setDebouncedQuery(query.trim()), 250);
    return () => window.clearTimeout(handle);
  }, [query]);

  const searching = debouncedQuery.length >= 2;
  const repos = data?.repos ?? [];
  const rolloutPending = Boolean(error && error.status === 404);
  const reposFailed = Boolean(error && error.status !== 404);
  const narrowed = isNarrowed(facets);
  // The reader changed nothing and the page's own default window is the only
  // narrowing in play.
  const windowOnly =
    narrowed && Boolean(facets.since) && countActiveFacets(facets) === 0;

  return (
    <div className="flex h-full flex-col gap-4">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Sessions</h1>
          <p className="text-sm text-muted-foreground">
            Your recent coding sessions from Claude Code, Codex, and Grok.
          </p>
        </div>
        <Link
          href="/transcripts/all"
          className="shrink-0 text-sm font-medium text-primary underline-offset-4 hover:underline"
        >
          Open as table
        </Link>
      </div>

      <div className="flex flex-wrap items-center gap-2" role="search">
        <SearchField
          aria-label="Search sessions and messages…"
          placeholder="Search sessions and messages…"
          value={query}
          onValueChange={setQuery}
          data-testid="transcripts-message-search"
          className="w-full max-w-xl"
          type="search"
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              setQuery("");
            }
          }}
        />
      </div>

      <TranscriptsTabs />

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[240px_minmax(0,1fr)]">
        <SessionFacets
          repos={repos}
          value={facets}
          onChange={setFacets}
          // `GET /telemetry/sessions` is unconditionally self-scoped, so there
          // is no org read to offer here yet.
          canReadOrg={false}
          disabled={searching}
          // The repo rollup feeds one facet. Its failure degrades that facet
          // and nothing else — see the comment on the content column.
          reposError={reposFailed ? error!.message : null}
          reposRollout={rolloutPending}
          onRetryRepos={() => {
            void mutate();
          }}
          className="lg:border-r lg:pr-4"
        />
        <div className="flex min-h-0 flex-col gap-3">
          {/* The session list is the page. It has its own hook and its own
              error state, so a failed `/telemetry/repos` must not stand in
              front of it: the old code rendered "Failed to load repos" (or a
              rollout card) *instead of* the list, and a reader whose repo
              rollup 500'd saw an empty column while their sessions were
              sitting there, fetched and fine. */}
          {searching ? (
            <MessageSearchResults key={debouncedQuery} query={debouncedQuery} />
          ) : (
            <SessionsList
              // Re-keyed on the facet set so the page accumulator resets when
              // the reader changes what they are asking for.
              key={facetKey(facets)}
              tool={facets.tool ?? ""}
              repoKey={facets.repoKey}
              since={facets.since}
              hasErrors={facets.hasErrors}
              hasIssueRef={facets.hasIssueRef}
              showSubagentRuns={facets.showSubagentRuns}
              groupByDate
              emptyHeading="No sessions yet."
              // A narrowed list that comes back empty must never render the
              // install-the-daemon prompt, so the gate is `isNarrowed`, not
              // the `Filters (N)` count: the default 30-day window narrows
              // while counting zero, and "All" counts one while narrowing
              // nothing. `windowOnly` is the case that used to slip through —
              // the reader touched nothing and the default window is the only
              // thing hiding their sessions.
              renderEmpty={
                narrowed ? (
                  <FilteredEmptyState
                    windowOnly={windowOnly}
                    onClear={() => setFacets(defaultSessionFacets())}
                    onShowAllTime={() =>
                      setFacets((prev) => ({ ...prev, since: undefined }))
                    }
                  />
                ) : undefined
              }
            />
          )}
        </div>
      </div>
    </div>
  );
}

/** Identity of the facet set, for remounting the paginated list. */
function facetKey(facets: SessionFacetValue): string {
  return [
    facets.repoKey ?? "all",
    facets.tool || "all",
    facets.since ?? "all",
    facets.hasErrors ? "err" : "",
    facets.hasIssueRef ? "issue" : "",
    facets.showSubagentRuns ? "sub" : "",
  ].join("::");
}

/**
 * Shown when the list came back empty *and* the reader has narrowed it — the
 * install prompt would be a lie here, since the absence is the filters'
 * doing, not the daemon's.
 *
 * `windowOnly` is the case that used to fall through to the install prompt:
 * the reader touched nothing, the page's own default 30-day window is the
 * only thing suppressing rows, and the recovery is one click. Naming the
 * window and offering to drop it is the whole content of that state — "Clear
 * filters" would be a no-op, since the default *is* the filter.
 */
function FilteredEmptyState({
  windowOnly,
  onClear,
  onShowAllTime,
}: {
  windowOnly?: boolean;
  onClear: () => void;
  onShowAllTime: () => void;
}) {
  return (
    <div
      className="flex flex-col items-center justify-center gap-3 py-16 text-center"
      data-testid="transcripts-filtered-empty"
      data-window-only={windowOnly ? "true" : undefined}
    >
      <p className="text-sm font-medium">
        {windowOnly
          ? `No sessions in the last ${DEFAULT_SINCE_DAYS} days.`
          : "Nothing matches these filters."}
      </p>
      {windowOnly ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onShowAllTime}
          data-testid="transcripts-show-all-time"
        >
          Show all time
        </Button>
      ) : (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onClear}
          data-testid="transcripts-clear-filters"
        >
          Clear filters
        </Button>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Cross-session message search
// ---------------------------------------------------------------------------

function MessageSearchResults({ query }: { query: string }) {
  const [pages, setPages] = useState<SessionMessageSearchResponse[]>([]);
  const [cursor, setCursor] = useState<string | undefined>(undefined);
  // Undefined until the reader narrows the window from the timed-out notice,
  // so an ordinary search never pins the lookback and the key stays the one
  // `handleRetry` can rebuild.
  const [days, setDays] = useState<number | undefined>(undefined);
  const { data, error, isLoading, mutate } = useTelemetryMessageSearch(query, {
    cursor,
    limit: 30,
    days,
  });

  const hits: TelemetryMessageSearchHit[] = useMemo(() => {
    const collected = pages.flatMap((page) => page.hits);
    if (data && (pages.length === 0 || pages[pages.length - 1] !== data)) {
      return [...collected, ...data.hits];
    }
    return collected;
  }, [pages, data]);

  const nextCursor = data?.next_cursor ?? null;

  // The backend gives up on the event-body scan after an 8s statement
  // timeout and reports `body_scan: "timed_out"`. Once any page in the
  // accumulated set came back partial the whole result set is partial, so
  // the notice stays up across "Load more".
  const partial =
    data?.body_scan === "timed_out" ||
    pages.some((page) => page.body_scan === "timed_out");

  function handleLoadMore() {
    if (!data || !data.next_cursor) return;
    setPages((prev) => [...prev, data]);
    setCursor(data.next_cursor);
  }

  /**
   * `partial` can be true because a page already folded into `pages` timed
   * out, and that page is not the one `mutate` is bound to — the hook follows
   * the *current* cursor. Revalidating the current page can never repair an
   * earlier one, so retry goes back to page 1 and revalidates that key
   * explicitly, bypassing the 8s deduping window.
   */
  function handleRetry() {
    const firstPageKey = messageSearchKey(query, { limit: 30, days });
    if (firstPageKey) {
      void globalMutate(firstPageKey, undefined, { revalidate: true });
    }
    setPages([]);
    setCursor(undefined);
    if (cursor === undefined) void mutate(undefined, { revalidate: true });
  }

  /**
   * Narrowing the window re-keys the hook, so the accumulated pages were
   * scanned over a window that no longer applies — drop them exactly as
   * Retry does, or 90-day hits stay glued above the 7-day ones.
   *
   * Picking the backend's own default clears `days` rather than pinning it to
   * 90, so the key returns to the unnarrowed form and the scope notice — which
   * exists to disclose a narrowing — goes away with the narrowing.
   */
  function handleDaysChange(next: number) {
    setDays(next === DEFAULT_SEARCH_DAYS ? undefined : next);
    setPages([]);
    setCursor(undefined);
  }

  // Shown while the scan is partial (the corpus was clipped by the timeout) OR
  // while the reader has pinned a window (the corpus was clipped by them).
  // NOT `partial` alone: narrowing the window is what stops the scan timing
  // out, so gating on `partial` unmounted the disclosure and the only control
  // that could undo it at exactly the moment both became load-bearing.
  const scoped = partial || days !== undefined;

  return (
    <ScrollArea className="flex-1">
      {error ? (
        <ErrorState message={error.message} />
      ) : isLoading && hits.length === 0 ? (
        <ListSkeleton />
      ) : hits.length === 0 ? (
        <div className="space-y-3 py-12">
          {scoped && (
            <ScanScopeNotice
              partial={partial}
              onRetry={handleRetry}
              days={days}
              onDaysChange={handleDaysChange}
            />
          )}
          <div
            className="text-center text-sm text-muted-foreground"
            data-testid="transcripts-message-search-empty"
          >
            {partial
              ? `No matches in the part of the corpus we scanned for “${query}”.`
              : days !== undefined
                ? `No messages match “${query}” in the last ${days} days.`
                : `No messages match “${query}”.`}
          </div>
        </div>
      ) : (
        <div className="space-y-2">
          {scoped && (
            <ScanScopeNotice
              partial={partial}
              onRetry={handleRetry}
              days={days}
              onDaysChange={handleDaysChange}
            />
          )}
          <p
            className="text-xs text-muted-foreground"
            data-testid="transcripts-message-search-count"
          >
            {hits.length} {hits.length === 1 ? "session" : "sessions"}
            {nextCursor ? " in this page" : ""}
            {/* The count is the claim most easily over-read, so it carries the
                window rather than leaving it to a banner above it. */}
            {days !== undefined ? ` · last ${days} days` : ""}
            {partial ? " (partial)" : ""}
          </p>
          {hits.map((hit) => (
            <MessageSearchHitRow key={hit.session.id} hit={hit} query={query} />
          ))}
          {nextCursor && (
            <div className="flex justify-center pt-3">
              <Button variant="outline" onClick={handleLoadMore}>
                Load more
              </Button>
            </div>
          )}
        </div>
      )}
    </ScrollArea>
  );
}

/** The lookback the backend applies when the request names none. */
const DEFAULT_SEARCH_DAYS = 90;

/**
 * What the corpus this result describes was clipped to, and the controls for
 * unclipping it.
 *
 * Two clippings, one surface. `partial` is the backend's: the preview pass
 * answered but the event-body pass was cancelled by the 8s statement timeout,
 * so the hits we have are real and there are probably more we never reached —
 * a degradation, not a failure. `days` is the reader's own narrowing.
 *
 * They are shown together because narrowing is the cure for the timeout, which
 * means the successful outcome of acting on the warning is a result that is
 * still not the full corpus. Retiring the disclosure at that point would hand
 * the reader a clipped "3 sessions" with nothing left on screen saying so and
 * no way back.
 */
function ScanScopeNotice({
  partial,
  onRetry,
  days,
  onDaysChange,
}: {
  partial: boolean;
  onRetry: () => void;
  days: number | undefined;
  onDaysChange: (days: number) => void;
}) {
  return (
    <div
      role="status"
      data-testid="transcripts-message-search-partial"
      data-partial={partial ? "true" : "false"}
      className={
        partial
          ? "flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-surface-warning-border bg-surface-warning px-3 py-2 text-xs text-surface-warning-foreground"
          : "flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border bg-muted/40 px-3 py-2 text-xs text-muted-foreground"
      }
    >
      <p className="min-w-0 flex-1">
        {partial
          ? "Results may be incomplete — the message-body scan timed out after 8 seconds. Older message bodies were not searched. Add more words to your search to narrow it, or narrow the time window."
          : `Searched the last ${days} days. Widen the window to search further back.`}
      </p>
      {/* `days ?? DEFAULT_SEARCH_DAYS` so the control never lies: unset means
          the backend's own 90-day default, not "no window". Picking that
          option clears the pin rather than setting it to 90. */}
      <select
        aria-label="Search window"
        data-testid="transcripts-message-search-days"
        value={days ?? DEFAULT_SEARCH_DAYS}
        onChange={(event) => onDaysChange(Number(event.target.value))}
        className={
          partial
            ? "rounded-md border border-surface-warning-border bg-transparent px-2 py-1 text-xs"
            : "rounded-md border bg-transparent px-2 py-1 text-xs"
        }
      >
        <option value={7}>Last 7 days</option>
        <option value={30}>Last 30 days</option>
        <option value={DEFAULT_SEARCH_DAYS}>All (last 90 days)</option>
      </select>
      {partial && (
        <Button
          variant="outline"
          size="sm"
          onClick={onRetry}
          data-testid="transcripts-message-search-retry"
        >
          Retry
        </Button>
      )}
    </div>
  );
}

function MessageSearchHitRow({
  hit,
  query,
}: {
  hit: TelemetryMessageSearchHit;
  query: string;
}) {
  const { session } = hit;
  const href = `${sessionHref(session)}?q=${encodeURIComponent(query)}`;
  const lastEventAt = session.last_event_at
    ? new Date(session.last_event_at)
    : null;
  const repoLabel =
    session.repo_owner && session.repo_name
      ? `${session.repo_owner}/${session.repo_name}`
      : session.cwd || "unattributed";

  return (
    <Link
      href={href}
      className="flex min-h-[44px] items-center gap-3 rounded-lg border p-3 transition-colors hover:bg-accent/50"
      data-testid="transcripts-message-search-hit"
    >
      <div className="min-w-0 flex-1">
        <div className="mb-1 flex items-center gap-2">
          <Badge
            variant="outline"
            className={cn("text-xs capitalize", toolBadgeClass(session.tool))}
          >
            {session.tool}
          </Badge>
          <Badge variant="secondary" className="text-[10px]">
            {hit.event_type === "assistant_message" ? "assistant" : "user"}
          </Badge>
          {hit.match_count > 1 ? (
            <span className="text-[10px] text-muted-foreground">
              {hit.match_count} matches
            </span>
          ) : null}
          {hit.hostname ? (
            <span className="truncate font-mono text-[10px] text-muted-foreground">
              {hit.hostname}
            </span>
          ) : null}
          <span className="truncate text-xs text-muted-foreground">{repoLabel}</span>
        </div>
        <p className="truncate text-sm">{highlightMatch(hit.snippet, query)}</p>
        {lastEventAt && (
          <p className="mt-1 text-[10px] text-muted-foreground" title={lastEventAt.toLocaleString()}>
            {formatRelative(lastEventAt)}
          </p>
        )}
      </div>
      <ArrowRight className="size-4 shrink-0 text-muted-foreground" />
    </Link>
  );
}

function highlightMatch(text: string, query: string): ReactNode {
  const needle = query.trim();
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

function ListSkeleton() {
  return (
    <div className="space-y-2">
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="rounded-lg border p-3">
          {/* This list is `MessageSearchHitRow`, not `SessionRow` — a *three*
              line row: two badges + hostname + repo, then the snippet, then
              the timestamp. `sessions-list.tsx`'s two-line skeleton is the
              wrong silhouette here, so the geometry is re-derived against the
              row above rather than copied: 12 + 20 (badge line) + 4 (`mb-1`)
              + 20 (`text-sm` snippet) + 4 (`mt-1`) + 14 (`text-[10px]`) + 12
              = 86px, a loaded hit exactly. Getting this wrong is what made
              the list jump when the fetch landed. */}
          <div className="mb-1 flex items-center gap-2">
            <div className="h-5 w-14 animate-pulse rounded-full bg-muted" />
            <div className="h-5 w-16 animate-pulse rounded-full bg-muted" />
            <div className="h-5 w-32 animate-pulse rounded bg-muted" />
          </div>
          <div className="h-5 w-full max-w-lg animate-pulse rounded bg-muted" />
          <div className="mt-1 h-3.5 w-20 animate-pulse rounded bg-muted" />
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------

function ErrorState({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Search failed</p>
      {/* One line, wrapped at word boundaries — `break-all` used to split the
          message mid-word. The clamp hides the remainder, so `title` keeps it
          reachable. */}
      <p
        className="line-clamp-1 max-w-sm break-words text-xs text-muted-foreground"
        title={message}
      >
        {message}
      </p>
    </div>
  );
}
