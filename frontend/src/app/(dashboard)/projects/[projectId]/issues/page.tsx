"use client";

import { useParams } from "next/navigation";
import { GitHubIssueList } from "@/components/github/issue-list";

/**
 * Project Issues tab — GitHub Issues cache (Linear replacement Phase B).
 *
 * Backend: GET /api/projects/{id}/issues from the github_issues table,
 * scoped via the same project_integrations GitHub repo bindings as PRs.
 */
export default function IssuesPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  return (
    <div className="space-y-4 p-4 md:p-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Issues</h1>
        <p className="text-sm text-muted-foreground">
          GitHub Issues from repos linked to this project. Use Sync to backfill
          from GitHub.
        </p>
      </div>
      <GitHubIssueList projectId={projectId} />
    </div>
  );
}
