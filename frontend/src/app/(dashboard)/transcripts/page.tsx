"use client";

/**
 * `/transcripts`, repo-grouped landing for laptop-telemetry sessions
 * (NEURA-657). The flat list that used to live here now lives at
 * `/transcripts/all`; click a repo card to drill into
 * `/transcripts/repo/[repo_key]`.
 *
 * The backend `/api/proxy/telemetry/repos` endpoint (NEURA-656) returns
 * one row per derived repo for the caller. When that endpoint isn't
 * deployed yet we render a friendly "rolling out" state pointing at the
 * flat list.
 *
 * The header search bar queries user/assistant message text across
 * every session for the caller and replaces the repo grid with hits.
 */

import { useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { mutate as globalMutate } from "swr";
import {
  Activity,
  ArrowRight,
  Boxes,
  ExternalLink,
  FolderGit2,
  MessageSquareText,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ScrollArea } from "@/components/ui/scroll-area";
import { SearchField } from "@/components/ui/search-field";
import {
  messageSearchKey,
  UNATTRIBUTED_REPO_KEY,
  useTelemetryMessageSearch,
  useTelemetryRepos,
  type SessionMessageSearchResponse,
  type TelemetryMessageSearchHit,
  type TelemetryRepo,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { sessionHref, toolBadgeClass } from "./_components/session-chrome";
import { TranscriptsTabs } from "./_components/transcripts-tabs";

const INSTALL_DOC_URL =
  "https://github.com/abhirupghosh/code-telemetry/blob/main/docs/install-mac.md";

export default function TranscriptsPage() {
  const { data, error, isLoading, mutate } = useTelemetryRepos();
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");

  useEffect(() => {
    const handle = window.setTimeout(() => setDebouncedQuery(query.trim()), 250);
    return () => window.clearTimeout(handle);
  }, [query]);

  const searching = debouncedQuery.length >= 2;

  // Split out the unattributed bucket so it doesn't clutter the grid.
  const allRepos = data?.repos ?? [];
  const repos = allRepos.filter((r) => r.repo_key !== UNATTRIBUTED_REPO_KEY);
  const unattributed = allRepos.find(
    (r) => r.repo_key === UNATTRIBUTED_REPO_KEY,
  );

  return (
    <div className="flex h-full flex-col gap-4">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Transcripts</h1>
          <p className="text-sm text-muted-foreground">
            Coding sessions from Claude Code, Codex, and Grok, grouped by the
            repository they came from.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <Link
            href="/transcripts/graph"
            className="inline-flex items-center gap-1 text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            <Boxes className="size-3.5" />
            Graph
          </Link>
          <Link
            href="/transcripts/all"
            className="text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            View all sessions →
          </Link>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2" role="search">
        <SearchField
          aria-label="Search messages across sessions"
          placeholder="Search messages across sessions…"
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

      {searching ? (
        <MessageSearchResults key={debouncedQuery} query={debouncedQuery} />
      ) : (
        <ScrollArea className="flex-1">
          {error ? (
            error.status === 404 ? (
              <RolloutState />
            ) : (
              <ErrorState
                message={error.message}
                onRetry={() => {
                  void mutate();
                }}
                retryTestId="transcripts-repos-error-retry"
              />
            )
          ) : isLoading ? (
            <GridSkeleton />
          ) : repos.length === 0 && !unattributed ? (
            <EmptyState />
          ) : (
            <div className="space-y-6">
              {repos.length > 0 && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {repos.map((repo) => (
                    <RepoCard key={repo.repo_key} repo={repo} />
                  ))}
                </div>
              )}
              {unattributed && <UnattributedCard repo={unattributed} />}
            </div>
          )}
        </ScrollArea>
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
          <div className="mb-2 h-4 w-32 animate-pulse rounded bg-muted" />
          <div className="h-3 w-64 animate-pulse rounded bg-muted" />
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Repo card
// ---------------------------------------------------------------------------

function RepoCard({ repo }: { repo: TelemetryRepo }) {
  const lastEventAt = repo.last_event_at ? new Date(repo.last_event_at) : null;
  // Canonical identity is only trustworthy when the backend matched the
  // derived key to exactly one repo. `ambiguous` means >1 candidate, so we
  // fall back to the bare derived key with an "ambiguous" badge.
  const isCanonical = repo.matched && !repo.ambiguous && !!repo.repo_full_name;
  const drillHref = `/transcripts/repo/${encodeURIComponent(repo.repo_key)}`;

  return (
    <Card className="group/card relative h-full transition-colors hover:border-primary/50 hover:bg-accent/30 focus-within:border-primary">
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <FolderGit2 className="size-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0">
              {isCanonical && repo.repo_owner ? (
                <span className="block truncate text-[11px] leading-tight text-muted-foreground">
                  {repo.repo_owner}/
                </span>
              ) : null}
              <CardTitle className="truncate text-base">
                <Link
                  href={drillHref}
                  className="rounded-sm outline-none after:absolute after:inset-0 hover:underline focus-visible:underline"
                  data-testid="transcripts-repo-card"
                >
                  {isCanonical && repo.repo_full_name
                    ? repo.repo_full_name.split("/").slice(1).join("/") ||
                      repo.repo_full_name
                    : repo.repo_key}
                </Link>
              </CardTitle>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {isCanonical && repo.repo_full_name ? (
              <a
                href={`https://github.com/${repo.repo_full_name}`}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Open ${repo.repo_full_name} on GitHub`}
                className="relative z-10 inline-flex size-6 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground active:scale-[0.96]"
                style={{
                  transitionProperty: "background-color, color, transform",
                  transitionDuration: "120ms",
                }}
              >
                <ExternalLink aria-hidden className="size-3.5" />
              </a>
            ) : (
              <UnmatchedBadge ambiguous={repo.ambiguous} />
            )}
            <ArrowRight className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover/card:opacity-100" />
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span style={{ fontVariantNumeric: "tabular-nums" }}>
            {repo.session_count}{" "}
            {repo.session_count === 1 ? "session" : "sessions"}
          </span>
          {lastEventAt && (
            <>
              <span aria-hidden>·</span>
              <span title={lastEventAt.toLocaleString()}>
                {formatRelative(lastEventAt)}
              </span>
            </>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {repo.tools.map((tool) => (
            <ToolBadge key={tool} tool={tool} />
          ))}
        </div>
      </CardContent>
    </Card>
  );
}

/**
 * Subtle text badge shown when the backend couldn't resolve the derived
 * repo key to a single canonical GitHub repo. Text-labelled (not
 * colour-only) so the distinction is conveyed without relying on hue.
 */
function UnmatchedBadge({ ambiguous }: { ambiguous: boolean }) {
  return (
    <Badge
      variant="outline"
      className="border-muted-foreground/30 text-[10px] font-medium uppercase tracking-wide text-muted-foreground"
      title={
        ambiguous
          ? "This key matched more than one repo; pick the right one to link it."
          : "We couldn't match this key to a known GitHub repo."
      }
    >
      {ambiguous ? "ambiguous" : "unmatched"}
    </Badge>
  );
}

function UnattributedCard({ repo }: { repo: TelemetryRepo }) {
  const lastEventAt = repo.last_event_at ? new Date(repo.last_event_at) : null;
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
        Unattributed
      </p>
      <Link
        href={`/transcripts/repo/${encodeURIComponent(UNATTRIBUTED_REPO_KEY)}`}
        className="group block focus:outline-none"
        data-testid="transcripts-unattributed-card"
      >
        <Card className="border-dashed transition-colors group-hover:border-primary/50 group-hover:bg-accent/30">
          <CardHeader className="pb-2">
            <div className="flex items-start justify-between gap-2">
              <CardTitle className="text-base">Unattributed sessions</CardTitle>
              <ArrowRight className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            <p className="text-xs text-muted-foreground">
              Sessions where we couldn&apos;t identify the repo, usually from
              cwds outside a git checkout.
            </p>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>
                {repo.session_count}{" "}
                {repo.session_count === 1 ? "session" : "sessions"}
              </span>
              {lastEventAt && (
                <>
                  <span aria-hidden>·</span>
                  <span title={lastEventAt.toLocaleString()}>
                    {formatRelative(lastEventAt)}
                  </span>
                </>
              )}
            </div>
          </CardContent>
        </Card>
      </Link>
    </div>
  );
}

function ToolBadge({ tool }: { tool: TelemetryTool }) {
  const className =
    tool === "claude"
      ? "border-primary/30 bg-primary/10 text-primary"
      : "border-surface-info-border bg-surface-info text-surface-info-foreground";
  return (
    <Badge variant="outline" className={cn("text-xs capitalize", className)}>
      {tool}
    </Badge>
  );
}

// ---------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------

function GridSkeleton() {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {Array.from({ length: 6 }).map((_, i) => (
        <Card key={i}>
          <CardHeader className="pb-2">
            <div className="h-5 w-40 animate-pulse rounded bg-muted" />
          </CardHeader>
          <CardContent className="space-y-2">
            <div className="h-3 w-32 animate-pulse rounded bg-muted" />
            <div className="h-5 w-20 animate-pulse rounded bg-muted" />
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function EmptyState() {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center gap-3 py-16 text-center">
        <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/10">
          <MessageSquareText className="size-8 text-primary" />
        </div>
        <h2 className="text-base font-semibold">No repos identified yet</h2>
        <p className="max-w-md text-sm text-muted-foreground">
          Sessions from your Claude, Codex, and Grok daemons will appear here
          once the server has enriched them with repo info. If you just
          installed the daemon, hold tight, new events get repo info on the next
          ingest.
        </p>
        <div className="flex items-center gap-3 pt-1">
          <Button asChild variant="outline" size="sm">
            <Link href="/transcripts/all">View all sessions</Link>
          </Button>
          <a
            href={INSTALL_DOC_URL}
            target="_blank"
            rel="noreferrer"
            className="text-sm font-medium text-primary underline-offset-4 hover:underline"
          >
            Install instructions →
          </a>
        </div>
      </CardContent>
    </Card>
  );
}

function RolloutState() {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center gap-3 py-16 text-center">
        <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/10">
          <FolderGit2 className="size-8 text-primary" />
        </div>
        <h2 className="text-base font-semibold">
          Repo grouping is rolling out
        </h2>
        <p className="max-w-md text-sm text-muted-foreground">
          The repo-grouped view ships in two PRs, this is the frontend half.
          Check back shortly. In the meantime, you can still see every session
          in the flat list.
        </p>
        <Button asChild variant="outline" size="sm">
          <Link href="/transcripts/all">View all sessions</Link>
        </Button>
      </CardContent>
    </Card>
  );
}

function ErrorState({
  message,
  onRetry,
  retryTestId,
}: {
  message: string;
  onRetry?: () => void;
  retryTestId?: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Failed to load repos</p>
      <p className="max-w-sm text-xs text-muted-foreground break-all">
        {message}
      </p>
      {onRetry && (
        <Button
          variant="outline"
          size="sm"
          className="mt-1"
          onClick={onRetry}
          data-testid={retryTestId}
        >
          Retry
        </Button>
      )}
    </div>
  );
}
