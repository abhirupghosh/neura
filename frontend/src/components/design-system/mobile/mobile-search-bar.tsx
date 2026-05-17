/**
 * Shared mobile search input for the Graph and Table lens mobile card
 * lists. The input keeps a min-height of 44px so it satisfies the
 * iOS Human Interface Guidelines tap-target floor, exposes a clear
 * button when text is present, and surfaces a `data-testid` driven by
 * the caller so multiple instances on the same page can be addressed
 * independently.
 *
 * Phase 16, NEURA-529.
 */
"use client";

import { Search, X } from "lucide-react";

interface MobileSearchBarProps {
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
  /** Stable test id for E2E + component tests. */
  testId: string;
  /** Accessible label for the search input. */
  ariaLabel: string;
}

export function MobileSearchBar({
  value,
  onChange,
  placeholder = "Search",
  testId,
  ariaLabel,
}: MobileSearchBarProps) {
  return (
    <div
      className="relative flex items-center"
      data-testid={`${testId}-wrapper`}
    >
      <Search
        className="pointer-events-none absolute left-3 size-4 text-muted-foreground"
        aria-hidden
      />
      <input
        type="search"
        inputMode="search"
        autoComplete="off"
        spellCheck={false}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        aria-label={ariaLabel}
        data-testid={testId}
        className="h-11 w-full rounded-md border border-input bg-background pl-9 pr-10 text-base text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      />
      {value ? (
        <button
          type="button"
          onClick={() => onChange("")}
          aria-label="Clear search"
          data-testid={`${testId}-clear`}
          className="absolute right-2 flex size-7 items-center justify-center rounded-sm text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" aria-hidden />
        </button>
      ) : null}
    </div>
  );
}
