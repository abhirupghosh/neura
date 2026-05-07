"use client";

import { useEffect, useState } from "react";
import {
  BookOpen,
  ExternalLink,
  GitBranch,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  addIntegration,
  deleteIntegration,
  getProject,
  getLinearProject,
  getLinearProjects,
  updateProject,
  updateIntegration,
  getLinearTeams,
  syncLinearProject,
  getLinearOAuthStatus,
  listIntegrations,
} from "@/lib/api";
import type {
  LinearProject,
  LinearTeam,
  Project,
  ProjectIntegration,
  GitHubIntegrationConfig,
  NotionIntegrationConfig,
} from "@/lib/types";

interface ProjectSettingsProps {
  projectId: string;
}

type BindingMode = "create" | "attach";

export function ProjectSettings({ projectId }: ProjectSettingsProps) {
  const [project, setProject] = useState<Project | null>(null);
  const [integrations, setIntegrations] = useState<ProjectIntegration[]>([]);
  const [boundLinearProject, setBoundLinearProject] =
    useState<LinearProject | null>(null);
  const [teams, setTeams] = useState<LinearTeam[]>([]);
  const [availableProjects, setAvailableProjects] = useState<LinearProject[]>(
    [],
  );
  const [selectedTeamId, setSelectedTeamId] = useState("");
  const [selectedLinearProjectId, setSelectedLinearProjectId] = useState("");
  const [bindingMode, setBindingMode] = useState<BindingMode>("create");
  const [linearProjectName, setLinearProjectName] = useState("");
  const [linearProjectDescription, setLinearProjectDescription] = useState("");
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savingNotion, setSavingNotion] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notionWorkspaceId, setNotionWorkspaceId] = useState("");
  const [notionWorkspaceName, setNotionWorkspaceName] = useState("");
  const [notionToken, setNotionToken] = useState("");

  useEffect(() => {
    Promise.all([
      getProject(projectId),
      getLinearTeams().catch(() => []),
      getLinearOAuthStatus().catch(() => ({ connected: false })),
      listIntegrations(projectId).catch(() => []),
    ])
      .then(async ([proj, t, oauthStatus, ints]) => {
        setProject(proj);
        setTeams(t);
        setSelectedTeamId(proj.linear_team_id || "");
        setConnected(Boolean(oauthStatus.connected));
        setIntegrations(ints);
        if (proj.linear_project_id) {
          try {
            const linearProject = await getLinearProject(
              proj.linear_project_id,
            );
            setBoundLinearProject(linearProject);
          } catch {
            setBoundLinearProject(null);
          }
        }
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load project");
      })
      .finally(() => setLoading(false));
  }, [projectId]);

  useEffect(() => {
    if (
      !project ||
      project.linear_project_id ||
      bindingMode !== "attach" ||
      !selectedTeamId
    ) {
      setAvailableProjects([]);
      setSelectedLinearProjectId("");
      return;
    }

    setSelectedLinearProjectId("");
    getLinearProjects(selectedTeamId)
      .then(setAvailableProjects)
      .catch(() => setAvailableProjects([]));
  }, [bindingMode, project, selectedTeamId]);

  useEffect(() => {
    const notionIntegration = integrations.find(
      (i) => i.integration_type === "notion",
    );
    const config = notionIntegration?.config as
      | NotionIntegrationConfig
      | undefined;
    if (config) {
      setNotionWorkspaceId(config.workspace_id);
      setNotionWorkspaceName(config.workspace_name || "");
      setNotionToken("");
    }
  }, [integrations]);

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      const payload =
        bindingMode === "create"
          ? {
              linear_binding_mode: "create" as const,
              linear_team_id: selectedTeamId,
              linear_project_name: linearProjectName || project?.project_slug,
              linear_project_description: linearProjectDescription,
            }
          : {
              linear_binding_mode: "attach" as const,
              linear_team_id: selectedTeamId,
              linear_project_id: selectedLinearProjectId,
            };
      const updated = await updateProject(projectId, payload);
      setProject(updated);
      if (updated.linear_project_id) {
        try {
          setBoundLinearProject(
            await getLinearProject(updated.linear_project_id),
          );
        } catch {
          setBoundLinearProject(null);
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    setError(null);
    try {
      await syncLinearProject(projectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync failed");
    } finally {
      setSyncing(false);
    }
  };

  const refreshIntegrations = async () => {
    setIntegrations(await listIntegrations(projectId));
  };

  const handleSaveNotion = async () => {
    setSavingNotion(true);
    setError(null);
    try {
      const notionIntegration = integrations.find(
        (i) => i.integration_type === "notion",
      );
      if (notionIntegration) {
        const updates: Record<string, unknown> = {
          workspace_name: notionWorkspaceName,
        };
        if (notionToken) {
          updates.notion_token = notionToken;
        }
        await updateIntegration(projectId, notionIntegration.id, updates);
      } else {
        await addIntegration(projectId, {
          type: "notion",
          workspace_id: notionWorkspaceId,
          workspace_name: notionWorkspaceName,
          notion_token: notionToken,
        });
      }
      setNotionToken("");
      await refreshIntegrations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save Notion");
    } finally {
      setSavingNotion(false);
    }
  };

  const handleDeleteNotion = async () => {
    const notionIntegration = integrations.find(
      (i) => i.integration_type === "notion",
    );
    if (!notionIntegration) {
      return;
    }
    setSavingNotion(true);
    setError(null);
    try {
      await deleteIntegration(projectId, notionIntegration.id);
      setNotionWorkspaceId("");
      setNotionWorkspaceName("");
      setNotionToken("");
      await refreshIntegrations();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove Notion");
    } finally {
      setSavingNotion(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-48 animate-pulse rounded bg-muted" />
        <div className="h-40 animate-pulse rounded-lg border bg-muted" />
        <div className="h-40 animate-pulse rounded-lg border bg-muted" />
      </div>
    );
  }

  if (!project) {
    return <div className="text-muted-foreground">Project not found</div>;
  }

  const isBound = Boolean(project.linear_project_id);

  const linearIntegration = integrations.find(
    (i) => i.integration_type === "linear",
  );
  const githubIntegration = integrations.find(
    (i) => i.integration_type === "github",
  );
  const githubConfig = githubIntegration?.config as
    | GitHubIntegrationConfig
    | undefined;
  const notionIntegration = integrations.find(
    (i) => i.integration_type === "notion",
  );
  const notionConfig = notionIntegration?.config as
    | NotionIntegrationConfig
    | undefined;

  return (
    <div className="max-w-2xl space-y-6">
      <h2 className="text-lg font-semibold">Project Settings</h2>

      {/* Project info */}
      <div className="rounded-lg border p-4 space-y-3">
        <h3 className="text-sm font-medium">Project Info</h3>
        <div className="grid gap-2 text-sm">
          <div className="flex justify-between">
            <span className="text-muted-foreground">Name</span>
            <span className="font-medium">
              {project.name || project.project_slug}
            </span>
          </div>
          <div className="flex justify-between">
            <span className="text-muted-foreground">Slug</span>
            <code className="text-xs">{project.project_slug}</code>
          </div>
          {project.description && (
            <div className="flex justify-between">
              <span className="text-muted-foreground">Description</span>
              <span className="text-right max-w-xs">{project.description}</span>
            </div>
          )}
        </div>
      </div>

      {/* Integrations overview */}
      <div className="rounded-lg border p-4 space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-medium">Integrations</h3>
          <div className="flex gap-2">
            {linearIntegration && (
              <Badge variant="outline" className="text-xs">
                Linear
              </Badge>
            )}
            {githubIntegration && (
              <Badge variant="outline" className="text-xs">
                GitHub
              </Badge>
            )}
            {notionIntegration && (
              <Badge variant="outline" className="text-xs">
                Notion
              </Badge>
            )}
          </div>
        </div>

        {/* GitHub integration card */}
        {githubConfig ? (
          <div className="rounded-md bg-muted p-4 text-sm space-y-2">
            <div className="flex items-center gap-2">
              <GitBranch className="h-4 w-4" />
              <span className="font-medium">GitHub Repository</span>
            </div>
            <div className="grid gap-1 text-sm">
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Repository</span>
                <a
                  href={`https://github.com/${githubConfig.repo_full_name}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-primary hover:underline"
                >
                  {githubConfig.repo_full_name}
                  <ExternalLink className="h-3 w-3" />
                </a>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">Default branch</span>
                <code className="text-xs">{githubConfig.default_branch}</code>
              </div>
            </div>
          </div>
        ) : (
          <div className="rounded-md border border-dashed p-4 text-center text-sm text-muted-foreground">
            No GitHub repository connected. You can add one by editing the
            project.
          </div>
        )}

        <div className="rounded-md border p-4 text-sm space-y-3">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <BookOpen className="h-4 w-4" />
              <span className="font-medium">Notion Workspace</span>
            </div>
            {notionConfig && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={handleDeleteNotion}
                disabled={savingNotion}
              >
                <Trash2 className="mr-2 h-4 w-4" />
                Remove
              </Button>
            )}
          </div>
          <div className="grid gap-3">
            <div>
              <label className="mb-1 block text-sm font-medium">
                Workspace ID
              </label>
              <input
                type="text"
                value={notionWorkspaceId}
                onChange={(e) => setNotionWorkspaceId(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                placeholder="workspace-id"
                disabled={Boolean(notionConfig) || savingNotion}
              />
            </div>
            <div>
              <label className="mb-1 block text-sm font-medium">
                Workspace name
              </label>
              <input
                type="text"
                value={notionWorkspaceName}
                onChange={(e) => setNotionWorkspaceName(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                placeholder="Neura"
                disabled={savingNotion}
              />
            </div>
            <div>
              <label className="mb-1 block text-sm font-medium">
                Notion API token
              </label>
              <input
                type="password"
                value={notionToken}
                onChange={(e) => setNotionToken(e.target.value)}
                className="w-full rounded-md border px-3 py-2 text-sm"
                placeholder={
                  notionConfig
                    ? "Leave blank to keep current token"
                    : "secret_..."
                }
                disabled={savingNotion}
              />
            </div>
          </div>
          <Button
            type="button"
            size="sm"
            onClick={handleSaveNotion}
            disabled={
              savingNotion ||
              !notionWorkspaceId ||
              (!notionConfig && !notionToken)
            }
          >
            {savingNotion
              ? "Saving..."
              : notionConfig
                ? "Update Notion"
                : "Connect Notion"}
          </Button>
        </div>
      </div>

      {/* Linear Integration */}
      <div className="rounded-lg border p-4 space-y-4">
        <h3 className="text-sm font-medium">Linear Integration</h3>

        {!connected && !isBound && (
          <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
            Connect your Linear account in Global Settings before binding this
            project.
          </div>
        )}

        {isBound ? (
          <div className="space-y-3 rounded-md bg-muted p-4 text-sm">
            <div>
              <p className="font-medium">
                {boundLinearProject?.name || project.project_slug}
              </p>
              <p className="text-muted-foreground">
                Team <code className="text-xs">{project.linear_team_id}</code>
              </p>
            </div>
            {boundLinearProject?.description && (
              <p className="text-muted-foreground">
                {boundLinearProject.description}
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-background px-2 py-1 text-xs">
                Linear project ID: {project.linear_project_id}
              </span>
              {boundLinearProject?.url && (
                <a
                  href={boundLinearProject.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-primary hover:underline"
                >
                  Open in Linear
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>
            <p className="text-xs text-muted-foreground">
              This binding is locked after the first successful link.
            </p>
          </div>
        ) : (
          <div className="space-y-4 rounded-md border p-4">
            <div>
              <label className="mb-1 block text-sm font-medium">
                Binding mode
              </label>
              <select
                value={bindingMode}
                onChange={(e) => setBindingMode(e.target.value as BindingMode)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                disabled={!connected || saving}
              >
                <option value="create">Create a new Linear project</option>
                <option value="attach">
                  Attach an existing Linear project
                </option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-sm font-medium">
                Linear team
              </label>
              <select
                value={selectedTeamId}
                onChange={(e) => setSelectedTeamId(e.target.value)}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                disabled={!connected || saving}
              >
                <option value="">Select a team</option>
                {teams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {team.name} ({team.key})
                  </option>
                ))}
              </select>
            </div>

            {bindingMode === "create" ? (
              <>
                <div>
                  <label className="mb-1 block text-sm font-medium">
                    Linear project name
                  </label>
                  <input
                    type="text"
                    value={linearProjectName}
                    onChange={(e) => setLinearProjectName(e.target.value)}
                    className="w-full rounded-md border px-3 py-2 text-sm"
                    placeholder={project.project_slug}
                    disabled={!connected || saving}
                  />
                </div>
                <div>
                  <label className="mb-1 block text-sm font-medium">
                    Linear project description
                  </label>
                  <textarea
                    value={linearProjectDescription}
                    onChange={(e) =>
                      setLinearProjectDescription(e.target.value)
                    }
                    className="w-full rounded-md border px-3 py-2 text-sm"
                    placeholder="Optional description for the Linear project"
                    rows={4}
                    disabled={!connected || saving}
                  />
                </div>
              </>
            ) : (
              <div>
                <label className="mb-1 block text-sm font-medium">
                  Existing Linear project
                </label>
                <select
                  value={selectedLinearProjectId}
                  onChange={(e) => setSelectedLinearProjectId(e.target.value)}
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                  disabled={!connected || saving || !selectedTeamId}
                >
                  <option value="">Select a project</option>
                  {availableProjects.map((linearProject) => (
                    <option key={linearProject.id} value={linearProject.id}>
                      {linearProject.name}
                    </option>
                  ))}
                </select>
                {selectedTeamId && availableProjects.length === 0 && (
                  <p className="mt-2 text-sm text-muted-foreground">
                    No existing Linear projects found for this team.
                  </p>
                )}
              </div>
            )}
          </div>
        )}

        <div className="space-y-2">
          <div className="flex gap-2">
            {!isBound && (
              <Button
                onClick={handleSave}
                disabled={
                  saving ||
                  !connected ||
                  !selectedTeamId ||
                  (bindingMode === "attach" && !selectedLinearProjectId)
                }
                size="sm"
              >
                {saving
                  ? "Saving..."
                  : bindingMode === "create"
                    ? "Create & Bind"
                    : "Bind"}
              </Button>
            )}
            <Button
              variant="outline"
              size="sm"
              onClick={handleSync}
              disabled={syncing || !project.linear_team_id}
            >
              <RefreshCw
                className={`mr-2 h-4 w-4 ${syncing ? "animate-spin" : ""}`}
              />
              {syncing ? "Syncing..." : "Sync Now"}
            </Button>
          </div>
          {error && <p className="text-sm text-red-600">{error}</p>}
        </div>
      </div>
    </div>
  );
}
