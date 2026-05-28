"use client";

import { useState } from "react";
import { ChevronRight, Wrench } from "lucide-react";
import { cn } from "@/lib/utils";
import type { ContentBlock } from "@/lib/api";

type MergedToolCall = Extract<ContentBlock, { type: "tool_call" }>;

/**
 * Render a single tool invocation as a collapsible block.
 *
 * Two call shapes are supported:
 *
 *   - **Merged** (``content_blocks`` path): a
 *     ``{ type: "tool_call", tool_name, arguments, result, error }``
 *     block, where a ``tool.start`` and its matching ``tool.result``
 *     have already been combined. Renders tool name + arguments +
 *     result/error in separate sections.
 *   - **Flat** (legacy fallback / grounding path): a raw
 *     ``Record<string, unknown>`` — either a ``tool.start`` or a
 *     ``tool.result`` SSE event. Rendered as a pretty-printed JSON
 *     dump, preserving the previous behavior for the
 *     ``message.tool_calls`` callers.
 *
 * ``defaultOpen`` controls the initial expanded state (automation
 * chats pass ``true`` per ADR-0019 §2 so the evidence trail is visible
 * without a click).
 */
export function ToolCallBlock({
  call,
  defaultOpen = false,
}: {
  call: MergedToolCall | Record<string, unknown>;
  // Automation chats expand tool calls by default — per ADR-0019 §2,
  // tool calls are first-class evidence the user can audit. Regular
  // chats keep the collapsed default to avoid wall-of-tools.
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const merged = isMergedToolCall(call) ? call : null;
  const name = merged
    ? merged.tool_name
    : String((call as Record<string, unknown>).tool_name || (call as Record<string, unknown>).name || "tool");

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
        {merged?.error ? (
          <span className="ml-auto rounded bg-destructive/10 px-1.5 py-0.5 text-[10px] font-medium text-destructive">
            error
          </span>
        ) : null}
      </button>
      {open &&
        (merged ? (
          <div className="space-y-2 border-t p-2">
            <ToolSection label="Arguments" value={merged.arguments} />
            {merged.error ? (
              <ToolSection label="Error" value={merged.error} variant="error" />
            ) : (
              <ToolSection label="Result" value={merged.result} />
            )}
          </div>
        ) : (
          <pre className="max-h-48 overflow-auto border-t p-2 text-[11px] leading-5 text-muted-foreground">
            {JSON.stringify(call, null, 2)}
          </pre>
        ))}
    </div>
  );
}

function isMergedToolCall(
  call: MergedToolCall | Record<string, unknown>
): call is MergedToolCall {
  return (
    typeof call === "object" &&
    call !== null &&
    (call as Record<string, unknown>).type === "tool_call" &&
    "tool_name" in call &&
    "arguments" in call
  );
}

function ToolSection({
  label,
  value,
  variant = "default",
}: {
  label: string;
  value: unknown;
  variant?: "default" | "error";
}) {
  return (
    <div>
      <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <pre
        className={cn(
          "max-h-48 overflow-auto rounded bg-background p-2 text-[11px] leading-5",
          variant === "error" ? "text-destructive" : "text-muted-foreground"
        )}
      >
        {formatValue(value)}
      </pre>
    </div>
  );
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
