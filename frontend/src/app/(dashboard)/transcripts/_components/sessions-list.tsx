"use client";

/**
 * Shared sessions list used by `/transcripts/all` (everything) and
 * `/transcripts/repo/[repo_key]` (filtered). The flat list was the
 * original `/transcripts` body in PR #244; NEURA-657 extracts it here so
 * the new repo-grouped landing page can sit on top.
 */

import { useMemo, useState } from "react";
import { Activity, MessageSquareText } from "lucide-react";

import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  useTelemetrySessions,
  useTelemetrySessionTree,
  type SessionListResponse,
  type TelemetrySessionListRow,
  type TelemetryTool,
} from "@/lib/api/telemetry";
import { cn } from "@/lib/utils";

import { groupSessionsByDate } from "./session-grouping";
import { SessionRow } from "./session-row";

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
   * Controlled tool filter. When provided the list stops rendering its own
   * filter pills and follows the caller — `/transcripts` owns Tool in its
   * facet rail. Omit it and the list keeps its self-contained pills.
   */
  tool?: TelemetryTool | "";
  /**
   * Filter to a single derived repo. Pass `"__none__"` for unattributed
   * sessions, or `undefined` for the full unfiltered list.
   */
  repoKey?: string;
  /** Optional copy for the empty state, swapped by the filtered view. */
  emptyHeading?: string;
  emptyBody?: React.ReactNode;
  /** ISO instant — only sessions whose last event landed at/after it. */
  since?: string;
  /** Only sessions with hook blocks, tool denials or a detected stuck loop. */
  hasErrors?: boolean;
  /** Only sessions carrying a GitHub issue reference. */
  hasIssueRef?: boolean;
  /**
   * Show subagent/workflow runs as top-level rows. Off by default: a child
   * belongs under its parent's disclosure, not competing with it in the
   * chronological list.
   */
  showSubagentRuns?: boolean;
  /** Insert day headers ("Today", "Yesterday", "This week", "Earlier"). */
  groupByDate?: boolean;
  /** Replaces the whole built-in empty state, headings included. */
  renderEmpty?: React.ReactNode;
}

export function SessionsList({
  tool,
  repoKey,
  emptyHeading,
  emptyBody,
  since,
  hasErrors,
  hasIssueRef,
  showSubagentRuns = false,
  groupByDate = false,
  renderEmpty,
}: SessionsListProps) {
  const [ownToolFilter, setOwnToolFilter] = useState<TelemetryTool | "">("");
  const controlled = tool !== undefined;
  const toolFilter = controlled ? tool : ownToolFilter;

  // Reset client-side page accumulator when the filter changes.
  //
  // Every prop that shapes the query belongs here, not just the two the
  // component started with. `SessionsListBody` holds the page accumulator and
  // the active cursor in state, so a facet change that leaves this key alone
  // concatenates rows from the old query with a page fetched from the old
  // query's cursor — 50 unfiltered rows above error-only rows, with every
  // matching session newer than that cursor missing. `/transcripts` happens to
  // wrap this in its own `key`, which made the bug invisible rather than
  // absent; the component's own guard has to be the correct one.
  const filterKey = [
    repoKey ?? "all",
    toolFilter || "all",
    since ?? "all",
    hasErrors ? "err" : "",
    hasIssueRef ? "issue" : "",
    showSubagentRuns ? "sub" : "",
  ].join("::");

  return (
    <>
      {/* Tool filter pills. Omitted entirely — not merely hidden — when the
          caller owns the facet, so the rail's pills are the only ones in the
          tab order. */}
      {!controlled && (
        <div className="flex gap-2">
          {TOOL_FILTERS.map((f) => (
            <button
              key={f.label}
              type="button"
              onClick={() => setOwnToolFilter(f.value)}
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
      )}

      <SessionsListBody
        key={filterKey}
        toolFilter={toolFilter}
        repoKey={repoKey}
        emptyHeading={emptyHeading}
        emptyBody={emptyBody}
        since={since}
        hasErrors={hasErrors}
        hasIssueRef={hasIssueRef}
        showSubagentRuns={showSubagentRuns}
        groupByDate={groupByDate}
        renderEmpty={renderEmpty}
      />
    </>
  );
}

function SessionsListBody({
  toolFilter,
  repoKey,
  emptyHeading,
  emptyBody,
  since,
  hasErrors,
  hasIssueRef,
  showSubagentRuns,
  groupByDate,
  renderEmpty,
}: {
  toolFilter: TelemetryTool | "";
  repoKey?: string;
  emptyHeading?: string;
  emptyBody?: React.ReactNode;
  since?: string;
  hasErrors?: boolean;
  hasIssueRef?: boolean;
  showSubagentRuns?: boolean;
  groupByDate?: boolean;
  renderEmpty?: React.ReactNode;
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
    // Children are folded under their parent unless the caller explicitly
    // asks to see every run flat.
    rollUpChildren: !showSubagentRuns,
    since,
    hasErrors,
    hasIssueRef,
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
        renderEmpty ?? <EmptyState heading={emptyHeading} body={emptyBody} />
      ) : (
        <div className="space-y-2">
          {sessionGroups(sessions, groupByDate).map((group) => (
            <div key={group.label ?? "__all__"} className="space-y-2">
              {group.label && (
                <div
                  className="pt-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground"
                  data-testid="sessions-date-heading"
                >
                  {group.label}
                </div>
              )}
              {group.sessions.map((s) => (
                <SessionRowWithChildren
                  key={s.id}
                  session={s}
                  showParentChip={Boolean(showSubagentRuns && s.parent_external_id)}
                />
              ))}
            </div>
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
// Row + lazily-disclosed children
// ---------------------------------------------------------------------------

/**
 * Owns the expansion state for one row. The child fetch is mounted only
 * once expanded, so a 50-row page costs exactly one request until the
 * reader asks for a family.
 */
function SessionRowWithChildren({
  session,
  showParentChip,
}: {
  session: TelemetrySessionListRow;
  showParentChip: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="space-y-2">
      {showParentChip && session.parent_external_id && (
        <div className="text-[10px] text-muted-foreground" data-testid="session-parent-chip">
          child of {session.parent_external_id.slice(0, 8)}
        </div>
      )}
      <SessionRow
        session={session}
        expanded={expanded}
        onToggleChildren={() => setExpanded((prev) => !prev)}
      />
      {expanded && <SubagentChildren sessionId={session.id} />}
    </div>
  );
}

/**
 * One nested level of subagent runs, fetched on demand. Mirrors the
 * per-section retry pattern in `session-chrome`: a failed child fetch is
 * recoverable with `mutate()` alone, never a page reload.
 */
function SubagentChildren({ sessionId }: { sessionId: string }) {
  const { data, error, isLoading, mutate: retryTree } = useTelemetrySessionTree(sessionId);
  if (error) {
    return (
      <div className="flex flex-wrap items-center gap-2 pl-6">
        <div className="text-xs text-destructive" data-testid="session-children-error">
          {error.message || "Failed to load subagent runs."}
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs"
          onClick={() => void retryTree()}
          data-testid="session-children-error-retry"
        >
          Retry
        </Button>
      </div>
    );
  }
  if (isLoading && !data) {
    return (
      <div className="pl-6 text-xs text-muted-foreground" data-testid="session-children-loading">
        Loading subagent runs…
      </div>
    );
  }
  const children = data?.children ?? [];
  if (children.length === 0) {
    return (
      <div className="pl-6 text-xs text-muted-foreground" data-testid="session-children-empty">
        No subagent runs recorded.
      </div>
    );
  }
  return (
    <div className="space-y-2">
      {children.map((node) => (
        <SessionRow key={node.session.id} session={node.session} depth={1} />
      ))}
    </div>
  );
}

/**
 * One unlabelled group when grouping is off, so the render path stays single.
 * The buckets themselves live in `session-grouping` — the landing page and the
 * fixture need the same boundaries, and they are only correct if a unit test
 * can inject `now`.
 */
function sessionGroups(
  sessions: TelemetrySessionListRow[],
  enabled: boolean | undefined,
): Array<{ label: string | null; sessions: TelemetrySessionListRow[] }> {
  if (!enabled) return [{ label: null, sessions }];
  return groupSessionsByDate(sessions).map((group) => ({
    label: group.bucket,
    sessions: group.sessions,
  }));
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
