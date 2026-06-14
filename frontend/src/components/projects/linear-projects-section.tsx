"use client";

import { useEffect, useMemo, useState } from "react";
import { ExternalLink, KanbanSquare, Loader2, Plus, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  IntegrationRow,
  IntegrationSection,
} from "@/components/projects/integration-section";
import {
  addIntegration,
  deleteIntegration,
  getLinearProjects,
  getLinearTeams,
} from "@/lib/api";
import type {
  LinearIntegrationConfig,
  LinearProject,
  LinearTeam,
  ProjectIntegration,
} from "@/lib/types";

interface LinearProjectsSectionProps {
  projectId: string;
  bindings: ProjectIntegration[];
  onChanged: () => Promise<void> | void;
}

export function LinearProjectsSection({
  projectId,
  bindings,
  onChanged,
}: LinearProjectsSectionProps) {
  const [adding, setAdding] = useState(false);
  const [teams, setTeams] = useState<LinearTeam[]>([]);
  const [teamsLoading, setTeamsLoading] = useState(false);
  const [selectedTeamId, setSelectedTeamId] = useState("");
  const [projects, setProjects] = useState<LinearProject[]>([]);
  const [projectsLoading, setProjectsLoading] = useState(false);
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [busy, setBusy] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const boundProjectIds = useMemo(
    () =>
      new Set(
        bindings
          .map((b) => (b.config as LinearIntegrationConfig)?.linear_project_id)
          .filter(Boolean),
      ),
    [bindings],
  );

  // Load projects for the chosen team.
  useEffect(() => {
    if (!adding || !selectedTeamId) {
      setProjects([]);
      setSelectedProjectId("");
      return;
    }
    let cancelled = false;
    setProjectsLoading(true);
    setSelectedProjectId("");
    getLinearProjects(selectedTeamId)
      .then((p) => {
        if (!cancelled) setProjects(p);
      })
      .catch(() => {
        if (!cancelled) setProjects([]);
      })
      .finally(() => {
        if (!cancelled) setProjectsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [adding, selectedTeamId]);

  const availableProjects = useMemo(
    () => projects.filter((p) => !boundProjectIds.has(p.id)),
    [projects, boundProjectIds],
  );

  const openPicker = async () => {
    setAdding(true);
    setError(null);
    if (teams.length === 0) {
      setTeamsLoading(true);
      try {
        setTeams(await getLinearTeams());
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load teams");
      } finally {
        setTeamsLoading(false);
      }
    }
  };

  const closePicker = () => {
    setAdding(false);
    setSelectedTeamId("");
    setSelectedProjectId("");
  };

  const handleAdd = async () => {
    if (!selectedTeamId || !selectedProjectId) return;
    setBusy(true);
    setError(null);
    try {
      await addIntegration(projectId, {
        type: "linear",
        linear_project_id: selectedProjectId,
        linear_team_id: selectedTeamId,
      });
      await onChanged();
      closePicker();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to add Linear project",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async (binding: ProjectIntegration) => {
    setRemovingId(binding.id);
    setError(null);
    try {
      await deleteIntegration(projectId, binding.id);
      await onChanged();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to remove Linear project",
      );
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <IntegrationSection
      icon={KanbanSquare}
      title="Linear projects"
      description="Linear projects whose issues sync into this project."
      count={bindings.length}
      error={error}
      emptyLabel="No Linear projects connected."
      addControl={
        adding ? (
          <div className="space-y-3 rounded-md border p-3">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium">Attach a Linear project</span>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label="Cancel"
                onClick={closePicker}
                disabled={busy}
              >
                <X className="size-4" />
              </Button>
            </div>

            {teamsLoading ? (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin" />
                Loading teams
              </div>
            ) : teams.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No Linear teams available. Connect Linear in Global Settings.
              </p>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">
                    Team
                  </span>
                  <Select
                    value={selectedTeamId}
                    onValueChange={setSelectedTeamId}
                    disabled={busy}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue placeholder="Select a team" />
                    </SelectTrigger>
                    <SelectContent>
                      {teams.map((team) => (
                        <SelectItem key={team.id} value={team.id}>
                          {team.name} ({team.key})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="space-y-1.5">
                  <span className="text-xs font-medium text-muted-foreground">
                    Project
                  </span>
                  <Select
                    value={selectedProjectId}
                    onValueChange={setSelectedProjectId}
                    disabled={busy || !selectedTeamId || projectsLoading}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue
                        placeholder={
                          projectsLoading ? "Loading…" : "Select a project"
                        }
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {availableProjects.map((p) => (
                        <SelectItem key={p.id} value={p.id}>
                          {p.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}

            {selectedTeamId &&
              !projectsLoading &&
              availableProjects.length === 0 && (
                <p className="text-sm text-muted-foreground">
                  No more Linear projects available for this team.
                </p>
              )}

            <div className="flex justify-end">
              <Button
                type="button"
                size="sm"
                onClick={handleAdd}
                disabled={busy || !selectedTeamId || !selectedProjectId}
              >
                {busy && <Loader2 className="mr-2 size-4 animate-spin" />}
                {busy ? "Adding…" : "Add project"}
              </Button>
            </div>
          </div>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={openPicker}
          >
            <Plus className="mr-1 size-4" />
            Add Linear project
          </Button>
        )
      }
    >
      {bindings.map((binding) => {
        const config = binding.config as LinearIntegrationConfig;
        return (
          <IntegrationRow
            key={binding.id}
            title={binding.label || config.linear_project_id}
            subtitle={
              <span className="font-mono">Team {config.linear_team_id}</span>
            }
            leading={
              <span className="inline-flex items-center rounded-[3px] bg-source-linear-bg px-1.5 py-0.5 text-[11px] font-medium text-source-linear-fg">
                Linear
              </span>
            }
            trailing={
              <a
                href={`https://linear.app/project/${config.linear_project_id}`}
                target="_blank"
                rel="noopener noreferrer"
                aria-label="Open in Linear"
                title="Open in Linear"
                className="text-muted-foreground hover:text-primary"
              >
                <ExternalLink className="size-3.5" />
              </a>
            }
            onRemove={() => handleRemove(binding)}
            removing={removingId === binding.id}
            removeLabel="Remove Linear project"
          />
        );
      })}
    </IntegrationSection>
  );
}
