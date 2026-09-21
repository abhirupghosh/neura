import type { TelemetryToolClass } from "@/lib/api/telemetry";

/**
 * Tool name -> coarse tool class, shared with the server-side
 * `tool_class=` filter on `GET /api/telemetry/sessions/{id}/events`.
 *
 * The taxonomy is pinned by `tests/fixtures/tool_class_taxonomy.json` at
 * the repo root: `tool-class.test.ts` asserts this function against every
 * fixture case, and `tests/test_telemetry_helpers.py` asserts the SQL
 * filter (`_tool_class_clause`) against the same file. Edit the fixture
 * and both suites go red until both classifiers agree again.
 */
const EXACT_NAMES = new Map<string, TelemetryToolClass>(
  Object.entries({
    bash: "shell",
    exec_command: "shell",
    exec: "shell",
    run_terminal_command: "shell",
    write_stdin: "shell",
    send_input: "shell",

    read: "file_read",
    read_file: "file_read",
    view_image: "file_read",

    edit: "file_edit",
    multiedit: "file_edit",
    apply_patch: "file_edit",
    str_replace: "file_edit",
    search_replace: "file_edit",
    insert: "file_edit",

    write: "file_write",
    create_file: "file_write",

    grep: "search",
    glob: "search",
    tool_search: "search",
    search_query: "search",
    image_query: "search",

    task: "subagent",
    taskcreate: "subagent",
    wait_agent: "subagent",
    close_agent: "subagent",

    todowrite: "plan",
    enterplanmode: "plan",
    exitplanmode: "plan",
    update_plan: "plan",

    webfetch: "network",
    websearch: "network",
    web: "network",
    weather: "network",
    finance: "network",
    sports: "network",
  } satisfies Record<string, TelemetryToolClass>),
);

/**
 * Precedence: exact names, then mcp, then browser, then the bare `agent`
 * substring, then `other`. The mcp/browser rules deliberately outrank the
 * `agent` substring so `mcp__exa__agent_run` reads as an MCP call rather
 * than a subagent spawn — that ordering is what makes the classes a
 * partition on both sides.
 */
export function classifyToolClassKey(name: string | null): TelemetryToolClass {
  if (!name) return "other";
  const lower = name.trim().toLowerCase();

  const exact = EXACT_NAMES.get(lower);
  if (exact) return exact;

  if (lower.startsWith("mcp__") || lower.includes("mcp_")) return "mcp";
  if (lower.startsWith("browser_") || lower.includes("playwright")) return "browser";
  if (lower.includes("agent")) return "subagent";
  return "other";
}

/**
 * Event types that carry their class in `type` rather than in a tool name.
 *
 * These payloads have no `name`/`tool` field at all — a `subagent_spawn`
 * carries `subagent_type`, a `plan_update` carries the plan — so the
 * server-side `_tool_class_clause` matches them on `type` and the two
 * rules never collide in practice. Without this map the reader counted
 * them under "Other" while `tool_class=other` explicitly excludes them:
 * the chip count and the filtered list disagreed.
 */
const EVENT_TYPE_CLASSES = new Map<string, TelemetryToolClass>(
  Object.entries({
    subagent_spawn: "subagent",
    plan_update: "plan",
    mcp_call: "mcp",
  } satisfies Record<string, TelemetryToolClass>),
);

/**
 * Classify a transcript event, using its `type` first and its tool name
 * second. Mirrors the server-side filter, which ORs a `type = '...'`
 * predicate onto the name predicates for exactly these three classes.
 */
export function classifyEventToolClassKey(
  eventType: string | null | undefined,
  name: string | null,
): TelemetryToolClass {
  const byType = eventType ? EVENT_TYPE_CLASSES.get(eventType) : undefined;
  if (byType) return byType;
  return classifyToolClassKey(name);
}
