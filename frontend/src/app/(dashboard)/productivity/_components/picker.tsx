"use client";

import { Check, ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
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

/** Labelled segmented control over the shared toggle-group. */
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
      <ToggleGroup
        aria-label={label}
        variant="outline"
        size="sm"
        value={[value]}
        onValueChange={(next: unknown[]) => {
          const v = next[0];
          if (typeof v === "string" && v !== value) onChange(v as T);
        }}
      >
        {options.map((opt) => (
          <ToggleGroupItem
            key={opt}
            value={opt}
            aria-label={optionLabel(opt)}
            className="px-2.5 text-xs aria-pressed:bg-foreground aria-pressed:text-background data-[state=on]:bg-foreground data-[state=on]:text-background"
          >
            {optionLabel(opt)}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </div>
  );
}
