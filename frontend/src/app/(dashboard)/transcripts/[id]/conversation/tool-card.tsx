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

import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  Bot,
  Check,
  ChevronRight,
  Copy,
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
import { Badge } from "@/components/ui/badge";
import type { TelemetryToolClass } from "@/lib/api/telemetry";

import { EventTime } from "./event-time";
import type {
  ConversationBlock,
  ConversationSubagentBlock,
  ConversationToolBlock,
  ConversationToolResult,
} from "./model";
import {
  asRecord,
  parseInputSummary,
  readString,
  summarizeToolInput,
  truncateInline,
} from "./payload";

/** The one focus ring every control in this file wears. */
const FOCUS_RING =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1";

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

/** Keys that name the file a read/edit/write acted on, in preference order. */
const FILE_PATH_KEYS = ["file_path", "path", "filename", "target_file", "file"] as const;
const SEARCH_QUERY_KEYS = ["query", "pattern", "q"] as const;
const SEARCH_PATH_KEYS = ["path", "include", "glob"] as const;

/**
 * An integer field, whichever side of the wire it came from: a number on the
 * raw payload, the same number as text once it has been through the backend's
 * `key=value` summary and back.
 */
function readIntField(record: Record<string, unknown> | null, key: string): number | null {
  if (!record) return null;
  const value = record[key];
  if (typeof value === "number" && Number.isFinite(value)) return Math.trunc(value);
  if (typeof value === "string" && /^-?\d+$/.test(value.trim())) return Number(value.trim());
  return null;
}

/** Untruncated, unlike `readString` — for a command the reader will copy. */
function rawField(
  record: Record<string, unknown> | null,
  ...keys: readonly string[]
): string | null {
  if (!record) return null;
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return null;
}

/**
 * ` · L10–L59` when the harness said which window it read, else nothing.
 *
 * `offset` is the 1-based FIRST line and `limit` is a COUNT of lines, so the
 * last line read is `offset + limit - 1`. The en-dash reads as an inclusive
 * range, which is why the arithmetic has to be inclusive too: `offset + limit`
 * named a line the tool never read, on every ranged read in the session.
 * A non-positive `limit` names no range at all rather than an inverted one.
 */
function readRangeSuffix(record: Record<string, unknown> | null): string {
  const offset = readIntField(record, "offset");
  const limit = readIntField(record, "limit");
  if (offset === null || limit === null || limit <= 0) return "";
  return ` · L${offset}–L${offset + limit - 1}`;
}

/**
 * ` +12 −3` — how much an edit actually changed.
 *
 * Two sources, in order: the counts the harness supplied (passed through by
 * `_summarize_tool_input`), and otherwise the line counts of the raw
 * `old_string`/`new_string`, which only full-payload mode carries. The second
 * is a REPLACE-style count — every old line out, every new line in — matching
 * the diff pane below; it is not an LCS diff, so a one-line change inside a
 * three-line hunk reads as `+3 −3`. Never `+0 −0`: with neither source the
 * title is left alone.
 */
function editChurnSuffix(
  record: Record<string, unknown> | null,
  rawInput: Record<string, unknown> | null,
): string {
  const added = readIntField(record, "lines_added");
  const removed = readIntField(record, "lines_removed");
  if (added !== null && removed !== null) return ` +${added} −${removed}`;

  const oldText = rawField(rawInput, "old_string");
  const newText = rawField(rawInput, "new_string");
  if (oldText === null || newText === null) return "";
  return ` +${newText.split("\n").length} −${oldText.split("\n").length}`;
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
 * what separate the pattern from the path it ran against; a read carries the
 * window it read (`Read src/x.py · L1–L121`) and an edit the churn it caused
 * (`Edit src/x.py +12 −3`), because "which lines" is the question the bare
 * path leaves open. Every other class is the verb plus whatever
 * `summarizeToolInput` pulled out of the arguments, so the conversation view
 * and the Events view always say the same thing.
 */
export function toolCardTitle(block: ConversationToolBlock): string {
  const key = block.toolClass;
  const verb = toolVerb(block.name, key);

  if (key === "search") {
    const record = toolInputRecord(block);
    const query = record ? readString(record, ...SEARCH_QUERY_KEYS) : null;
    const path = record ? readString(record, ...SEARCH_PATH_KEYS) : null;
    if (query && path) return `${verb} "${query}" · ${path}`;
    if (query) return `${verb} "${query}"`;
    if (path) return `${verb} ${path}`;
    return block.inputSummary ? `${verb} ${block.inputSummary}` : verb;
  }

  if (key === "file_read" || key === "file_edit") {
    const record = toolInputRecord(block);
    const path = record ? readString(record, ...FILE_PATH_KEYS) : null;
    // Built from the path rather than from `summarizeToolInput`, whose edit
    // shape (`path · old -> new`) would push the churn off the end of the line.
    if (path) {
      const suffix =
        key === "file_read"
          ? readRangeSuffix(record)
          : editChurnSuffix(record, asRecord(block.input));
      return `${verb} ${path}${suffix}`;
    }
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

/** Longer than this and the two timestamps are not one call. */
const MAX_DERIVED_DURATION_MS = 6 * 60 * 60 * 1000;

/** A duration, and whether anyone actually measured it. */
export interface ToolDuration {
  ms: number;
  /** True when the number is the gap between two events, not a reported `duration_ms`. */
  derived: boolean;
}

/**
 * How long the call took.
 *
 * `result.durationMs` is only ever set when a payload carried a literal
 * `duration_ms`, which summary-mode Claude transcripts never do — which is
 * why every card in production showed no timing at all. The call event and
 * the result event each carry an `occurred_at`, so the wall clock between
 * them IS the duration; no backend field is needed. Bounded because a
 * reordered or re-ingested pair would otherwise report "4h 12m" for a `ls`.
 *
 * DERIVATION IS SKIPPED WHEN THE PAIRING IS AMBIGUOUS. A round of parallel
 * calls goes out in one assistant message and comes back in one batched
 * result, so every member shares both timestamps: the gap is the round's wall
 * clock, and handing it to each card in turn tells a reader hunting slow
 * calls that a 40ms grep took three seconds. Nothing is shown rather than
 * something wrong — the card still reports its output size. What survives is
 * marked `derived`, because an estimate presented in the same badge as a
 * measurement reads as a measurement.
 */
function toolDuration(block: ConversationToolBlock): ToolDuration | null {
  if (!block.result) return null;
  if (block.result.durationMs !== null) {
    return { ms: block.result.durationMs, derived: false };
  }
  if (block.parallelCall || block.result.batched) return null;
  const started = Date.parse(block.callEvent.occurred_at);
  const ended = Date.parse(block.result.event.occurred_at);
  const delta = ended - started;
  // `<= 0` rather than `< 0`: two events stamped at the same instant means the
  // clock was too coarse to say anything, not that the call took no time.
  if (!Number.isFinite(delta) || delta <= 0 || delta >= MAX_DERIVED_DURATION_MS) return null;
  return { ms: delta, derived: true };
}

/** `1.2 KB` / `840 B` — bytes approximated by characters, close enough here. */
function formatSize(chars: number): string {
  return chars >= 1024 ? `${(chars / 1024).toFixed(1)} KB` : `${chars} B`;
}

/** "How big was the answer", when nothing more specific is known. */
function resultSize(result: ConversationToolResult): string | null {
  const text = result.text;
  if (!text) return null;
  const lines = text.split("\n").length;
  return lines > 1 ? `${lines} lines` : formatSize(text.length);
}

/**
 * What the header says on the right, as words.
 *
 * A finished call ALWAYS says something: the previous rule ("exit code or
 * literal duration, else nothing") left every non-failing card in production
 * blank, because summary payloads carry neither. Failures lead with `error`;
 * everything else reports the facts it has — exit status, how long it took —
 * and falls back to the size of the output, then to a bare `done`.
 */
interface StatusPart {
  text: string;
  /** Hover copy, for a value whose provenance the badge cannot show. */
  title?: string;
}

/** A derived duration wears a `~` and says why on hover. */
const DERIVED_DURATION_TITLE =
  "Measured between the call event and its result — the harness reported no duration.";

function statusParts(
  result: ConversationToolResult | null,
  duration: ToolDuration | null,
): StatusPart[] {
  if (!result) return [];
  if (isFailure(result)) {
    return result.exitCode !== null
      ? [{ text: "error" }, { text: `exit ${result.exitCode}` }]
      : [{ text: "error" }];
  }
  const parts: StatusPart[] = [];
  if (result.exitCode === 0) parts.push({ text: "exit 0" });
  if (duration !== null) {
    parts.push(
      duration.derived
        ? { text: `~${formatDuration(duration.ms)}`, title: DERIVED_DURATION_TITLE }
        : { text: formatDuration(duration.ms) },
    );
  }
  if (parts.length === 0) {
    const size = resultSize(result);
    parts.push({ text: size ?? "done" });
  }
  return parts;
}

function isFailure(result: ConversationToolResult | null): boolean {
  if (!result) return false;
  return result.isError || (result.exitCode !== null && result.exitCode !== 0);
}

export type ToolCardStatus = "ok" | "error" | "running";

function cardStatus(result: ConversationToolResult | null, pending: boolean): ToolCardStatus {
  if (result) return isFailure(result) ? "error" : "ok";
  return pending ? "running" : "ok";
}

/**
 * Right-aligned outcome. Never colour alone: a failed call carries the word
 * `error`, a call with no result yet carries the word `running`.
 */
function ToolStatus({
  result,
  pending,
  duration,
}: {
  result: ConversationToolResult | null;
  /** Is a result still expected? False for a spawn, which never gets one. */
  pending: boolean;
  duration: ToolDuration | null;
}) {
  const parts = result ? statusParts(result, duration) : pending ? [{ text: "running" }] : [];
  if (parts.length === 0) return null;
  const failed = isFailure(result);
  return (
    <span className="flex shrink-0 items-center gap-1">
      {parts.map((part) => (
        <Badge
          key={part.text}
          variant={failed ? "destructive" : "outline"}
          className={cn("h-4 px-1 font-mono text-[10px]", failed && "font-medium")}
          title={part.title}
        >
          {part.text}
        </Badge>
      ))}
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

/** Keys already spoken for by the title, per class — never repeated below it. */
const TITLE_KEYS: Partial<Record<TelemetryToolClass, readonly string[]>> = {
  file_read: [...FILE_PATH_KEYS, "offset", "limit"],
  file_edit: [...FILE_PATH_KEYS, "lines_added", "lines_removed", "old_string", "new_string"],
  file_write: [...FILE_PATH_KEYS],
  search: [...SEARCH_QUERY_KEYS, ...SEARCH_PATH_KEYS],
};

interface ToolInputPresentation {
  /** Rendered as a `<pre>` pane. Empty means "the title already said it". */
  text: string;
  /** Leftover arguments, as a label/value list. */
  fields: [string, string][];
  diff: ToolDiff | null;
}

/**
 * What the body should show about the arguments, given what the title says.
 *
 * Previously this was `formatInput(input) || inputSummary`, which made
 * expanding `Bash: git status --short` reveal a pane reading
 * `command=git status --short` — the header, again, in the backend's wire
 * format. A shell call shows its command as a command; a read or a search
 * whose every argument is already in the title shows no pane at all; anything
 * left over is listed as fields rather than re-serialised.
 */
function toolInputPresentation(block: ConversationToolBlock): ToolInputPresentation {
  const record = toolInputRecord(block);
  const raw = asRecord(block.input);

  if (block.toolClass === "shell") {
    const command = rawField(record, "command", "cmd");
    if (command) return { text: `$ ${command}`, fields: [], diff: null };
  }

  const covered = TITLE_KEYS[block.toolClass];
  if (covered && record) {
    const oldText = block.toolClass === "file_edit" ? rawField(raw, "old_string") : null;
    const newText = block.toolClass === "file_edit" ? rawField(raw, "new_string") : null;
    const fields: [string, string][] = [];
    for (const [key, value] of Object.entries(record)) {
      if (covered.includes(key)) continue;
      const text = typeof value === "string" ? value : formatInput(value);
      if (text.trim()) fields.push([key, truncateInline(text, 180)]);
    }
    return {
      text: "",
      fields,
      diff: oldText !== null && newText !== null ? { oldText, newText } : null,
    };
  }

  // Raw JSON when the reader has it, the backend's `key=value` summary when it
  // does not — an empty pane is what "summary mode drops `input`" looked like.
  return {
    text: formatInput(block.input) || (block.inputSummary ?? ""),
    fields: [],
    diff: null,
  };
}

/** A replace-style diff: the old lines, then the new ones. */
export interface ToolDiff {
  oldText: string;
  newText: string;
}

function ToolCardShell({
  Icon,
  title,
  result,
  pending = true,
  inputText,
  inputFields,
  diff,
  duration = null,
  occurredAt,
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
  /** Arguments the title does NOT already say, as a label/value list. */
  inputFields?: [string, string][];
  diff?: ToolDiff | null;
  /** Derived by the caller — the model only has it when a payload said so. */
  duration?: ToolDuration | null;
  /** The call's own instant, for the hover meta line. */
  occurredAt?: string | null;
  seq: number;
  onOpenEvent?: (seq: number) => void;
  footer?: React.ReactNode;
  testId: string;
}) {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const resultText = result?.text ?? null;

  return (
    <div
      className="group relative rounded-md border bg-card text-xs"
      data-testid={testId}
      data-status={cardStatus(result, pending)}
    >
      {/*
        Sequence and clock: overhead on hover, never in the scan line — but
        hidden VISUALLY only. `hidden` is `display:none`, which takes the seq
        out of the accessibility tree as well as off the screen, and the seq
        is the one handle a reader has for citing a row (it is what `?seq=`,
        `data-seq` and the Events view all address). Opacity keeps it
        announced and keeps `group-focus-within` reachable.
      */}
      {occurredAt ? (
        <span
          data-testid="conversation-row-meta"
          className="absolute right-0 -top-4 font-mono text-[10px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100"
        >
          #{seq} · <EventTime iso={occurredAt} />
        </span>
      ) : null}
      <button
        type="button"
        className={cn(
          "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-foreground",
          FOCUS_RING,
        )}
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
        <ToolStatus result={result} pending={pending} duration={duration} />
      </button>
      <div id={bodyId} hidden={!open}>
        {open ? (
          <div className="space-y-2 border-t p-2">
            {inputFields && inputFields.length > 0 ? (
              <InputFields fields={inputFields} />
            ) : null}
            {inputText ? <ToolPane label="Input" text={inputText} /> : null}
            {diff ? <DiffPane diff={diff} /> : null}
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
                className={cn(
                  "rounded text-[10px] text-muted-foreground underline-offset-2 hover:underline",
                  FOCUS_RING,
                )}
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

/**
 * Copy the pane's text.
 *
 * Local rather than shared: there is no `CopyButton` in `components/ui` to
 * reuse. The button renders unconditionally — a clipboard-less environment is
 * discovered on click, not guessed at render, so the control never silently
 * disappears where the reader expects it.
 */
function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const copy = useCallback(() => {
    if (typeof navigator === "undefined" || !navigator.clipboard) return;
    void navigator.clipboard
      .writeText(text)
      .then(() => {
        setCopied(true);
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), 1500);
      })
      /*
       * The guard above only covers a clipboard that is ABSENT (an insecure
       * context). The write itself rejects for reasons no render-time check
       * can see — "Document is not focused" when the reader has clicked into
       * devtools, a `clipboard-write` Permissions-Policy, a missing user
       * gesture. Unhandled, that is a console error on a route whose whole
       * acceptance criterion is a clean console; caught, the icon simply
       * never flips, which is the honest report that nothing was copied.
       */
      .catch(() => setCopied(false));
  }, [text]);

  return (
    <button
      type="button"
      aria-label={label}
      onClick={copy}
      className={cn(
        // Revealed by hovering the CARD (the reader's actual gesture), and by
        // tabbing into the pane — never a control that only exists on hover.
        "absolute right-1 top-1 inline-flex items-center gap-1 rounded border bg-card px-1 py-0.5 text-[10px] text-muted-foreground opacity-0 transition-opacity hover:text-foreground group-hover:opacity-100 group-focus-within/pane:opacity-100 focus-visible:opacity-100",
        FOCUS_RING,
      )}
    >
      {copied ? <Check aria-hidden className="size-3" /> : <Copy aria-hidden className="size-3" />}
      {copied ? "Copied" : null}
    </button>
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
      <div className="group/pane relative">
        <pre
          className={cn(
            "max-h-80 overflow-auto rounded bg-muted p-2 text-[11px] leading-5 whitespace-pre-wrap",
            variant === "error" ? "text-destructive" : "text-muted-foreground",
          )}
        >
          {text}
        </pre>
        <CopyButton text={text} label={label === "Input" ? "Copy input" : "Copy output"} />
      </div>
    </div>
  );
}

/**
 * What an edit replaced, as a diff.
 *
 * Deliberately NOT an LCS diff: every old line is rendered removed and every
 * new line added, which is exactly what the harness told us happened (a
 * `replace(old, new)` call) and what `editChurnSuffix` counts. Aligning the
 * unchanged lines would need a real diff algorithm and would then disagree
 * with the `+a −b` in the title; that is a separate piece of work.
 */
function DiffPane({ diff }: { diff: ToolDiff }) {
  const removed = diff.oldText.split("\n");
  const added = diff.newText.split("\n");
  return (
    <div>
      <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
        Diff
      </div>
      <div className="group/pane relative">
        <pre
          data-testid="conversation-diff-pane"
          className="max-h-80 overflow-auto rounded bg-muted p-2 font-mono text-[11px] leading-5 whitespace-pre-wrap"
        >
          {removed.map((line, index) => (
            <div key={`-${index}`} className="text-destructive">
              -{line}
            </div>
          ))}
          {added.map((line, index) => (
            <div key={`+${index}`} className="text-tone-success-text">
              +{line}
            </div>
          ))}
        </pre>
        <CopyButton
          text={[...removed.map((l) => `-${l}`), ...added.map((l) => `+${l}`)].join("\n")}
          label="Copy output"
        />
      </div>
    </div>
  );
}

/** The arguments the title did not already say, one per row. */
function InputFields({ fields }: { fields: [string, string][] }) {
  return (
    <div>
      <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
        Input
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 text-[11px]">
        {fields.map(([key, value]) => (
          <div key={key} className="contents">
            <dt className="font-mono text-muted-foreground">{key}</dt>
            <dd className="min-w-0 truncate font-mono text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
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
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a block is immutable per id.
  const input = useMemo(() => toolInputPresentation(block), [block.id]);
  const duration = toolDuration(block);

  return (
    <ToolCardShell
      Icon={presentation.Icon}
      title={title}
      result={block.result}
      inputText={input.text}
      inputFields={input.fields}
      diff={input.diff}
      duration={duration}
      occurredAt={block.callEvent.occurred_at}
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
      occurredAt={block.event.occurred_at}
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
