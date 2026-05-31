"use client";

/**
 * Active-filters chip strip — shown above the active preset's chart
 * so the user can see exactly which (repo, user, error) filters are
 * narrowing the data and clear any one of them in a single click.
 *
 * Empty filters render nothing; the strip stays out of the way when
 * there's nothing to clear.
 */

import { X } from "lucide-react";

import { cn } from "@/lib/utils";
import type { ComposerFilters } from "@/lib/composer";

export interface ActiveFiltersProps {
  filters: ComposerFilters;
  onClear: (key: keyof ComposerFilters) => void;
  onClearAll: () => void;
  className?: string;
}

export function ActiveFilters({
  filters,
  onClear,
  onClearAll,
  className,
}: ActiveFiltersProps) {
  const hasAny = Boolean(filters.repo || filters.user || filters.error);
  if (!hasAny) return null;

  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2 text-xs",
        className,
      )}
    >
      <span className="text-muted-foreground">Filters:</span>
      {filters.repo ? (
        <Chip label={`repo = ${filters.repo}`} onClear={() => onClear("repo")} />
      ) : null}
      {filters.user ? (
        <Chip
          label={`user = ${filters.user.slice(0, 8)}…`}
          tabular
          onClear={() => onClear("user")}
        />
      ) : null}
      {filters.error ? (
        <Chip label="errors only" onClear={() => onClear("error")} />
      ) : null}
      <button
        type="button"
        onClick={onClearAll}
        className={cn(
          "ml-1 inline-flex items-center text-xs text-muted-foreground hover:text-foreground",
          "active:scale-[0.96]",
        )}
        style={{
          transitionProperty: "color, transform",
          transitionDuration: "120ms",
          transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
        }}
      >
        Clear all
      </button>
    </div>
  );
}

function Chip({
  label,
  tabular = false,
  onClear,
}: {
  label: string;
  tabular?: boolean;
  onClear: () => void;
}) {
  return (
    <span
      className={cn(
        "inline-flex h-7 items-center gap-1.5 rounded-full border bg-muted/40 pl-2.5 pr-1 text-xs",
      )}
      style={tabular ? { fontVariantNumeric: "tabular-nums" } : undefined}
    >
      <span className="text-foreground/80">{label}</span>
      <button
        type="button"
        onClick={onClear}
        className={cn(
          "inline-flex size-5 items-center justify-center rounded-full text-muted-foreground hover:bg-muted hover:text-foreground",
          "active:scale-[0.96]",
        )}
        style={{
          transitionProperty: "background-color, color, transform",
          transitionDuration: "120ms",
          transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
        }}
        aria-label={`Clear ${label} filter`}
      >
        <X aria-hidden className="size-3" />
      </button>
    </span>
  );
}
