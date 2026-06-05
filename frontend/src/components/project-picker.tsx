"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useRouter, useParams, usePathname } from "next/navigation";
import { Check, ChevronsUpDown, FolderKanban, Plus, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { listProjects } from "@/lib/api";
import type { Project } from "@/lib/types";
import { cn } from "@/lib/utils";

interface ProjectPickerProps {
  onNewProject?: () => void;
}

function getRepoName(project: Project): string | null {
  const ghIntegration = project.integrations?.find(
    (i) => i.integration_type === "github"
  );
  if (ghIntegration && ghIntegration.config.type === "github") {
    return ghIntegration.config.repo_full_name;
  }
  return null;
}

export function ProjectPicker({ onNewProject }: ProjectPickerProps) {
  const router = useRouter();
  const params = useParams();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(false);
  const [highlightIndex, setHighlightIndex] = useState(0);
  const listboxId = useId();
  const searchRef = useRef<HTMLInputElement>(null);

  const currentProjectId = params.projectId as string | undefined;

  const currentProject = useMemo(
    () => projects.find((p) => p.project_id === currentProjectId) ?? null,
    [projects, currentProjectId]
  );

  const filtered = useMemo(() => {
    if (!search.trim()) return projects;
    const q = search.toLowerCase();
    return projects.filter(
      (p) =>
        p.name?.toLowerCase().includes(q) ||
        p.project_slug.toLowerCase().includes(q) ||
        getRepoName(p)?.toLowerCase().includes(q)
    );
  }, [projects, search]);

  useEffect(() => {
    if (!open) {
      return;
    }

    listProjects()
      .then(setProjects)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [open]);

  function handleOpenChange(nextOpen: boolean) {
    setOpen(nextOpen);
    if (nextOpen) {
      setLoading(true);
      setTimeout(() => searchRef.current?.focus(), 100);
      return;
    }

    setSearch("");
    setHighlightIndex(0);
  }

  function handleSearchChange(value: string) {
    setSearch(value);
    setHighlightIndex(0);
  }

  function selectProject(projectId: string) {
    setOpen(false);
    // Navigate to the project board (or keep current sub-route if already within a project)
    if (currentProjectId && pathname.startsWith(`/projects/${currentProjectId}/`)) {
      const subRoute = pathname.replace(`/projects/${currentProjectId}`, "");
      router.push(`/projects/${projectId}${subRoute}`);
    } else {
      router.push(`/projects/${projectId}/board`);
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlightIndex((prev) => Math.min(prev + 1, filtered.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlightIndex((prev) => Math.max(prev - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (filtered[highlightIndex]) {
        selectProject(filtered[highlightIndex].project_id);
      }
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  }

  const displayName = currentProject
    ? currentProject.name || currentProject.project_slug
    : "Select a project";
  const displaySub = currentProject ? getRepoName(currentProject) : null;

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          role="combobox"
          aria-controls={listboxId}
          aria-expanded={open}
          aria-haspopup="listbox"
          className="w-full justify-between gap-2 px-3 py-2 h-auto"
        >
          <div className="flex items-center gap-2 min-w-0">
            <FolderKanban className="size-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0 text-left">
              <p className="truncate text-sm font-medium">{displayName}</p>
              {displaySub && (
                <p className="truncate text-xs text-muted-foreground">
                  {displaySub}
                </p>
              )}
            </div>
          </div>
          <ChevronsUpDown className="size-4 shrink-0 opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-64 p-0" align="start">
        <div className="flex items-center gap-2 border-b px-3 py-2">
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <Input
            ref={searchRef}
            placeholder="Search projects"
            value={search}
            onChange={(e) => handleSearchChange(e.target.value)}
            onKeyDown={handleKeyDown}
            className="h-8 border-0 p-0 shadow-none focus-visible:ring-0"
          />
        </div>
        <ScrollArea className="max-h-60">
          {loading ? (
            <div className="py-6 text-center text-sm text-muted-foreground">
              Loading projects
            </div>
          ) : filtered.length === 0 ? (
            <div className="py-6 text-center text-sm text-muted-foreground">
              {search ? "No projects match your search." : "No projects yet. Create one to get started."}
            </div>
          ) : (
            <ul id={listboxId} role="listbox" className="p-1 list-none">
              {filtered.map((project, index) => {
                const repoName = getRepoName(project);
                const isSelected = project.project_id === currentProjectId;
                const isHighlighted = index === highlightIndex;
                return (
                  <li
                    key={project.project_id}
                    role="option"
                    aria-selected={isSelected}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm transition-colors cursor-pointer",
                      isHighlighted && "bg-accent text-accent-foreground",
                      !isHighlighted && "hover:bg-accent/50"
                    )}
                    onClick={() => selectProject(project.project_id)}
                    onMouseEnter={() => setHighlightIndex(index)}
                  >
                    <Check
                      className={cn(
                        "size-4 shrink-0",
                        isSelected ? "opacity-100" : "opacity-0"
                      )}
                    />
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium">
                        {project.name || project.project_slug}
                      </p>
                      {repoName && (
                        <p className="truncate text-xs text-muted-foreground">
                          {repoName}
                        </p>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </ScrollArea>
        <Separator />
        <div className="p-1">
          <button type="button"
            className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm hover:bg-accent/50 transition-colors"
            onClick={() => {
              setOpen(false);
              if (onNewProject) {
                onNewProject();
              } else {
                router.push("/projects");
              }
            }}
          >
            <Plus className="size-4 shrink-0" />
            <span>New Project</span>
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
