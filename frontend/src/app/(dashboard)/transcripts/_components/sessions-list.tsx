"use client";

/**
 * Shared sessions list used by `/transcripts/all` (everything) and
 * `/transcripts/repo/[repo_key]` (filtered). The flat list was the
 * original `/transcripts` body in PR #244; NEURA-657 extracts it here so
 * the new repo-grouped landing page can sit on top.
 */

import { useMemo, useState } from "react";
import Link from "next/link";
import { Activity, ArrowRight, MessageSquareText } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  useTelemetrySessions,
  type SessionListResponse,
  type TelemetrySessionListRow,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/lib/format-relative";
import { cn } from "@/lib/utils";

import { kindClassName, kindLabel, sessionHref, toolBadgeClass } from "./session-chrome";

const TOOL_FILTERS: Array<{ label: string; value: TelemetryTool | "" }> = [
  { label: "All", value: "" },
  { label: "Claude", value: "claude" },
  { label: "Codex", value: "codex" },
  { label: "Grok", value: "grok" },
];

const INSTALL_DOC_URL =
  "https://github.com/abhirupghosh/code-telemetry/blob/main/docs/install-mac.md";

interface SessionsListProps {
  /**
   * Filter to a single derived repo. Pass `"__none__"` for unattributed
   * sessions, or `undefined` for the full unfiltered list.
   */
  repoKey?: string;
  /** Optional copy for the empty state, swapped by the filtered view. */
  emptyHeading?: string;
  emptyBody?: React.ReactNode;
}

export function SessionsList({
  repoKey,
  emptyHeading,
  emptyBody,
}: SessionsListProps) {
  const [toolFilter, setToolFilter] = useState<TelemetryTool | "">("");

  // Reset client-side page accumulator when the filter changes.
  const filterKey = `${repoKey ?? "all"}::${toolFilter || "all"}`;

  return (
    <>
      {/* Tool filter pills */}
      <div className="flex gap-2">
        {TOOL_FILTERS.map((f) => (
          <button
            key={f.label}
            type="button"
            onClick={() => setToolFilter(f.value)}
            className={cn(
              "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
              toolFilter === f.value
                ? "border-primary bg-primary text-primary-foreground"
                : "border-border text-muted-foreground hover:bg-accent hover:text-accent-foreground",
            )}
            data-testid={`transcripts-filter-${f.value || "all"}`}
          >
            {f.label}
          </button>
        ))}
      </div>

      <SessionsListBody
        key={filterKey}
        toolFilter={toolFilter}
        repoKey={repoKey}
        emptyHeading={emptyHeading}
        emptyBody={emptyBody}
      />
    </>
  );
}

function SessionsListBody({
  toolFilter,
  repoKey,
  emptyHeading,
  emptyBody,
}: {
  toolFilter: TelemetryTool | "";
  repoKey?: string;
  emptyHeading?: string;
  emptyBody?: React.ReactNode;
}) {
  // Each "Load more" appends one page; rendered list is the concatenation.
  const [pages, setPages] = useState<SessionListResponse[]>([]);
  const [activeCursor, setActiveCursor] = useState<string | undefined>(
    undefined,
  );

  const { data, error, isLoading, mutate: retrySessions } = useTelemetrySessions({
    tool: toolFilter || undefined,
    cursor: activeCursor,
    limit: 50,
    repoKey,
    view: "summary",
  });

  // Merge the in-flight SWR page with the previously collected pages. The
  // current page is always the *last* one, SWR re-fetches it when the
  // cursor changes, so we de-dupe by index, not by id.
  const sessions: TelemetrySessionListRow[] = useMemo(() => {
    const collected = pages.flatMap((p) => p.sessions);
    if (data && (pages.length === 0 || pages[pages.length - 1] !== data)) {
      return [...collected, ...data.sessions];
    }
    return collected;
  }, [pages, data]);

  const nextCursor = data?.next_cursor ?? null;

  function handleLoadMore() {
    if (!data || !data.next_cursor) return;
    setPages((prev) => [...prev, data]);
    setActiveCursor(data.next_cursor);
  }

  return (
    <ScrollArea className="flex-1">
      {error ? (
        <ErrorState message={error.message} onRetry={() => void retrySessions()} />
      ) : isLoading && sessions.length === 0 ? (
        <ListSkeleton />
      ) : sessions.length === 0 ? (
        <EmptyState heading={emptyHeading} body={emptyBody} />
      ) : (
        <div className="space-y-2">
          {sessions.map((s) => (
            <SessionRow key={s.id} session={s} />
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

// ---------------------------------------------------------------------------
// Row
// ---------------------------------------------------------------------------

function SessionRow({ session }: { session: TelemetrySessionListRow }) {
  const lastEventAt = session.last_event_at
    ? new Date(session.last_event_at)
    : null;
  const repoLabel = formatRepoOrCwd(session);
  const shortId = session.external_session_id.slice(0, 12);

  return (
    <Link
      href={sessionHref(session)}
      className="flex min-h-[44px] items-center gap-3 rounded-lg border p-3 transition-colors hover:bg-accent/50"
      data-testid="transcripts-session-row"
    >
      <div className="flex-1 min-w-0">
        <div className="mb-1 flex items-center gap-2">
          <ToolBadge tool={session.tool} />
          {session.kind && (
            <Badge
              variant="outline"
              className={cn("text-[10px]", kindClassName(session.kind))}
            >
              {kindLabel(session.kind)}
            </Badge>
          )}
          {session.nick && (
            <span className="truncate text-xs font-medium text-foreground">
              {session.nick}
            </span>
          )}
          <span className="truncate font-mono text-xs text-muted-foreground">
            {shortId}
          </span>
        </div>
        {session.first_prompt_preview && (
          <p className="mb-1 truncate text-sm text-foreground/90">
            {session.first_prompt_preview}
          </p>
        )}
        <div className="flex items-center gap-3 text-xs text-muted-foreground">
          <span className="truncate">{repoLabel}</span>
          {lastEventAt && (
            <>
              <span aria-hidden>·</span>
              <span title={lastEventAt.toLocaleString()}>
                {formatRelative(lastEventAt)}
              </span>
            </>
          )}
        </div>
      </div>
      <ArrowRight className="size-4 shrink-0 text-muted-foreground" />
    </Link>
  );
}

function ToolBadge({ tool }: { tool: TelemetryTool }) {
  return (
    <Badge variant="outline" className={cn("text-xs capitalize", toolBadgeClass(tool))}>
      {tool}
    </Badge>
  );
}

function formatRepoOrCwd(s: TelemetrySessionListRow): string {
  if (s.repo_matched && s.repo_full_name) {
    return s.branch ? `${s.repo_full_name}#${s.branch}` : s.repo_full_name;
  }
  if (s.repo_owner && s.repo_name) {
    const base = `${s.repo_owner}/${s.repo_name}`;
    return s.branch ? `${base}#${s.branch}` : base;
  }
  if (s.cwd) {
    return s.cwd.length > 50 ? "…" + s.cwd.slice(s.cwd.length - 49) : s.cwd;
  }
  return "(no repo context)";
}

// ---------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------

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

function EmptyState({
  heading,
  body,
}: {
  heading?: string;
  body?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
      <div className="flex size-16 items-center justify-center rounded-2xl bg-primary/10">
        <MessageSquareText className="size-8 text-primary" />
      </div>
      <h2 className="text-base font-semibold">
        {heading ?? "No transcripts yet"}
      </h2>
      <div className="max-w-sm text-sm text-muted-foreground">
        {body ?? (
          <>
            <p>
              Install the{" "}
              <code className="rounded bg-muted px-1 py-0.5 text-xs">
                code-telemetry
              </code>{" "}
              daemon on your laptop and Neura will start showing your Claude
              Code, Codex, and Grok sessions here in real time.
            </p>
            <a
              href={INSTALL_DOC_URL}
              target="_blank"
              rel="noreferrer"
              className="mt-3 inline-block text-sm font-medium text-primary underline-offset-4 hover:underline"
            >
              Install instructions →
            </a>
          </>
        )}
      </div>
    </div>
  );
}

/**
 * `onRetry` re-runs only the list fetch (SWR `mutate`), so a transient 5xx no
 * longer costs the user a full page reload.
 */
function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="size-8 text-destructive" />
      <p className="text-sm font-medium">Failed to load transcripts</p>
      <p className="max-w-sm text-xs text-muted-foreground break-all">
        {message}
      </p>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        onClick={onRetry}
        data-testid="transcripts-sessions-error-retry"
      >
        Retry
      </Button>
    </div>
  );
}
