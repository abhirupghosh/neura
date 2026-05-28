"use client";

import { cn } from "@/lib/utils";
import type { RepoSummary } from "@/lib/types";

interface RepoFilterBarProps {
  repos: RepoSummary[];
  selected: string | null; // null = "All repos"
  onSelect: (repo: string | null) => void;
}

/**
 * Horizontal, scrollable row of repo chips for the org-wide /repos page.
 *
 * The first chip is always "All repos" (selected when `selected === null`).
 * Each subsequent chip shows the short repo name (`owner/name → name`) plus
 * an open-PR count badge. Clicking a chip raises `onSelect` with the full
 * `owner/name` slug so the parent can wire it into the URL `?repo=` query.
 */
export function RepoFilterBar({ repos, selected, onSelect }: RepoFilterBarProps) {
  return (
    <div className="-mx-1 flex items-center gap-2 overflow-x-auto px-1 py-1">
      <RepoChip
        label="All repos"
        count={repos.reduce((acc, r) => acc + r.open_pr_count, 0)}
        active={selected === null}
        onClick={() => onSelect(null)}
      />
      {repos.map((r) => {
        const short = r.repo_full_name.split("/")[1] ?? r.repo_full_name;
        return (
          <RepoChip
            key={r.repo_full_name}
            label={short}
            title={r.repo_full_name}
            count={r.open_pr_count}
            active={selected === r.repo_full_name}
            onClick={() => onSelect(r.repo_full_name)}
          />
        );
      })}
    </div>
  );
}

interface RepoChipProps {
  label: string;
  title?: string;
  count: number;
  active: boolean;
  onClick: () => void;
}

function RepoChip({ label, title, count, active, onClick }: RepoChipProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={title ?? label}
      aria-pressed={active}
      className={cn(
        "feel-press inline-flex shrink-0 items-center gap-2 rounded-full border px-3 py-1.5 text-sm transition-colors duration-150 ease-out",
        active
          ? "border-primary bg-primary text-primary-foreground"
          : "border-border bg-background text-foreground hover:bg-accent"
      )}
    >
      <span className="font-medium">{label}</span>
      <span
        className={cn(
          "inline-flex min-w-5 items-center justify-center rounded-full px-1.5 text-[10px] font-medium feel-tabular",
          active
            ? "bg-primary-foreground/20 text-primary-foreground"
            : "bg-muted text-muted-foreground"
        )}
      >
        {count}
      </span>
    </button>
  );
}
