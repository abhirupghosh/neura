"use client";

import { useState } from "react";
import useSWR from "swr";
import { RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { GitHubReposSection } from "@/components/projects/github-repos-section";
import { LinearProjectsSection } from "@/components/projects/linear-projects-section";
import { SlackChannelsSection } from "@/components/projects/slack-channels-section";
import { NotionIntegrationSection } from "@/components/notion/notion-integration-section";
import { getProject, syncLinearProject } from "@/lib/api";
import type { Project, ProjectIntegration } from "@/lib/types";

interface ProjectSettingsProps {
  projectId: string;
}

/** Pull the bindings for one type out of the grouped map (always an array). */
function bindingsOf(
  project: Project | undefined,
  type: ProjectIntegration["integration_type"],
): ProjectIntegration[] {
  if (!project) return [];
  const grouped = project.integrations_by_type?.[type as never] as
    | ProjectIntegration[]
    | undefined;
  if (grouped) return grouped;
  // Fall back to the canonical flat list if the grouping is absent.
  return project.integrations.filter((i) => i.integration_type === type);
}

export function ProjectSettings({ projectId }: ProjectSettingsProps) {
  const {
    data: project,
    error,
    isLoading,
    mutate,
  } = useSWR<Project>(["project", projectId], () => getProject(projectId));

  const [syncing, setSyncing] = useState(false);
  const [syncError, setSyncError] = useState<string | null>(null);

  const refresh = async () => {
    await mutate();
  };

  const handleSync = async () => {
    setSyncing(true);
    setSyncError(null);
    try {
      await syncLinearProject(projectId);
      await refresh();
    } catch (err) {
      setSyncError(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setSyncing(false);
    }
  };

  if (isLoading) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        <div className="h-8 w-48 animate-pulse rounded bg-muted" />
        <div className="h-32 animate-pulse rounded-xl border bg-muted/40" />
        <div className="h-40 animate-pulse rounded-xl border bg-muted/40" />
        <div className="h-40 animate-pulse rounded-xl border bg-muted/40" />
      </div>
    );
  }

  if (error || !project) {
    return (
      <div className="mx-auto max-w-2xl">
        <p className="text-sm text-surface-error-foreground">
          {error instanceof Error ? error.message : "Project not found"}
        </p>
      </div>
    );
  }

  const linearBindings = bindingsOf(project, "linear");

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div className="flex items-center justify-between gap-3">
        <div className="space-y-0.5">
          <h2 className="font-serif text-xl font-medium">Project settings</h2>
          <p className="text-sm text-muted-foreground">
            Manage the integrations bound to this project.
          </p>
        </div>
        {linearBindings.length > 0 && (
          <Button
            variant="outline"
            size="sm"
            onClick={handleSync}
            disabled={syncing}
          >
            <RefreshCw
              className={`mr-2 size-4 ${syncing ? "animate-spin" : ""}`}
            />
            {syncing ? "Syncing…" : "Sync Linear"}
          </Button>
        )}
      </div>

      {syncError && (
        <p className="text-sm text-surface-error-foreground">{syncError}</p>
      )}

      <ProjectInfoCard project={project} />

      <div className="space-y-4">
        <GitHubReposSection
          projectId={projectId}
          bindings={bindingsOf(project, "github")}
          onChanged={refresh}
        />
        <LinearProjectsSection
          projectId={projectId}
          bindings={linearBindings}
          onChanged={refresh}
        />
        <SlackChannelsSection
          projectId={projectId}
          bindings={bindingsOf(project, "slack")}
          onChanged={refresh}
        />
        <NotionIntegrationSection projectId={projectId} />
      </div>
    </div>
  );
}

interface ProjectInfoCardProps {
  project: Project;
}

function ProjectInfoCard({ project }: ProjectInfoCardProps) {
  return (
    <Card className="gap-0 py-0">
      <CardHeader className="px-4 py-4">
        <CardTitle className="text-sm font-medium">Project info</CardTitle>
      </CardHeader>
      <CardContent className="px-4 pb-4">
        <dl className="grid gap-2 text-sm">
          <div className="flex items-center justify-between gap-4">
            <dt className="text-muted-foreground">Name</dt>
            <dd className="font-medium">
              {project.name || project.project_slug}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-4">
            <dt className="text-muted-foreground">Slug</dt>
            <dd>
              <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xs">
                {project.project_slug}
              </code>
            </dd>
          </div>
          {project.description && (
            <div className="flex items-start justify-between gap-4">
              <dt className="text-muted-foreground">Description</dt>
              <dd className="max-w-xs text-right text-foreground">
                {project.description}
              </dd>
            </div>
          )}
        </dl>
      </CardContent>
    </Card>
  );
}
