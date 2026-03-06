"use client";

import { useCallback, useEffect, useState } from "react";
import { listLinearIssues } from "@/lib/api";
import type { LinearIssue } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { IssuePriorityIcon } from "./issue-priority-icon";
import { IssueDetailPanel } from "./issue-detail-panel";
import { CreateIssueDialog } from "./create-issue-dialog";

interface IssueListProps {
  projectId: string;
}

export function IssueList({ projectId }: IssueListProps) {
  const [issues, setIssues] = useState<LinearIssue[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedIssue, setSelectedIssue] = useState<LinearIssue | null>(null);
  const [search, setSearch] = useState("");

  const fetchIssues = useCallback(() => {
    setLoading(true);
    setError(null);
    listLinearIssues(projectId)
      .then(setIssues)
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load issues");
      })
      .finally(() => setLoading(false));
  }, [projectId]);

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      void fetchIssues();
    }, 0);
    return () => window.clearTimeout(timeoutId);
  }, [fetchIssues]);

  const filtered = issues.filter(
    (issue) =>
      !search ||
      issue.title.toLowerCase().includes(search.toLowerCase()) ||
      issue.identifier.toLowerCase().includes(search.toLowerCase())
  );

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="h-8 w-8 animate-spin rounded-full border-4 border-primary border-t-transparent" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <h3 className="text-lg font-medium text-red-600">Error loading issues</h3>
        <p className="mt-1 text-sm text-muted-foreground">{error}</p>
        <Button onClick={fetchIssues} className="mt-4" size="sm">
          Retry
        </Button>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-4">
        <input
          type="text"
          placeholder="Search issues..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="flex-1 rounded-md border px-3 py-2 text-sm"
        />
        <CreateIssueDialog projectId={projectId} onCreated={() => fetchIssues()} />
      </div>

      {filtered.length === 0 ? (
        <div className="py-8 text-center text-muted-foreground">
          {search ? "No matching issues" : "No issues found"}
        </div>
      ) : (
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
              {filtered.map((issue) => (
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
