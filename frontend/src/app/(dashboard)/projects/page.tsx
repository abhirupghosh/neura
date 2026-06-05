"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { FolderKanban, GitBranch } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { EmptyState } from "@/components/ui/empty-state";
import { listProjects } from "@/lib/api";
import type { Project, GitHubIntegrationConfig } from "@/lib/types";
import { CreateProjectDialog } from "@/components/linear/create-project-dialog";

function getGitHubRepo(project: Project): string | null {
  const gh = project.integrations?.find(
    (i) => i.integration_type === "github"
  );
  if (gh && gh.config.type === "github") {
    return (gh.config as GitHubIntegrationConfig).repo_full_name;
  }
  return null;
}

function hasLinear(project: Project): boolean {
  return (
    Boolean(project.linear_project_id) ||
    project.integrations?.some((i) => i.integration_type === "linear") ||
    false
  );
}

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    listProjects()
      .then(setProjects)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="flex items-center justify-between">
          <h1 className="font-serif text-2xl font-bold">Projects</h1>
        </div>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {[1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-32 animate-pulse rounded-lg border bg-muted"
            />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="font-serif text-2xl font-bold">Projects</h1>
        <CreateProjectDialog
          onCreated={(project) => setProjects((prev) => [project, ...prev])}
        />
      </div>

      {projects.length === 0 ? (
        <EmptyState
          icon={FolderKanban}
          title="No projects yet"
          description="Create a project to connect your Linear board and GitHub repository in one place."
          action={
            <CreateProjectDialog
              onCreated={(project) =>
                setProjects((prev) => [project, ...prev])
              }
            />
          }
        />
      ) : (
        <div
          className="grid gap-4 md:grid-cols-2 lg:grid-cols-3"
          data-testid="projects-grid"
        >
          {projects.map((p) => {
            const repoName = getGitHubRepo(p);
            const linearConnected = hasLinear(p);
            return (
              <Link
                key={p.project_id}
                href={`/projects/${p.project_id}/board`}
                data-testid="project-card"
                className="group block min-h-[44px] rounded-lg border p-4 transition-colors hover:bg-accent active:bg-accent/70"
              >
                <div className="flex items-start justify-between">
                  <h3 className="font-medium">
                    {p.name || p.project_slug}
                  </h3>
                  <div className="flex gap-1">
                    {linearConnected && (
                      <Badge
                        variant="secondary"
                        className="text-[10px] px-1.5"
                      >
                        Linear
                      </Badge>
                    )}
                    {repoName && (
                      <Badge
                        variant="secondary"
                        className="text-[10px] px-1.5"
                      >
                        GitHub
                      </Badge>
                    )}
                  </div>
                </div>
                {p.description && (
                  <p className="mt-1 text-xs text-muted-foreground line-clamp-2">
                    {p.description}
                  </p>
                )}
                {repoName && (
                  <div className="mt-2 flex items-center gap-1 text-xs text-muted-foreground">
                    <GitBranch className="size-3" />
                    <span className="truncate">{repoName}</span>
                  </div>
                )}
                {!repoName && !p.description && (
                  <p className="mt-1 text-xs text-muted-foreground">
                    {linearConnected
                      ? `Connected to Linear (${p.linear_team_id || "team pending"})`
                      : "No integrations connected"}
                  </p>
                )}
                {p.updated_at && (
                  <p className="mt-2 text-[10px] text-muted-foreground">
                    Updated{" "}
                    {new Date(p.updated_at).toLocaleDateString()}
                  </p>
                )}
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
