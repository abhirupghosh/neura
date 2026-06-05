"use client";

import { useId, useMemo, useRef, useState } from "react";
import { Check, ChevronsUpDown, Search } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { RepoSummary } from "@/lib/types";

interface RepoFilterSelectProps {
  repos: RepoSummary[];
  selected: string | null; // null = "All repositories"
  onSelect: (repo: string | null) => void;
}

/**
 * Searchable repo combobox for the org-wide /repos page.
 *
 * Replaces the old horizontally-scrolling chip strip: with
 * 35+ GitHub-App-accessible repos, the strip was unusable on desktop and
 * overflowed on mobile. This is a typeahead-filterable `Popover` listbox built
 * on the repo's radix `Popover` primitive (no `cmdk` dependency in this
 * codebase). The trigger spans the full width and stacks cleanly on narrow
 * screens, so there is no horizontal scroll at 320px.
 *
 * The first option is always "All repositories" (selected when
 * `selected === null`), which clears the `?repo=` filter. Each repo option
 * shows the full `owner/name` slug plus an open-PR count badge. Selecting an
 * option raises `onSelect` with the full slug (or `null` for "All").
 */
export function RepoFilterSelect({ repos, selected, onSelect }: RepoFilterSelectProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const listboxId = useId();

  const totalOpen = useMemo(
    () => repos.reduce((acc, r) => acc + r.open_pr_count, 0),
    [repos]
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return repos;
    return repos.filter((r) => r.repo_full_name.toLowerCase().includes(q));
  }, [repos, query]);

  const selectedRepo = selected
    ? repos.find((r) => r.repo_full_name === selected)
    : null;

  const triggerLabel = selected ?? "All repositories";

  const handleSelect = (repo: string | null) => {
    onSelect(repo);
    setOpen(false);
    setQuery("");
  };

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next);
        if (next) {
          // Focus the search box once the popover content mounts.
          requestAnimationFrame(() => inputRef.current?.focus());
        } else {
          setQuery("");
        }
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          role="combobox"
          aria-expanded={open}
          aria-controls={listboxId}
          aria-label="Filter by repository"
          className={cn(
            "feel-press flex h-10 w-full items-center justify-between gap-2 rounded-md border bg-background px-3 text-sm",
            "transition-colors duration-150 ease-out hover:bg-accent",
            "focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] focus-visible:outline-none"
          )}
        >
          <span className="flex min-w-0 items-center gap-2">
            <span className="truncate font-medium">{triggerLabel}</span>
            <span
              className="inline-flex min-w-5 shrink-0 items-center justify-center rounded-full bg-muted px-1.5 text-[10px] font-medium text-muted-foreground feel-tabular"
              title={`${selectedRepo ? selectedRepo.open_pr_count : totalOpen} open PRs`}
            >
              {selectedRepo ? selectedRepo.open_pr_count : totalOpen}
            </span>
          </span>
          <ChevronsUpDown className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        className="w-[--radix-popover-trigger-width] min-w-[16rem] p-0"
        onOpenAutoFocus={(e) => e.preventDefault()}
      >
        <div className="flex items-center gap-2 border-b px-3">
          <Search className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <Input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search repositories…"
            aria-label="Search repositories"
            className="h-10 border-0 bg-transparent px-0 shadow-none focus-visible:ring-0"
          />
        </div>
        <div
          id={listboxId}
          role="listbox"
          aria-label="Repositories"
          className="max-h-72 overflow-y-auto overflow-x-hidden p-1"
        >
          <RepoOption
            label="All repositories"
            count={totalOpen}
            selected={selected === null}
            onClick={() => handleSelect(null)}
          />
          {filtered.length === 0 ? (
            <div className="px-3 py-6 text-center text-sm text-muted-foreground">
              No repositories match “{query}”
            </div>
          ) : (
            filtered.map((r) => (
              <RepoOption
                key={r.repo_full_name}
                label={r.repo_full_name}
                count={r.open_pr_count}
                selected={selected === r.repo_full_name}
                onClick={() => handleSelect(r.repo_full_name)}
              />
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

interface RepoOptionProps {
  label: string;
  count: number;
  selected: boolean;
  onClick: () => void;
}

function RepoOption({ label, count, selected, onClick }: RepoOptionProps) {
  return (
    <div
      role="option"
      aria-selected={selected}
      onClick={onClick}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onClick();
        }
      }}
      tabIndex={0}
      className={cn(
        "flex w-full cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-left text-sm",
        "transition-colors duration-150 ease-out hover:bg-accent",
        selected && "bg-accent/60"
      )}
    >
      <Check
        className={cn(
          "size-4 shrink-0",
          selected ? "opacity-100" : "opacity-0"
        )}
        aria-hidden="true"
      />
      <span className="min-w-0 flex-1 truncate">{label}</span>
      <span className="inline-flex min-w-5 shrink-0 items-center justify-center rounded-full bg-muted px-1.5 text-[10px] font-medium text-muted-foreground feel-tabular">
        {count}
      </span>
    </div>
  );
}
