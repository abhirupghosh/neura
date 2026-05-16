"use client";

import { AudioLines } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

export function VoiceModePlaceholder() {
  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="h-9 w-9 shrink-0 opacity-60 md:h-8 md:w-8"
            disabled
            aria-label="Voice mode"
          >
            <AudioLines className="h-4 w-4" />
          </Button>
        </TooltipTrigger>
        <TooltipContent>Voice mode coming soon.</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}
