"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  getProject,
  updateProject,
  getLinearTeams,
  syncLinearProject,
} from "@/lib/api";
import type { LinearTeam, Project } from "@/lib/types";

interface ProjectSettingsProps {
  projectId: string;
}

export function ProjectSettings({ projectId }: ProjectSettingsProps) {
  const [project, setProject] = useState<Project | null>(null);
  const [teams, setTeams] = useState<LinearTeam[]>([]);
  const [selectedTeamId, setSelectedTeamId] = useState("");
  const [linearProjectId, setLinearProjectId] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([getProject(projectId), getLinearTeams().catch(() => [])])
      .then(([proj, t]) => {
        setProject(proj);
        setTeams(t);
        setSelectedTeamId(proj.linear_team_id || "");
        setLinearProjectId(proj.linear_project_id || "");
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load project");
      })
      .finally(() => setLoading(false));
  }, [projectId]);

  const handleSave = async () => {
    setSaving(true);
    setError(null);
    try {
      const updated = await updateProject(projectId, {
        linear_team_id: selectedTeamId,
        linear_project_id: linearProjectId,
      });
      setProject(updated);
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

  if (loading) {
    return <div className="text-muted-foreground">Loading...</div>;
  }

  if (!project) {
    return <div className="text-muted-foreground">Project not found</div>;
  }

  return (
    <div className="max-w-lg space-y-6">
      <h2 className="text-lg font-semibold">Project Settings</h2>

      <div className="rounded-lg border p-4 space-y-4">
        <h3 className="text-sm font-medium">Linear Integration</h3>

        <div>
          <label className="block text-sm font-medium mb-1">Linear Team</label>
          <select
            value={selectedTeamId}
            onChange={(e) => setSelectedTeamId(e.target.value)}
            className="w-full rounded-md border px-3 py-2 text-sm"
          >
            <option value="">Select a team</option>
            {teams.map((team) => (
              <option key={team.id} value={team.id}>
                {team.name} ({team.key})
              </option>
            ))}
          </select>
        </div>

        <div>
          <label className="block text-sm font-medium mb-1">
            Linear Project ID (optional)
          </label>
          <input
            type="text"
            value={linearProjectId}
            onChange={(e) => setLinearProjectId(e.target.value)}
            className="w-full rounded-md border px-3 py-2 text-sm"
            placeholder="Paste Linear project ID to scope issues"
          />
        </div>

        <div className="space-y-2">
          <div className="flex gap-2">
            <Button onClick={handleSave} disabled={saving} size="sm">
              {saving ? "Saving..." : "Save"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={handleSync}
              disabled={syncing || !selectedTeamId}
            >
              <RefreshCw
                className={`mr-2 h-4 w-4 ${syncing ? "animate-spin" : ""}`}
              />
              {syncing ? "Syncing..." : "Sync Now"}
            </Button>
          </div>
          {error && (
            <p className="text-sm text-red-600">{error}</p>
          )}
        </div>

        {project.linear_team_id && (
          <div className="rounded-md bg-muted p-3 text-sm">
            <p>
              <strong>Current binding:</strong> Team{" "}
              <code className="text-xs">{project.linear_team_id}</code>
            </p>
            {project.linear_project_id && (
              <p>
                Project{" "}
                <code className="text-xs">{project.linear_project_id}</code>
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
