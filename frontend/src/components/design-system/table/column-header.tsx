"use client";

import * as React from "react";
import {
  ArrowDownAZ,
  ArrowUpAZ,
  ArrowUpDown,
  HelpCircle,
} from "lucide-react";
import type { Column } from "@tanstack/react-table";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { fieldDoc } from "./schema-docs";

interface Props<TData> {
  column: Column<TData, unknown>;
  entity: string;
  fieldKey: string;
  label: string;
  sortable?: boolean;
}

export function TableColumnHeader<TData>({
  column,
  entity,
  fieldKey,
  label,
  sortable = true,
}: Props<TData>) {
  const doc = fieldDoc(entity, fieldKey);
  const sorted = column.getIsSorted();

  return (
    <div className="flex items-center gap-1.5">
      <button
        type="button"
        onClick={
          sortable ? () => column.toggleSorting(sorted === "asc") : undefined
        }
        disabled={!sortable}
        className={cn(
          "inline-flex items-center gap-1 text-xs font-medium uppercase tracking-wide text-muted-foreground hover:text-foreground",
          "disabled:cursor-default disabled:hover:text-muted-foreground",
          sorted ? "text-foreground" : ""
        )}
        aria-label={
          sortable
            ? `Sort by ${label}, currently ${sorted || "unsorted"}`
            : label
        }
        data-testid={`column-header-${fieldKey}`}
      >
        <span>{label}</span>
        {sortable ? (
          sorted === "asc" ? (
            <ArrowDownAZ className="size-3" aria-hidden />
          ) : sorted === "desc" ? (
            <ArrowUpAZ className="size-3" aria-hidden />
          ) : (
            <ArrowUpDown className="size-3 opacity-40" aria-hidden />
          )
        ) : null}
      </button>
      {doc ? (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              className="text-muted-foreground/60 hover:text-foreground"
              aria-label={`What is ${label}?`}
              data-testid={`column-info-${fieldKey}`}
            >
              <HelpCircle className="size-3" aria-hidden />
            </button>
          </TooltipTrigger>
          <TooltipContent className="max-w-xs" side="top">
            <div className="space-y-1">
              <div className="font-medium">{doc.label}</div>
              <p className="text-xs opacity-80">{doc.description}</p>
              {doc.example ? (
                <p className="text-xs opacity-60">
                  e.g. <code className="font-mono">{doc.example}</code>
                </p>
              ) : null}
            </div>
          </TooltipContent>
        </Tooltip>
      ) : null}
    </div>
  );
}
