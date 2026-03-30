"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2, Plus } from "lucide-react";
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
  getLinearOAuthStatus,
  getLinearProjects,
  getLinearTeams,
} from "@/lib/api";
import type { LinearProject, LinearTeam, Project } from "@/lib/types";

type BindingMode = "none" | "create" | "attach";

interface CreateProjectDialogProps {
  onCreated?: (project: Project) => void;
}

export function CreateProjectDialog({ onCreated }: CreateProjectDialogProps) {
  const [open, setOpen] = useState(false);
  const [projectSlug, setProjectSlug] = useState("");
  const [bindingMode, setBindingMode] = useState<BindingMode>("create");
  const [linearProjectName, setLinearProjectName] = useState("");
  const [linearProjectDescription, setLinearProjectDescription] = useState("");
  const [selectedTeamId, setSelectedTeamId] = useState("");
  const [selectedLinearProjectId, setSelectedLinearProjectId] = useState("");
  const [teams, setTeams] = useState<LinearTeam[]>([]);
  const [projects, setProjects] = useState<LinearProject[]>([]);
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(false);
  const [metadataLoading, setMetadataLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;

    setMetadataLoading(true);
    Promise.all([
      getLinearOAuthStatus().catch(() => ({ connected: false } as const)),
      getLinearTeams().catch(() => []),
    ])
      .then(([status, fetchedTeams]) => {
        setConnected(Boolean(status.connected));
        setTeams(fetchedTeams);
      })
      .finally(() => setMetadataLoading(false));
  }, [open]);

  useEffect(() => {
    if (!open || bindingMode !== "attach" || !selectedTeamId) {
      setProjects([]);
      setSelectedLinearProjectId("");
      return;
    }

    setSelectedLinearProjectId("");
    getLinearProjects(selectedTeamId)
      .then(setProjects)
      .catch(() => {
        setProjects([]);
      });
  }, [bindingMode, open, selectedTeamId]);

  const defaultLinearProjectName = useMemo(
    () => linearProjectName || projectSlug.trim(),
    [linearProjectName, projectSlug]
  );

  const requiresLinear = bindingMode !== "none";
  const canSubmit =
    projectSlug.trim() &&
    (!requiresLinear ||
      (connected &&
        selectedTeamId &&
        (bindingMode === "create" || selectedLinearProjectId)));

  const resetForm = () => {
    setProjectSlug("");
    setBindingMode("create");
    setLinearProjectName("");
    setLinearProjectDescription("");
    setSelectedTeamId("");
    setSelectedLinearProjectId("");
    setProjects([]);
    setError("");
  };

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setLoading(true);
    setError("");
    try {
      const project = await createProject({
        project_slug: projectSlug.trim(),
        linear_binding_mode: bindingMode,
        linear_project_id:
          bindingMode === "attach" ? selectedLinearProjectId : undefined,
        linear_project_name:
          bindingMode === "create" ? defaultLinearProjectName : undefined,
        linear_project_description:
          bindingMode === "create" ? linearProjectDescription.trim() : undefined,
        linear_team_id: requiresLinear ? selectedTeamId : undefined,
      });
      onCreated?.(project);
      setOpen(false);
      resetForm();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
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
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Create project</DialogTitle>
          <DialogDescription>
            Create a Neura project and optionally bind it to a Linear project.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="space-y-2">
            <label className="text-sm font-medium">Project slug</label>
            <Input
              value={projectSlug}
              onChange={(e) => setProjectSlug(e.target.value)}
              placeholder="roadmap-automation"
              disabled={loading}
            />
          </div>

          <div className="space-y-2">
            <label className="text-sm font-medium">Linear binding</label>
            <select
              className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
              value={bindingMode}
              onChange={(e) => setBindingMode(e.target.value as BindingMode)}
              disabled={loading}
            >
              <option value="create">Create a new Linear project</option>
              <option value="attach">Attach an existing Linear project</option>
              <option value="none">Create a Neura-only project</option>
            </select>
          </div>

          {metadataLoading ? (
            <div className="flex items-center gap-2 rounded-md border p-3 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading Linear workspace details…
            </div>
          ) : requiresLinear && !connected ? (
            <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              Connect your Linear account in Settings before creating or attaching
              a Linear project.
            </div>
          ) : null}

          {requiresLinear && (
            <div className="space-y-4 rounded-lg border p-4">
              <div className="space-y-2">
                <label className="text-sm font-medium">Linear team</label>
                <select
                  className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                  value={selectedTeamId}
                  onChange={(e) => setSelectedTeamId(e.target.value)}
                  disabled={loading || !connected}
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
                    <label className="text-sm font-medium">Linear project name</label>
                    <Input
                      value={linearProjectName}
                      onChange={(e) => setLinearProjectName(e.target.value)}
                      placeholder={projectSlug.trim() || "Project name"}
                      disabled={loading || !connected}
                    />
                  </div>
                  <div className="space-y-2">
                    <label className="text-sm font-medium">
                      Linear project description
                    </label>
                    <Textarea
                      value={linearProjectDescription}
                      onChange={(e) => setLinearProjectDescription(e.target.value)}
                      placeholder="Optional project summary for Linear"
                      rows={4}
                      disabled={loading || !connected}
                    />
                  </div>
                </>
              ) : bindingMode === "attach" ? (
                <div className="space-y-2">
                  <label className="text-sm font-medium">Existing Linear project</label>
                  <select
                    className="w-full rounded-md border bg-background px-3 py-2 text-sm text-foreground"
                    value={selectedLinearProjectId}
                    onChange={(e) => setSelectedLinearProjectId(e.target.value)}
                    disabled={loading || !connected || !selectedTeamId}
                  >
                    <option value="">Select a project</option>
                    {projects.map((project) => (
                      <option key={project.id} value={project.id}>
                        {project.name}
                      </option>
                    ))}
                  </select>
                  {selectedTeamId && projects.length === 0 && (
                    <p className="text-sm text-muted-foreground">
                      No existing Linear projects found for this team.
                    </p>
                  )}
                </div>
              ) : null}
            </div>
          )}

          {error && <p className="text-sm text-red-600">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)} disabled={loading}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!canSubmit || loading}>
            {loading ? "Creating…" : "Create project"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
