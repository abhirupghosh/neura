"use client";

import { useEffect, useMemo, useState } from "react";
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

type BindingMode = "none" | "create" | "attach";

interface CreateProjectDialogProps {
  onCreated?: (project: Project) => void;
}

const STEPS = [
  { label: "Project", description: "Name and description" },
  { label: "Linear", description: "Issue tracking" },
  { label: "GitHub", description: "Repository" },
];

export function CreateProjectDialog({ onCreated }: CreateProjectDialogProps) {
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState(0);

  // Step 1: Project info
  const [projectSlug, setProjectSlug] = useState("");
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");

  // Step 2: Linear
  const [bindingMode, setBindingMode] = useState<BindingMode>("none");
  const [linearProjectName, setLinearProjectName] = useState("");
  const [linearProjectDescription, setLinearProjectDescription] = useState("");
  const [selectedTeamId, setSelectedTeamId] = useState("");
  const [selectedLinearProjectId, setSelectedLinearProjectId] = useState("");
  const [teams, setTeams] = useState<LinearTeam[]>([]);
  const [linearProjects, setLinearProjects] = useState<LinearProject[]>([]);
  const [linearConnected, setLinearConnected] = useState(false);
  const [linearMetadataLoading, setLinearMetadataLoading] = useState(false);

  // Step 3: GitHub
  const [githubConnected, setGithubConnected] = useState(false);
  const [githubRepos, setGithubRepos] = useState<GitHubRepo[]>([]);
  const [selectedRepo, setSelectedRepo] = useState<GitHubRepo | null>(null);
  const [repoSearch, setRepoSearch] = useState("");
  const [githubLoading, setGithubLoading] = useState(false);

  // Shared
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Load Linear metadata when dialog opens
  useEffect(() => {
    if (!open) return;

    setLinearMetadataLoading(true);
    // Per-user Linear OAuth was retired; Linear is reachable whenever the
    // org-wide token yields teams. Treat a non-empty team list as connected.
    getLinearTeams()
      .then((fetchedTeams) => {
        setLinearConnected(fetchedTeams.length > 0);
        setTeams(fetchedTeams);
      })
      .catch(() => {
        setLinearConnected(false);
        setTeams([]);
      })
      .finally(() => setLinearMetadataLoading(false));
  }, [open]);

  // Load Linear projects when team changes
  useEffect(() => {
    if (!open || bindingMode !== "attach" || !selectedTeamId) {
      setLinearProjects([]);
      setSelectedLinearProjectId("");
      return;
    }

    setSelectedLinearProjectId("");
    getLinearProjects(selectedTeamId)
      .then(setLinearProjects)
      .catch(() => setLinearProjects([]));
  }, [bindingMode, open, selectedTeamId]);

  // Load GitHub data when entering step 3
  useEffect(() => {
    if (!open || step !== 2) return;

    setGithubLoading(true);
    Promise.all([
      listGitHubAppInstallations().catch(() => []),
      listGitHubRepos().catch(() => []),
    ])
      .then(([installations, repos]) => {
        setGithubConnected(installations.length > 0);
        setGithubRepos(repos);
      })
      .finally(() => setGithubLoading(false));
  }, [open, step]);

  const defaultLinearProjectName = useMemo(
    () => linearProjectName || projectName.trim() || projectSlug.trim(),
    [linearProjectName, projectName, projectSlug]
  );

  const filteredRepos = useMemo(() => {
    if (!repoSearch.trim()) return githubRepos;
    const q = repoSearch.toLowerCase();
    return githubRepos.filter(
      (r) =>
        r.full_name.toLowerCase().includes(q) ||
        r.name.toLowerCase().includes(q)
    );
  }, [githubRepos, repoSearch]);

  // Validation per step
  const isStep1Valid = projectSlug.trim().length > 0;
  const isStep2Valid =
    bindingMode === "none" ||
    (linearConnected &&
      Boolean(selectedTeamId) &&
      (bindingMode === "create" || Boolean(selectedLinearProjectId)));

  const canProceed = step === 0 ? isStep1Valid : step === 1 ? isStep2Valid : true;
  const canSubmit = isStep1Valid && isStep2Valid;

  const resetForm = () => {
    setStep(0);
    setProjectSlug("");
    setProjectName("");
    setProjectDescription("");
    setBindingMode("none");
    setLinearProjectName("");
    setLinearProjectDescription("");
    setSelectedTeamId("");
    setSelectedLinearProjectId("");
    setLinearProjects([]);
    setSelectedRepo(null);
    setRepoSearch("");
    setGithubRepos([]);
    setLinearConnected(false);
    setGithubConnected(false);
    setError("");
  };

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setLoading(true);
    setError("");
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
      setError(
        err instanceof Error ? err.message : "Failed to create project"
      );
    } finally {
      setLoading(false);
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
          <Plus className="mr-2 h-4 w-4" />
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

        {/* Step indicator */}
        <div className="flex items-center justify-center gap-2 py-2">
          {STEPS.map((s, i) => (
            <div key={s.label} className="flex items-center gap-2">
              <button
                className={cn(
                  "flex h-8 w-8 items-center justify-center rounded-full text-xs font-medium transition-colors",
                  i < step
                    ? "bg-primary text-primary-foreground"
                    : i === step
                      ? "border-2 border-primary text-primary"
                      : "border-2 border-muted text-muted-foreground"
                )}
                onClick={() => {
                  if (i < step) setStep(i);
                }}
                disabled={i > step}
              >
                {i < step ? <Check className="h-4 w-4" /> : i + 1}
              </button>
              <span
                className={cn(
                  "hidden text-xs sm:inline",
                  i === step
                    ? "font-medium text-foreground"
                    : "text-muted-foreground"
                )}
              >
                {s.label}
              </span>
              {i < STEPS.length - 1 && (
                <div
                  className={cn(
                    "mx-1 h-px w-8",
                    i < step ? "bg-primary" : "bg-muted"
                  )}
                />
              )}
            </div>
          ))}
        </div>

        <div className="min-h-[280px]">
          {/* Step 1: Project info */}
          {step === 0 && (
            <div className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium">
                  Project slug <span className="text-destructive">*</span>
                </label>
                <Input
                  value={projectSlug}
                  onChange={(e) => setProjectSlug(e.target.value)}
                  placeholder="roadmap-automation"
                  disabled={loading}
                />
                <p className="text-xs text-muted-foreground">
                  A unique identifier for this project. Use lowercase letters,
                  numbers, and hyphens.
                </p>
              </div>

              <div className="space-y-2">
                <label className="text-sm font-medium">Project name</label>
                <Input
                  value={projectName}
                  onChange={(e) => setProjectName(e.target.value)}
                  placeholder="Roadmap Automation"
                  disabled={loading}
                />
              </div>

              <div className="space-y-2">
                <label className="text-sm font-medium">Description</label>
                <Textarea
                  value={projectDescription}
                  onChange={(e) => setProjectDescription(e.target.value)}
                  placeholder="What is this project about?"
                  rows={3}
                  disabled={loading}
                />
              </div>
            </div>
          )}

          {/* Step 2: Linear binding */}
          {step === 1 && (
            <div className="space-y-4">
              <div className="space-y-2">
                <label className="text-sm font-medium">
                  Linear integration
                </label>
                <select
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                  value={bindingMode}
                  onChange={(e) =>
                    setBindingMode(e.target.value as BindingMode)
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
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Loading Linear workspace details...
                </div>
              ) : !linearConnected ? (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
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
                    <label className="text-sm font-medium">
                      Linear team <span className="text-destructive">*</span>
                    </label>
                    <select
                      className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                      value={selectedTeamId}
                      onChange={(e) => setSelectedTeamId(e.target.value)}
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
                        <label className="text-sm font-medium">
                          Linear project name
                        </label>
                        <Input
                          value={linearProjectName}
                          onChange={(e) =>
                            setLinearProjectName(e.target.value)
                          }
                          placeholder={
                            projectName.trim() ||
                            projectSlug.trim() ||
                            "Project name"
                          }
                          disabled={loading}
                        />
                      </div>
                      <div className="space-y-2">
                        <label className="text-sm font-medium">
                          Linear project description
                        </label>
                        <Textarea
                          value={linearProjectDescription}
                          onChange={(e) =>
                            setLinearProjectDescription(e.target.value)
                          }
                          placeholder="Optional project summary for Linear"
                          rows={3}
                          disabled={loading}
                        />
                      </div>
                    </>
                  ) : (
                    <div className="space-y-2">
                      <label className="text-sm font-medium">
                        Existing Linear project{" "}
                        <span className="text-destructive">*</span>
                      </label>
                      <select
                        className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                        value={selectedLinearProjectId}
                        onChange={(e) =>
                          setSelectedLinearProjectId(e.target.value)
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
          )}

          {/* Step 3: GitHub repo */}
          {step === 2 && (
            <div className="space-y-4">
              {githubLoading ? (
                <div className="flex items-center gap-2 rounded-md border p-3 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Loading repos...
                </div>
              ) : !githubConnected ? (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
                  <p className="font-medium">GitHub not connected</p>
                  <p className="mt-1">
                    Connect your GitHub account in Global Settings to attach a
                    repository. You can create this project without GitHub now.
                  </p>
                </div>
              ) : (
                <>
                  <div className="space-y-2">
                    <label className="text-sm font-medium">
                      GitHub repository
                    </label>
                    <Input
                      placeholder="Search repositories..."
                      value={repoSearch}
                      onChange={(e) => setRepoSearch(e.target.value)}
                      disabled={loading}
                    />
                  </div>

                  <ScrollArea className="h-48 overflow-hidden rounded-md border">
                    {filteredRepos.length === 0 ? (
                      <div className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground">
                        {repoSearch
                          ? "No repos match your search."
                          : "No repos found. Make sure your GitHub account has accessible repositories."}
                      </div>
                    ) : (
                      <div className="p-1">
                        {filteredRepos.map((repo) => {
                          const isSelected =
                            selectedRepo?.id === repo.id;
                          return (
                            <button
                              key={repo.id}
                              className={cn(
                                "flex w-full items-center gap-3 rounded-sm px-3 py-2 text-left text-sm transition-colors",
                                isSelected
                                  ? "bg-accent text-accent-foreground"
                                  : "hover:bg-accent/50"
                              )}
                              onClick={() =>
                                setSelectedRepo(
                                  isSelected ? null : repo
                                )
                              }
                            >
                              <Check
                                className={cn(
                                  "h-4 w-4 shrink-0",
                                  isSelected
                                    ? "opacity-100"
                                    : "opacity-0"
                                )}
                              />
                              <div className="min-w-0 flex-1">
                                <p className="truncate font-medium">
                                  {repo.full_name}
                                </p>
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
                      <span className="font-medium">
                        {selectedRepo.full_name}
                      </span>{" "}
                      (branch: {selectedRepo.default_branch})
                    </div>
                  )}

                  {!selectedRepo && (
                    <div className="rounded-md bg-muted p-3 text-sm text-muted-foreground">
                      No repository selected. The project will be created
                      without GitHub.
                    </div>
                  )}
                </>
              )}
            </div>
          )}

          {error && <p className="mt-4 text-sm text-red-600">{error}</p>}
        </div>

        <DialogFooter className="flex-row justify-between sm:justify-between">
          <div>
            {step > 0 && (
              <Button
                variant="outline"
                onClick={() => setStep((s) => s - 1)}
                disabled={loading}
              >
                <ChevronLeft className="mr-1 h-4 w-4" />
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
                onClick={() => setStep((s) => s + 1)}
                disabled={!canProceed}
              >
                Next
                <ChevronRight className="ml-1 h-4 w-4" />
              </Button>
            ) : (
              <Button onClick={handleSubmit} disabled={!canSubmit || loading}>
                {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                {loading ? "Creating..." : "Create project"}
              </Button>
            )}
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
