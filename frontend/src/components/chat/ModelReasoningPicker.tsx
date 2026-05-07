"use client";

import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";

export function ModelReasoningPicker() {
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-8 shrink-0 gap-1 px-2 text-xs text-slate-700 hover:bg-slate-100"
      aria-label="Model and reasoning"
    >
      Sonnet · medium
      <ChevronDown className="h-3.5 w-3.5" />
    </Button>
  );
}
