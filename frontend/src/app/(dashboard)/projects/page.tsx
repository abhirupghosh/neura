"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { FolderKanban } from "lucide-react";
import { listProjects } from "@/lib/api";
import type { Project } from "@/lib/types";
import { CreateProjectDialog } from "@/components/linear/create-project-dialog";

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
        <h1 className="text-2xl font-bold">Projects</h1>
        <div className="text-muted-foreground">Loading...</div>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold">Projects</h1>
        <CreateProjectDialog
          onCreated={(project) => setProjects((prev) => [project, ...prev])}
        />
      </div>

      {projects.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-lg border border-dashed p-12 text-center">
          <FolderKanban className="mb-4 h-12 w-12 text-muted-foreground" />
          <h3 className="text-lg font-medium">No projects yet</h3>
          <p className="mt-1 text-sm text-muted-foreground">
            Create a project to get started with Linear integration.
          </p>
          <div className="mt-4">
            <CreateProjectDialog
              onCreated={(project) => setProjects((prev) => [project, ...prev])}
            />
          </div>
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
                {p.linear_project_id
                  ? `Connected to Linear (${p.linear_team_id || "team pending"})`
                  : "No Linear project connected"}
              </p>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
