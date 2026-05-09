"use client";

import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

const MODELS = [
  { id: "anthropic/claude-sonnet-4.5", label: "Claude Sonnet" },
  { id: "openai/gpt-5.5", label: "GPT-5.5" },
  { id: "openai/gpt-5.4", label: "GPT-5.4" },
  { id: "openai/gpt-5.4-mini", label: "GPT-5.4 Mini" },
];

const EFFORTS = ["low", "medium", "high"] as const;

export type ReasoningEffort = (typeof EFFORTS)[number];

export function ModelReasoningPicker({
  model,
  reasoningEffort,
  onModelChange,
  onReasoningEffortChange,
}: {
  model: string;
  reasoningEffort: ReasoningEffort;
  onModelChange: (model: string) => void;
  onReasoningEffortChange: (effort: ReasoningEffort) => void;
}) {
  const activeModel = MODELS.find((entry) => entry.id === model) || MODELS[0];
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-8 shrink-0 gap-1 px-2 text-xs text-muted-foreground hover:bg-accent hover:text-accent-foreground"
          aria-label="Model and reasoning"
        >
          {activeModel.label.replace("Claude ", "")} · {reasoningEffort}
          <ChevronDown className="h-3.5 w-3.5" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 p-2" align="start">
        <div className="space-y-3">
          <div className="grid gap-1">
            {MODELS.map((entry) => (
              <button
                key={entry.id}
                type="button"
                className={cn(
                  "rounded-md px-2 py-2 text-left text-sm text-foreground hover:bg-accent hover:text-accent-foreground",
                  entry.id === model && "bg-accent font-medium text-accent-foreground"
                )}
                onClick={() => onModelChange(entry.id)}
              >
                {entry.label}
              </button>
            ))}
          </div>
          <div className="grid grid-cols-3 gap-1">
            {EFFORTS.map((effort) => (
              <button
                key={effort}
                type="button"
                className={cn(
                  "rounded-md border px-2 py-1.5 text-xs capitalize text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                  effort === reasoningEffort &&
                    "border-foreground/40 bg-accent text-foreground"
                )}
                onClick={() => onReasoningEffortChange(effort)}
              >
                {effort}
              </button>
            ))}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}
