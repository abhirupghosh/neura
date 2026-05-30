"use client";

/**
 * `/transcripts` — list view for laptop-telemetry sessions (NEURA-651).
 *
 * Sessions come from the `code-telemetry` daemon
 * (github.com/abhirupghosh/code-telemetry) running on each user's laptop.
 * Each row links to `/transcripts/{id}` for the event timeline. The list
 * is intrinsically per-user — the backend 401s any caller without a
 * per-user identity, so unauthenticated UI states are handled by the
 * dashboard layout, not here.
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
  type TelemetrySession,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { formatRelative } from "@/components/automations/utils";
import { cn } from "@/lib/utils";

const TOOL_FILTERS: Array<{ label: string; value: TelemetryTool | "" }> = [
  { label: "All", value: "" },
  { label: "Claude", value: "claude" },
  { label: "Codex", value: "codex" },
];

const INSTALL_DOC_URL =
  "https://github.com/abhirupghosh/code-telemetry/blob/main/docs/install-mac.md";

export default function TranscriptsPage() {
  const [toolFilter, setToolFilter] = useState<TelemetryTool | "">("");
  // Each "Load more" appends one page; rendered list is the concatenation.
  const [pages, setPages] = useState<SessionListResponse[]>([]);
  const [activeCursor, setActiveCursor] = useState<string | undefined>(undefined);

  const { data, error, isLoading } = useTelemetrySessions({
    tool: toolFilter || undefined,
    cursor: activeCursor,
    limit: 50,
  });

  // Reset client-side page accumulator when the filter changes.
  const filterKey = toolFilter || "all";
  const [lastFilterKey, setLastFilterKey] = useState(filterKey);
  if (lastFilterKey !== filterKey) {
    setLastFilterKey(filterKey);
    setPages([]);
    setActiveCursor(undefined);
  }

  // Merge the in-flight SWR page with the previously collected pages. The
  // current page is always the *last* one — SWR re-fetches it when the
  // cursor changes, so we de-dupe by index, not by id.
  const sessions: TelemetrySession[] = useMemo(() => {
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
    <div className="flex h-full flex-col gap-4">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Transcripts</h1>
          <p className="text-sm text-muted-foreground">
            Live coding sessions from Claude Code and Codex, streamed by the{" "}
            <code className="rounded bg-muted px-1 py-0.5 text-xs">
              code-telemetry
            </code>{" "}
            daemon on your laptop.
          </p>
        </div>
      </div>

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

      {/* List */}
      <ScrollArea className="flex-1">
        {error ? (
          <ErrorState message={error.message} />
        ) : isLoading && sessions.length === 0 ? (
          <ListSkeleton />
        ) : sessions.length === 0 ? (
          <EmptyState />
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
    </div>
  );
}

// ---------------------------------------------------------------------------
// Row
// ---------------------------------------------------------------------------

function SessionRow({ session }: { session: TelemetrySession }) {
  const lastEventAt = session.last_event_at
    ? new Date(session.last_event_at)
    : null;
  const repoLabel = formatRepoOrCwd(session);
  const shortId = session.external_session_id.slice(0, 12);

  return (
    <Link
      href={`/transcripts/${session.id}`}
      className="flex min-h-[44px] items-center gap-3 rounded-lg border p-3 transition-colors hover:bg-accent/50"
      data-testid="transcripts-session-row"
    >
      <div className="flex-1 min-w-0">
        <div className="mb-1 flex items-center gap-2">
          <ToolBadge tool={session.tool} />
          <span className="truncate font-mono text-xs text-muted-foreground">
            {shortId}
          </span>
        </div>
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
      <ArrowRight className="h-4 w-4 shrink-0 text-muted-foreground" />
    </Link>
  );
}

function ToolBadge({ tool }: { tool: TelemetryTool }) {
  // Colour-code so the eye picks the tool out faster than reading text.
  // Both colours are pulled from the existing palette so dark mode behaves.
  const className =
    tool === "claude"
      ? "border-orange-500/30 bg-orange-500/10 text-orange-700 dark:text-orange-300"
      : "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-300";
  return (
    <Badge variant="outline" className={cn("text-xs capitalize", className)}>
      {tool}
    </Badge>
  );
}

function formatRepoOrCwd(s: TelemetrySession): string {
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

function EmptyState() {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-16 text-center">
      <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-primary/10">
        <MessageSquareText className="h-8 w-8 text-primary" />
      </div>
      <h2 className="text-base font-semibold">No transcripts yet</h2>
      <p className="max-w-sm text-sm text-muted-foreground">
        Install the{" "}
        <code className="rounded bg-muted px-1 py-0.5 text-xs">
          code-telemetry
        </code>{" "}
        daemon on your laptop and Neura will start showing your Claude Code
        and Codex sessions here in real time.
      </p>
      <a
        href={INSTALL_DOC_URL}
        target="_blank"
        rel="noreferrer"
        className="text-sm font-medium text-primary underline-offset-4 hover:underline"
      >
        Install instructions →
      </a>
    </div>
  );
}

function ErrorState({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
      <Activity className="h-8 w-8 text-destructive" />
      <p className="text-sm font-medium">Failed to load transcripts</p>
      <p className="max-w-sm text-xs text-muted-foreground break-all">
        {message}
      </p>
    </div>
  );
}
