"use client";

import * as React from "react";
import { Columns3 } from "lucide-react";
import type { Table } from "@tanstack/react-table";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

interface Props<TData> {
  table: Table<TData>;
  labels?: Record<string, string>;
}

const EMPTY_LABELS: Record<string, string> = {};

export function ColumnVisibility<TData>({ table, labels = EMPTY_LABELS }: Props<TData>) {
  const hidableCols = table
    .getAllLeafColumns()
    .filter((c) => c.getCanHide());

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          data-testid="column-visibility-trigger"
        >
          <Columns3 className="size-3.5" aria-hidden />
          <span className="ml-1.5">Columns</span>
        </Button>
      </PopoverTrigger>
      <PopoverContent
        className="w-56 p-2"
        align="end"
        data-testid="column-visibility-popover"
      >
        <div className="px-2 py-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">
          Toggle columns
        </div>
        <div className="flex flex-col gap-0.5">
          {hidableCols.map((col) => {
            const id = col.id;
            const label = labels[id] ?? id;
            return (
              <label
                key={id}
                className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-accent"
              >
                <Checkbox
                  checked={col.getIsVisible()}
                  onCheckedChange={(v) => col.toggleVisibility(Boolean(v))}
                  data-testid={`column-toggle-${id}`}
                />
                <span>{label}</span>
              </label>
            );
          })}
        </div>
      </PopoverContent>
    </Popover>
  );
}
