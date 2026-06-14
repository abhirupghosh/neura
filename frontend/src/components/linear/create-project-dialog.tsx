"use client";

import { useCallback, useEffect, useId, useMemo, useReducer, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  createProject,
  getLinearProjects,
  getLinearTeams,
  listGitHubAppInstallations,
  listGitHubRepos,
} from "@/lib/api";
import type {
  GitHubRepo,
  LinearProject,
  LinearTeam,
  Project,
} from "@/lib/types";
import { cn } from "@/lib/utils";
import { ScrollArea } from "@/components/ui/scroll-area";

// ---------------------------------------------------------------------------
// Sub-component prop types
// ---------------------------------------------------------------------------

interface PatchForm {
  (patch: Partial<FormState>): void;
}

interface StepIndicatorProps {
  steps: typeof STEPS;
  currentStep: number;
  onGoToStep: (index: number) => void;
}

interface ProjectInfoStepProps {
  projectSlugId: string;
  projectNameId: string;
  projectDescriptionId: string;
  projectSlug: string;
  projectName: string;
  projectDescription: string;
  loading: boolean;
  patchForm: PatchForm;
}

interface LinearBindingStepProps {
  bindingModeId: string;
  selectedTeamIdId: string;
  linearProjectNameId: string;
  linearProjectDescriptionId: string;
  selectedLinearProjectIdId: string;
  bindingMode: BindingMode;
  linearConnected: boolean;
  linearMetadataLoading: boolean;
  teams: LinearTeam[];
  linearProjects: LinearProject[];
  selectedTeamId: string;
  selectedLinearProjectId: string;
  linearProjectName: string;
  linearProjectDescription: string;
  projectName: string;
  projectSlug: string;
  loading: boolean;
  patchForm: PatchForm;
}

interface GitHubRepoStepProps {
  repoSearchId: string;
  githubConnected: boolean;
  githubLoading: boolean;
  filteredRepos: GitHubRepo[];
  selectedRepo: GitHubRepo | null;
  repoSearch: string;
  loading: boolean;
  patchForm: PatchForm;
}

type BindingMode = "none" | "create" | "attach";

interface CreateProjectDialogProps {
  onCreated?: (project: Project) => void;
}

const STEPS = [
  { label: "Project", description: "Name and description" },
  { label: "Linear", description: "Issue tracking" },
  { label: "GitHub", description: "Repository" },
];

interface FormState {
  step: number;
  projectSlug: string;
  projectName: string;
  projectDescription: string;
  bindingMode: BindingMode;
  linearProjectName: string;
  linearProjectDescription: string;
  selectedTeamId: string;
  selectedLinearProjectId: string;
  teams: LinearTeam[];
  linearProjects: LinearProject[];
  linearConnected: boolean;
  linearMetadataLoading: boolean;
  githubConnected: boolean;
  githubRepos: GitHubRepo[];
  selectedRepo: GitHubRepo | null;
  repoSearch: string;
  githubLoading: boolean;
  loading: boolean;
  error: string;
}

const INITIAL_FORM_STATE: FormState = {
  step: 0,
  projectSlug: "",
  projectName: "",
  projectDescription: "",
  bindingMode: "none",
  linearProjectName: "",
  linearProjectDescription: "",
  selectedTeamId: "",
  selectedLinearProjectId: "",
  teams: [],
  linearProjects: [],
  linearConnected: false,
  linearMetadataLoading: false,
  githubConnected: false,
  githubRepos: [],
  selectedRepo: null,
  repoSearch: "",
  githubLoading: false,
  loading: false,
  error: "",
};

type FormAction =
  | { type: "patch"; patch: Partial<FormState> }
  | { type: "reset" };

function formReducer(state: FormState, action: FormAction): FormState {
  switch (action.type) {
    case "patch":
      return { ...state, ...action.patch };
    case "reset":
      return INITIAL_FORM_STATE;
  }
}

export function CreateProjectDialog({ onCreated }: CreateProjectDialogProps) {
  const idPrefix = useId();
  const [open, setOpen] = useState(false);
  const [form, dispatchForm] = useReducer(formReducer, INITIAL_FORM_STATE);
  const {
    step,
    projectSlug,
    projectName,
    projectDescription,
    bindingMode,
    linearProjectName,
    linearProjectDescription,
    selectedTeamId,
    selectedLinearProjectId,
    teams,
    linearProjects,
    linearConnected,
    linearMetadataLoading,
    githubConnected,
    githubRepos,
    selectedRepo,
    repoSearch,
    githubLoading,
    loading,
    error,
  } = form;
  const patchForm = useCallback(
    (patch: Partial<FormState>) => dispatchForm({ type: "patch", patch }),
    [],
  );

  // Load Linear metadata when dialog opens
  useEffect(() => {
    if (!open) return;

    let cancelled = false;
    patchForm({ linearMetadataLoading: true });
    // Per-user Linear OAuth was retired; Linear is reachable whenever the
    // org-wide token yields teams. Treat a non-empty team list as connected.
    getLinearTeams()
      .then((fetchedTeams) => {
        if (cancelled) return;
        patchForm({
          linearConnected: fetchedTeams.length > 0,
          teams: fetchedTeams,
          linearMetadataLoading: false,
        });
      })
      .catch(() => {
        if (cancelled) return;
        patchForm({
          linearConnected: false,
          teams: [],
          linearMetadataLoading: false,
        });
      });
    return () => {
      cancelled = true;
    };
  }, [open, patchForm]);

  // Load Linear projects when team changes
  useEffect(() => {
    if (!open || bindingMode !== "attach" || !selectedTeamId) {
      patchForm({ linearProjects: [], selectedLinearProjectId: "" });
      return;
    }

    let cancelled = false;
    patchForm({ selectedLinearProjectId: "" });
    getLinearProjects(selectedTeamId)
      .then((projects) => {
        if (!cancelled) patchForm({ linearProjects: projects });
      })
      .catch(() => {
        if (!cancelled) patchForm({ linearProjects: [] });
      });
    return () => {
      cancelled = true;
    };
  }, [bindingMode, open, patchForm, selectedTeamId]);

  // Load GitHub data when entering step 3
  useEffect(() => {
    if (!open || step !== 2) return;

    let cancelled = false;
    patchForm({ githubLoading: true });
    Promise.all([
      listGitHubAppInstallations().catch(() => []),
      listGitHubRepos().catch(() => []),
    ])
      .then(([installations, repos]) => {
        if (cancelled) return;
        patchForm({
          githubConnected: installations.length > 0,
          githubRepos: repos,
          githubLoading: false,
        });
      });
    return () => {
      cancelled = true;
    };
  }, [open, patchForm, step]);

  const defaultLinearProjectName = useMemo(
    () => linearProjectName || projectName.trim() || projectSlug.trim(),
    [linearProjectName, projectName, projectSlug],
  );

  const filteredRepos = useMemo(() => {
    if (!repoSearch.trim()) return githubRepos;
    const q = repoSearch.toLowerCase();
    return githubRepos.filter(
      (r) =>
        r.full_name.toLowerCase().includes(q) ||
        r.name.toLowerCase().includes(q),
    );
  }, [githubRepos, repoSearch]);

  // Validation per step
  const isStep1Valid = projectSlug.trim().length > 0;
  const isStep2Valid =
    bindingMode === "none" ||
    (linearConnected &&
      Boolean(selectedTeamId) &&
      (bindingMode === "create" || Boolean(selectedLinearProjectId)));

  const canProceed =
    step === 0 ? isStep1Valid : step === 1 ? isStep2Valid : true;
  const canSubmit = isStep1Valid && isStep2Valid;
  const projectSlugId = `${idPrefix}-project-slug`;
  const projectNameId = `${idPrefix}-project-name`;
  const projectDescriptionId = `${idPrefix}-project-description`;
  const bindingModeId = `${idPrefix}-binding-mode`;
  const selectedTeamIdId = `${idPrefix}-selected-team-id`;
  const linearProjectNameId = `${idPrefix}-linear-project-name`;
  const linearProjectDescriptionId = `${idPrefix}-linear-project-description`;
  const selectedLinearProjectIdId = `${idPrefix}-selected-linear-project-id`;
  const repoSearchId = `${idPrefix}-repo-search`;

  const resetForm = () => {
    dispatchForm({ type: "reset" });
  };

  const handleSubmit = async () => {
    if (!canSubmit) return;
    patchForm({ loading: true, error: "" });
    try {
      const payload: Parameters<typeof createProject>[0] = {
        project_slug: projectSlug.trim(),
        name: projectName.trim() || undefined,
        description: projectDescription.trim() || undefined,
        linear_binding_mode: bindingMode,
      };

      if (bindingMode !== "none") {
        payload.linear_team_id = selectedTeamId;
        payload.linear_project_id =
          bindingMode === "attach" ? selectedLinearProjectId : undefined;
        payload.linear_project_name =
          bindingMode === "create" ? defaultLinearProjectName : undefined;
        payload.linear_project_description =
          bindingMode === "create"
            ? linearProjectDescription.trim()
            : undefined;
      }

      if (selectedRepo) {
        payload.github_repo_full_name = selectedRepo.full_name;
        payload.github_repo_id = selectedRepo.id;
        payload.github_default_branch = selectedRepo.default_branch;
      }

      const project = await createProject(payload);
      onCreated?.(project);
      setOpen(false);
      resetForm();
    } catch (err) {
      patchForm({
        error: err instanceof Error ? err.message : "Failed to create project",
      });
    } finally {
      patchForm({ loading: false });
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(nextOpen) => {
        setOpen(nextOpen);
        if (!nextOpen) resetForm();
      }}
    >
      <DialogTrigger asChild>
        <Button size="sm">
          <Plus className="mr-2 size-4" />
          New Project
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-md:!fixed max-md:!inset-0 max-md:!top-0 max-md:!left-0 max-md:!translate-x-0 max-md:!translate-y-0 max-md:!h-[100dvh] max-md:!max-h-[100dvh] max-md:!w-screen max-md:!max-w-none max-md:!rounded-none max-md:!border-0 max-md:overflow-y-auto sm:max-w-2xl"
        data-testid="create-project-dialog"
      >
        <DialogHeader>
          <DialogTitle>Create project</DialogTitle>
          <DialogDescription>
            Set up a new Neura project. Integrations can be added now or later.
          </DialogDescription>
        </DialogHeader>

        <StepIndicator
          steps={STEPS}
          currentStep={step}
          onGoToStep={(i) => patchForm({ step: i })}
        />

        <div className="min-h-[280px]">
          {step === 0 && (
            <ProjectInfoStep
              projectSlugId={projectSlugId}
              projectNameId={projectNameId}
              projectDescriptionId={projectDescriptionId}
              projectSlug={projectSlug}
              projectName={projectName}
              projectDescription={projectDescription}
              loading={loading}
              patchForm={patchForm}
            />
          )}

          {step === 1 && (
            <LinearBindingStep
              bindingModeId={bindingModeId}
              selectedTeamIdId={selectedTeamIdId}
              linearProjectNameId={linearProjectNameId}
              linearProjectDescriptionId={linearProjectDescriptionId}
              selectedLinearProjectIdId={selectedLinearProjectIdId}
              bindingMode={bindingMode}
              linearConnected={linearConnected}
              linearMetadataLoading={linearMetadataLoading}
              teams={teams}
              linearProjects={linearProjects}
              selectedTeamId={selectedTeamId}
              selectedLinearProjectId={selectedLinearProjectId}
              linearProjectName={linearProjectName}
              linearProjectDescription={linearProjectDescription}
              projectName={projectName}
              projectSlug={projectSlug}
              loading={loading}
              patchForm={patchForm}
            />
          )}

          {step === 2 && (
            <GitHubRepoStep
              repoSearchId={repoSearchId}
              githubConnected={githubConnected}
              githubLoading={githubLoading}
              filteredRepos={filteredRepos}
              selectedRepo={selectedRepo}
              repoSearch={repoSearch}
              loading={loading}
              patchForm={patchForm}
            />
          )}

          {error && <p className="mt-4 text-sm text-destructive">{error}</p>}
        </div>

        <DialogFooter className="flex-row justify-between sm:justify-between">
          <div>
            {step > 0 && (
              <Button
                variant="outline"
                onClick={() => patchForm({ step: step - 1 })}
                disabled={loading}
              >
                <ChevronLeft className="mr-1 size-4" />
                Back
              </Button>
            )}
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              onClick={() => setOpen(false)}
              disabled={loading}
            >
              Cancel
            </Button>
            {step < STEPS.length - 1 ? (
              <Button
                onClick={() => patchForm({ step: step + 1 })}
                disabled={!canProceed}
              >
                Next
                <ChevronRight className="ml-1 size-4" />
              </Button>
            ) : (
              <Button onClick={handleSubmit} disabled={!canSubmit || loading}>
                {loading && <Loader2 className="mr-2 size-4 animate-spin" />}
                {loading ? "Creating..." : "Create project"}
              </Button>
            )}
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ---------------------------------------------------------------------------
// StepIndicator
// ---------------------------------------------------------------------------

function StepIndicator({ steps, currentStep, onGoToStep }: StepIndicatorProps) {
  return (
    <div className="flex items-center justify-center gap-2 py-2">
      {steps.map((s, i) => (
        <div key={s.label} className="flex items-center gap-2">
          <button
            type="button"
            aria-label={`Go to ${s.label} step`}
            className={cn(
              "flex size-8 items-center justify-center rounded-full text-xs font-medium transition-colors",
              i < currentStep
                ? "bg-primary text-primary-foreground"
                : i === currentStep
                  ? "border-2 border-primary text-primary"
                  : "border-2 border-muted text-muted-foreground",
            )}
            onClick={() => {
              if (i < currentStep) onGoToStep(i);
            }}
            disabled={i > currentStep}
          >
            {i < currentStep ? <Check className="size-4" /> : i + 1}
          </button>
          <span
            className={cn(
              "hidden text-xs sm:inline",
              i === currentStep
                ? "font-medium text-foreground"
                : "text-muted-foreground",
            )}
          >
            {s.label}
          </span>
          {i < steps.length - 1 && (
            <div
              className={cn(
                "mx-1 h-px w-8",
                i < currentStep ? "bg-primary" : "bg-muted",
              )}
            />
          )}
        </div>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// ProjectInfoStep — step 0
// ---------------------------------------------------------------------------

function ProjectInfoStep({
  projectSlugId,
  projectNameId,
  projectDescriptionId,
  projectSlug,
  projectName,
  projectDescription,
  loading,
  patchForm,
}: ProjectInfoStepProps) {
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <label htmlFor={projectSlugId} className="text-sm font-medium">
          Project slug <span className="text-destructive">*</span>
        </label>
        <Input
          id={projectSlugId}
          value={projectSlug}
          onChange={(e) => patchForm({ projectSlug: e.target.value })}
          placeholder="roadmap-automation"
          disabled={loading}
        />
        <p className="text-xs text-muted-foreground">
          A unique identifier for this project. Use lowercase letters,
          numbers, and hyphens.
        </p>
      </div>

      <div className="space-y-2">
        <label htmlFor={projectNameId} className="text-sm font-medium">
          Project name
        </label>
        <Input
          id={projectNameId}
          value={projectName}
          onChange={(e) => patchForm({ projectName: e.target.value })}
          placeholder="Roadmap Automation"
          disabled={loading}
        />
      </div>

      <div className="space-y-2">
        <label htmlFor={projectDescriptionId} className="text-sm font-medium">
          Description
        </label>
        <Textarea
          id={projectDescriptionId}
          value={projectDescription}
          onChange={(e) => patchForm({ projectDescription: e.target.value })}
          placeholder="What is this project about?"
          rows={3}
          disabled={loading}
        />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// LinearBindingStep — step 1
// ---------------------------------------------------------------------------

function LinearBindingStep({
  bindingModeId,
  selectedTeamIdId,
  linearProjectNameId,
  linearProjectDescriptionId,
  selectedLinearProjectIdId,
  bindingMode,
  linearConnected,
  linearMetadataLoading,
  teams,
  linearProjects,
  selectedTeamId,
  selectedLinearProjectId,
  linearProjectName,
  linearProjectDescription,
  projectName,
  projectSlug,
  loading,
  patchForm,
}: LinearBindingStepProps) {
  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <label htmlFor={bindingModeId} className="text-sm font-medium">
          Linear integration
        </label>
        <select
          id={bindingModeId}
          className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
          value={bindingMode}
          onChange={(e) =>
            patchForm({ bindingMode: e.target.value as BindingMode })
          }
          disabled={loading}
        >
          <option value="none">No Linear integration</option>
          <option value="create" disabled={!linearConnected}>
            Create a new Linear project
          </option>
          <option value="attach" disabled={!linearConnected}>
            Attach an existing Linear project
          </option>
        </select>
      </div>

      {bindingMode === "none" ? (
        <div className="rounded-md border bg-muted/40 p-4 text-sm text-muted-foreground">
          This project will be created without Linear. You can add a
          Linear integration from project settings later.
        </div>
      ) : linearMetadataLoading ? (
        <div className="flex items-center gap-2 rounded-md border p-3 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" />
          Loading Linear workspace details
        </div>
      ) : !linearConnected ? (
        <div className="rounded-md border border-surface-warning-border bg-surface-warning p-4 text-sm text-surface-warning-foreground">
          <p className="font-medium">Linear not connected</p>
          <p className="mt-1">
            Connect your Linear account in Global Settings before
            creating a project with Linear integration. You can also
            choose no Linear integration and continue.
          </p>
        </div>
      ) : (
        <>
          <div className="space-y-2">
            <label htmlFor={selectedTeamIdId} className="text-sm font-medium">
              Linear team <span className="text-destructive">*</span>
            </label>
            <select
              id={selectedTeamIdId}
              className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
              value={selectedTeamId}
              onChange={(e) => patchForm({ selectedTeamId: e.target.value })}
              disabled={loading}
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
              <div className="space-y-2">
                <label
                  htmlFor={linearProjectNameId}
                  className="text-sm font-medium"
                >
                  Linear project name
                </label>
                <Input
                  id={linearProjectNameId}
                  value={linearProjectName}
                  onChange={(e) =>
                    patchForm({ linearProjectName: e.target.value })
                  }
                  placeholder={
                    projectName.trim() || projectSlug.trim() || "Project name"
                  }
                  disabled={loading}
                />
              </div>
              <div className="space-y-2">
                <label
                  htmlFor={linearProjectDescriptionId}
                  className="text-sm font-medium"
                >
                  Linear project description
                </label>
                <Textarea
                  id={linearProjectDescriptionId}
                  value={linearProjectDescription}
                  onChange={(e) =>
                    patchForm({ linearProjectDescription: e.target.value })
                  }
                  placeholder="Optional project summary for Linear"
                  rows={3}
                  disabled={loading}
                />
              </div>
            </>
          ) : (
            <div className="space-y-2">
              <label
                htmlFor={selectedLinearProjectIdId}
                className="text-sm font-medium"
              >
                Existing Linear project{" "}
                <span className="text-destructive">*</span>
              </label>
              <select
                id={selectedLinearProjectIdId}
                className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                value={selectedLinearProjectId}
                onChange={(e) =>
                  patchForm({ selectedLinearProjectId: e.target.value })
                }
                disabled={loading || !selectedTeamId}
              >
                <option value="">Select a project</option>
                {linearProjects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
              {selectedTeamId && linearProjects.length === 0 && (
                <p className="text-sm text-muted-foreground">
                  No existing Linear projects found for this team.
                </p>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// GitHubRepoStep — step 2
// ---------------------------------------------------------------------------

function GitHubRepoStep({
  repoSearchId,
  githubConnected,
  githubLoading,
  filteredRepos,
  selectedRepo,
  repoSearch,
  loading,
  patchForm,
}: GitHubRepoStepProps) {
  return (
    <div className="space-y-4">
      {githubLoading ? (
        <div className="flex items-center gap-2 rounded-md border p-3 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" />
          Loading repos
        </div>
      ) : !githubConnected ? (
        <div className="rounded-md border border-surface-warning-border bg-surface-warning p-4 text-sm text-surface-warning-foreground">
          <p className="font-medium">GitHub not connected</p>
          <p className="mt-1">
            Connect your GitHub account in Global Settings to attach a
            repository. You can create this project without GitHub now.
          </p>
        </div>
      ) : (
        <>
          <div className="space-y-2">
            <label htmlFor={repoSearchId} className="text-sm font-medium">
              GitHub repository
            </label>
            <Input
              id={repoSearchId}
              placeholder="Search repositories"
              value={repoSearch}
              onChange={(e) => patchForm({ repoSearch: e.target.value })}
              disabled={loading}
            />
          </div>

          {/* Radix wraps the viewport content in a display:table element, which
              defeats `truncate`/`min-w-0` on the rows — long repo descriptions
              then push the dialog past max-w-2xl. Force that wrapper to block so
              truncation works and the width stays bounded. */}
          <ScrollArea className="h-48 overflow-hidden rounded-md border [&_[data-slot=scroll-area-viewport]>div]:!block">
            {filteredRepos.length === 0 ? (
              <div className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground">
                {repoSearch
                  ? "No repos match your search."
                  : "No repos found. Make sure your GitHub account has accessible repositories."}
              </div>
            ) : (
              <div className="p-1">
                {filteredRepos.map((repo) => {
                  const isSelected = selectedRepo?.id === repo.id;
                  return (
                    <button
                      type="button"
                      key={repo.id}
                      className={cn(
                        "flex w-full items-center gap-3 rounded-sm px-3 py-2 text-left text-sm transition-colors",
                        isSelected
                          ? "bg-accent text-accent-foreground"
                          : "hover:bg-accent/50",
                      )}
                      onClick={() =>
                        patchForm({ selectedRepo: isSelected ? null : repo })
                      }
                    >
                      <Check
                        className={cn(
                          "size-4 shrink-0",
                          isSelected ? "opacity-100" : "opacity-0",
                        )}
                      />
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium">{repo.full_name}</p>
                        {repo.description && (
                          <p className="truncate text-xs text-muted-foreground">
                            {repo.description}
                          </p>
                        )}
                        <p className="text-xs text-muted-foreground">
                          {repo.default_branch}
                          {repo.private && " · Private"}
                        </p>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </ScrollArea>

          {selectedRepo && (
            <div className="rounded-md bg-muted p-3 text-sm">
              Selected:{" "}
              <span className="font-medium">{selectedRepo.full_name}</span>{" "}
              (branch: {selectedRepo.default_branch})
            </div>
          )}

          {!selectedRepo && (
            <div className="rounded-md bg-muted p-3 text-sm text-muted-foreground">
              No repository selected. The project will be created without
              GitHub.
            </div>
          )}
        </>
      )}
    </div>
  );
}
