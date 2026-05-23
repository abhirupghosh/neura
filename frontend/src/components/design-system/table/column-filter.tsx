"use client";

import * as React from "react";
import type { Column } from "@tanstack/react-table";
import { ChevronDown, Filter } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

interface TextFilterProps<TData> {
  column: Column<TData, unknown>;
  placeholder?: string;
}

export function TextColumnFilter<TData>({
  column,
  placeholder,
}: TextFilterProps<TData>) {
  const value = (column.getFilterValue() as string | undefined) ?? "";
  return (
    <Input
      value={value}
      onChange={(e) => column.setFilterValue(e.target.value || undefined)}
      placeholder={placeholder ?? "Filter…"}
      className="h-7 text-xs"
      data-testid={`filter-text-${column.id}`}
    />
  );
}

interface MultiFilterProps<TData> {
  column: Column<TData, unknown>;
  options: { value: string; label: string }[];
  label: string;
}

export function MultiSelectColumnFilter<TData>({
  column,
  options,
  label,
}: MultiFilterProps<TData>) {
  const raw = column.getFilterValue() as string[] | undefined;
  const selected = raw ?? [];

  function toggle(value: string) {
    const next = selected.includes(value)
      ? selected.filter((v) => v !== value)
      : [...selected, value];
    column.setFilterValue(next.length ? next : undefined);
  }

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          className="h-7 text-xs font-normal"
          data-testid={`filter-multi-${column.id}`}
        >
          <Filter className="mr-1 size-3" aria-hidden />
          {selected.length
            ? `${label} (${selected.length})`
            : `Filter ${label.toLowerCase()}`}
          <ChevronDown className="ml-1 size-3 opacity-50" aria-hidden />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-48 p-2" align="start">
        <div className="flex flex-col gap-0.5">
          {options.map((opt) => (
            <label
              key={opt.value}
              className="flex cursor-pointer items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-accent"
            >
              <Checkbox
                checked={selected.includes(opt.value)}
                onCheckedChange={() => toggle(opt.value)}
                data-testid={`filter-option-${column.id}-${opt.value}`}
              />
              <span>{opt.label}</span>
            </label>
          ))}
          {selected.length ? (
            <button
              type="button"
              className="mt-1 rounded-sm px-2 py-1 text-left text-xs text-muted-foreground hover:bg-accent"
              onClick={() => column.setFilterValue(undefined)}
            >
              Clear
            </button>
          ) : null}
        </div>
      </PopoverContent>
    </Popover>
  );
}
