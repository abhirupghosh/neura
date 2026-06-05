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

interface NotionDraft {
  workspaceId?: string;
  workspaceName?: string;
  token?: string;
}

interface ProjectSettingsData {
  project: Project | null;
  integrations: ProjectIntegration[];
  boundLinearProject: LinearProject | null;
  teams: LinearTeam[];
  selectedTeamId: string;
  connected: boolean;
}

interface AttachProjectState {
  availableProjects: LinearProject[];
  selectedLinearProjectId: string;
}

const initialProjectSettingsData: ProjectSettingsData = {
  project: null,
  integrations: [],
  boundLinearProject: null,
  teams: [],
  selectedTeamId: "",
  connected: false,
};

const initialAttachProjectState: AttachProjectState = {
  availableProjects: [],
  selectedLinearProjectId: "",
};

export function ProjectSettings({ projectId }: ProjectSettingsProps) {
  const [settingsData, setSettingsData] = useState<ProjectSettingsData>(
    initialProjectSettingsData,
  );
  const [attachProjectState, setAttachProjectState] =
    useState<AttachProjectState>(initialAttachProjectState);
  const [bindingMode, setBindingMode] = useState<BindingMode>("create");
  const [linearProjectName, setLinearProjectName] = useState("");
  const [linearProjectDescription, setLinearProjectDescription] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savingNotion, setSavingNotion] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notionDraft, setNotionDraft] = useState<NotionDraft>({});
  const {
    project,
    integrations,
    boundLinearProject,
    teams,
    selectedTeamId,
    connected,
  } = settingsData;
  const canFetchLinearProjects =
    Boolean(project) &&
    !project?.linear_project_id &&
    bindingMode === "attach" &&
    Boolean(selectedTeamId);
  const availableProjects = canFetchLinearProjects
    ? attachProjectState.availableProjects
    : [];
  const selectedLinearProjectId = canFetchLinearProjects
    ? attachProjectState.selectedLinearProjectId
    : "";

  useEffect(() => {
    Promise.all([
      getProject(projectId),
      getLinearTeams().catch(() => []),
      listIntegrations(projectId).catch(() => []),
    ])
      .then(async ([proj, t, ints]) => {
        let linearProject: LinearProject | null = null;
        if (proj.linear_project_id) {
          try {
            linearProject = await getLinearProject(proj.linear_project_id);
          } catch {
            linearProject = null;
          }
        }
        setSettingsData({
          project: proj,
          integrations: ints,
          boundLinearProject: linearProject,
          teams: t,
          selectedTeamId: proj.linear_team_id || "",
          // Per-user Linear OAuth was retired; Linear is reachable whenever
          // the org-wide token yields teams.
          connected: t.length > 0,
        });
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
      return;
    }

    let cancelled = false;
    getLinearProjects(selectedTeamId).then(
      (projects) => {
        if (!cancelled) {
          setAttachProjectState({
            availableProjects: projects,
            selectedLinearProjectId: "",
          });
        }
      },
      () => {
        if (!cancelled) setAttachProjectState(initialAttachProjectState);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [bindingMode, project, selectedTeamId]);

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
      let linearProject: LinearProject | null = null;
      if (updated.linear_project_id) {
        try {
          linearProject = await getLinearProject(updated.linear_project_id);
        } catch {
          linearProject = null;
        }
      }
      setSettingsData((current) => ({
        ...current,
        project: updated,
        boundLinearProject: linearProject,
        selectedTeamId: updated.linear_team_id || current.selectedTeamId,
      }));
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
    const nextIntegrations = await listIntegrations(projectId);
    setSettingsData((current) => ({
      ...current,
      integrations: nextIntegrations,
    }));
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
      await refreshIntegrations();
      setNotionDraft({});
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
      await refreshIntegrations();
      setNotionDraft({});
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
  const notionWorkspaceId =
    notionDraft.workspaceId ?? notionConfig?.workspace_id ?? "";
  const notionWorkspaceName =
    notionDraft.workspaceName ?? notionConfig?.workspace_name ?? "";
  const notionToken = notionDraft.token ?? "";
  const bindingModeInputId = `${projectId}-linear-binding-mode`;
  const linearTeamInputId = `${projectId}-linear-team`;
  const linearProjectNameInputId = `${projectId}-linear-project-name`;
  const linearProjectDescriptionInputId = `${projectId}-linear-project-description`;
  const existingLinearProjectInputId = `${projectId}-existing-linear-project`;

  return (
    <div className="max-w-2xl space-y-6">
      <h2 className="text-lg font-semibold">Project Settings</h2>

      <ProjectInfoCard project={project} />

      <IntegrationsCard
        projectId={projectId}
        linearIntegration={linearIntegration}
        githubIntegration={githubIntegration}
        notionIntegration={notionIntegration}
        githubConfig={githubConfig}
        notionConfig={notionConfig}
        notionWorkspaceId={notionWorkspaceId}
        notionWorkspaceName={notionWorkspaceName}
        notionToken={notionToken}
        savingNotion={savingNotion}
        onNotionDraftChange={setNotionDraft}
        onSaveNotion={handleSaveNotion}
        onDeleteNotion={handleDeleteNotion}
      />

      {/* Linear Integration */}
      <div className="rounded-lg border p-4 space-y-4">
        <h3 className="text-sm font-medium">Linear Integration</h3>

        {!connected && !isBound && (
          <div className="rounded-md border border-surface-warning-border bg-surface-warning p-3 text-sm text-surface-warning-foreground">
            Connect your Linear account in Global Settings before binding this
            project.
          </div>
        )}

        {isBound ? (
          <LinearBoundCard
            project={project}
            boundLinearProject={boundLinearProject}
          />
        ) : (
          <LinearBindingForm
            project={project}
            teams={teams}
            connected={connected}
            saving={saving}
            bindingMode={bindingMode}
            selectedTeamId={selectedTeamId}
            linearProjectName={linearProjectName}
            linearProjectDescription={linearProjectDescription}
            availableProjects={availableProjects}
            selectedLinearProjectId={selectedLinearProjectId}
            bindingModeInputId={bindingModeInputId}
            linearTeamInputId={linearTeamInputId}
            linearProjectNameInputId={linearProjectNameInputId}
            linearProjectDescriptionInputId={linearProjectDescriptionInputId}
            existingLinearProjectInputId={existingLinearProjectInputId}
            onBindingModeChange={setBindingMode}
            onTeamChange={(teamId) =>
              setSettingsData((current) => ({
                ...current,
                selectedTeamId: teamId,
              }))
            }
            onProjectNameChange={setLinearProjectName}
            onProjectDescriptionChange={setLinearProjectDescription}
            onAttachProjectChange={(projectId) =>
              setAttachProjectState((current) => ({
                ...current,
                selectedLinearProjectId: projectId,
              }))
            }
          />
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
                className={`mr-2 size-4 ${syncing ? "animate-spin" : ""}`}
              />
              {syncing ? "Syncing..." : "Sync Now"}
            </Button>
          </div>
          {error && <p className="text-sm text-surface-error-foreground">{error}</p>}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sub-components
// ---------------------------------------------------------------------------

interface ProjectInfoCardProps {
  project: Project;
}

function ProjectInfoCard({ project }: ProjectInfoCardProps) {
  return (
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
  );
}

interface IntegrationsCardProps {
  projectId: string;
  linearIntegration: ProjectIntegration | undefined;
  githubIntegration: ProjectIntegration | undefined;
  notionIntegration: ProjectIntegration | undefined;
  githubConfig: GitHubIntegrationConfig | undefined;
  notionConfig: NotionIntegrationConfig | undefined;
  notionWorkspaceId: string;
  notionWorkspaceName: string;
  notionToken: string;
  savingNotion: boolean;
  onNotionDraftChange: React.Dispatch<React.SetStateAction<NotionDraft>>;
  onSaveNotion: () => Promise<void>;
  onDeleteNotion: () => Promise<void>;
}

function IntegrationsCard({
  projectId,
  linearIntegration,
  githubIntegration,
  notionIntegration,
  githubConfig,
  notionConfig,
  notionWorkspaceId,
  notionWorkspaceName,
  notionToken,
  savingNotion,
  onNotionDraftChange,
  onSaveNotion,
  onDeleteNotion,
}: IntegrationsCardProps) {
  const workspaceIdInputId = `${projectId}-notion-workspace-id`;
  const workspaceNameInputId = `${projectId}-notion-workspace-name`;
  const notionTokenInputId = `${projectId}-notion-token`;

  return (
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

      <GitHubIntegrationCard githubConfig={githubConfig} />

      <div className="rounded-md border p-4 text-sm space-y-3">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <BookOpen className="size-4" />
            <span className="font-medium">Notion Workspace</span>
          </div>
          {notionConfig && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onDeleteNotion}
              disabled={savingNotion}
            >
              <Trash2 className="mr-2 size-4" />
              Remove
            </Button>
          )}
        </div>
        <div className="grid gap-3">
          <div>
            <label
              htmlFor={workspaceIdInputId}
              className="mb-1 block text-sm font-medium"
            >
              Workspace ID
            </label>
            <input
              id={workspaceIdInputId}
              type="text"
              value={notionWorkspaceId}
              onChange={(e) =>
                onNotionDraftChange((draft) => ({
                  ...draft,
                  workspaceId: e.target.value,
                }))
              }
              className="w-full rounded-md border px-3 py-2 text-sm"
              placeholder="workspace-id"
              disabled={Boolean(notionConfig) || savingNotion}
            />
          </div>
          <div>
            <label
              htmlFor={workspaceNameInputId}
              className="mb-1 block text-sm font-medium"
            >
              Workspace name
            </label>
            <input
              id={workspaceNameInputId}
              type="text"
              value={notionWorkspaceName}
              onChange={(e) =>
                onNotionDraftChange((draft) => ({
                  ...draft,
                  workspaceName: e.target.value,
                }))
              }
              className="w-full rounded-md border px-3 py-2 text-sm"
              placeholder="Neura"
              disabled={savingNotion}
            />
          </div>
          <div>
            <label
              htmlFor={notionTokenInputId}
              className="mb-1 block text-sm font-medium"
            >
              Notion API token
            </label>
            <input
              id={notionTokenInputId}
              type="password"
              value={notionToken}
              onChange={(e) =>
                onNotionDraftChange((draft) => ({
                  ...draft,
                  token: e.target.value,
                }))
              }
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
          onClick={onSaveNotion}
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
  );
}

interface GitHubIntegrationCardProps {
  githubConfig: GitHubIntegrationConfig | undefined;
}

function GitHubIntegrationCard({ githubConfig }: GitHubIntegrationCardProps) {
  if (!githubConfig) {
    return (
      <div className="rounded-md border border-dashed p-4 text-center text-sm text-muted-foreground">
        No GitHub repository connected. You can add one by editing the project.
      </div>
    );
  }

  return (
    <div className="rounded-md bg-muted p-4 text-sm space-y-2">
      <div className="flex items-center gap-2">
        <GitBranch className="size-4" />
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
            <ExternalLink className="size-3" />
          </a>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-muted-foreground">Default branch</span>
          <code className="text-xs">{githubConfig.default_branch}</code>
        </div>
      </div>
    </div>
  );
}

interface LinearBoundCardProps {
  project: Project;
  boundLinearProject: LinearProject | null;
}

function LinearBoundCard({ project, boundLinearProject }: LinearBoundCardProps) {
  return (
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
            <ExternalLink className="size-3.5" />
          </a>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        This binding is locked after the first successful link.
      </p>
    </div>
  );
}

interface LinearBindingFormProps {
  project: Project;
  teams: LinearTeam[];
  connected: boolean;
  saving: boolean;
  bindingMode: BindingMode;
  selectedTeamId: string;
  linearProjectName: string;
  linearProjectDescription: string;
  availableProjects: LinearProject[];
  selectedLinearProjectId: string;
  bindingModeInputId: string;
  linearTeamInputId: string;
  linearProjectNameInputId: string;
  linearProjectDescriptionInputId: string;
  existingLinearProjectInputId: string;
  onBindingModeChange: (mode: BindingMode) => void;
  onTeamChange: (teamId: string) => void;
  onProjectNameChange: (name: string) => void;
  onProjectDescriptionChange: (description: string) => void;
  onAttachProjectChange: (projectId: string) => void;
}

function LinearBindingForm({
  project,
  teams,
  connected,
  saving,
  bindingMode,
  selectedTeamId,
  linearProjectName,
  linearProjectDescription,
  availableProjects,
  selectedLinearProjectId,
  bindingModeInputId,
  linearTeamInputId,
  linearProjectNameInputId,
  linearProjectDescriptionInputId,
  existingLinearProjectInputId,
  onBindingModeChange,
  onTeamChange,
  onProjectNameChange,
  onProjectDescriptionChange,
  onAttachProjectChange,
}: LinearBindingFormProps) {
  return (
    <div className="space-y-4 rounded-md border p-4">
      <div>
        <label
          htmlFor={bindingModeInputId}
          className="mb-1 block text-sm font-medium"
        >
          Binding mode
        </label>
        <select
          id={bindingModeInputId}
          value={bindingMode}
          onChange={(e) => onBindingModeChange(e.target.value as BindingMode)}
          className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
          disabled={!connected || saving}
        >
          <option value="create">Create a new Linear project</option>
          <option value="attach">Attach an existing Linear project</option>
        </select>
      </div>

      <div>
        <label
          htmlFor={linearTeamInputId}
          className="mb-1 block text-sm font-medium"
        >
          Linear team
        </label>
        <select
          id={linearTeamInputId}
          value={selectedTeamId}
          onChange={(e) => onTeamChange(e.target.value)}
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
            <label
              htmlFor={linearProjectNameInputId}
              className="mb-1 block text-sm font-medium"
            >
              Linear project name
            </label>
            <input
              id={linearProjectNameInputId}
              type="text"
              value={linearProjectName}
              onChange={(e) => onProjectNameChange(e.target.value)}
              className="w-full rounded-md border px-3 py-2 text-sm"
              placeholder={project.project_slug}
              disabled={!connected || saving}
            />
          </div>
          <div>
            <label
              htmlFor={linearProjectDescriptionInputId}
              className="mb-1 block text-sm font-medium"
            >
              Linear project description
            </label>
            <textarea
              id={linearProjectDescriptionInputId}
              value={linearProjectDescription}
              onChange={(e) => onProjectDescriptionChange(e.target.value)}
              className="w-full rounded-md border px-3 py-2 text-sm"
              placeholder="Optional description for the Linear project"
              rows={4}
              disabled={!connected || saving}
            />
          </div>
        </>
      ) : (
        <div>
          <label
            htmlFor={existingLinearProjectInputId}
            className="mb-1 block text-sm font-medium"
          >
            Existing Linear project
          </label>
          <select
            id={existingLinearProjectInputId}
            value={selectedLinearProjectId}
            onChange={(e) => onAttachProjectChange(e.target.value)}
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
  );
}
