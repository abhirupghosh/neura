"use client";

import { useParams } from "next/navigation";
import { GitHubIssueList } from "@/components/github/issue-list";

/**
 * Project Board tab — GitHub Issues (open/closed) via the project Issues cache.
 *
 * Linear kanban was removed in Phase D. Board reuses :class:`GitHubIssueList`
 * (same data as the Issues tab) so the product no longer calls listLinearIssues
 * or getLinearBoard.
 */
export default function BoardPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return (
    <div className="space-y-4 p-4 md:p-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Board</h1>
        <p className="text-sm text-muted-foreground">
          GitHub Issues from repos linked to this project. Filter by open or
          closed state. Full list also lives under Issues.
        </p>
      </div>
      <GitHubIssueList projectId={projectId} />
    </div>
  );
}
