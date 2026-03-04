"use client";

import { useEffect, useState } from "react";
import { listLinearIssues } from "@/lib/api";
import type { LinearIssue } from "@/lib/types";
import { IssuePriorityIcon } from "./issue-priority-icon";
import { IssueDetailPanel } from "./issue-detail-panel";

interface IssueListProps {
  projectId: string;
}

export function IssueList({ projectId }: IssueListProps) {
  const [issues, setIssues] = useState<LinearIssue[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedIssue, setSelectedIssue] = useState<LinearIssue | null>(null);
  const [search, setSearch] = useState("");

  useEffect(() => {
    listLinearIssues(projectId)
      .then(setIssues)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [projectId]);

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
          onClose={() => setSelectedIssue(null)}
          onUpdate={() => {
            listLinearIssues(projectId).then(setIssues).catch(() => {});
          }}
        />
      )}
    </div>
  );
}
