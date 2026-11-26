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
import {
  matchFetchedTelemetryEvent,
  useTelemetryEventPayload,
  type TelemetryEvent,
  type TelemetryToolClass,
} from "@/lib/api/telemetry";

import { useDisclosure, useLatch } from "./disclosure";
import { EventTime } from "./event-time";
import { DISCLOSURE_FOCUS } from "./markers";
import type {
  ConversationBlock,
  ConversationSubagentBlock,
  ConversationToolBlock,
  ConversationToolResult,
} from "./model";
import {
  asRecord,
  extractBlocks,
  parseInputSummary,
  readString,
  summarizeToolInput,
  truncateInline,
} from "./payload";

/**
 * The one focus ring every control in this file wears — the same one every
 * other disclosure in the conversation wears, imported rather than re-spelled.
 */
const FOCUS_RING = DISCLOSURE_FOCUS;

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
export interface ToolCardTitleParts {
  /**
   * The part a reader can afford to lose: the verb and the DIRECTORY. Wears
   * the `truncate`, so a narrow column eats the middle of a path.
   */
  head: string;
  /**
   * The part the title exists to show: the basename, the line range, the
   * `+a −b`. Never truncated. At 390px the old single-span title rendered
   * `Edit src/neura/server/webhooks_github.…` — every word that answered the
   * reader's question was in the ellipsis.
   */
  tail: string;
  /** Hover copy, when the head dropped something (shell env assignments). */
  title?: string;
}

/** `VAR=1 OTHER=2 uv run pytest` → `uv run pytest`, plus what was stripped. */
function stripEnvAssignments(command: string): { command: string; stripped: string } {
  const match = /^((?:[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|\S*)\s+)+)/.exec(command);
  if (!match) return { command, stripped: "" };
  return { command: command.slice(match[0].length), stripped: match[1].trim() };
}

/** `src/a/b.py` → head `src/a/`, tail `b.py`. A bare name is all tail. */
function splitPath(path: string): { dir: string; base: string } {
  const cut = path.lastIndexOf("/");
  return cut === -1
    ? { dir: "", base: path }
    : { dir: path.slice(0, cut + 1), base: path.slice(cut + 1) };
}

/** How long a search path may be before it stops being a protected tail. */
const MAX_TAIL_PATH = 24;

/**
 * The gap between the head and the tail, as a NON-BREAKING space.
 *
 * The two halves are separate spans inside a flex row, and a flex item's
 * leading whitespace is collapsed away: a plain `" · src/neura"` rendered as
 * `Grep "retries="· src/neura`, with the separator welded to the quote.
 */
const TAIL_GAP = "\u00A0";

/**
 * The header line for a tool card, split at the point truncation may cut.
 *
 * Search gets its own shape (`Grep "needle" · src/`) because the quotes are
 * what separate the pattern from the path it ran against; a read carries the
 * window it read (`Read src/x.py · L1–L121`) and an edit the churn it caused
 * (`Edit src/x.py +12 −3`), because "which lines" is the question the bare
 * path leaves open. Every other class is the verb plus whatever
 * `summarizeToolInput` pulled out of the arguments, so the conversation view
 * and the Events view always say the same thing.
 *
 * Returned in two pieces rather than as one string so the row can truncate
 * the MIDDLE. A shell call has no tail: its env assignments are lifted into
 * the hover title so the visible text starts at the binary, which is the
 * token a reader scans for.
 */
export function toolCardTitleParts(block: ConversationToolBlock): ToolCardTitleParts {
  const key = block.toolClass;
  const verb = toolVerb(block.name, key);

  if (key === "search") {
    const record = toolInputRecord(block);
    const query = record ? readString(record, ...SEARCH_QUERY_KEYS) : null;
    const path = record ? readString(record, ...SEARCH_PATH_KEYS) : null;
    if (query && path) {
      return path.length <= MAX_TAIL_PATH
        ? { head: `${verb} "${query}"`, tail: `${TAIL_GAP}· ${path}` }
        : { head: `${verb} "${query}" · ${path}`, tail: "" };
    }
    if (query) return { head: `${verb} "${query}"`, tail: "" };
    if (path) return { head: verb, tail: `${TAIL_GAP}${path}` };
    return { head: block.inputSummary ? `${verb} ${block.inputSummary}` : verb, tail: "" };
  }

  if (key === "file_read" || key === "file_edit" || key === "file_write") {
    const record = toolInputRecord(block);
    const path = record ? readString(record, ...FILE_PATH_KEYS) : null;
    // Built from the path rather than from `summarizeToolInput`, whose edit
    // shape (`path · old -> new`) would push the churn off the end of the line.
    if (path) {
      const suffix =
        key === "file_read"
          ? readRangeSuffix(record)
          : key === "file_edit"
            ? editChurnSuffix(record, asRecord(block.input))
            : "";
      const { dir, base } = splitPath(path);
      return { head: `${verb} ${dir}`, tail: `${base}${suffix}` };
    }
  }

  if (key === "shell") {
    const record = toolInputRecord(block);
    const command = rawField(record, "command", "cmd");
    if (command) {
      const { command: bare, stripped } = stripEnvAssignments(command.trim());
      const visible = bare || command.trim();
      return {
        head: `${verb}: ${truncateInline(visible, 180)}`,
        tail: "",
        ...(stripped ? { title: command.trim() } : {}),
      };
    }
  }

  const summary = toolInputText(block, key);
  if (!summary) return { head: verb, tail: "" };
  return {
    head: COLON_CLASSES.has(key) ? `${verb}: ${summary}` : `${verb} ${summary}`,
    tail: "",
  };
}

/** The whole line, for callers (and tests) that want one string. */
export function toolCardTitle(block: ConversationToolBlock): string {
  const parts = toolCardTitleParts(block);
  return `${parts.head}${parts.tail}`;
}

/**
 * A spawn's header line. Separate from `toolCardTitle` because a
 * `subagent_spawn` block carries no tool class and no arguments — only the
 * type the harness named and the description it was given.
 */
export function subagentCardTitle(block: ConversationSubagentBlock): ToolCardTitleParts {
  const detail = block.description ?? block.subagentType;
  return { head: detail ? `Subagent: ${detail}` : "Subagent", tail: "" };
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

/** Why a `≈` duration is not a measurement, said where the reader can find it. */
const DERIVED_DURATION_TITLE =
  "Approximate: measured between the call event and its result, because the harness reported no duration.";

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

/** How many lines the tool answered with. Null when it answered with nothing. */
function resultLines(result: ConversationToolResult): number | null {
  const text = result.text;
  if (!text) return null;
  // A trailing newline is punctuation, not a line: `"a\nb\n"` is two lines.
  return text.replace(/\n+$/, "").split("\n").length;
}

/**
 * What the header says on the right, as words.
 *
 * ONE VOCABULARY PER CARD KIND. The rule, in order:
 *
 *   failed call      → `error`, plus `exit N` when the harness reported one
 *   exit code known  → `exit N`
 *   MEASURED duration→ `1.2s` — only a literal `duration_ms`, never a guess
 *   file read        → `N lines` of the RESULT
 *   search           → `N matches`
 *   file edit/write  → nothing; the `+a −b` is already in the title
 *   anything else    → `N lines`, else `done`
 *   no result yet    → `running`
 *
 * Three things this deliberately does NOT do. It never prints bytes: `49 B`
 * on a file read reads as the size of the file and is actually the size of an
 * elided preview. It never prints a tilde: a duration derived from two event
 * timestamps is an estimate, and an estimate in the same badge as a
 * measurement reads as a measurement — the derived figure goes to the row's
 * hover meta, labelled, where it belongs. And it never stacks two units: the
 * chip is a single primary fact, so three adjacent cards can be compared
 * down the column instead of each meaning something different.
 */
type StatusKind = "exit" | "duration" | "lines" | "matches" | "state";

interface StatusPart {
  text: string;
  kind: StatusKind;
}

function statusParts(
  result: ConversationToolResult | null,
  duration: ToolDuration | null,
  toolClass: TelemetryToolClass,
): StatusPart[] {
  if (!result) return [];
  if (isFailure(result)) {
    return result.exitCode !== null
      ? [
          { text: "error", kind: "state" },
          { text: `exit ${result.exitCode}`, kind: "exit" },
        ]
      : [{ text: "error", kind: "state" }];
  }
  if (result.exitCode !== null) {
    return [{ text: `exit ${result.exitCode}`, kind: "exit" }];
  }
  if (duration !== null && !duration.derived) {
    return [{ text: formatDuration(duration.ms), kind: "duration" }];
  }

  // The churn is already on an edit's title; a second number beside it would
  // be the same fact twice, in a different unit.
  if (toolClass === "file_edit" || toolClass === "file_write") return [];

  const lines = resultLines(result);
  if (lines === null) return [{ text: "done", kind: "state" }];
  if (toolClass === "search") {
    return [{ text: `${lines} ${lines === 1 ? "match" : "matches"}`, kind: "matches" }];
  }
  return [{ text: `${lines} ${lines === 1 ? "line" : "lines"}`, kind: "lines" }];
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
 *
 * ONLY A FAILURE GETS COLOUR. In dark mode the neutral chip was near-white
 * text on the card surface — about 17:1, brighter than the title it sits
 * beside and far brighter than the muted text around it — so the eye landed
 * on `56 lines` before it landed on which file had been read. A secondary
 * fact should read as secondary: muted foreground on a hairline border, the
 * same 7:1-ish weight as the rest of the row's metadata, with the
 * `destructive` variant left exactly as it was.
 */
function ToolStatus({
  result,
  pending,
  duration,
  toolKind,
}: {
  result: ConversationToolResult | null;
  /** Is a result still expected? False for a spawn, which never gets one. */
  pending: boolean;
  duration: ToolDuration | null;
  toolKind: TelemetryToolClass;
}) {
  const parts: StatusPart[] = result
    ? statusParts(result, duration, toolKind)
    : pending
      ? [{ text: "running", kind: "state" }]
      : [];
  if (parts.length === 0) return null;
  const failed = isFailure(result);
  return (
    <span className="flex shrink-0 items-center gap-1">
      {parts.map((part) => (
        <Badge
          key={part.text}
          variant={failed ? "destructive" : "quiet"}
          size="tight"
          data-status-kind={part.kind}
          className="h-4"
        >
          <span
            className={
              failed ? "font-mono text-3xs font-medium" : "font-mono text-3xs"
            }
          >
            {part.text}
          </span>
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
  /**
   * The title promises `+a −b` but no hunk reached the browser. The card owes
   * the reader an explanation and a way to get the diff, not a silent Output
   * pane reading `Edit applied to …`.
   */
  diffMissing: boolean;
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
    if (command) return { text: `$ ${command}`, fields: [], diff: null, diffMissing: false };
  }

  const covered = TITLE_KEYS[block.toolClass];
  if (covered && record) {
    const fields: [string, string][] = [];
    for (const [key, value] of Object.entries(record)) {
      if (covered.includes(key)) continue;
      const text = typeof value === "string" ? value : formatInput(value);
      if (text.trim()) fields.push([key, truncateInline(text, 180)]);
    }
    return { text: "", fields, diff: editDiff(block, raw), diffMissing: diffIsMissing(block) };
  }

  // Raw JSON when the reader has it, the backend's `key=value` summary when it
  // does not — an empty pane is what "summary mode drops `input`" looked like.
  return {
    text: formatInput(block.input) || (block.inputSummary ?? ""),
    fields: [],
    diff: null,
    diffMissing: false,
  };
}

/**
 * What an edit changed, from whichever of the two sources exists.
 *
 * Full-payload mode carries `old_string`/`new_string` and the pane can render
 * both sides itself; summary mode — the only mode this view requests — drops
 * `input` entirely, which is why the pane had nothing to draw and an `Edit`
 * card promising `+12 −3` expanded to `Edit applied to …`. `diff_preview` is
 * the backend's precomputed hunk for exactly that case.
 */
function editDiff(
  block: ConversationToolBlock,
  raw: Record<string, unknown> | null,
): ToolDiff | null {
  if (block.toolClass !== "file_edit") return null;
  const oldText = rawField(raw, "old_string");
  const newText = rawField(raw, "new_string");
  if (oldText !== null && newText !== null) return { kind: "replace", oldText, newText };
  if (block.diffPreview) return { kind: "preview", text: block.diffPreview };
  return null;
}

/** An edit whose title claims churn but whose payload carried no hunk. */
function diffIsMissing(block: ConversationToolBlock): boolean {
  if (block.toolClass !== "file_edit") return false;
  if (editDiff(block, asRecord(block.input)) !== null) return false;
  return editChurnSuffix(toolInputRecord(block), asRecord(block.input)) !== "";
}

/**
 * The two shapes a diff reaches the pane in.
 *
 * `replace` is the raw pair, rendered every-old-line-out then
 * every-new-line-in — what the harness said happened (a `replace(old, new)`
 * call) and what `+a −b` counts. `preview` is the backend's already-prefixed
 * hunk, drawn verbatim so the two can never disagree.
 */
export type ToolDiff =
  | { kind: "replace"; oldText: string; newText: string }
  | { kind: "preview"; text: string };

function ToolCardShell({
  Icon,
  title,
  result,
  pending = true,
  toolKind = "other",
  inputText,
  inputFields,
  diff,
  diffFallback,
  status,
  duration = null,
  occurredAt,
  seq,
  onOpenEvent,
  footer,
  testId,
  disclosureId,
}: {
  Icon: LucideIcon;
  /** Split at the point truncation may cut — see `toolCardTitleParts`. */
  title: ToolCardTitleParts;
  result: ConversationToolResult | null;
  pending?: boolean;
  /** Decides the status vocabulary: `N lines` vs `N matches` vs nothing. */
  toolKind?: TelemetryToolClass;
  /** Already rendered to text by the caller — summary mode has no JSON. */
  inputText: string;
  /** Arguments the title does NOT already say, as a label/value list. */
  inputFields?: [string, string][];
  diff?: ToolDiff | null;
  /** Shown in the diff's place when the payload carried no hunk. */
  diffFallback?: React.ReactNode;
  /** Overrides the derived status entirely — used by a spawn, which has none. */
  status?: React.ReactNode;
  /** Derived by the caller — the model only has it when a payload said so. */
  duration?: ToolDuration | null;
  /** The call's own instant, for the hover meta line. */
  occurredAt?: string | null;
  seq: number;
  onOpenEvent?: (seq: number) => void;
  footer?: React.ReactNode;
  testId: string;
  /**
   * Stable id this card's open state is filed under. The list is
   * virtualized, so state kept in the row is state the reader loses by
   * scrolling past their own open card and back.
   */
  disclosureId: string;
}) {
  const [open, toggleOpen] = useDisclosure(disclosureId);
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
          className="absolute right-0 -top-4 font-mono text-3xs text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100"
        >
          #{seq} · <EventTime iso={occurredAt} />
          {/*
            A DERIVED duration lives here and nowhere else. It is the gap
            between the call event and its result, not a number anyone
            measured, and in the status badge — same shape, same place as a
            reported `duration_ms` — it read as a measurement. Demoted to the
            overhead line, marked `≈`, and told to say so on hover.
          */}
          {duration?.derived ? (
            <span title={DERIVED_DURATION_TITLE}> · ≈{formatDuration(duration.ms)}</span>
          ) : null}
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
        onClick={toggleOpen}
        onKeyDown={(event) => {
          // Handled explicitly rather than relying on the button's implicit
          // click: `preventDefault` also stops the browser synthesising one,
          // so the handler runs exactly once.
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            toggleOpen();
          }
        }}
      >
        <ChevronRight
          aria-hidden
          className={cn("size-3.5 shrink-0 transition-transform", open && "rotate-90")}
        />
        <Icon aria-hidden className="size-3.5 shrink-0" />
        {/*
          MIDDLE truncation, not tail truncation. One span wearing `truncate`
          ate exactly the words the title exists for: at 390px the row read
          `Edit src/neura/server/webhooks_github.…` — no basename, no line
          range, no `+12 −3`. The directory is what a narrow column can
          afford to lose, so it wears the ellipsis and the tail does not.
        */}
        <span
          className="flex min-w-0 flex-1 items-baseline font-mono text-2xs"
          data-testid="conversation-tool-title"
          title={title.title}
        >
          <span className="min-w-0 truncate">{title.head}</span>
          {title.tail ? <span className="shrink-0">{title.tail}</span> : null}
        </span>
        {status ?? (
          <ToolStatus
            result={result}
            pending={pending}
            duration={duration}
            toolKind={toolKind}
          />
        )}
      </button>
      <div id={bodyId} hidden={!open}>
        {open ? (
          <div className="space-y-2 border-t p-2">
            {inputFields && inputFields.length > 0 ? (
              <InputFields fields={inputFields} />
            ) : null}
            {inputText ? <ToolPane label="Input" text={inputText} /> : null}
            {diff ? <DiffPane diff={diff} /> : diffFallback}
            {/*
              A successful edit's output is `Edit applied to <path>` — the
              title, again, with less in it. Once the diff is on screen the
              pane is noise, so the diff replaces it. A FAILED call always
              shows its error.
            */}
            {resultText && (!diff || isFailure(result)) ? (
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
                  "rounded text-3xs text-muted-foreground underline-offset-2 hover:underline",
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
        "absolute right-1 top-1 inline-flex items-center gap-1 rounded border bg-card px-1 py-0.5 text-3xs text-muted-foreground opacity-0 transition-opacity hover:text-foreground group-hover:opacity-100 group-focus-within/pane:opacity-100 focus-visible:opacity-100",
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
      <div className="mb-0.5 text-3xs font-semibold uppercase tracking-wide text-muted-foreground">
        {label}
      </div>
      <div className="group/pane relative">
        <pre
          className={cn(
            "max-h-80 overflow-auto rounded bg-muted p-2 text-2xs leading-5 whitespace-pre-wrap",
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
function diffLines(diff: ToolDiff): string[] {
  if (diff.kind === "preview") return diff.text.split("\n");
  return [
    ...diff.oldText.split("\n").map((line) => `-${line}`),
    ...diff.newText.split("\n").map((line) => `+${line}`),
  ];
}

function DiffPane({ diff }: { diff: ToolDiff }) {
  const lines = diffLines(diff);
  return (
    <div>
      <div className="mb-0.5 text-3xs font-semibold uppercase tracking-wide text-muted-foreground">
        Diff
      </div>
      <div className="group/pane relative">
        <pre
          data-testid="conversation-diff-pane"
          className="max-h-80 overflow-auto rounded bg-muted p-2 font-mono text-2xs leading-5 whitespace-pre-wrap"
        >
          {lines.map((line, index) => (
            <div
              key={index}
              className={cn(
                "diff-line",
                line.startsWith("-")
                  ? "diff-del bg-destructive/5 text-destructive"
                  : line.startsWith("+")
                    ? "diff-add bg-tone-success-bg text-tone-success-text"
                    : "text-muted-foreground",
              )}
            >
              {line}
            </div>
          ))}
        </pre>
        <CopyButton text={lines.join("\n")} label="Copy output" />
      </div>
    </div>
  );
}

/**
 * The honest version of a missing diff.
 *
 * An `Edit` card whose title says `+12 −3` and whose body says only
 * `Edit applied to …` has told the reader nothing they did not already know,
 * and left them no way to find out. The hint names WHY (the hunk is not in
 * the summary payload) and the button goes and gets it — one request, on
 * demand, against the event the card is already sitting on.
 */
function MissingDiffNotice({
  sessionId,
  event,
  toolUseId,
  seq,
  disclosureId,
}: {
  sessionId: string;
  event: TelemetryEvent;
  toolUseId: string | null;
  seq: number;
  /** Same store as the card's open state — see `useDisclosure`. */
  disclosureId: string;
}) {
  const [requested, request] = useLatch(`${disclosureId}:full-diff`);
  const { data, error, isLoading, mutate } = useTelemetryEventPayload(sessionId, seq, requested);
  const fetched = matchFetchedTelemetryEvent(data, event);
  const diff = fetched ? fullPayloadDiff(fetched, toolUseId) : null;

  if (diff) return <DiffPane diff={diff} />;

  return (
    <div className="space-y-1" data-testid="conversation-diff-missing">
      <p className="text-3xs text-muted-foreground">
        {error
          ? `The full payload could not be loaded: ${error.message}`
          : requested && fetched
            ? "The full payload carries no diff for this edit."
            : "Diff not stored for this event — the summary payload carries the counts only."}
      </p>
      {!requested || error ? (
        <button
          type="button"
          className={cn(
            "text-3xs text-muted-foreground underline-offset-2 hover:underline",
            FOCUS_RING,
          )}
          onClick={() => {
            // `setRequested(true)` when it is ALREADY true leaves the SWR key
            // unchanged, so the retry issued no request at all and the only
            // way out of a failed fetch was a page reload.
            if (requested) void mutate();
            else request();
          }}
        >
          {error ? "Try again" : "View full diff"}
        </button>
      ) : isLoading ? (
        <p className="text-3xs text-muted-foreground">Loading the full payload…</p>
      ) : null}
    </div>
  );
}

/** The `old_string`/`new_string` pair on a full-mode event, if it has one. */
function fullPayloadDiff(event: TelemetryEvent, toolUseId: string | null): ToolDiff | null {
  for (const block of extractBlocks(event, "unknown")) {
    if (block.kind !== "tool_use") continue;
    // A round of parallel calls arrives on ONE event, so the id is what says
    // which of them this card is; a call with no id at all can only be the
    // single-call case, where the first block is the right one.
    if (toolUseId !== null && block.toolUseId !== null && block.toolUseId !== toolUseId) continue;
    const record = asRecord(block.input);
    const oldText = rawField(record, "old_string");
    const newText = rawField(record, "new_string");
    if (oldText !== null && newText !== null) return { kind: "replace", oldText, newText };
  }
  return null;
}

/** The arguments the title did not already say, one per row. */
function InputFields({ fields }: { fields: [string, string][] }) {
  return (
    <div>
      <div className="mb-0.5 text-3xs font-semibold uppercase tracking-wide text-muted-foreground">
        Input
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-3 text-2xs">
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
  const title = useMemo(() => toolCardTitleParts(block), [block.id]);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a block is immutable per id.
  const input = useMemo(() => toolInputPresentation(block), [block.id]);
  const duration = toolDuration(block);

  return (
    <ToolCardShell
      Icon={presentation.Icon}
      title={title}
      result={block.result}
      toolKind={block.toolClass}
      inputText={input.text}
      inputFields={input.fields}
      diff={input.diff}
      diffFallback={
        input.diffMissing ? (
          <MissingDiffNotice
            sessionId={block.callEvent.session_id}
            event={block.callEvent}
            toolUseId={block.toolUseId}
            seq={block.seq}
            disclosureId={block.id}
          />
        ) : null
      }
      duration={duration}
      occurredAt={block.callEvent.occurred_at}
      seq={block.seq}
      onOpenEvent={onOpenEvent}
      disclosureId={block.id}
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
/** Hover copy for a link the view matched by time rather than by name. */
const SUBAGENT_INFERRED_TITLE =
  "Best match: paired with the child session that started next, not by name.";

export function SubagentCard({
  block,
  childHref,
  child,
  inferred = false,
}: {
  block: ConversationSubagentBlock;
  childHref?: string | null;
  /** What the tree knows about the session this spawn started, when it knows any. */
  child?: SubagentChildSummary | null;
  /** The link was matched by TIME — render it as a guess, not a fact. */
  inferred?: boolean;
}) {
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a block is immutable per id.
  const title = useMemo(() => subagentCardTitle(block), [block.id]);
  /*
   * The description is already the title (`Subagent: write the exhausted-
   * retries test`), so an Input pane repeating it is a disclosure that opens
   * onto the line the reader just clicked.
   */
  const description = block.description?.trim() ?? "";
  const inputText = title.head === `Subagent: ${description}` ? "" : description;

  return (
    <ToolCardShell
      Icon={Users}
      title={title}
      result={null}
      pending={false}
      inputText={inputText}
      // A spawn has no tool result to derive a status from — what it has is a
      // CHILD SESSION, and its state and length are the two facts a reader
      // scanning the column wants. The only card with an empty right side was
      // the one card whose work happened somewhere else.
      status={
        child ? (
          <span className="flex shrink-0 items-center gap-1">
            <Badge
              variant="outline"
              size="tight"
              data-status={child.status}
              data-status-kind="state"
              className="h-4"
            >
              <span className="font-mono text-3xs text-muted-foreground">
                {child.duration ? `${child.status} · ${child.duration}` : child.status}
              </span>
            </Badge>
          </span>
        ) : undefined
      }
      occurredAt={block.event.occurred_at}
      seq={block.seq}
      disclosureId={block.id}
      testId="conversation-subagent-card"
      footer={
        childHref ? (
          <Link
            href={childHref}
            className={cn(
              "inline-block text-3xs text-muted-foreground underline-offset-2 hover:underline",
              FOCUS_RING,
            )}
            // A time-matched link is a GUESS. Several agents launched in one
            // assistant message share an `occurred_at`, so the order their
            // hosts registered in decided the pairing — say so rather than
            // sending the reader into another agent's transcript as fact.
            title={inferred ? SUBAGENT_INFERRED_TITLE : undefined}
            data-inferred={inferred ? "true" : undefined}
          >
            {inferred ? "Open likely subagent transcript ↗" : "Open subagent transcript ↗"}
          </Link>
        ) : null
      }
    />
  );
}

/** What the session tree can say about a spawned child, at a glance. */
export interface SubagentChildSummary {
  status: "running" | "done";
  /** `2m`, `45s` — null when the session's own timestamps do not support one. */
  duration: string | null;
}

/** Narrowing helper for callers folding a mixed block list. */
export function isToolBlock(
  block: ConversationBlock,
): block is ConversationToolBlock | ConversationSubagentBlock {
  return block.kind === "tool" || block.kind === "subagent";
}
