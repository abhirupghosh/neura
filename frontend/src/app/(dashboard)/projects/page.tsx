"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Plus, FolderKanban } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { listProjects, createProject } from "@/lib/api";
import type { Project } from "@/lib/types";

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [newSlug, setNewSlug] = useState("");
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    listProjects()
      .then(setProjects)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleCreate = async () => {
    if (!newSlug.trim()) return;
    setCreating(true);
    try {
      const project = await createProject({ project_slug: newSlug.trim() });
      setProjects((prev) => [project, ...prev]);
      setNewSlug("");
      setShowForm(false);
    } catch {
      // handle error
    } finally {
      setCreating(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-bold">Projects</h1>
        <div className="text-muted-foreground">Loading...</div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold">Projects</h1>
        {showForm ? (
          <form
            className="flex items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              handleCreate();
            }}
          >
            <Input
              autoFocus
              placeholder="project-slug"
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
              className="h-8 w-48"
              disabled={creating}
            />
            <Button type="submit" size="sm" disabled={creating || !newSlug.trim()}>
              {creating ? "Creating..." : "Create"}
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setShowForm(false);
                setNewSlug("");
              }}
            >
              Cancel
            </Button>
          </form>
        ) : (
          <Button onClick={() => setShowForm(true)} size="sm">
            <Plus className="mr-2 h-4 w-4" />
            New Project
          </Button>
        )}
      </div>

      {projects.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
          <FolderKanban className="mb-4 h-12 w-12 text-muted-foreground" />
          <h3 className="text-lg font-medium">No projects yet</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            Create a project to get started with Linear integration.
          </p>
          <Button onClick={() => setShowForm(true)} className="mt-4" size="sm">
            <Plus className="mr-2 h-4 w-4" />
            Create Project
          </Button>
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {projects.map((p) => (
            <Link
              key={p.project_id}
              href={`/projects/${p.project_id}`}
              className="block rounded-lg border p-4 transition-colors hover:bg-accent"
            >
              <h3 className="font-medium">{p.project_slug}</h3>
              <p className="mt-1 text-xs text-muted-foreground">
                {p.linear_team_id
                  ? `Linear team: ${p.linear_team_id}`
                  : "No Linear team connected"}
              </p>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
