"use client";

import { useState } from "react";
import { ChevronRight, Wrench } from "lucide-react";
import { cn } from "@/lib/utils";

export function ToolCallBlock({ call }: { call: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  const name = String(call.tool_name || call.name || "tool");
  return (
    <div className="rounded-md border bg-muted text-xs">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-foreground"
        onClick={() => setOpen((value) => !value)}
      >
        <ChevronRight className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-90")} />
        <Wrench className="h-3.5 w-3.5" />
        <span className="font-medium">{name}</span>
      </button>
      {open && (
        <pre className="max-h-48 overflow-auto border-t p-2 text-[11px] leading-5 text-muted-foreground">
          {JSON.stringify(call, null, 2)}
        </pre>
      )}
    </div>
  );
}
