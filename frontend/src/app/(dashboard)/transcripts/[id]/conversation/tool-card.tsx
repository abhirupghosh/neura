"use client";

/**
 * One tool call, as one line until you ask for more.
 *
 * The Events view renders a tool call as two rows (the call and its result)
 * in a flat stream; the conversation view folds them into a single collapsed
 * card whose header answers the only question a reader has at a glance —
 * *what did it do, and did it work*. Everything else (arguments, output)
 * lives behind the disclosure.
 *
 * The look is deliberately the app's existing tool-card look
 * (`components/chat/ToolCallBlock`): same border, same `size-3.5` icons, same
 * `ChevronRight` + `rotate-90` affordance. It is not imported because that
 * component's prop type is the chat `ContentBlock`.
 */

import { memo, useId, useMemo, useState } from "react";
import Link from "next/link";
import {
  Bot,
  ChevronRight,
  FileText,
  Globe,
  Monitor,
  Network,
  Pencil,
  Search,
  Terminal,
  Users,
  Wrench,
  type LucideIcon,
} from "lucide-react";

import { cn } from "@/lib/utils";
import type { TelemetryToolClass } from "@/lib/api/telemetry";

import type {
  ConversationBlock,
  ConversationSubagentBlock,
  ConversationToolBlock,
  ConversationToolResult,
} from "./model";
import { asRecord, parseInputSummary, readString, summarizeToolInput } from "./payload";

// ---------------------------------------------------------------------------
// Tool-class presentation
// ---------------------------------------------------------------------------

export interface ToolClassPresentation {
  key: TelemetryToolClass;
  label: string;
  Icon: LucideIcon;
  className: string;
}

/**
 * Icon + tint per tool class, shared by the Events view and the conversation
 * view so a shell call looks like a shell call in both. Moved here from
 * `page.tsx`, where it was module-private as `TOOL_CLASSES`.
 */
export const TOOL_CLASS_PRESENTATION: Record<TelemetryToolClass, ToolClassPresentation> = {
  shell: {
    key: "shell",
    label: "Shell",
    Icon: Terminal,
    className:
      "border-surface-success-border bg-surface-success text-surface-success-foreground",
  },
  file_read: {
    key: "file_read",
    label: "File read",
    Icon: FileText,
    className: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  file_edit: {
    key: "file_edit",
    label: "File edit",
    Icon: Pencil,
    className:
      "border-surface-warning-border bg-surface-warning text-surface-warning-foreground",
  },
  file_write: {
    key: "file_write",
    label: "File write",
    Icon: Pencil,
    className: "border-surface-error-border bg-surface-error text-surface-error-foreground",
  },
  search: {
    key: "search",
    label: "Search",
    Icon: Search,
    className: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  subagent: {
    key: "subagent",
    label: "Subagent",
    Icon: Users,
    className: "border-border bg-muted text-muted-foreground",
  },
  plan: {
    key: "plan",
    label: "Plan",
    Icon: Bot,
    className: "border-border bg-muted text-muted-foreground",
  },
  mcp: {
    key: "mcp",
    label: "MCP",
    Icon: Network,
    className: "border-border bg-muted text-muted-foreground",
  },
  browser: {
    key: "browser",
    label: "Browser",
    Icon: Monitor,
    className: "border-surface-info-border bg-surface-info text-surface-info-foreground",
  },
  network: {
    key: "network",
    label: "Network",
    Icon: Globe,
    className: "border-border/50 bg-accent/40 text-brand-accent",
  },
  other: {
    key: "other",
    label: "Other",
    Icon: Wrench,
    className: "border-border bg-muted text-muted-foreground",
  },
};

// ---------------------------------------------------------------------------
// Titles
// ---------------------------------------------------------------------------

/**
 * Classes whose title reads as a sentence (`Bash: uv run pytest -q`) rather
 * than a verb plus its object (`Read src/x.py`). Shell commands, subagent
 * prompts and MCP server names are all long enough that the colon is what
 * makes the line scannable.
 */
const COLON_CLASSES = new Set<TelemetryToolClass>([
  "shell",
  "subagent",
  "plan",
  "mcp",
  "browser",
  "network",
  "other",
]);

function toolVerb(name: string | null, key: TelemetryToolClass): string {
  const lower = name?.trim().toLowerCase() ?? "";
  switch (key) {
    case "shell":
      return "Bash";
    case "file_read":
      return "Read";
    case "file_edit":
      return "Edit";
    case "file_write":
      return "Write";
    case "search":
      return lower.includes("glob") ? "Glob" : "Grep";
    case "subagent":
      return "Subagent";
    case "plan":
      return "Plan";
    case "mcp":
      return "MCP";
    case "browser":
      return "Browser";
    case "network":
      return "Fetch";
    default:
      return name?.trim() || "Tool";
  }
}

/**
 * The arguments a title can be built from.
 *
 * The raw `input` when the reader has it, and otherwise the `input_summary`
 * the backend shipped instead — summary mode is the only mode this view
 * requests (`use-session-events.ts`), and it drops `input` on every tool_use.
 * Reading `input` alone is what made every card in production read as a bare
 * verb: `Read`, `Grep`, `Bash`, with no path, pattern or command.
 */
function toolInputRecord(
  block: ConversationToolBlock,
): Record<string, unknown> | null {
  return (
    asRecord(block.input) ??
    (block.inputSummary ? parseInputSummary(block.inputSummary) : null)
  );
}

/** The one-line "what did this call do", from whichever arguments exist. */
function toolInputText(
  block: ConversationToolBlock,
  key: TelemetryToolClass,
): string | null {
  if (block.input !== undefined) {
    const fromInput = summarizeToolInput(block.input, key);
    if (fromInput) return fromInput;
  }
  const parsed = block.inputSummary ? parseInputSummary(block.inputSummary) : null;
  // A summary that did not parse (a JSON dump, a bare string) is still the
  // best description available — shown verbatim rather than thrown away.
  return (parsed ? summarizeToolInput(parsed, key) : null) ?? block.inputSummary;
}

/**
 * The header line for a tool card.
 *
 * Search gets its own shape (`Grep "needle" · src/`) because the quotes are
 * what separate the pattern from the path it ran against; every other class
 * is the verb plus whatever `summarizeToolInput` pulled out of the arguments,
 * so the conversation view and the Events view always say the same thing.
 */
export function toolCardTitle(block: ConversationToolBlock): string {
  const key = block.toolClass;
  const verb = toolVerb(block.name, key);

  if (key === "search") {
    const record = toolInputRecord(block);
    const query = record ? readString(record, "query", "pattern", "q") : null;
    const path = record ? readString(record, "path", "include", "glob") : null;
    if (query && path) return `${verb} "${query}" · ${path}`;
    if (query) return `${verb} "${query}"`;
    if (path) return `${verb} ${path}`;
    return block.inputSummary ? `${verb} ${block.inputSummary}` : verb;
  }

  const summary = toolInputText(block, key);
  if (!summary) return verb;
  return COLON_CLASSES.has(key) ? `${verb}: ${summary}` : `${verb} ${summary}`;
}

/**
 * A spawn's header line. Separate from `toolCardTitle` because a
 * `subagent_spawn` block carries no tool class and no arguments — only the
 * type the harness named and the description it was given.
 */
export function subagentCardTitle(block: ConversationSubagentBlock): string {
  const detail = block.description ?? block.subagentType;
  return detail ? `Subagent: ${detail}` : "Subagent";
}

// ---------------------------------------------------------------------------
// Status
// ---------------------------------------------------------------------------

function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return `${minutes}m ${seconds}s`;
}

function statusParts(result: ConversationToolResult | null): string[] {
  if (!result) return [];
  const parts: string[] = [];
  if (result.exitCode !== null) parts.push(`exit ${result.exitCode}`);
  if (result.durationMs !== null) parts.push(formatDuration(result.durationMs));
  return parts;
}

function isFailure(result: ConversationToolResult | null): boolean {
  if (!result) return false;
  return result.isError || (result.exitCode !== null && result.exitCode !== 0);
}

/**
 * Right-aligned outcome. Never colour alone: a failed call carries the word
 * `error`, a call with no result yet carries the word `running`.
 */
function ToolStatus({
  result,
  pending,
}: {
  result: ConversationToolResult | null;
  /** Is a result still expected? False for a spawn, which never gets one. */
  pending: boolean;
}) {
  if (!result) {
    return pending ? (
      <span className="shrink-0 text-[10px] text-muted-foreground">running</span>
    ) : null;
  }
  const parts = statusParts(result);
  if (isFailure(result)) {
    return (
      <span className="shrink-0 text-[10px] font-medium text-destructive">
        {["error", ...parts].join(" · ")}
      </span>
    );
  }
  return (
    <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
      {parts.join(" · ")}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Cards
// ---------------------------------------------------------------------------

function formatInput(input: unknown): string {
  if (input === null || input === undefined) return "";
  if (typeof input === "string") return input;
  try {
    return JSON.stringify(input, null, 2);
  } catch {
    return String(input);
  }
}

function ToolCardShell({
  Icon,
  title,
  result,
  pending = true,
  inputText,
  seq,
  onOpenEvent,
  footer,
  testId,
}: {
  Icon: LucideIcon;
  title: string;
  result: ConversationToolResult | null;
  pending?: boolean;
  /** Already rendered to text by the caller — summary mode has no JSON. */
  inputText: string;
  seq: number;
  onOpenEvent?: (seq: number) => void;
  footer?: React.ReactNode;
  testId: string;
}) {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const resultText = result?.text ?? null;

  return (
    <div className="rounded-md border bg-card text-xs" data-testid={testId}>
      <button
        type="button"
        className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-foreground"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          // Handled explicitly rather than relying on the button's implicit
          // click: `preventDefault` also stops the browser synthesising one,
          // so the handler runs exactly once.
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setOpen((value) => !value);
          }
        }}
      >
        <ChevronRight
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")}
        />
        <Icon aria-hidden className="size-3.5 shrink-0" />
        <span className="min-w-0 flex-1 truncate font-mono text-[11px]">{title}</span>
        <ToolStatus result={result} pending={pending} />
      </button>
      <div id={bodyId} hidden={!open}>
        {open ? (
          <div className="space-y-2 border-t p-2">
            {inputText ? (
              <ToolPane label="Input" text={inputText} />
            ) : null}
            {resultText ? (
              <ToolPane
                label={isFailure(result) ? "Error" : "Output"}
                text={resultText}
                variant={isFailure(result) ? "error" : "default"}
              />
            ) : null}
            {footer}
            {onOpenEvent ? (
              <button
                type="button"
                className="text-[10px] text-muted-foreground underline-offset-2 hover:underline"
                onClick={() => onOpenEvent(seq)}
              >
                Open event #{seq}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function ToolPane({
  label,
  text,
  variant = "default",
}: {
  label: string;
  text: string;
  variant?: "default" | "error";
}) {
  return (
    <div>
      <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <pre
        className={cn(
          "max-h-80 overflow-auto rounded bg-muted p-2 text-[11px] leading-5 whitespace-pre-wrap",
          variant === "error" ? "text-destructive" : "text-muted-foreground",
        )}
      >
        {text}
      </pre>
    </div>
  );
}

/**
 * A tool call. Expansion state lives here rather than in the list, so opening
 * one card re-renders one card.
 */
export const ToolCard = memo(function ToolCard({
  block,
  onOpenEvent,
}: {
  block: ConversationToolBlock;
  onOpenEvent?: (seq: number) => void;
}) {
  const presentation = TOOL_CLASS_PRESENTATION[block.toolClass] ?? TOOL_CLASS_PRESENTATION.other;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a block is immutable per id.
  const title = useMemo(() => toolCardTitle(block), [block.id]);
  // Raw JSON when the reader has it, the backend's `key=value` summary when
  // it does not — an empty pane is what "summary mode drops `input`" used to
  // look like.
  const inputText = formatInput(block.input) || (block.inputSummary ?? "");

  return (
    <ToolCardShell
      Icon={presentation.Icon}
      title={title}
      result={block.result}
      inputText={inputText}
      seq={block.seq}
      onOpenEvent={onOpenEvent}
      testId="conversation-tool-card"
    />
  );
});

/**
 * A spawned subagent. Same card, plus a way into the child session's own
 * transcript when the caller can name one.
 *
 * A spawn has no paired result in this model — the child's work is a SESSION,
 * not a tool output — so the status slot stays empty rather than reporting a
 * call that finished hours ago as `running`.
 */
export function SubagentCard({
  block,
  childHref,
}: {
  block: ConversationSubagentBlock;
  childHref?: string | null;
}) {
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a block is immutable per id.
  const title = useMemo(() => subagentCardTitle(block), [block.id]);

  return (
    <ToolCardShell
      Icon={Users}
      title={title}
      result={null}
      pending={false}
      inputText={block.description ?? ""}
      seq={block.seq}
      testId="conversation-subagent-card"
      footer={
        childHref ? (
          <Link
            href={childHref}
            className="inline-block text-[10px] text-muted-foreground underline-offset-2 hover:underline"
          >
            Open subagent transcript
          </Link>
        ) : null
      }
    />
  );
}

/** Narrowing helper for callers folding a mixed block list. */
export function isToolBlock(
  block: ConversationBlock,
): block is ConversationToolBlock | ConversationSubagentBlock {
  return block.kind === "tool" || block.kind === "subagent";
}
