"use client";

import { Check, ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

interface PickerProps<T extends string> {
  label: string;
  value: T;
  options: readonly T[];
  optionLabel: (v: T) => string;
  onChange: (next: T) => void;
  className?: string;
}

/** Labelled single-select dropdown (same shape as the analytics composer's). */
export function Picker<T extends string>({
  label,
  value,
  options,
  optionLabel,
  onChange,
  className,
}: PickerProps<T>) {
  return (
    <div className={cn("flex min-w-0 items-center gap-2", className)}>
      <span className="shrink-0 text-xs text-muted-foreground">{label}</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            aria-label={`${label}: ${optionLabel(value)}`}
            className="h-9 max-w-56 justify-between gap-2 px-3 text-sm active:scale-[0.96] transition-[transform,background-color,border-color] duration-150"
          >
            <span className="truncate font-medium">{optionLabel(value)}</span>
            <ChevronDown aria-hidden className="size-3.5 opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="max-h-80 min-w-44 overflow-y-auto">
          {options.map((opt) => (
            <DropdownMenuItem
              key={opt}
              onClick={() => onChange(opt)}
              className="flex items-center justify-between gap-3 text-sm"
            >
              <span className="truncate">{optionLabel(opt)}</span>
              {opt === value ? <Check aria-hidden className="size-3.5 text-foreground/70" /> : null}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

interface SegmentedProps<T extends string> {
  label: string;
  value: T;
  options: readonly T[];
  optionLabel: (v: T) => string;
  onChange: (next: T) => void;
}

export function Segmented<T extends string>({
  label,
  value,
  options,
  optionLabel,
  onChange,
}: SegmentedProps<T>) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="shrink-0 text-xs text-muted-foreground">{label}</span>
      <div role="group" aria-label={label} className="inline-flex h-8 items-center rounded-md border p-0.5">
        {options.map((opt) => {
          const active = opt === value;
          return (
            <button
              key={opt}
              type="button"
              aria-pressed={active}
              aria-label={optionLabel(opt)}
              onClick={() => onChange(opt)}
              className={cn(
                "h-full rounded px-2.5 text-sm font-medium whitespace-nowrap",
                active
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:bg-accent hover:text-foreground",
              )}
            >
              {optionLabel(opt)}
            </button>
          );
        })}
      </div>
    </div>
  );
}
