"use client";

import { useCallback, useEffect, useMemo, useReducer, useState } from "react";
import { ExternalLink, GitPullRequest, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { listPRs, syncRepo } from "@/lib/api/github";
import { formatTimeAgo } from "@/lib/utils/time";
import type { GitHubPRState, GitHubPRSummary } from "@/lib/types";
import { EmptyState } from "@/components/ui/empty-state";
import { PRDetail } from "./pr-detail";

interface PRListProps {
  projectId: string;
}

type StateFilter = "all" | GitHubPRState;

// Mirrors `issue-list.tsx`: state lives locally, no SWR (the data is
// project-scoped and the Linear list uses the same pattern). State filter
// goes through the API so the cache-side `state` index actually carries
// its weight; search is client-side over the loaded page.
const STATE_BADGE: Record<GitHubPRState, string> = {
  open: "bg-surface-success text-surface-success-foreground border-surface-success-border",
  merged: "bg-surface-info text-surface-info-foreground border-surface-info-border",
  closed: "bg-surface-error text-surface-error-foreground border-surface-error-border",
};
const PR_PAGE_LIMIT = 50;

// --- Fetch state machine ---

interface FetchState {
  prs: GitHubPRSummary[];
  loading: boolean;
  loadingMore: boolean;
  error: string | null;
  nextCursor: string | null;
}

type FetchAction =
  | { type: "FETCH_START" }
  | { type: "FETCH_MORE_START" }
  | { type: "FETCH_SUCCESS"; prs: GitHubPRSummary[]; nextCursor: string | null }
  | { type: "FETCH_MORE_SUCCESS"; prs: GitHubPRSummary[]; nextCursor: string | null }
  | { type: "FETCH_ERROR"; error: string }
  | { type: "FETCH_MORE_ERROR" };

const initialFetchState: FetchState = {
  prs: [],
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
        prs: action.prs,
        nextCursor: action.nextCursor,
      };
    case "FETCH_MORE_SUCCESS":
      return {
        ...state,
        loadingMore: false,
        prs: [...state.prs, ...action.prs],
        nextCursor: action.nextCursor,
      };
    case "FETCH_ERROR":
      return { ...state, loading: false, error: action.error };
    case "FETCH_MORE_ERROR":
      return { ...state, loadingMore: false };
  }
}

export function PRList({ projectId }: PRListProps) {
  const [fetchState, dispatch] = useReducer(fetchReducer, initialFetchState);
  const { prs, loading, loadingMore, error, nextCursor } = fetchState;

  const [selectedPR, setSelectedPR] = useState<GitHubPRSummary | null>(null);
  const [search, setSearch] = useState("");
  const [stateFilter, setStateFilter] = useState<StateFilter>("all");
  const [syncStatus, setSyncStatus] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  const fetchPRs = useCallback((cursor?: string) => {
    if (cursor) {
      dispatch({ type: "FETCH_MORE_START" });
    } else {
      dispatch({ type: "FETCH_START" });
    }
    listPRs(projectId, {
      state: stateFilter,
      view: "summary",
      limit: PR_PAGE_LIMIT,
      cursor,
    })
      .then((res) => {
        if (cursor) {
          dispatch({ type: "FETCH_MORE_SUCCESS", prs: res.prs, nextCursor: res.next_cursor });
        } else {
          dispatch({ type: "FETCH_SUCCESS", prs: res.prs, nextCursor: res.next_cursor });
        }
      })
      .catch((err) => {
        if (cursor) {
          dispatch({ type: "FETCH_MORE_ERROR" });
        } else {
          dispatch({
            type: "FETCH_ERROR",
            error: err instanceof Error ? err.message : "Failed to load PRs",
          });
        }
      });
  }, [projectId, stateFilter]);

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      void fetchPRs();
    }, 0);
    return () => window.clearTimeout(timeoutId);
  }, [fetchPRs]);

  const handleSync = useCallback(async () => {
    setSyncing(true);
    setSyncStatus(null);
    try {
      const res = await syncRepo(projectId);
      setSyncStatus(`Sync ${res.status}`);
    } catch (err) {
      setSyncStatus(
        err instanceof Error ? `Sync failed: ${err.message}` : "Sync failed"
      );
    } finally {
      setSyncing(false);
      // Clear status after a few seconds so the header doesn't get sticky.
      window.setTimeout(() => setSyncStatus(null), 4000);
    }
  }, [projectId]);

  const filtered = useMemo(
    () =>
      prs.filter(
        (pr) =>
          !search ||
          pr.title.toLowerCase().includes(search.toLowerCase()) ||
          String(pr.pr_number).includes(search) ||
          pr.author_login.toLowerCase().includes(search.toLowerCase())
      ),
    [prs, search]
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
        <h3 className="text-lg font-medium text-surface-error-foreground">Error loading PRs</h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={() => fetchPRs()} className="mt-4" size="sm">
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
        >
          <option value="all">All</option>
          <option value="open">Open</option>
          <option value="merged">Merged</option>
          <option value="closed">Closed</option>
        </select>
        <input
          type="text"
          aria-label="Search pull requests"
          placeholder="Search PRs"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="h-10 flex-1 rounded-md border px-3 text-sm"
        />
        <Button
          onClick={handleSync}
          size="sm"
          variant="outline"
          disabled={syncing}
          className="feel-press h-10"
        >
          <span
            className="feel-icon-twin mr-2 size-4"
            aria-hidden="true"
          >
            <span data-icon-state={syncing ? "active" : "inactive"}>
              <RefreshCw className="size-4 animate-spin" />
            </span>
            <span data-icon-state={syncing ? "inactive" : "active"}>
              <RefreshCw className="size-4" />
            </span>
          </span>
          Sync now
        </Button>
        {syncStatus && (
          <span className="text-xs text-muted-foreground">{syncStatus}</span>
        )}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          icon={GitPullRequest}
          title={search || stateFilter !== "all" ? "No matching pull requests" : "No pull requests yet"}
          description={
            search || stateFilter !== "all"
              ? "Try adjusting your search or filter."
              : "Sync the repository to load pull requests."
          }
        />
      ) : (
        <div className="overflow-hidden rounded-lg border">
          <table className="w-full">
            <thead>
              <tr className="border-b bg-muted/50">
                <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                  #
                </th>
                <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                  Title
                </th>
                <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                  State
                </th>
                <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                  Author
                </th>
                <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                  Comments
                </th>
                <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                  Updated
                </th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((pr) => (
                <PRRow
                  key={pr.id}
                  pr={pr}
                  onSelect={() => setSelectedPR(pr)}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {nextCursor && (
        <div className="flex justify-center">
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => fetchPRs(nextCursor)}
            disabled={loadingMore}
          >
            {loadingMore ? "Loading..." : "Load more"}
          </Button>
        </div>
      )}

      {selectedPR && (
        <PRDetail
          pr={selectedPR}
          projectId={projectId}
          onClose={() => setSelectedPR(null)}
        />
      )}
    </div>
  );
}

interface PRRowProps {
  pr: GitHubPRSummary;
  onSelect: () => void;
}

function PRRow({ pr, onSelect }: PRRowProps) {
  const totalComments =
    pr.comment_count + pr.review_comment_count + pr.review_count;
  const commentsTitle =
    `${pr.comment_count} issue · ` +
    `${pr.review_comment_count} review · ` +
    `${pr.review_count} reviews`;
  return (
    <tr
      className="feel-press border-b cursor-pointer hover:bg-accent/50 [transition:background-color_150ms_ease-out,transform_120ms_cubic-bezier(0.2,0,0,1)]"
      onClick={onSelect}
    >
      <td className="px-4 py-2 text-sm text-muted-foreground feel-tabular">
        <a
          href={pr.url}
          target="_blank"
          rel="noopener noreferrer"
          onClick={(e) => e.stopPropagation()}
          aria-label={`Open PR #${pr.pr_number} in GitHub`}
          className="-mx-2 -my-2 inline-flex min-h-10 min-w-10 items-center gap-1 rounded-md p-2 [transition:color_150ms_ease-out] hover:text-foreground hover:underline"
        >
          #{pr.pr_number}
          <ExternalLink className="size-3" aria-hidden="true" />
        </a>
      </td>
      <td className="px-4 py-2 text-sm">
        <div className="flex items-center gap-2">
          <span className="font-medium feel-pretty">{pr.title}</span>
          {pr.draft && (
            <span className="inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wide text-muted-foreground">
              Draft
            </span>
          )}
        </div>
      </td>
      <td className="px-4 py-2 text-sm">
        <span
          className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs ${STATE_BADGE[pr.state]}`}
        >
          {pr.state}
        </span>
      </td>
      <td className="px-4 py-2 text-sm text-muted-foreground">
        <div className="flex items-center gap-2">
          <Avatar className="size-5 feel-image-outline">
            {pr.author_avatar_url ? (
              <AvatarImage src={pr.author_avatar_url} alt="" />
            ) : null}
            <AvatarFallback className="text-[9px]">
              {pr.author_login.slice(0, 2).toUpperCase()}
            </AvatarFallback>
          </Avatar>
          <span>{pr.author_login}</span>
        </div>
      </td>
      <td
        className="px-4 py-2 text-sm text-muted-foreground feel-tabular"
        title={commentsTitle}
      >
        {totalComments}
      </td>
      <td className="px-4 py-2 text-sm text-muted-foreground feel-tabular">
        {pr.updated_at_remote ? formatTimeAgo(pr.updated_at_remote) : "-"}
      </td>
    </tr>
  );
}
