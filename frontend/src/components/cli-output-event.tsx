"use client";

import { useState } from "react";
import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import { ChevronDown, ChevronRight, FileCode, Terminal, CheckCircle, XCircle, Lightbulb } from "lucide-react";
import { cn } from "@/lib/utils";
import type { CLIOutputEvent } from "@/lib/types";

interface CLIOutputEventProps {
  event: CLIOutputEvent;
}

export function CLIOutputEventItem({ event }: CLIOutputEventProps) {
  if (event.type === "stdout") {
    return (
      <pre className="text-xs font-mono whitespace-pre-wrap text-foreground/80 px-3 py-0.5">
        {String(event.data)}
      </pre>
    );
  }

  if (event.type === "stderr") {
    return (
      <pre className="text-xs font-mono whitespace-pre-wrap text-surface-error-foreground px-3 py-0.5">
        {String(event.data)}
      </pre>
    );
  }

  if (event.type === "exit") {
    const exitCode = Number(event.data);
    return (
      <div className="flex items-center gap-2 px-3 py-2 text-xs border-t mt-2">
        {exitCode === 0 ? (
          <CheckCircle className="size-3.5 text-surface-success-foreground" />
        ) : (
          <XCircle className="size-3.5 text-destructive" />
        )}
        <span className="text-muted-foreground">
          Process exited with code <span className="font-mono font-medium">{exitCode}</span>
        </span>
      </div>
    );
  }

  // type === "json" — route by data.type
  const d = event.data as Record<string, unknown>;
  const dataType = d.type as string | undefined;

  // Hide CLI-specific protocol events that are just noise
  const HIDDEN_TYPES = new Set([
    "rate_limit_event", "eos", "input_tokens", "output_tokens",
    "hook_started", "hook_completed",
  ]);
  if (dataType && HIDDEN_TYPES.has(dataType)) return null;

  if (dataType === "assistant") {
    return <AssistantEvent data={d} eventTimestamp={event.timestamp} />;
  }

  if (dataType === "user") {
    return <UserEvent data={d} eventTimestamp={event.timestamp} />;
  }

  if (dataType === "result") {
    return <ResultEvent data={d} />;
  }

  if (dataType === "system") {
    if (d.subtype !== "init") return null;
    return (
      <div className="text-xs text-muted-foreground px-3 py-1 italic">
        Session initialized
        {d.session_id ? ` (${String(d.session_id).slice(0, 8)}...)` : ""}
      </div>
    );
  }

  // Codex: exec_command_begin / exec_command_end
  if (dataType === "exec_command_begin" || dataType === "exec_command_end") {
    return <ExecCommandEvent data={d} />;
  }

  // Codex: patch_apply
  if (dataType === "patch_apply") {
    return <PatchApplyEvent data={d} />;
  }

  // Fallback for unknown json event types
  return (
    <pre className="text-xs font-mono whitespace-pre-wrap text-muted-foreground px-3 py-1">
      {JSON.stringify(d, null, 2)}
    </pre>
  );
}

// ---- Sub-components for json event types ----

function AssistantEvent({
  data,
  eventTimestamp,
}: {
  data: Record<string, unknown>;
  eventTimestamp: number;
}) {
  // Claude stream-json nests content under data.message.content;
  // fall back to data.content for backwards compatibility.
  const msg = data.message as Record<string, unknown> | undefined;
  const content = (msg?.content ?? data.content) as Array<Record<string, unknown>> | undefined;
  if (!content || !Array.isArray(content)) {
    // Simple text message (string in data.message or data.message.content)
    const textMsg = typeof data.message === "string" ? data.message : undefined;
    if (textMsg) {
      return (
        <div className="px-3 py-2">
          <Streamdown
            className="prose prose-sm max-w-none dark:prose-invert [&_pre]:bg-muted [&_pre]:rounded [&_pre]:p-3 [&_code]:text-xs"
            plugins={{ code }}
          >
            {textMsg}
          </Streamdown>
        </div>
      );
    }
    return null;
  }

  const contentKey = createStableListKey((block: Record<string, unknown>) =>
    cliContentBlockKey("assistant", block, eventTimestamp)
  );

  return (
    <div className="space-y-2">
      {content.map((block) => {
        const key = contentKey(block);
        if (block.type === "text") {
          return (
            <div key={key} className="px-3 py-2">
              <Streamdown
                className="prose prose-sm max-w-none dark:prose-invert [&_pre]:bg-muted [&_pre]:rounded [&_pre]:p-3 [&_code]:text-xs"
                plugins={{ code }}
              >
                {String(block.text || "")}
              </Streamdown>
            </div>
          );
        }
        if (block.type === "thinking") {
          return <ThinkingBlock key={key} text={String(block.thinking || "")} />;
        }
        if (block.type === "tool_use") {
          return <ToolUseBlock key={key} block={block} />;
        }
        return null;
      })}
    </div>
  );
}

function ToolUseBlock({ block }: { block: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  const name = String(block.name || "tool");
  const input = block.input;
  const inputStr =
    typeof input === "string" ? input : JSON.stringify(input, null, 2);

  return (
    <div className="rounded-md border bg-muted/50 text-sm mx-3">
      <button type="button"
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted/80 transition-colors"
        onClick={() => setOpen(!open)}
      >
        {open ? (
          <ChevronDown className="size-3 shrink-0" />
        ) : (
          <ChevronRight className="size-3 shrink-0" />
        )}
        <Terminal className="size-3 shrink-0 text-muted-foreground" />
        <span className="font-mono text-xs font-medium">{name}</span>
      </button>
      {open && (
        <div className="border-t px-3 py-2">
          <p className="text-xs font-medium text-muted-foreground mb-1">Input</p>
          <pre className="text-xs whitespace-pre-wrap font-mono bg-background rounded p-2 overflow-x-auto max-h-48 overflow-y-auto">
            {inputStr}
          </pre>
        </div>
      )}
    </div>
  );
}

function ThinkingBlock({ text }: { text: string }) {
  const [open, setOpen] = useState(false);

  if (!text) return null;

  return (
    <div className="rounded-md border bg-muted/50 text-sm mx-3">
      <button type="button"
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted/80 transition-colors"
        onClick={() => setOpen(!open)}
      >
        {open ? (
          <ChevronDown className="size-3 shrink-0" />
        ) : (
          <ChevronRight className="size-3 shrink-0" />
        )}
        <Lightbulb className="size-3 shrink-0 text-surface-warning-foreground" />
        <span className="text-xs font-medium text-muted-foreground">Thinking</span>
      </button>
      {open && (
        <div className="border-t px-3 py-2">
          <p className="text-xs italic text-muted-foreground whitespace-pre-wrap">{text}</p>
        </div>
      )}
    </div>
  );
}

function UserEvent({
  data,
  eventTimestamp,
}: {
  data: Record<string, unknown>;
  eventTimestamp: number;
}) {
  // Claude stream-json nests content under data.message.content;
  // fall back to data.content for backwards compatibility.
  const msg = data.message as Record<string, unknown> | undefined;
  const content = (msg?.content ?? data.content) as Array<Record<string, unknown>> | undefined;
  if (!content || !Array.isArray(content)) return null;

  const contentKey = createStableListKey((block: Record<string, unknown>) =>
    cliContentBlockKey("user", block, eventTimestamp)
  );

  return (
    <div className="space-y-2">
      {content.map((block) => {
        if (block.type === "tool_result") {
          return <ToolResultBlock key={contentKey(block)} block={block} />;
        }
        return null;
      })}
    </div>
  );
}

function ToolResultBlock({ block }: { block: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  const toolUseId = String(block.tool_use_id || "");
  const isError = block.is_error === true;
  const content = block.content;
  const contentStr =
    typeof content === "string"
      ? content
      : JSON.stringify(content, null, 2);

  return (
    <div
      className={cn(
        "rounded-md border text-sm mx-3",
        isError ? "border-surface-error-border bg-surface-error" : "bg-muted/30"
      )}
    >
      <button type="button"
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted/80 transition-colors"
        onClick={() => setOpen(!open)}
      >
        {open ? (
          <ChevronDown className="size-3 shrink-0" />
        ) : (
          <ChevronRight className="size-3 shrink-0" />
        )}
        <span className="text-xs text-muted-foreground">
          {isError ? "Tool error" : "Tool result"}
          {toolUseId && ` (${toolUseId.slice(0, 8)})`}
        </span>
      </button>
      {open && (
        <div className="border-t px-3 py-2">
          <pre className="text-xs whitespace-pre-wrap font-mono bg-background rounded p-2 overflow-x-auto max-h-48 overflow-y-auto">
            {contentStr}
          </pre>
        </div>
      )}
    </div>
  );
}

function ResultEvent({ data }: { data: Record<string, unknown> }) {
  const isError = data.is_error === true;
  const costUsd = data.cost_usd as number | undefined;
  const durationMs = data.duration_ms as number | undefined;
  const result = data.result as string | undefined;

  return (
    <div
      className={cn(
        "rounded-md border mx-3 px-3 py-2 text-xs",
        isError ? "border-surface-error-border bg-surface-error" : "border-surface-success-border bg-surface-success"
      )}
    >
      <div className="flex items-center gap-2 mb-1">
        {isError ? (
          <XCircle className="size-3.5 text-destructive" />
        ) : (
          <CheckCircle className="size-3.5 text-surface-success-foreground" />
        )}
        <span className="font-medium">{isError ? "Completed with error" : "Completed"}</span>
      </div>
      <div className="flex gap-4 text-muted-foreground">
        {costUsd != null && <span>Cost: ${costUsd.toFixed(4)}</span>}
        {durationMs != null && <span>Duration: {(durationMs / 1000).toFixed(1)}s</span>}
      </div>
      {result && (
        <div className="mt-2">
          <Streamdown
            className="prose prose-sm max-w-none dark:prose-invert [&_pre]:bg-muted [&_pre]:rounded [&_pre]:p-3 [&_code]:text-xs"
            plugins={{ code }}
          >
            {result}
          </Streamdown>
        </div>
      )}
    </div>
  );
}

function ExecCommandEvent({ data }: { data: Record<string, unknown> }) {
  const command = String(data.command || data.cmd || "");
  const output = data.output as string | undefined;
  const isBegin = data.type === "exec_command_begin";

  return (
    <div className="rounded-md border bg-muted/50 mx-3 px-3 py-2 text-xs">
      <div className="flex items-center gap-2 mb-1">
        <Terminal className="size-3 text-muted-foreground" />
        <span className="font-mono font-medium">{isBegin ? "Running:" : "Completed:"}</span>
        <code className="font-mono text-foreground">{command}</code>
      </div>
      {output && (
        <pre className="font-mono whitespace-pre-wrap bg-background rounded p-2 mt-1 max-h-48 overflow-y-auto">
          {output}
        </pre>
      )}
    </div>
  );
}

function PatchApplyEvent({ data }: { data: Record<string, unknown> }) {
  const files = (data.files || data.paths || []) as string[];
  const fileKey = createStableListKey((file: string) => `file-${file}`);

  return (
    <div className="rounded-md border bg-muted/50 mx-3 px-3 py-2 text-xs">
      <div className="flex items-center gap-2 mb-1">
        <FileCode className="size-3 text-muted-foreground" />
        <span className="font-medium">Files changed</span>
      </div>
      {files.length > 0 ? (
        <ul className="space-y-0.5 text-muted-foreground">
          {files.map((f) => (
            <li key={fileKey(f)} className="font-mono truncate">{String(f)}</li>
          ))}
        </ul>
      ) : (
        <pre className="font-mono whitespace-pre-wrap bg-background rounded p-2 mt-1 max-h-48 overflow-y-auto">
          {JSON.stringify(data, null, 2)}
        </pre>
      )}
    </div>
  );
}

function cliContentBlockKey(
  role: "assistant" | "user",
  block: Record<string, unknown>,
  eventTimestamp: number
): string {
  const blockType = stringField(block, "type") || "block";
  const explicitId =
    stringField(block, "id") ||
    stringField(block, "tool_use_id") ||
    stringField(block, "call_id");
  if (explicitId) return `${role}-${blockType}-${explicitId}`;

  const name = stringField(block, "name") || stringField(block, "tool_name");
  return `${role}-${blockType}-${eventTimestamp}-${name || stableHash(block)}`;
}

function createStableListKey<T>(
  getBaseKey: (value: T) => string
): (value: T) => string {
  const seen = new Map<string, number>();
  return (value: T) => {
    const baseKey = getBaseKey(value);
    const count = seen.get(baseKey) ?? 0;
    seen.set(baseKey, count + 1);
    return count === 0 ? baseKey : `${baseKey}-${count + 1}`;
  };
}

function stringField(
  value: Record<string, unknown>,
  field: string
): string | null {
  const fieldValue = value[field];
  return typeof fieldValue === "string" && fieldValue.length > 0
    ? fieldValue
    : null;
}

function stableHash(value: unknown): string {
  const serialized = stableSerialize(value);
  let hash = 5381;
  for (let i = 0; i < serialized.length; i += 1) {
    hash = (hash * 33) ^ serialized.charCodeAt(i);
  }
  return (hash >>> 0).toString(36);
}

function stableSerialize(value: unknown): string {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value) ?? String(value);
  }
  if (Array.isArray(value)) return `[${value.map(stableSerialize).join(",")}]`;

  const record = value as Record<string, unknown>;
  return `{${Object.keys(record)
    .sort()
    .map((key) => `${JSON.stringify(key)}:${stableSerialize(record[key])}`)
    .join(",")}}`;
}
