"use client";

import { useState } from "react";
import { ChevronRight, Wrench } from "lucide-react";
import { cn } from "@/lib/utils";

export function ToolCallBlock({ call }: { call: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  const name = String(call.tool_name || call.name || "tool");
  return (
    <div className="rounded-md border border-[#d6ddd4] bg-[#eef2ed] text-xs">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-[#424b44]"
        onClick={() => setOpen((value) => !value)}
      >
        <ChevronRight className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-90")} />
        <Wrench className="h-3.5 w-3.5" />
        <span className="font-medium">{name}</span>
      </button>
      {open && (
        <pre className="max-h-48 overflow-auto border-t border-[#d6ddd4] p-2 text-[11px] leading-5 text-[#58645c]">
          {JSON.stringify(call, null, 2)}
        </pre>
      )}
    </div>
  );
}
