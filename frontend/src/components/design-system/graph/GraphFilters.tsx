"use client";

import { Search, X } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import {
  ROW_ORDER,
  KIND_LABEL,
  STATUS_VALUES,
  type DesignStatus,
  type EntityKind,
} from "./types";
import { KIND_FILL, STATUS_COLOR, STATUS_LABEL } from "./palette";

interface Props {
  visibleKinds: Set<EntityKind>;
  onToggleKind: (kind: EntityKind) => void;
  visibleStatuses: Set<DesignStatus>;
  onToggleStatus: (status: DesignStatus) => void;
  searchQuery: string;
  onSearchChange: (q: string) => void;
}

/**
 * Top-right overlay. Three groups of controls:
 *   1. Row visibility toggles (one chip per EntityKind)
 *   2. Status toggles (ready / in-review / draft / deprecated)
 *   3. Free-text search (highlights matching nodes, drives dimming)
 *
 * The search input is uncontrolled in shape (the parent owns the query) so
 * the e2e test can drive it via the `data-testid="graph-search"` selector.
 */
export function GraphFilters({
  visibleKinds,
  onToggleKind,
  visibleStatuses,
  onToggleStatus,
  searchQuery,
  onSearchChange,
}: Props) {
  return (
    <div
      data-testid="graph-filters"
      className="absolute right-4 top-4 z-10 w-72 space-y-3 rounded-lg border bg-background/90 p-3 text-xs shadow-sm backdrop-blur"
    >
      <div className="space-y-1.5">
        <label
          className="block font-semibold uppercase tracking-wide opacity-70"
          htmlFor="graph-search"
        >
          Search
        </label>
        <div className="relative">
          <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 opacity-60" />
          <Input
            id="graph-search"
            data-testid="graph-search"
            value={searchQuery}
            placeholder="slug, name, category…"
            onChange={(e) => onSearchChange(e.target.value)}
            className="h-8 pl-7 pr-7 text-xs"
          />
          {searchQuery && (
            <button
              type="button"
              aria-label="Clear search"
              onClick={() => onSearchChange("")}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-full p-0.5 hover:bg-accent"
            >
              <X className="size-3" />
            </button>
          )}
        </div>
      </div>

      <div className="space-y-1.5">
        <div className="font-semibold uppercase tracking-wide opacity-70">
          Rows
        </div>
        <div className="flex flex-wrap gap-1.5">
          {ROW_ORDER.slice()
            .reverse()
            .map((kind) => {
              const active = visibleKinds.has(kind);
              return (
                <button
                  key={kind}
                  type="button"
                  data-testid={`graph-row-toggle-${kind}`}
                  data-active={active}
                  onClick={() => onToggleKind(kind)}
                  aria-pressed={active}
                  className={
                    "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition-all " +
                    (active
                      ? "border-transparent bg-foreground/90 text-background"
                      : "border-border bg-background opacity-60 hover:opacity-100")
                  }
                >
                  <span
                    className="inline-block size-2 rounded-full"
                    style={{ backgroundColor: KIND_FILL[kind] }}
                  />
                  {KIND_LABEL[kind]}
                </button>
              );
            })}
        </div>
      </div>

      <div className="space-y-1.5">
        <div className="font-semibold uppercase tracking-wide opacity-70">
          Status
        </div>
        <div className="flex flex-wrap gap-1.5">
          {STATUS_VALUES.map((status) => {
            const active = visibleStatuses.has(status);
            return (
              <button
                key={status}
                type="button"
                data-testid={`graph-status-toggle-${status}`}
                data-active={active}
                onClick={() => onToggleStatus(status)}
                aria-pressed={active}
                className={
                  "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition-all " +
                  (active
                    ? "border-transparent bg-foreground/90 text-background"
                    : "border-border bg-background opacity-60 hover:opacity-100")
                }
              >
                <span
                  className="inline-block size-2 rounded-full"
                  style={{ backgroundColor: STATUS_COLOR[status] }}
                />
                {STATUS_LABEL[status]}
              </button>
            );
          })}
        </div>
      </div>

      {(searchQuery ||
        visibleKinds.size < ROW_ORDER.length ||
        visibleStatuses.size < STATUS_VALUES.length) && (
        <Button
          variant="ghost"
          size="sm"
          className="h-7 w-full text-[11px]"
          onClick={() => {
            onSearchChange("");
            ROW_ORDER.forEach((k) => {
              if (!visibleKinds.has(k)) onToggleKind(k);
            });
            STATUS_VALUES.forEach((s) => {
              if (!visibleStatuses.has(s)) onToggleStatus(s);
            });
          }}
        >
          Reset filters
        </Button>
      )}
    </div>
  );
}
