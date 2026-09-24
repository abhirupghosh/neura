"use client";

import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { ProductivityMetricDef } from "@/lib/api/productivity";
import { MAX_TREND_METRICS } from "@/lib/productivity-filters";
import { humanize } from "@/lib/productivity-metrics";

interface Props {
  value: string[];
  catalogue: ProductivityMetricDef[];
  onChange: (next: string[]) => void;
}

/** Multi-select over the `/metrics` catalogue, capped at `MAX_TREND_METRICS`. */
export function MetricPicker({ value, catalogue, onChange }: Props) {
  const labelOf = (key: string) => catalogue.find((m) => m.key === key)?.label ?? humanize(key);
  const summary =
    value.length === 1 ? labelOf(value[0]) : `${value.length} metrics`;
  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="shrink-0 text-xs text-muted-foreground">Metrics</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            aria-label={`Metrics: ${value.map(labelOf).join(", ")}`}
            className="h-9 max-w-64 justify-between gap-2 px-3 text-sm active:scale-[0.96] transition-[transform,background-color,border-color] duration-150"
          >
            <span className="truncate font-medium">{summary}</span>
            <ChevronDown aria-hidden className="size-3.5 opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-96 min-w-64 overflow-y-auto">
          {catalogue.map((m) => {
            const checked = value.includes(m.key);
            return (
              <DropdownMenuCheckboxItem
                key={m.key}
                checked={checked}
                disabled={!checked && value.length >= MAX_TREND_METRICS}
                onCheckedChange={(next: boolean) => {
                  if (next) onChange([...value, m.key]);
                  else if (value.length > 1) onChange(value.filter((k) => k !== m.key));
                }}
                title={m.description}
              >
                {m.label}
              </DropdownMenuCheckboxItem>
            );
          })}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
