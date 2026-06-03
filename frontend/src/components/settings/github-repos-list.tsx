"use client";

import useSWR from "swr";

import { listGitHubRepos } from "@/lib/api";

export function GitHubReposList() {
  const { data: repos, isLoading } = useSWR("github-repos", () => listGitHubRepos());

  if (isLoading) {
    return (
      <div className="text-sm text-muted-foreground">
        Loading repositories
      </div>
    );
  }
  if (!repos?.length) {
    return (
      <p className="text-sm text-muted-foreground">No repositories found</p>
    );
  }

  return (
    <div className="rounded-md border">
      <div className="px-3 py-2 border-b bg-muted/50">
        <p className="text-xs font-medium text-muted-foreground">
          {repos.length} repositor{repos.length !== 1 ? "ies" : "y"} available
        </p>
      </div>
      <div className="divide-y max-h-48 overflow-y-auto">
        {repos.map((repo) => (
          <div
            key={repo.id}
            className="px-3 py-2 flex items-center justify-between text-sm"
          >
            <div className="flex items-center gap-2">
              <span>{repo.full_name}</span>
              {repo.private && (
                <span className="text-xs text-muted-foreground bg-muted px-1.5 py-0.5 rounded">
                  private
                </span>
              )}
            </div>
            <span className="text-xs text-muted-foreground">
              {repo.default_branch}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
