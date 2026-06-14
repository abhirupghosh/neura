"use client";

import { useMemo, useState } from "react";
import { ExternalLink, GitBranch, Loader2, Plus, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  IntegrationRow,
  IntegrationSection,
} from "@/components/projects/integration-section";
import { addIntegration, deleteIntegration, listGitHubRepos } from "@/lib/api";
import type {
  GitHubIntegrationConfig,
  GitHubRepo,
  ProjectIntegration,
} from "@/lib/types";
import { cn } from "@/lib/utils";

interface GitHubReposSectionProps {
  projectId: string;
  bindings: ProjectIntegration[];
  onChanged: () => Promise<void> | void;
}

export function GitHubReposSection({
  projectId,
  bindings,
  onChanged,
}: GitHubReposSectionProps) {
  const [adding, setAdding] = useState(false);
  const [repos, setRepos] = useState<GitHubRepo[]>([]);
  const [reposLoading, setReposLoading] = useState(false);
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const boundRepoNames = useMemo(
    () =>
      new Set(
        bindings
          .map((b) => (b.config as GitHubIntegrationConfig)?.repo_full_name)
          .filter(Boolean),
      ),
    [bindings],
  );

  const filteredRepos = useMemo(() => {
    const q = search.trim().toLowerCase();
    return repos.filter((r) => {
      if (boundRepoNames.has(r.full_name)) return false;
      if (!q) return true;
      return (
        r.full_name.toLowerCase().includes(q) ||
        r.name.toLowerCase().includes(q)
      );
    });
  }, [repos, search, boundRepoNames]);

  const openPicker = async () => {
    setAdding(true);
    setError(null);
    if (repos.length === 0) {
      setReposLoading(true);
      try {
        setRepos(await listGitHubRepos());
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "Failed to load repositories",
        );
      } finally {
        setReposLoading(false);
      }
    }
  };

  const closePicker = () => {
    setAdding(false);
    setSearch("");
  };

  const handleAdd = async (repo: GitHubRepo) => {
    setBusy(true);
    setError(null);
    try {
      await addIntegration(projectId, {
        type: "github",
        repo_full_name: repo.full_name,
        repo_id: repo.id,
        default_branch: repo.default_branch,
      });
      await onChanged();
      closePicker();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add repository");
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
        err instanceof Error ? err.message : "Failed to remove repository",
      );
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <IntegrationSection
      icon={GitBranch}
      title="GitHub repositories"
      description="Repos this project can open PRs against."
      count={bindings.length}
      error={error}
      emptyLabel="No repositories connected."
      addControl={
        adding ? (
          <div className="space-y-2 rounded-md border p-3">
            <div className="flex items-center gap-2">
              <Input
                autoFocus
                placeholder="Search repositories"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                disabled={busy}
              />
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
            <ScrollArea className="h-44 overflow-hidden rounded-md border [&_[data-slot=scroll-area-viewport]>div]:!block">
              {reposLoading ? (
                <div className="flex h-full items-center justify-center gap-2 p-6 text-sm text-muted-foreground">
                  <Loader2 className="size-4 animate-spin" />
                  Loading repositories
                </div>
              ) : filteredRepos.length === 0 ? (
                <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
                  {search
                    ? "No repos match your search."
                    : "No more repositories available to add."}
                </div>
              ) : (
                <div className="p-1">
                  {filteredRepos.map((repo) => (
                    <button
                      type="button"
                      key={repo.id}
                      className={cn(
                        "feel-press flex w-full items-center gap-3 rounded-sm px-3 py-2 text-left text-sm",
                        "hover:bg-accent/50",
                      )}
                      onClick={() => handleAdd(repo)}
                      disabled={busy}
                    >
                      <Plus className="size-4 shrink-0 text-muted-foreground" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium">{repo.full_name}</p>
                        <p className="truncate text-xs text-muted-foreground">
                          {repo.default_branch}
                          {repo.private && " · Private"}
                        </p>
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </ScrollArea>
          </div>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={openPicker}
          >
            <Plus className="mr-1 size-4" />
            Add repository
          </Button>
        )
      }
    >
      {bindings.map((binding) => {
        const config = binding.config as GitHubIntegrationConfig;
        return (
          <IntegrationRow
            key={binding.id}
            title={
              <a
                href={`https://github.com/${config.repo_full_name}`}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 hover:underline"
              >
                {binding.label || config.repo_full_name}
                <ExternalLink className="size-3 text-muted-foreground" />
              </a>
            }
            subtitle={
              <span className="font-mono">
                {config.default_branch}
                {binding.label ? ` · ${config.repo_full_name}` : ""}
              </span>
            }
            leading={
              <span className="inline-flex items-center rounded-[3px] bg-source-github-bg px-1.5 py-0.5 text-[11px] font-medium text-source-github-fg">
                GitHub
              </span>
            }
            onRemove={() => handleRemove(binding)}
            removing={removingId === binding.id}
            removeLabel={`Remove ${config.repo_full_name}`}
          />
        );
      })}
    </IntegrationSection>
  );
}
