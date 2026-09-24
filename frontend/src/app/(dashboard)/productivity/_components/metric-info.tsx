"use client";

import { Info } from "lucide-react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

interface Props {
  label: string;
  description?: string;
  /** Wrap long labels (cards) instead of truncating them (table rows). */
  wrap?: boolean;
}

/** Label with a small (i) that reveals the metric definition. */
export function MetricInfo({ label, description, wrap = false }: Props) {
  if (!description) return <span>{label}</span>;
  return (
    // `max-w-full` bounds the inline-flex box by its container, so the
    // label truncates (or wraps) instead of pushing the (i) out of a
    // narrow card on a phone.
    <span className="inline-flex max-w-full min-w-0 items-center gap-1">
      <span className={wrap ? "min-w-0 [text-wrap:pretty]" : "truncate"}>{label}</span>
      <Tooltip>
        <TooltipTrigger
          aria-label={`About ${label}: ${description}`}
          className="inline-flex size-5 shrink-0 items-center justify-center rounded text-muted-foreground hover:text-foreground"
        >
          <Info aria-hidden className="size-3.5" />
        </TooltipTrigger>
        <TooltipContent className="max-w-64 text-xs">{description}</TooltipContent>
      </Tooltip>
    </span>
  );
}
