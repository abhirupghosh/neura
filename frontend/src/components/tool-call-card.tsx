"use client";

import { useState } from "react";
import { ChevronDown, ChevronRight, Wrench } from "lucide-react";
import { cn } from "@/lib/utils";
import type { ToolCallEvent, ToolResultEvent } from "@/lib/types";

interface ToolCallCardProps {
  call: ToolCallEvent;
  result?: ToolResultEvent;
}

export function ToolCallCard({ call, result }: ToolCallCardProps) {
  const [open, setOpen] = useState(false);

  return (
    <div className="rounded-md border bg-muted/50 text-sm">
      <button
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted/80 transition-colors"
        onClick={() => setOpen(!open)}
      >
        {open ? (
          <ChevronDown className="h-3 w-3 shrink-0" />
        ) : (
          <ChevronRight className="h-3 w-3 shrink-0" />
        )}
        <Wrench className="h-3 w-3 shrink-0 text-muted-foreground" />
        <span className="font-mono text-xs font-medium">{call.tool_name}</span>
        <span className="truncate text-xs text-muted-foreground">
          {call.input}
        </span>
      </button>
      {open && (
        <div className="border-t px-3 py-2 space-y-2">
          <div>
            <p className="text-xs font-medium text-muted-foreground mb-1">
              Input
            </p>
            <pre className="text-xs whitespace-pre-wrap font-mono bg-background rounded p-2 overflow-x-auto">
              {call.input}
            </pre>
          </div>
          {result && (
            <div>
              <p className="text-xs font-medium text-muted-foreground mb-1">
                Output
              </p>
              <pre className="text-xs whitespace-pre-wrap font-mono bg-background rounded p-2 overflow-x-auto max-h-48 overflow-y-auto">
                {result.output}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
