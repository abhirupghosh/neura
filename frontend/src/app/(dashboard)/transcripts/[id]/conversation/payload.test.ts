import { describe, expect, it } from "vitest";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import {
  extractBlocks,
  extractDurationMs,
  extractExitCode,
  extractHookOutcome,
  extractSubagentSpawn,
  extractSubtype,
  inferTool,
  isCompactionEvent,
  parseInputSummary,
} from "./payload";

/** Minimal event literal — only the fields the extractors read. */
function ev(
  type: string,
  payload: Record<string, unknown>,
  overrides: Partial<TelemetryEvent> = {},
): TelemetryEvent {
  return {
    id: `e-${type}-${JSON.stringify(payload).length}`,
    session_id: "s1",
    seq: 1,
    type: type as TelemetryEvent["type"],
    payload,
    occurred_at: "2026-05-30T12:00:00Z",
    ingested_at: "2026-05-30T12:00:00Z",
    ...overrides,
  };
}

describe("inferTool", () => {
  it("matches the page.tsx original on each provider's marker keys", () => {
    expect(inferTool(ev("user_message", { sessionId: "abc" }))).toBe("claude");
    expect(inferTool(ev("user_message", { uuid: "abc" }))).toBe("claude");
    expect(inferTool(ev("tool_call", { tool_calls: [] }))).toBe("grok");
    expect(inferTool(ev("tool_call", { git_remotes: ["origin"] }))).toBe("grok");
    expect(inferTool(ev("response_item", { payload: { type: "reasoning" } }))).toBe("codex");
    expect(inferTool(ev("system_message", { nothing: true }))).toBe("unknown");
  });

  it("prefers claude over codex when both markers are present, like the original", () => {
    expect(inferTool(ev("assistant_message", { uuid: "u", payload: {} }))).toBe("claude");
  });
});

describe("extractBlocks — path 1 (structured summary blocks)", () => {
  it("maps every block kind 1:1", () => {
    const blocks = extractBlocks(
      ev("assistant_message", {
        _summary: true,
        blocks: [
          { type: "text", text: "hello" },
          { type: "thinking", text: "hmm" },
          { type: "thinking", redacted: true },
          { type: "tool_use", id: "toolu_1", name: "Bash", input_summary: "ls" },
          { type: "tool_result", tool_use_id: "toolu_1", text: "out", is_error: true },
          { type: "truncated", dropped: 17 },
        ],
      }),
      "claude",
    );
    expect(blocks).toEqual([
      { kind: "text", text: "hello" },
      { kind: "thinking", text: "hmm", redacted: false },
      { kind: "thinking", text: null, redacted: true },
      {
        kind: "tool_use",
        toolUseId: "toolu_1",
        name: "Bash",
        inputSummary: "ls",
        input: undefined,
        diffPreview: null,
      },
      { kind: "tool_result", toolUseId: "toolu_1", text: "out", isError: true },
      { kind: "truncated", dropped: 17 },
    ]);
  });

  it("keeps every parallel tool_use, not just the first", () => {
    const blocks = extractBlocks(
      ev("assistant_message", {
        _summary: true,
        blocks: [
          { type: "tool_use", id: "a", name: "Read" },
          { type: "tool_use", id: "b", name: "Grep" },
          { type: "tool_use", id: "c", name: "Bash" },
        ],
      }),
      "claude",
    );
    expect(blocks.map((b) => (b.kind === "tool_use" ? b.name : b.kind))).toEqual([
      "Read",
      "Grep",
      "Bash",
    ]);
  });
});

describe("extractBlocks — path 2 (legacy flattened summary)", () => {
  it("synthesises a text block from `text`", () => {
    expect(extractBlocks(ev("user_message", { _summary: true, text: "hi" }), "claude")).toEqual([
      { kind: "text", text: "hi" },
    ]);
  });

  it("synthesises an id-less tool_use from `name` + `input_summary`", () => {
    expect(
      extractBlocks(
        ev("tool_call", { _summary: true, name: "Bash", input_summary: "git status" }),
        "claude",
      ),
    ).toEqual([
      {
        kind: "tool_use",
        toolUseId: null,
        name: "Bash",
        inputSummary: "git status",
        input: undefined,
        diffPreview: null,
      },
    ]);
  });

  it("reads a result event's `text` as a tool_result, with exit code as error", () => {
    expect(
      extractBlocks(ev("tool_result", { _summary: true, text: "boom", exit_code: 2 }), "codex"),
    ).toEqual([{ kind: "tool_result", toolUseId: null, text: "boom", isError: true }]);
  });
});

describe("extractBlocks — path 3 (raw payloads, per provider)", () => {
  it("walks a Claude message.content array", () => {
    const blocks = extractBlocks(
      ev("assistant_message", {
        uuid: "u1",
        message: {
          content: [
            { type: "thinking", thinking: "let me look" },
            { type: "text", text: "Reading now." },
            { type: "tool_use", id: "toolu_9", name: "Read", input: { file_path: "/a.py" } },
          ],
        },
      }),
      "claude",
    );
    expect(blocks).toEqual([
      { kind: "thinking", text: "let me look", redacted: false },
      { kind: "text", text: "Reading now." },
      {
        kind: "tool_use",
        toolUseId: "toolu_9",
        name: "Read",
        inputSummary: "/a.py",
        input: { file_path: "/a.py" },
        diffPreview: null,
      },
    ]);
  });

  it("reads a Claude tool_result with an id, error flag and list content", () => {
    expect(
      extractBlocks(
        ev("user_message", {
          uuid: "u2",
          message: {
            content: [
              {
                type: "tool_result",
                tool_use_id: "toolu_9",
                is_error: true,
                content: [{ type: "text", text: "no such file" }],
              },
            ],
          },
        }),
        "claude",
      ),
    ).toEqual([
      { kind: "tool_result", toolUseId: "toolu_9", text: "no such file", isError: true },
    ]);
  });

  it("reads a Codex function_call and its output on call_id", () => {
    // Shape from tests/fixtures/telemetry/codex/tool_call_exec_command.json.
    const call = extractBlocks(
      ev("tool_call", {
        type: "response_item",
        payload: {
          type: "function_call",
          name: "exec_command",
          call_id: "call_1",
          arguments: '{"command":"git status --short","workdir":"/work"}',
        },
      }),
      "codex",
    );
    expect(call).toEqual([
      {
        kind: "tool_use",
        toolUseId: "call_1",
        name: "exec_command",
        inputSummary: "git status --short",
        input: { command: "git status --short", workdir: "/work" },
        diffPreview: null,
      },
    ]);

    const out = extractBlocks(
      ev("tool_result", {
        type: "response_item",
        payload: {
          type: "function_call_output",
          call_id: "call_1",
          output: "process exited with code 2",
          exit_code: 2,
        },
      }),
      "codex",
    );
    expect(out).toEqual([
      {
        kind: "tool_result",
        toolUseId: "call_1",
        text: "process exited with code 2",
        isError: true,
      },
    ]);
  });

  it("turns a Codex reasoning item into a thinking block", () => {
    expect(
      extractBlocks(
        ev("response_item", {
          payload: {
            type: "reasoning",
            summary: [{ type: "summary_text", text: "weighing options" }],
          },
        }),
        "codex",
      ),
    ).toEqual([{ kind: "thinking", text: "weighing options", redacted: false }]);
  });

  it("keeps EVERY Grok tool_calls entry", () => {
    const blocks = extractBlocks(
      ev("tool_call", {
        tool_calls: [
          { id: "g1", name: "read_file", arguments: { target_file: "/a.py" } },
          { tool_call_id: "g2", name: "grep", arguments: { pattern: "def " } },
        ],
      }),
      "grok",
    );
    expect(blocks.map((b) => (b.kind === "tool_use" ? b.toolUseId : null))).toEqual(["g1", "g2"]);
  });

  it("reads the flat Grok tool_name shape", () => {
    // tests/fixtures/telemetry/grok/tool_call_read_file.json.
    expect(
      extractBlocks(
        ev("tool_call", { tool_name: "read_file", arguments: { target_file: "/work/src/app.py" } }),
        "grok",
      ),
    ).toEqual([
      {
        kind: "tool_use",
        toolUseId: null,
        name: "read_file",
        inputSummary: "/work/src/app.py",
        input: { target_file: "/work/src/app.py" },
        diffPreview: null,
      },
    ]);
  });

  it('tries claude -> codex -> grok when the tool is "unknown"', () => {
    expect(extractBlocks(ev("tool_call", { tool_name: "grep" }), "unknown")[0].kind).toBe(
      "tool_use",
    );
    expect(
      extractBlocks(ev("response_item", { payload: { type: "reasoning", text: "x" } }), "unknown"),
    ).toEqual([{ kind: "thinking", text: "x", redacted: false }]);
  });

  it("returns nothing for a payload with no block structure", () => {
    expect(extractBlocks(ev("session_meta", { cwd: "/work" }), "claude")).toEqual([]);
  });
});

describe("scalar extractors", () => {
  it("reads exit code and duration from the top level or the Codex inner payload", () => {
    expect(extractExitCode(ev("tool_result", { exit_code: 2 }))).toBe(2);
    expect(extractExitCode(ev("tool_result", { payload: { exitCode: 0 } }))).toBe(0);
    expect(extractExitCode(ev("tool_result", {}))).toBeNull();
    // `true` is a malformed payload, not exit status 1.
    expect(extractExitCode(ev("tool_result", { exit_code: true }))).toBeNull();
    expect(extractDurationMs(ev("tool_result", { duration_ms: 1200 }))).toBe(1200);
    expect(extractDurationMs(ev("tool_result", { payload: { durationMs: 7 } }))).toBe(7);
  });

  it("reads subtype from the payload or the inner payload", () => {
    expect(extractSubtype(ev("system_message", { subtype: "compact_boundary" }))).toBe(
      "compact_boundary",
    );
    expect(extractSubtype(ev("response_item", { payload: { subtype: "x" } }))).toBe("x");
    expect(extractSubtype(ev("system_message", {}))).toBeNull();
  });
});

describe("isCompactionEvent", () => {
  it("detects both the summary turn and the boundary line", () => {
    expect(isCompactionEvent(ev("user_message", { _summary: true, isCompactSummary: true }))).toBe(
      true,
    );
    expect(isCompactionEvent(ev("system_message", { type: "system", subtype: "compact_boundary" })))
      .toBe(true);
    // Summary mode folds `subtype` into `type` when `type` was absent.
    expect(isCompactionEvent(ev("system_message", { _summary: true, type: "compact_boundary" })))
      .toBe(true);
    expect(isCompactionEvent(ev("system_message", { type: "system" }))).toBe(false);
  });
});

describe("extractHookOutcome", () => {
  it("reads a blocking hook attachment and its stderr", () => {
    // tests/fixtures/telemetry/claude/hook_blocking.json.
    expect(
      extractHookOutcome(
        ev("hook_event", {
          uuid: "u",
          attachment: {
            type: "hook_blocking_error",
            stderr: "PreToolUse hook blocked the edit",
            stdout: "",
          },
        }),
      ),
    ).toEqual({ blocking: true, text: "PreToolUse hook blocked the edit" });
  });

  it("reads a non-blocking hook attachment, falling back to stdout", () => {
    expect(
      extractHookOutcome(
        ev("hook_event", { uuid: "u", attachment: { type: "hook_output", stdout: "ok" } }),
      ),
    ).toEqual({ blocking: false, text: "ok" });
  });

  it("returns null when the event carries no hook attachment", () => {
    expect(extractHookOutcome(ev("hook_event", { uuid: "u", type: "system" }))).toBeNull();
  });

  it("accepts the hook type off `type` when a summary ever surfaces it", () => {
    expect(
      extractHookOutcome(ev("hook_event", { _summary: true, type: "hook_blocking_error" })),
    ).toEqual({ blocking: true, text: null });
  });
});

describe("extractSubagentSpawn", () => {
  it("reads subagent_type off a spawn event", () => {
    // tests/fixtures/telemetry/claude/subagent_spawn.json.
    expect(
      extractSubagentSpawn(
        ev("subagent_spawn", { uuid: "u", isSidechain: true, subagent_type: "backend-testing" }),
      ),
    ).toEqual({ subagentType: "backend-testing", description: null });
  });

  it("reads a Task tool_use's input", () => {
    expect(
      extractSubagentSpawn(
        ev("assistant_message", {
          uuid: "u",
          message: {
            content: [
              {
                type: "tool_use",
                id: "t",
                name: "Task",
                input: { subagent_type: "frontend", description: "build the card" },
              },
            ],
          },
        }),
      ),
    ).toEqual({ subagentType: "frontend", description: "build the card" });
  });

  it("returns null for an ordinary tool call", () => {
    expect(
      extractSubagentSpawn(ev("tool_call", { tool_name: "read_file", arguments: {} })),
    ).toBeNull();
  });
});

describe("parseInputSummary", () => {
  it("reads a Read's line window", () => {
    // `offset`/`limit` follow the path in `_summarize_tool_input`'s key
    // order; the card turns them into `· L1–L120`.
    expect(parseInputSummary("file_path=a.py offset=1 limit=120")).toEqual({
      file_path: "a.py",
      offset: "1",
      limit: "120",
    });
  });

  it("keeps a shell command whole when its arguments contain key tokens", () => {
    // The backend emits `cmd`/`command` FIRST and a shell input carries no
    // other key from `_TOOL_INPUT_TEXT_KEYS`, so the whole remainder IS the
    // command. Splitting on the first recognised token it happened to
    // contain rewrote the command shown in the title, the `$ …` pane and the
    // Copy button — a transcript that says a different thing ran.
    expect(
      parseInputSummary("command=gh api graphql -f query='query { viewer { login } }'"),
    ).toEqual({ command: "gh api graphql -f query='query { viewer { login } }'" });
    expect(parseInputSummary("command=curl -sG https://example.com/s -d q=needle")).toEqual({
      command: "curl -sG https://example.com/s -d q=needle",
    });
    expect(parseInputSummary("command=rg --json pattern=foo src")).toEqual({
      command: "rg --json pattern=foo src",
    });
    expect(parseInputSummary("cmd=make install path=/usr/local")).toEqual({
      cmd: "make install path=/usr/local",
    });
    // And the numeric veto it already had still holds.
    expect(parseInputSummary("command=sed -n offset=1 limit=120")).toEqual({
      command: "sed -n offset=1 limit=120",
    });
    // A key the backend emitted BEFORE the command still parses.
    expect(parseInputSummary("file_path=a.py command=ls -la a.py")).toEqual({
      file_path: "a.py",
      command: "ls -la a.py",
    });
  });

  it("reads an Edit's churn", () => {
    expect(parseInputSummary("file_path=a.py lines_added=12 lines_removed=3")).toEqual({
      file_path: "a.py",
      lines_added: "12",
      lines_removed: "3",
    });
  });

  it("keeps a spaced value whole when a new key follows it", () => {
    // Splitting on whitespace would make the pattern `TODO` and lose the
    // rest; the split is on the KNOWN keys, in the backend's order.
    expect(parseInputSummary("pattern=TODO or FIXME path=src/neura")).toEqual({
      pattern: "TODO or FIXME",
      path: "src/neura",
    });
  });

  it("never splits a shell command at an `offset=`-shaped argument", () => {
    /*
     * The numeric keys are exactly the shape a command line is full of.
     * Split greedily, this told the reader `Bash: curl … -d` was the command
     * that ran — in the card title, in the expanded `$ …` pane, and in what
     * the Copy button put on their clipboard. A command is one value.
     */
    const summary = "command=curl -s https://api.example.com/v1/items -d offset=0 -d limit=50";
    expect(parseInputSummary(summary)).toEqual({
      command: "curl -s https://api.example.com/v1/items -d offset=0 -d limit=50",
    });
  });

  it("ignores a numeric key whose tail is not a well-formed run", () => {
    // `offset=3 --json` is an argument list, not a read window: the tail has
    // to be integers all the way to the end before it is taken as one.
    expect(parseInputSummary("query=rg offset=3 --json")).toEqual({
      query: "rg offset=3 --json",
    });
  });

  it("returns null for anything that is not a key=value projection", () => {
    expect(parseInputSummary('{"stdin":"y"}')).toBeNull();
  });
});

describe("summary-mode gaps the backend now fills", () => {
  it("keeps Grok prose beside its tool calls", () => {
    // `grok/assistant_message.json` carries BOTH. Returning as soon as the
    // calls were collected dropped the model's own words entirely.
    const blocks = extractBlocks(
      ev("assistant_message", {
        role: "assistant",
        content: "Reading the entrypoint.",
        tool_calls: [{ name: "read_file", arguments: { target_file: "a.py" } }],
      }),
      "grok",
    );
    expect(blocks[0]).toEqual({ kind: "text", text: "Reading the entrypoint." });
    expect(blocks[1].kind).toBe("tool_use");
  });

  it("carries the server's truncation flag onto a text block", () => {
    const [block] = extractBlocks(
      ev("assistant_message", {
        _summary: true,
        blocks: [{ type: "text", text: "the first 500 chars", truncated: true }],
      }),
      "claude",
    );
    expect(block).toEqual({ kind: "text", text: "the first 500 chars", truncated: true });
  });

  it("pairs a flat tool_result by the id the server now emits", () => {
    const [block] = extractBlocks(
      ev("tool_result", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "call_B", text: "B" }],
      }),
      "grok",
    );
    expect(block).toEqual({
      kind: "tool_result",
      toolUseId: "call_B",
      text: "B",
      isError: false,
    });
  });
});
