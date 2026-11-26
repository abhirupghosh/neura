"use client";

import { useCallback, useEffect, useMemo, useReducer, useState } from "react";
import { CircleDot, ExternalLink, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { listIssues, syncRepo } from "@/lib/api/github";
import { formatTimeAgo } from "@/lib/utils/time";
import type { GitHubIssueState, GitHubIssueSummary } from "@/lib/types";
import { EmptyState } from "@/components/ui/empty-state";

interface IssueListProps {
  projectId: string;
}

type StateFilter = "all" | GitHubIssueState;

const STATE_BADGE: Record<GitHubIssueState, string> = {
  open: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  closed:
    "bg-surface-error text-surface-error-foreground border-surface-error-border",
};

const ISSUE_PAGE_LIMIT = 50;

interface FetchState {
  issues: GitHubIssueSummary[];
  loading: boolean;
  loadingMore: boolean;
  error: string | null;
  nextCursor: string | null;
}

type FetchAction =
  | { type: "FETCH_START" }
  | { type: "FETCH_MORE_START" }
  | {
      type: "FETCH_SUCCESS";
      issues: GitHubIssueSummary[];
      nextCursor: string | null;
    }
  | {
      type: "FETCH_MORE_SUCCESS";
      issues: GitHubIssueSummary[];
      nextCursor: string | null;
    }
  | { type: "FETCH_ERROR"; error: string }
  | { type: "FETCH_MORE_ERROR" };

const initialFetchState: FetchState = {
  issues: [],
  loading: true,
  loadingMore: false,
  error: null,
  nextCursor: null,
};

function fetchReducer(state: FetchState, action: FetchAction): FetchState {
  switch (action.type) {
    case "FETCH_START":
      return { ...state, loading: true, loadingMore: false, error: null };
    case "FETCH_MORE_START":
      return { ...state, loadingMore: true, error: null };
    case "FETCH_SUCCESS":
      return {
        ...state,
        loading: false,
        issues: action.issues,
        nextCursor: action.nextCursor,
      };
    case "FETCH_MORE_SUCCESS":
      return {
        ...state,
        loadingMore: false,
        issues: [...state.issues, ...action.issues],
        nextCursor: action.nextCursor,
      };
    case "FETCH_ERROR":
      return { ...state, loading: false, error: action.error };
    case "FETCH_MORE_ERROR":
      return { ...state, loadingMore: false };
  }
}

function parseLabels(labelsJson: string | undefined): string[] {
  if (!labelsJson) return [];
  try {
    const parsed = JSON.parse(labelsJson) as Array<{ name?: string }>;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map((l) => (typeof l?.name === "string" ? l.name : ""))
      .filter(Boolean);
  } catch {
    return [];
  }
}

export function GitHubIssueList({ projectId }: IssueListProps) {
  const [fetchState, dispatch] = useReducer(fetchReducer, initialFetchState);
  const { issues, loading, loadingMore, error, nextCursor } = fetchState;

  const [search, setSearch] = useState("");
  const [stateFilter, setStateFilter] = useState<StateFilter>("open");
  const [syncStatus, setSyncStatus] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  const fetchIssues = useCallback(
    (cursor?: string) => {
      if (cursor) {
        dispatch({ type: "FETCH_MORE_START" });
      } else {
        dispatch({ type: "FETCH_START" });
      }
      listIssues(projectId, {
        state: stateFilter,
        view: "summary",
        limit: ISSUE_PAGE_LIMIT,
        cursor,
        q: search.trim() || undefined,
      })
        .then((res) => {
          if (cursor) {
            dispatch({
              type: "FETCH_MORE_SUCCESS",
              issues: res.issues,
              nextCursor: res.next_cursor,
            });
          } else {
            dispatch({
              type: "FETCH_SUCCESS",
              issues: res.issues,
              nextCursor: res.next_cursor,
            });
          }
        })
        .catch((err) => {
          if (cursor) {
            dispatch({ type: "FETCH_MORE_ERROR" });
          } else {
            dispatch({
              type: "FETCH_ERROR",
              error: err instanceof Error ? err.message : "Failed to load issues",
            });
          }
        });
    },
    [projectId, stateFilter, search]
  );

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      void fetchIssues();
    }, 200);
    return () => window.clearTimeout(timeoutId);
  }, [fetchIssues]);

  const handleSync = useCallback(async () => {
    setSyncing(true);
    setSyncStatus(null);
    try {
      const res = await syncRepo(projectId);
      setSyncStatus(`Sync ${res.status}`);
      // Background sync is async: poll the cache a few times so the UI
      // reflects newly written issues instead of reloading before work starts.
      void fetchIssues();
      window.setTimeout(() => void fetchIssues(), 2500);
      window.setTimeout(() => void fetchIssues(), 6000);
    } catch (err) {
      setSyncStatus(
        err instanceof Error ? `Sync failed: ${err.message}` : "Sync failed"
      );
    } finally {
      setSyncing(false);
      window.setTimeout(() => setSyncStatus(null), 4000);
    }
  }, [projectId, fetchIssues]);

  const filtered = useMemo(
    () =>
      issues.filter(
        (issue) =>
          !search ||
          issue.title.toLowerCase().includes(search.toLowerCase()) ||
          String(issue.issue_number).includes(search) ||
          issue.author_login.toLowerCase().includes(search.toLowerCase()) ||
          issue.repo_full_name.toLowerCase().includes(search.toLowerCase())
      ),
    [issues, search]
  );

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="size-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-surface-error-foreground">
          Error loading issues
        </h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={() => fetchIssues()} className="mt-4" size="sm">
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <select
          value={stateFilter}
          onChange={(e) => setStateFilter(e.target.value as StateFilter)}
          className="h-10 rounded-md border bg-background px-3 text-sm"
          aria-label="Filter by state"
        >
          <option value="all">All</option>
          <option value="open">Open</option>
          <option value="closed">Closed</option>
        </select>
        <input
          type="text"
          aria-label="Search issues"
          placeholder="Search issues"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="h-10 flex-1 rounded-md border px-3 text-sm"
        />
        <Button
          variant="outline"
          size="sm"
          onClick={() => void handleSync()}
          disabled={syncing}
        >
          <span className="inline-flex items-center gap-2">
            <RefreshCw className={`size-4 ${syncing ? "animate-spin" : ""}`} />
            Sync
          </span>
        </Button>
        {syncStatus ? (
          <span className="text-xs text-muted-foreground">{syncStatus}</span>
        ) : null}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon={CircleDot}
          title="No GitHub issues"
          description="Link a GitHub repo to this project and sync, or create issues on the repo. Pull requests are listed under PRs, not here."
        />
      ) : (
        <ul className="divide-y rounded-lg border bg-card">
          {filtered.map((issue) => (
            <IssueRow key={issue.id} issue={issue} />
          ))}
        </ul>
      )}

      {nextCursor ? (
        <div className="flex justify-center pt-2">
          <Button
            variant="outline"
            size="sm"
            disabled={loadingMore}
            onClick={() => fetchIssues(nextCursor)}
          >
            {loadingMore ? "Loading…" : "Load more"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

function IssueRow({ issue }: { issue: GitHubIssueSummary }) {
  const labels = parseLabels(issue.labels_json);
  const state = (issue.state === "closed" ? "closed" : "open") as GitHubIssueState;
  const ticketId = `${issue.repo_full_name}#${issue.issue_number}`;

  return (
    <li className="flex items-start gap-3 px-4 py-3 hover:bg-muted/40">
      <CircleDot
        className={`mt-1 size-4 shrink-0 ${
          state === "open" ? "text-surface-success-foreground" : "text-surface-error-foreground"
        }`}
        aria-hidden
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={issue.url || undefined}
            target="_blank"
            rel="noreferrer"
            className="font-medium text-foreground hover:underline"
          >
            {issue.title}
          </a>
          <span
            className={`rounded border px-1.5 py-0.5 text-3xs font-medium uppercase tracking-wide ${STATE_BADGE[state]}`}
          >
            {state}
          </span>
          {issue.issue_type ? (
            <span className="rounded bg-muted px-1.5 py-0.5 text-3xs text-muted-foreground">
              {issue.issue_type}
            </span>
          ) : null}
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span className="font-mono">{ticketId}</span>
          {issue.updated_at_remote ? (
            <span>· updated {formatTimeAgo(issue.updated_at_remote)}</span>
          ) : null}
          {issue.comments_count > 0 ? (
            <span>· {issue.comments_count} comments</span>
          ) : null}
          {issue.parent_issue_number != null ? (
            <span>· sub-issue of #{issue.parent_issue_number}</span>
          ) : null}
        </div>
        {labels.length > 0 ? (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {labels.slice(0, 6).map((name) => (
              <span
                key={name}
                className="rounded-full bg-muted px-2 py-0.5 text-3xs text-muted-foreground"
              >
                {name}
              </span>
            ))}
          </div>
        ) : null}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {issue.author_login ? (
          <Avatar className="size-6">
            {issue.author_avatar_url ? (
              <AvatarImage src={issue.author_avatar_url} alt="" />
            ) : null}
            <AvatarFallback>
              <span className="text-3xs">
                {issue.author_login.slice(0, 2).toUpperCase()}
              </span>
            </AvatarFallback>
          </Avatar>
        ) : null}
        {issue.url ? (
          <a
            href={issue.url}
            target="_blank"
            rel="noreferrer"
            className="text-muted-foreground hover:text-foreground"
            aria-label={`Open ${ticketId} on GitHub`}
          >
            <ExternalLink className="size-4" />
          </a>
        ) : null}
      </div>
    </li>
  );
}
