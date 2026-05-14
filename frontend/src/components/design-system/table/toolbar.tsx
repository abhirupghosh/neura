"use client";

import * as React from "react";
import { Download, Rows3, Rows4, Search } from "lucide-react";
import type { Table as TanstackTable } from "@tanstack/react-table";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

import { ColumnVisibility } from "./column-visibility";

export type Density = "compact" | "comfortable";

interface Props<TData> {
  table: TanstackTable<TData>;
  globalFilter: string;
  onGlobalFilterChange: (v: string) => void;
  density: Density;
  onDensityChange: (d: Density) => void;
  columnLabels: Record<string, string>;
  onExportClick: () => void;
}

export function TableToolbar<TData>({
  table,
  globalFilter,
  onGlobalFilterChange,
  density,
  onDensityChange,
  columnLabels,
  onExportClick,
}: Props<TData>) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative w-64">
        <Search
          className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground"
          aria-hidden
        />
        <Input
          value={globalFilter}
          onChange={(e) => onGlobalFilterChange(e.target.value)}
          placeholder="Search all columns…"
          className="h-8 pl-8 text-sm"
          data-testid="table-global-search"
        />
      </div>

      <div className="ml-auto flex items-center gap-2">
        <div
          className="inline-flex overflow-hidden rounded-md border"
          role="group"
          aria-label="Row density"
        >
          <button
            type="button"
            className={cn(
              "inline-flex items-center gap-1 px-2 py-1 text-xs",
              density === "compact"
                ? "bg-accent text-foreground"
                : "text-muted-foreground hover:bg-accent/50"
            )}
            onClick={() => onDensityChange("compact")}
            aria-pressed={density === "compact"}
            data-testid="density-compact"
          >
            <Rows4 className="size-3" aria-hidden />
            Compact
          </button>
          <button
            type="button"
            className={cn(
              "inline-flex items-center gap-1 border-l px-2 py-1 text-xs",
              density === "comfortable"
                ? "bg-accent text-foreground"
                : "text-muted-foreground hover:bg-accent/50"
            )}
            onClick={() => onDensityChange("comfortable")}
            aria-pressed={density === "comfortable"}
            data-testid="density-comfortable"
          >
            <Rows3 className="size-3" aria-hidden />
            Comfortable
          </button>
        </div>

        <ColumnVisibility table={table} labels={columnLabels} />

        <Button
          variant="outline"
          size="sm"
          onClick={onExportClick}
          data-testid="table-export-csv"
        >
          <Download className="size-3.5" aria-hidden />
          <span className="ml-1.5">Export CSV</span>
        </Button>
      </div>
    </div>
  );
}
