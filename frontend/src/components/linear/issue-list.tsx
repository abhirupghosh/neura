"use client";

import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { listLinearIssues } from "@/lib/api";
import type { LinearIssueSummary } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { ClipboardList, SearchX } from "lucide-react";
import { IssuePriorityIcon } from "./issue-priority-icon";
import { IssueDetailPanel } from "./issue-detail-panel";
import { CreateIssueDialog } from "./create-issue-dialog";

interface IssueListProps {
  projectId: string;
}

const ISSUE_PAGE_SIZE = 50;

// --- fetch state machine ---

interface FetchState {
  issues: LinearIssueSummary[];
  loading: boolean;
  loadingMore: boolean;
  error: string | null;
  nextCursor: string | null;
  total: number;
}

type FetchAction =
  | { type: "FETCH_START"; append: boolean }
  | { type: "FETCH_SUCCESS"; items: LinearIssueSummary[]; nextCursor: string | null; total: number; append: boolean }
  | { type: "FETCH_ERROR"; message: string }
  | { type: "FETCH_DONE" };

const initialFetchState: FetchState = {
  issues: [],
  loading: true,
  loadingMore: false,
  error: null,
  nextCursor: null,
  total: 0,
};

function fetchReducer(state: FetchState, action: FetchAction): FetchState {
  switch (action.type) {
    case "FETCH_START":
      return {
        ...state,
        error: null,
        loading: action.append ? state.loading : true,
        loadingMore: action.append ? true : state.loadingMore,
      };
    case "FETCH_SUCCESS":
      return {
        ...state,
        issues: action.append ? [...state.issues, ...action.items] : action.items,
        nextCursor: action.nextCursor,
        total: action.total,
      };
    case "FETCH_ERROR":
      return { ...state, error: action.message };
    case "FETCH_DONE":
      return { ...state, loading: false, loadingMore: false };
  }
}

export function IssueList({ projectId }: IssueListProps) {
  const [fetchState, dispatch] = useReducer(fetchReducer, initialFetchState);
  const { issues, loading, loadingMore, error, nextCursor, total } = fetchState;

  const [selectedIssue, setSelectedIssue] = useState<LinearIssueSummary | null>(null);
  const [searchInput, setSearchInput] = useState("");
  const [query, setQuery] = useState("");
  const requestIdRef = useRef(0);

  const fetchIssues = useCallback((cursor: string | null = null) => {
    const requestId = ++requestIdRef.current;
    const append = cursor !== null;
    dispatch({ type: "FETCH_START", append });
    void listLinearIssues(projectId, {
      limit: ISSUE_PAGE_SIZE,
      cursor,
      q: query || undefined,
      view: "summary",
    })
      .then((page) => {
        if (requestId !== requestIdRef.current) return;
        dispatch({ type: "FETCH_SUCCESS", items: page.items, nextCursor: page.next_cursor, total: page.total, append });
      })
      .catch((err: unknown) => {
        if (requestId !== requestIdRef.current) return;
        dispatch({ type: "FETCH_ERROR", message: err instanceof Error ? err.message : "Failed to load issues" });
      })
      .finally(() => {
        if (requestId !== requestIdRef.current) return;
        dispatch({ type: "FETCH_DONE" });
      });
  }, [projectId, query]);

  useEffect(() => {
    const timeoutId = window.setTimeout(() => setQuery(searchInput.trim()), 250);
    return () => window.clearTimeout(timeoutId);
  }, [searchInput]);

  useEffect(() => {
    void Promise.resolve().then(() => fetchIssues());
  }, [fetchIssues]);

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
        <h3 className="text-lg font-medium text-surface-error-foreground">Error loading issues</h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={() => fetchIssues()} className="mt-4" size="sm">
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-4">
        <label htmlFor="linear-issue-search" className="sr-only">
          Search issues
        </label>
        <input
          id="linear-issue-search"
          type="text"
          placeholder="Search issues"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          className="flex-1 rounded-md border px-3 py-2 text-sm"
        />
        <CreateIssueDialog projectId={projectId} onCreated={() => fetchIssues()} />
      </div>

      {issues.length === 0 ? (
        <EmptyState
          icon={query ? SearchX : ClipboardList}
          title={query ? "No matching issues" : "No issues yet"}
          description={
            query
              ? "Try a different search term or clear the filter."
              : "Create your first issue to start tracking work."
          }
          action={
            !query ? (
              <CreateIssueDialog projectId={projectId} onCreated={() => fetchIssues()} />
            ) : undefined
          }
        />
      ) : (
        <>
          <div className="rounded-lg border">
            <table className="w-full">
              <thead>
                <tr className="border-b bg-muted/50">
                  <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                    ID
                  </th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                    Title
                  </th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                    Status
                  </th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                    Priority
                  </th>
                  <th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground">
                    Assignee
                  </th>
                </tr>
              </thead>
              <tbody>
                {issues.map((issue) => (
                  <tr
                    key={issue.id}
                    className="border-b cursor-pointer transition-colors hover:bg-accent/50"
                    onClick={() => setSelectedIssue(issue)}
                  >
                    <td className="px-4 py-2 text-sm text-muted-foreground">
                      {issue.identifier}
                    </td>
                    <td className="px-4 py-2 text-sm font-medium">
                      {issue.title}
                    </td>
                    <td className="px-4 py-2 text-sm">
                      <span className="inline-flex items-center rounded-full px-2 py-0.5 text-xs bg-muted">
                        {issue.state_name || "Unknown"}
                      </span>
                    </td>
                    <td className="px-4 py-2">
                      <IssuePriorityIcon priority={issue.priority} />
                    </td>
                    <td className="px-4 py-2 text-sm text-muted-foreground">
                      {issue.assignee_name || "-"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center justify-between text-sm text-muted-foreground">
            <span>
              Showing {issues.length} of {total}
            </span>
            {nextCursor ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => fetchIssues(nextCursor)}
                disabled={loadingMore}
              >
                {loadingMore ? "Loading" : "Load more"}
              </Button>
            ) : null}
          </div>
        </>
      )}

      {selectedIssue && (
        <IssueDetailPanel
          issue={selectedIssue}
          projectId={projectId}
          onClose={() => setSelectedIssue(null)}
          onUpdate={() => fetchIssues()}
        />
      )}
    </div>
  );
}
