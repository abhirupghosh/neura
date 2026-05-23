"use client";

/**
 * Small "from #N" pill rendered on the file tree row and each diff file
 * header for files that originated in a parent PR (Phase 9 of NEURA-500).
 *
 * Intentionally a pure presentational component. The originating-PR
 * map is computed once at the page root via `useOriginatingPRFiles`
 * and passed down — keeps this component cheap and the wiring
 * inspectable.
 */

import { GitBranch } from "lucide-react";

import { cn } from "@/lib/utils";

interface PROriginatingPillProps {
  prNumber: number;
  className?: string;
  size?: "xs" | "sm";
}

export function PROriginatingPill({
  prNumber,
  className,
  size = "xs",
}: PROriginatingPillProps) {
  return (
    <span
      data-testid={`pr-originating-pill-${prNumber}`}
      title={`This file's first change in the stack came from #${prNumber}`}
      className={cn(
        "inline-flex items-center gap-0.5 rounded border border-surface-info-border bg-surface-info/40 px-1 font-mono text-surface-info-foreground",
        size === "xs" ? "py-0 text-[9px]" : "py-0.5 text-[10px]",
        className
      )}
    >
      <GitBranch className="size-2.5 shrink-0" aria-hidden />
      from #{prNumber}
    </span>
  );
}
