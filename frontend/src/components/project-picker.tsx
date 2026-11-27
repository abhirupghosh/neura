"use client";

import { useEffect, useId, useMemo, useReducer, useRef, useState } from "react";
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

// ---------------------------------------------------------------------------
// Picker UI state — open/close, search text, loading flag, and keyboard
// highlight all change together, so they form a cohesive reducer unit.
// `projects` is kept separate because it is set asynchronously and
// independently of the UI interaction state.
// ---------------------------------------------------------------------------
interface PickerState {
  open: boolean;
  search: string;
  loading: boolean;
  highlightIndex: number;
}

type PickerAction =
  | { type: "OPEN" }
  | { type: "CLOSE" }
  | { type: "SET_SEARCH"; value: string }
  | { type: "SET_LOADING_DONE" }
  | { type: "HIGHLIGHT_NEXT"; max: number }
  | { type: "HIGHLIGHT_PREV" }
  | { type: "HIGHLIGHT_SET"; index: number };

const initialPickerState: PickerState = {
  open: false,
  search: "",
  loading: false,
  highlightIndex: 0,
};

function pickerReducer(state: PickerState, action: PickerAction): PickerState {
  switch (action.type) {
    case "OPEN":
      return { ...state, open: true, loading: true };
    case "CLOSE":
      return { ...state, open: false, search: "", highlightIndex: 0 };
    case "SET_SEARCH":
      return { ...state, search: action.value, highlightIndex: 0 };
    case "SET_LOADING_DONE":
      return { ...state, loading: false };
    case "HIGHLIGHT_NEXT":
      return { ...state, highlightIndex: Math.min(state.highlightIndex + 1, action.max) };
    case "HIGHLIGHT_PREV":
      return { ...state, highlightIndex: Math.max(state.highlightIndex - 1, 0) };
    case "HIGHLIGHT_SET":
      return { ...state, highlightIndex: action.index };
    default:
      return state;
  }
}

export function ProjectPicker({ onNewProject }: ProjectPickerProps) {
  const router = useRouter();
  const params = useParams();
  const pathname = usePathname();
  const [{ open, search, loading, highlightIndex }, dispatch] = useReducer(
    pickerReducer,
    initialPickerState
  );
  const [projects, setProjects] = useState<Project[]>([]);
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
      .finally(() => dispatch({ type: "SET_LOADING_DONE" }));
  }, [open]);

  function handleOpenChange(nextOpen: boolean) {
    if (nextOpen) {
      dispatch({ type: "OPEN" });
      setTimeout(() => searchRef.current?.focus(), 100);
      return;
    }
    dispatch({ type: "CLOSE" });
  }

  function handleSearchChange(value: string) {
    dispatch({ type: "SET_SEARCH", value });
  }

  function selectProject(projectId: string) {
    dispatch({ type: "CLOSE" });
    // Navigate to project issues (or keep current sub-route if already within a project)
    if (currentProjectId && pathname.startsWith(`/projects/${currentProjectId}/`)) {
      const subRoute = pathname.replace(`/projects/${currentProjectId}`, "");
      router.push(`/projects/${projectId}${subRoute}`);
    } else {
      router.push(`/projects/${projectId}/issues`);
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      dispatch({ type: "HIGHLIGHT_NEXT", max: filtered.length - 1 });
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      dispatch({ type: "HIGHLIGHT_PREV" });
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (filtered[highlightIndex]) {
        selectProject(filtered[highlightIndex].project_id);
      }
    } else if (e.key === "Escape") {
      dispatch({ type: "CLOSE" });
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
          size="xs"
          role="combobox"
          aria-controls={listboxId}
          aria-expanded={open}
          aria-haspopup="listbox"
          className="h-auto w-full justify-between"
        >
          <span className="flex w-full min-w-0 items-center justify-between gap-2.5 py-2">
            <span className="flex min-w-0 items-center gap-2.5">
              <FolderKanban className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 text-left">
                <span className="block truncate text-sm font-medium">{displayName}</span>
                {displaySub && (
                  <span className="block truncate text-xs text-muted-foreground">
                    {displaySub}
                  </span>
                )}
              </span>
            </span>
            <ChevronsUpDown className="size-4 shrink-0 opacity-50" />
          </span>
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-64 p-0" align="start">
        <div className="flex items-center gap-2 border-b px-3 py-2">
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <div className="min-w-0 flex-1 bg-bg-field-area">
            <Input
              ref={searchRef}
              placeholder="Search projects"
              value={search}
              onChange={(e) => handleSearchChange(e.target.value)}
              onKeyDown={handleKeyDown}
              variant="unstyled"
              size="sm"
              className="-mx-3"
            />
          </div>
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
            // Keyboard navigation is owned by the search Input above via handleKeyDown.
            // tabIndex={-1} on each option makes them programmatically focusable
            // without inserting them into the natural tab order.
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
                    tabIndex={-1}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm transition-colors cursor-pointer",
                      isHighlighted && "bg-accent text-accent-foreground",
                      !isHighlighted && "hover:bg-accent/50"
                    )}
                    onClick={() => selectProject(project.project_id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        selectProject(project.project_id);
                      }
                    }}
                    onMouseEnter={() => dispatch({ type: "HIGHLIGHT_SET", index })}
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
              dispatch({ type: "CLOSE" });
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
