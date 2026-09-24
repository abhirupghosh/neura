"use client";

import { Info } from "lucide-react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

interface Props {
  label: string;
  description?: string;
}

/** Label with a small (i) that reveals the metric definition. */
export function MetricInfo({ label, description }: Props) {
  if (!description) return <span>{label}</span>;
  return (
    <span className="inline-flex min-w-0 items-center gap-1">
      <span className="truncate">{label}</span>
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
