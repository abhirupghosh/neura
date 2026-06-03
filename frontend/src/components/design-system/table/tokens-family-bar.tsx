"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

import type { TokenFamily } from "@/lib/design-system/types";

import { TOKEN_FAMILIES } from "./types";

interface Props {
  active: TokenFamily;
  onChange: (f: TokenFamily) => void;
  counts: Partial<Record<TokenFamily, number>>;
}

export function TokensFamilyBar({ active, onChange, counts }: Props) {
  return (
    <div
      className="flex flex-wrap items-center gap-1 rounded-md border bg-muted/30 p-1"
      role="tablist"
      aria-label="Token family"
      data-testid="tokens-family-bar"
    >
      {TOKEN_FAMILIES.map((f) => {
        const isActive = f.id === active;
        const count = counts[f.id] ?? 0;
        return (
          <button type="button"
            key={f.id}
            role="tab"
            aria-selected={isActive}
            onClick={() => onChange(f.id)}
            className={cn(
              "inline-flex items-center gap-1.5 rounded-sm px-2 py-1 text-xs transition-colors",
              isActive
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:text-foreground"
            )}
            data-testid={`tokens-family-${f.id}`}
          >
            <span>{f.label}</span>
            <span
              className={cn(
                "rounded-full px-1.5 py-0.5 text-[10px] font-medium",
                isActive
                  ? "bg-foreground/10 text-foreground"
                  : "bg-muted text-muted-foreground"
              )}
            >
              {count}
            </span>
          </button>
        );
      })}
    </div>
  );
}
