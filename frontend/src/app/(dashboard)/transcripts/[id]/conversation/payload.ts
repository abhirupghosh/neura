/**
 * Provider-agnostic payload extraction for the conversation reader.
 *
 * The Events view (`../page.tsx`) carries module-private helpers that each
 * answer ONE question about an event and return at most ONE answer:
 * `extractToolCall` returns the first `tool_use` block and returns, so a turn
 * that fires three tools in parallel reads as one call; `extractMessageText`
 * flattens thinking and tool blocks into prose. That is the right shape for a
 * scanning list and the wrong shape for a reader that has to pair a call with
 * its result.
 *
 * This module generalises those same provider branches to N blocks. The
 * branches are copied rather than re-derived so the two views never disagree
 * about what a payload says; when page.tsx is re-pointed at this module (a
 * later item), its private copies disappear.
 *
 * Nothing here touches React or the network: it is a pure function of one
 * `TelemetryEvent`.
 */

import type {
  TelemetryEvent,
  TelemetrySummaryBlock,
  TelemetryTool,
  TelemetryToolClass,
} from "@/lib/api/telemetry";

import { classifyToolClassKey } from "../tool-class";

// ---------------------------------------------------------------------------
// Scalar helpers (copied from page.tsx so the two views summarise alike)
// ---------------------------------------------------------------------------

export function truncateInline(s: string, max = 120): string {
  return s.length > max ? s.slice(0, max - 1) + "…" : s;
}

export function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** First non-empty string (or scalar) among `keys`, truncated for inline use. */
export function readString(
  record: Record<string, unknown>,
  ...keys: string[]
): string | null {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) {
      return truncateInline(value.trim(), 180);
    }
    if (typeof value === "number" || typeof value === "boolean") {
      return String(value);
    }
  }
  return null;
}

/** Tool arguments arrive as a JSON string from some tools; parse those. */
export function normalizeToolInput(input: unknown): unknown {
  if (typeof input !== "string") return input;
  const trimmed = input.trim();
  if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return input;
  try {
    return JSON.parse(trimmed);
  } catch {
    return input;
  }
}

/** The one-line "what did this call actually do" string, per tool class. */
export function summarizeToolInput(
  input: unknown,
  key: TelemetryToolClass,
): string | null {
  const record = asRecord(input);
  if (!record) {
    return typeof input === "string" ? truncateInline(input, 180) : null;
  }

  if (key === "shell") {
    return readString(record, "command", "cmd", "chars");
  }
  if (key === "file_read" || key === "file_edit" || key === "file_write") {
    const path = readString(record, "file_path", "path", "filename", "target_file", "file");
    const oldString = readString(record, "old_string");
    const newString = readString(record, "new_string", "content");
    if (path && oldString && newString) {
      return `${path} · ${truncateInline(oldString, 64)} -> ${truncateInline(newString, 64)}`;
    }
    if (path) return path;
  }
  if (key === "search") {
    const query = readString(record, "query", "pattern", "q");
    const path = readString(record, "path", "include", "glob");
    if (query && path) return `${query} · ${path}`;
    return query ?? path;
  }
  if (key === "subagent") {
    return readString(record, "description", "prompt", "message", "target");
  }
  if (key === "plan") {
    const plan = record.plan;
    if (Array.isArray(plan)) return `${plan.length} plan items`;
    return readString(record, "step", "status");
  }
  if (key === "mcp") {
    return readString(record, "server", "tool", "resource", "uri", "query");
  }
  if (key === "browser" || key === "network") {
    return readString(record, "url", "location", "q", "query", "ref_id");
  }
  return readString(record, "name", "type", "id");
}

/**
 * Keys the backend's `_summarize_tool_input` emits, in its order.
 *
 * Mirrors `api_telemetry.py` exactly. Order matters: the summary is
 * `"<key>=<value> <key>=<value>"` and a value can contain spaces
 * (`command=uv run pytest -q`), so the only way back is to split on the
 * known keys rather than on whitespace.
 */
const SUMMARY_INPUT_KEYS = [
  "cmd",
  "command",
  "path",
  "file_path",
  "target_file",
  "pattern",
  "query",
  "q",
  "url",
] as const;

/**
 * A Read's line window and an Edit's churn — the backend's LAST four keys.
 *
 * Split off from the text keys because they cannot be parsed the same way.
 * Every key above takes a free-form value, so the only way back is to split
 * on the next known key; these four take an integer, and an integer key is
 * exactly the shape a shell argument or an API query string is full of
 * (`curl … -d offset=0 -d limit=50`). Matched greedily, `offset=` inside a
 * `command=` value silently truncated the command the card showed, the
 * command the `$ …` pane showed, and the command the Copy button copied —
 * a reader auditing what ran was shown something that never ran.
 */
const SUMMARY_NUMERIC_KEYS = ["offset", "limit", "lines_added", "lines_removed"] as const;

const SUMMARY_INPUT_PATTERN = new RegExp(
  `(?:^|\\s)(${SUMMARY_INPUT_KEYS.join("|")})=`,
  "g",
);

/**
 * The numeric tail, as the backend can only ever emit it: those four keys, in
 * that order, each with a bare integer, running to the end of the summary.
 *
 * Anchored at `$` and requiring the WHOLE tail to be well-formed is what
 * rejects the shell case: `command=curl … -d offset=0 -d limit=50` has ` -d `
 * between the pairs, so no numeric split is taken at all and the command
 * survives intact. `_summarize_tool_input` emits keys in a fixed order and
 * these four are last, so a genuine read window always matches.
 */
const SUMMARY_NUMERIC_TAIL = new RegExp(
  `(?:^|\\s)((?:${SUMMARY_NUMERIC_KEYS.join("|")})=-?\\d+(?:\\s(?:${SUMMARY_NUMERIC_KEYS.join(
    "|",
  )})=-?\\d+)*)$`,
);

/** Keys whose value is a shell command — never paired with a read window. */
const SUMMARY_COMMAND_KEYS = new Set<string>(["cmd", "command"]);

/**
 * The inverse of the backend's `key=value` tool-input summary.
 *
 * Summary mode is the ONLY mode this reader requests, and it ships
 * `input_summary` with the raw arguments dropped. Parsing the summary back
 * into a record is what lets `summarizeToolInput` produce the same per-class
 * title it produces from a raw payload — rather than the card degrading to a
 * bare verb. Returns null for anything that is not that shape (a JSON dump, a
 * bare string), so callers can fall back to the summary verbatim.
 */
export function parseInputSummary(summary: string): Record<string, string> | null {
  const record: Record<string, string> = {};

  /*
   * A SHELL COMMAND IS OPAQUE. Everything from a `cmd=`/`command=` key to
   * the end of the summary is its value, verbatim — nothing inside it is a
   * key, and nothing after it belongs to anything else.
   *
   * The command can contain any of the tokens this file splits on: `gh api
   * graphql -f query=…`, `curl -d q=…`, `rg --json pattern=…`, `make install
   * path=/usr/local`, `sed -n offset=1`. Splitting on the first one it
   * happened to contain cut the command there, and the card title, the `$ …`
   * input pane and the Copy button then all showed a command that never ran
   * — the one failure an auditor reading a transcript cannot detect.
   *
   * It vetoes the numeric tail for the same reason (a bare `offset=0` at the
   * end of an argument list looks exactly like a read window), and the head
   * BEFORE the command key still parses normally, so a hypothetical input
   * carrying both keeps whichever the backend emitted first.
   */
  const command = SUMMARY_COMMAND_KEY_PATTERN.exec(summary);
  const head = command ? summary.slice(0, command.index) : summary;
  if (command) {
    const value = summary.slice(command.index + command[0].length).trim();
    if (value) record[command[1]] = value;
  } else {
    // Peel the numeric tail off FIRST, so the free-form keys below never have
    // to reason about it — and only when the whole tail is well-formed.
    const tail = SUMMARY_NUMERIC_TAIL.exec(summary);
    if (tail) {
      for (const pair of tail[1].split(" ")) {
        const separator = pair.indexOf("=");
        record[pair.slice(0, separator)] = pair.slice(separator + 1);
      }
      return parseFreeFormKeys(summary.slice(0, tail.index), record);
    }
  }

  return parseFreeFormKeys(head, record);
}

/** Split a command-free stretch of summary on the known free-form keys. */
function parseFreeFormKeys(
  head: string,
  record: Record<string, string>,
): Record<string, string> | null {
  const matches = Array.from(head.matchAll(SUMMARY_INPUT_PATTERN));
  matches.forEach((match, index) => {
    const key = match[1];
    const start = (match.index ?? 0) + match[0].length;
    const end = index + 1 < matches.length ? matches[index + 1].index : head.length;
    const value = head.slice(start, end ?? head.length).trim();
    if (value) record[key] = value;
  });
  return Object.keys(record).length > 0 ? record : null;
}

/**
 * The first `cmd=`/`command=` in a summary — everything after it is its value.
 * Its own non-global regex: `exec` on `SUMMARY_INPUT_PATTERN` would advance
 * that shared object's `lastIndex`.
 */
const SUMMARY_COMMAND_KEY_PATTERN = new RegExp(
  `(?:^|\\s)(${[...SUMMARY_COMMAND_KEYS].join("|")})=`,
);

/** An integer that is genuinely an integer: `true` is a malformed exit code. */
function readInt(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return Math.trunc(value);
}

function readFlag(value: unknown): boolean {
  // JSONB projects booleans to text on some paths, same tolerance as the
  // backend's `_summary_flag`.
  return value === true || (typeof value === "string" && value.trim().toLowerCase() === "true");
}

/** Raw (untruncated) string read — `readString` is for inline display. */
function rawString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

// ---------------------------------------------------------------------------
// Block extraction
// ---------------------------------------------------------------------------

export type ExtractedBlock =
  /**
   * `truncated` is the backend saying it CLIPPED this text (summary mode is
   * the only mode this view requests, and its cap is 500 chars). Without it
   * a 4 KB answer ended mid-sentence with nothing on screen admitting the
   * rest existed, and no way to ask for it.
   */
  | { kind: "text"; text: string; truncated?: boolean }
  | { kind: "thinking"; text: string | null; redacted: boolean; truncated?: boolean }
  | {
      kind: "tool_use";
      toolUseId: string | null;
      name: string | null;
      inputSummary: string | null;
      input: unknown;
      /**
       * The edit hunk the backend precomputed, `-`/`+` prefixed. Null on
       * every non-edit and on a backend predating `diff_preview`; full-payload
       * mode carries `old_string`/`new_string` on `input` instead.
       */
      diffPreview: string | null;
    }
  | { kind: "tool_result"; toolUseId: string | null; text: string | null; isError: boolean }
  | { kind: "truncated"; dropped: number };

/** Mirrors `_CODEX_TOOL_CALL_TYPES` in `src/neura/server/api_telemetry.py`. */
const CODEX_TOOL_CALL_TYPES = new Set([
  "function_call",
  "local_shell_call",
  "custom_tool_call",
]);

/** Mirrors `_CODEX_TOOL_OUTPUT_TYPES`. */
const CODEX_TOOL_OUTPUT_TYPES = new Set([
  "function_call_output",
  "local_shell_call_output",
  "custom_tool_call_output",
]);

/**
 * Event types whose body IS a tool result.
 *
 * Only consulted on the legacy-summary and raw-Grok paths, where the payload
 * carries bare output text with nothing saying what it is output *of*.
 */
const RESULT_EVENT_TYPES = new Set([
  "tool_result",
  "exec_command_end",
  "function_call_output",
]);

/**
 * `inferTool` — copied verbatim from `page.tsx`.
 *
 * Used when the session row says nothing about the provider, which happens on
 * mixed-provider sessions and on the fixtures.
 */
export function inferTool(event: TelemetryEvent): TelemetryTool | "unknown" {
  const p = event.payload as Record<string, unknown>;
  // Claude JSONL lines carry top-level `sessionId` + `uuid`; Codex wraps
  // its semantic body in an inner `payload`.
  if (typeof p.sessionId === "string" || typeof p.uuid === "string") {
    return "claude";
  }
  if (p.git_remotes || p.hunkId || p.tool_calls) return "grok";
  if (p.payload && typeof p.payload === "object") return "codex";
  return "unknown";
}

function toolUseBlock(
  toolUseId: string | null,
  name: string | null,
  rawInput: unknown,
): ExtractedBlock {
  const input = normalizeToolInput(rawInput);
  return {
    kind: "tool_use",
    toolUseId,
    name,
    inputSummary:
      input === undefined ? null : summarizeToolInput(input, classifyToolClassKey(name)),
    input,
    diffPreview: null,
  };
}

/** Path (1): the backend's structured per-block projection, mapped 1:1. */
function fromSummaryBlocks(blocks: unknown[]): ExtractedBlock[] {
  const out: ExtractedBlock[] = [];
  for (const entry of blocks) {
    const record = asRecord(entry) as (TelemetrySummaryBlock & Record<string, unknown>) | null;
    if (!record) continue;
    switch (record.type) {
      case "text": {
        const text = rawString(record.text);
        // Only when the server SAID so — an absent flag must not read as a
        // deliberate "this is complete".
        if (text) {
          out.push(
            readFlag(record.truncated)
              ? { kind: "text", text, truncated: true }
              : { kind: "text", text },
          );
        }
        break;
      }
      case "thinking":
        out.push({
          kind: "thinking",
          text: rawString(record.text),
          redacted: readFlag(record.redacted),
          ...(readFlag(record.truncated) ? { truncated: true } : {}),
        });
        break;
      case "tool_use":
        out.push({
          kind: "tool_use",
          toolUseId: rawString(record.id),
          name: rawString(record.name),
          // Summary mode ships the one-line summary and drops the arguments;
          // the card renders the summary and offers raw JSON as an expansion
          // against the full payload, not against this.
          inputSummary: rawString(record.input_summary),
          input: undefined,
          diffPreview: rawString(record.diff_preview),
        });
        break;
      case "tool_result":
        out.push({
          kind: "tool_result",
          toolUseId: rawString(record.tool_use_id),
          text: rawString(record.text),
          isError: readFlag(record.is_error),
        });
        break;
      case "truncated": {
        const dropped = readInt(record.dropped);
        if (dropped !== null) out.push({ kind: "truncated", dropped });
        break;
      }
      default:
        break;
    }
  }
  return out;
}

/**
 * Path (2): the legacy flattened summary — one `text`, one tool `name`.
 *
 * A backend predating the `blocks` projection still has to read, so the view
 * degrades to a single block rather than an empty turn. Pairing then falls
 * back to call order, because there are no ids to pair on.
 */
function fromLegacySummary(
  payload: Record<string, unknown>,
  eventType: string,
): ExtractedBlock[] {
  const text = rawString(payload.text);
  if (RESULT_EVENT_TYPES.has(eventType)) {
    const exitCode = readInt(payload.exit_code);
    return [
      {
        kind: "tool_result",
        toolUseId: null,
        text,
        isError: readFlag(payload.is_error) || (exitCode !== null && exitCode !== 0),
      },
    ];
  }
  const name = rawString(payload.name);
  const inputSummary = rawString(payload.input_summary);
  if (name || inputSummary) {
    return [
      {
        kind: "tool_use",
        toolUseId: null,
        name,
        inputSummary,
        input: undefined,
        // The legacy flat summary predates per-block projection entirely, so
        // it can never carry a hunk.
        diffPreview: null,
      },
    ];
  }
  return text ? [{ kind: "text", text }] : [];
}

/** Claude `message.content`, every entry — not just the first tool block. */
function fromClaude(payload: Record<string, unknown>): ExtractedBlock[] {
  const message = asRecord(payload.message);
  if (!message) return [];
  const content = message.content;
  if (typeof content === "string") {
    return content.trim() ? [{ kind: "text", text: content }] : [];
  }
  if (!Array.isArray(content)) return [];

  const out: ExtractedBlock[] = [];
  for (const entry of content) {
    const b = asRecord(entry);
    if (!b) continue;
    if (b.type === "text") {
      const text = rawString(b.text);
      if (text) out.push({ kind: "text", text });
    } else if (b.type === "redacted_thinking") {
      out.push({ kind: "thinking", text: null, redacted: true });
    } else if (b.type === "thinking") {
      out.push({
        kind: "thinking",
        text: rawString(b.thinking) ?? rawString(b.text),
        redacted: false,
      });
    } else if (b.type === "tool_use") {
      out.push(toolUseBlock(rawString(b.id), rawString(b.name), b.input));
    } else if (b.type === "tool_result") {
      out.push({
        kind: "tool_result",
        toolUseId: rawString(b.tool_use_id),
        text: claudeResultText(b.content),
        isError: readFlag(b.is_error),
      });
    }
  }
  return out;
}

/** `tool_result.content` is a string or a list of `{type, text}` parts. */
function claudeResultText(content: unknown): string | null {
  if (typeof content === "string") return content.trim() ? content : null;
  if (!Array.isArray(content)) return null;
  const parts = content
    .map((x) => {
      if (typeof x === "string") return x;
      const record = asRecord(x);
      return record && typeof record.text === "string" ? record.text : null;
    })
    .filter((x): x is string => Boolean(x && x.trim()));
  return parts.length ? parts.join("\n") : null;
}

/** Codex response items: `payload.payload` carries the semantic body. */
function fromCodex(payload: Record<string, unknown>): ExtractedBlock[] {
  const inner = asRecord(payload.payload);
  if (!inner) return [];
  const innerType = typeof inner.type === "string" ? inner.type : "";

  if (CODEX_TOOL_CALL_TYPES.has(innerType)) {
    const rawInput =
      inner.arguments !== undefined
        ? inner.arguments
        : inner.input !== undefined
          ? inner.input
          : // `local_shell_call` carries no `arguments` at all — its command
            // lives under `action`.
            inner.action;
    return [
      toolUseBlock(
        rawString(inner.call_id) ?? rawString(inner.id),
        rawString(inner.name) ?? rawString(inner.tool) ?? rawString(inner.tool_name),
        rawInput,
      ),
    ];
  }

  if (CODEX_TOOL_OUTPUT_TYPES.has(innerType)) {
    const exitCode = readInt(inner.exit_code) ?? readInt(inner.exitCode);
    return [
      {
        kind: "tool_result",
        toolUseId: rawString(inner.call_id) ?? rawString(inner.id),
        text:
          rawString(inner.output) ??
          rawString(inner.content) ??
          rawString(inner.text) ??
          rawString(inner.stdout) ??
          rawString(inner.stderr),
        isError: readFlag(inner.is_error) || (exitCode !== null && exitCode !== 0),
      },
    ];
  }

  if (innerType === "reasoning") {
    for (const key of ["summary", "content", "text"] as const) {
      const text = reasoningText(inner[key]);
      if (text) return [{ kind: "thinking", text, redacted: false }];
    }
    return [];
  }

  const text = rawString(inner.text) ?? rawString(inner.message) ?? rawString(inner.content);
  return text ? [{ kind: "text", text }] : [];
}

/** Codex reasoning is a string, or a list of `{type: summary_text, text}`. */
function reasoningText(value: unknown): string | null {
  if (typeof value === "string") return value.trim() ? value : null;
  if (!Array.isArray(value)) return null;
  const parts: string[] = [];
  for (const entry of value) {
    if (typeof entry === "string") {
      if (entry.trim()) parts.push(entry);
      continue;
    }
    const record = asRecord(entry);
    if (!record) continue;
    const text =
      rawString(record.text) ?? rawString(record.summary) ?? rawString(record.content);
    if (text) parts.push(text);
  }
  return parts.length ? parts.join("\n\n") : null;
}

/** Grok: `tool_calls` (EVERY entry), the flat `tool_name` shape, or prose. */
function fromGrok(payload: Record<string, unknown>, eventType: string): ExtractedBlock[] {
  const out: ExtractedBlock[] = [];
  const calls = payload.tool_calls;
  if (Array.isArray(calls)) {
    // Grok carries the assistant's prose in a SIBLING `content` string —
    // `grok/assistant_message.json` has both — and returning as soon as the
    // calls were collected dropped the model's own words from the transcript
    // entirely. Prose first: it is what the calls below it were for.
    const prose = rawString(payload.content);
    if (prose) out.push({ kind: "text", text: prose });
    for (const call of calls) {
      const record = asRecord(call);
      if (!record) continue;
      out.push(
        toolUseBlock(
          rawString(record.id) ?? rawString(record.tool_call_id) ?? rawString(record.call_id),
          rawString(record.name) ?? rawString(record.tool) ?? rawString(record.tool_name),
          record.arguments !== undefined ? record.arguments : record.input,
        ),
      );
    }
  }
  if (out.length === 0 && typeof payload.tool_name === "string") {
    out.push(
      toolUseBlock(
        rawString(payload.tool_call_id) ?? rawString(payload.call_id),
        payload.tool_name,
        payload.arguments !== undefined ? payload.arguments : payload.input,
      ),
    );
  }
  if (out.length > 0) return out;

  if (RESULT_EVENT_TYPES.has(eventType)) {
    const exitCode = readInt(payload.exit_code) ?? readInt(payload.exitCode);
    const text =
      rawString(payload.output) ??
      rawString(payload.result) ??
      rawString(payload.content) ??
      rawString(payload.text);
    if (text !== null) {
      return [
        {
          kind: "tool_result",
          toolUseId: rawString(payload.tool_call_id) ?? rawString(payload.call_id),
          text,
          isError: readFlag(payload.is_error) || (exitCode !== null && exitCode !== 0),
        },
      ];
    }
  }

  const content = payload.content;
  if (typeof content === "string") {
    return content.trim() ? [{ kind: "text", text: content }] : [];
  }
  if (Array.isArray(content)) {
    const texts = content
      .map((block) => {
        const record = asRecord(block);
        return record ? rawString(record.text) : null;
      })
      .filter((text): text is string => text !== null);
    if (texts.length) return [{ kind: "text", text: texts.join("\n\n") }];
  }
  return [];
}

/**
 * Every renderable block on one event, in payload order.
 *
 * Precedence:
 *  1. the backend's structured `blocks` projection — authoritative,
 *  2. the legacy flattened summary — one block, so an older backend still
 *     renders,
 *  3. the raw payload, walked per provider.
 *
 * `tool === "unknown"` tries all three providers in Claude → Codex → Grok
 * order, exactly like the page.tsx helpers do.
 */
export function extractBlocks(
  event: TelemetryEvent,
  tool: TelemetryTool | "unknown",
): ExtractedBlock[] {
  const payload = (event.payload ?? {}) as Record<string, unknown>;

  if (payload._summary === true) {
    if (Array.isArray(payload.blocks)) {
      const mapped = fromSummaryBlocks(payload.blocks);
      if (mapped.length > 0) return mapped;
    }
    return fromLegacySummary(payload, event.type);
  }

  const out: ExtractedBlock[] = [];
  if (tool === "claude" || tool === "unknown") out.push(...fromClaude(payload));
  if (out.length === 0 && (tool === "codex" || tool === "unknown")) {
    out.push(...fromCodex(payload));
  }
  if (out.length === 0 && (tool === "grok" || tool === "unknown")) {
    out.push(...fromGrok(payload, event.type));
  }
  return out;
}

// ---------------------------------------------------------------------------
// Scalar facts about an event
// ---------------------------------------------------------------------------

export function extractExitCode(event: TelemetryEvent): number | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  for (const source of [payload, asRecord(payload.payload) ?? {}]) {
    // `true` is a malformed payload, not exit status 1 — same rule as the
    // backend's `_summary_int`.
    const code = readInt(source.exit_code) ?? readInt(source.exitCode);
    if (code !== null) return code;
  }
  return null;
}

export function extractDurationMs(event: TelemetryEvent): number | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  for (const source of [payload, asRecord(payload.payload) ?? {}]) {
    const ms = readInt(source.duration_ms) ?? readInt(source.durationMs);
    if (ms !== null) return ms;
  }
  return null;
}

export function extractSubtype(event: TelemetryEvent): string | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  const direct = rawString(payload.subtype);
  if (direct) return direct.trim();
  const inner = asRecord(payload.payload);
  const nested = inner ? rawString(inner.subtype) : null;
  return nested ? nested.trim() : null;
}

/**
 * A compaction boundary — the point where the harness replaced the transcript
 * with a summary of itself.
 *
 * `isCompactSummary` marks the summary turn; `compact_boundary` marks the
 * system line. Summary mode folds `subtype` into `type` when `type` was absent
 * (`_summarize_event_payload`'s `meta` takes the FIRST of type/status/event/
 * subtype), so the boundary can arrive under either key.
 */
export function isCompactionEvent(event: TelemetryEvent): boolean {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  if (readFlag(payload.isCompactSummary)) return true;
  if (extractSubtype(event) === "compact_boundary") return true;
  return rawString(payload.type)?.trim() === "compact_boundary";
}

/**
 * Hook output, when the event carries any.
 *
 * Claude attaches it as `payload.attachment` with a `hook_*` type;
 * `hook_blocking_error` is the one that changed what happened, so it is the
 * only one the reader shows by default.
 *
 * NOTE: summary mode does NOT preserve the attachment today — the backend's
 * `meta` reads `type`/`status`/`event`/`subtype` off the top level, and the
 * `hook_blocking` fixture's top-level `type` is `"system"`. The `type`/
 * `subtype` fallback below is therefore forward-looking: it fires only if a
 * summary ever surfaces the `hook_*` string, and costs nothing until then.
 */
export function extractHookOutcome(
  event: TelemetryEvent,
): { blocking: boolean; text: string | null } | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  const attachment = asRecord(payload.attachment);
  const attachmentType = attachment ? rawString(attachment.type)?.trim() ?? null : null;
  const summaryType = rawString(payload.type)?.trim() ?? extractSubtype(event);
  let type: string | null = null;
  if (attachmentType?.startsWith("hook_")) {
    type = attachmentType;
  } else if (summaryType?.startsWith("hook_")) {
    type = summaryType;
  }
  if (!type) return null;

  const text = attachment
    ? rawString(attachment.stderr) ?? rawString(attachment.stdout)
    : rawString(payload.text);
  return { blocking: type === "hook_blocking_error", text };
}

/** Task/subagent spawn names, by any of the three shapes that carry them. */
const SUBAGENT_TOOL_NAMES = new Set(["task", "taskcreate", "agent"]);

export function extractSubagentSpawn(
  event: TelemetryEvent,
): { subagentType: string | null; description: string | null } | null {
  const payload = (event.payload ?? {}) as Record<string, unknown>;
  if (event.type === "subagent_spawn") {
    return {
      subagentType: rawString(payload.subagent_type) ?? rawString(payload.subagentType),
      description: readString(payload, "description", "prompt", "message"),
    };
  }

  for (const block of extractBlocks(event, inferTool(event))) {
    if (block.kind !== "tool_use") continue;
    if (!block.name || !SUBAGENT_TOOL_NAMES.has(block.name.trim().toLowerCase())) continue;
    const input = asRecord(block.input);
    return {
      subagentType: input ? readString(input, "subagent_type", "subagentType") : null,
      description:
        (input ? readString(input, "description", "prompt") : null) ?? block.inputSummary,
    };
  }
  return null;
}
