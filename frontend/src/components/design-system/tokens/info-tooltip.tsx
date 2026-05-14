"use client";

import { Info } from "lucide-react";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

interface InfoTooltipProps {
  /** Tooltip body — short prose. Newlines are honoured. */
  children: React.ReactNode;
  /** Accessible label. Required because the trigger is icon-only. */
  label: string;
  className?: string;
  /** Tooltip-content alignment. Defaults to top. */
  side?: "top" | "bottom" | "left" | "right";
}

/**
 * Tiny icon-only tooltip used to surface schema-doc field descriptions on
 * the Tokens lens. The trigger is a 12px `Info` glyph that fits inline
 * inside a code block or a field row without dominating the layout.
 *
 * Keep the wording terse — anything longer than one sentence belongs in
 * the family header's prose, not in the tooltip.
 */
export function InfoTooltip({
  children,
  label,
  className,
  side = "top",
}: InfoTooltipProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          className={cn(
            "inline-flex h-3.5 w-3.5 items-center justify-center rounded-sm",
            "text-muted-foreground/70 transition-colors",
            "hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            className,
          )}
        >
          <Info className="h-3 w-3" aria-hidden />
        </button>
      </TooltipTrigger>
      <TooltipContent
        side={side}
        sideOffset={4}
        className="max-w-xs whitespace-pre-line text-xs leading-relaxed"
      >
        {children}
      </TooltipContent>
    </Tooltip>
  );
}
