import { describe, expect, it } from "vitest";

import type { TelemetryEvent, TelemetrySpeaker } from "@/lib/api/telemetry";

import {
  buildConversation,
  flattenConversation,
  parseTaskNotification,
  type ConversationModel,
  type ConversationToolBlock,
} from "./model";

let nextSeq = 1;

function ev(
  type: string,
  payload: Record<string, unknown>,
  overrides: Partial<TelemetryEvent> = {},
): TelemetryEvent {
  const seq = overrides.seq ?? nextSeq++;
  return {
    id: `e${seq}`,
    session_id: "s1",
    seq,
    type: type as TelemetryEvent["type"],
    payload,
    occurred_at: `2026-05-30T12:00:${String(seq).padStart(2, "0")}Z`,
    ingested_at: "2026-05-30T12:00:00Z",
    ...overrides,
    // `seq`/`id` must agree even when the caller overrode one of them.
    ...(overrides.seq !== undefined ? { id: overrides.id ?? `e${overrides.seq}` } : {}),
  };
}

/** A prompt: a user_message carrying real prose. */
function prompt(text: string, speaker?: TelemetrySpeaker): TelemetryEvent {
  return ev(
    "user_message",
    { _summary: true, blocks: [{ type: "text", text }] },
    speaker ? { speaker } : {},
  );
}

function build(
  events: TelemetryEvent[],
  options: Partial<Parameters<typeof buildConversation>[1]> = {},
): ConversationModel {
  return buildConversation(events, { tool: "claude", groupRewinds: true, ...options });
}

function toolBlocks(model: ConversationModel, turnIndex = 0): ConversationToolBlock[] {
  return model.turns[turnIndex].blocks.filter(
    (b): b is ConversationToolBlock => b.kind === "tool",
  );
}

describe("buildConversation — turns", () => {
  it("folds a prompt, prose and a paired tool call into one turn", () => {
    nextSeq = 1;
    const model = build([
      prompt("run the tests"),
      ev("assistant_message", {
        _summary: true,
        blocks: [
          { type: "text", text: "Running them now." },
          { type: "tool_use", id: "toolu_1", name: "Bash", input_summary: "uv run pytest" },
        ],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "toolu_1", text: "42 passed" }],
      }),
    ]);

    expect(model.turns).toHaveLength(1);
    const turn = model.turns[0];
    expect(turn.prompt?.text).toBe("run the tests");
    expect(turn.startSeq).toBe(1);
    expect(turn.endSeq).toBe(3);
    expect(turn.blocks.map((b) => b.kind)).toEqual(["text", "tool"]);
    const [tool] = toolBlocks(model);
    expect(tool.name).toBe("Bash");
    expect(tool.toolClass).toBe("shell");
    expect(tool.result?.text).toBe("42 passed");
    expect(tool.result?.seq).toBe(3);
    expect(model.counts).toMatchObject({ turns: 1, tools: 1, toolErrors: 0 });
  });

  it("pairs three parallel calls with results that arrive out of order", () => {
    nextSeq = 1;
    const model = build([
      prompt("look around"),
      ev("assistant_message", {
        _summary: true,
        blocks: [
          { type: "tool_use", id: "a", name: "Read", input_summary: "/a.py" },
          { type: "tool_use", id: "b", name: "Grep", input_summary: "def" },
          { type: "tool_use", id: "c", name: "Bash", input_summary: "ls" },
        ],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "c", text: "C" }],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "a", text: "A", is_error: true }],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "b", text: "B" }],
      }),
    ]);

    expect(model.turns).toHaveLength(1);
    const tools = toolBlocks(model);
    expect(tools.map((t) => [t.toolUseId, t.result?.text])).toEqual([
      ["a", "A"],
      ["b", "B"],
      ["c", "C"],
    ]);
    expect(tools[0].result?.isError).toBe(true);
    expect(model.counts.toolErrors).toBe(1);
  });

  it("pairs by call order when neither side carries an id (legacy summary)", () => {
    nextSeq = 1;
    const model = build([
      prompt("two things"),
      ev("tool_call", { _summary: true, name: "Read", input_summary: "/a.py" }),
      ev("tool_call", { _summary: true, name: "Read", input_summary: "/b.py" }),
      ev("tool_result", { _summary: true, text: "first" }),
      ev("tool_result", { _summary: true, text: "second" }),
    ]);

    const tools = toolBlocks(model);
    expect(tools.map((t) => [t.inputSummary, t.result?.text])).toEqual([
      ["/a.py", "first"],
      ["/b.py", "second"],
    ]);
  });

  it("turns an unmatched tool_result into an `orphan_result` marker, never a drop", () => {
    nextSeq = 1;
    const model = build([
      prompt("hi"),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "nobody", text: "orphan" }],
      }),
    ]);

    const markers = model.turns[0].blocks.filter((b) => b.kind === "marker");
    expect(markers).toHaveLength(1);
    expect(markers[0]).toMatchObject({
      kind: "marker",
      // Its own variant so the view can open it onto the result TEXT: a bare
      // label the reader cannot expand is the output still missing.
      variant: "orphan_result",
      label: "Result without a call · #2",
      // NOT plumbing: tool output is what the reader came for, and an
      // orphan is the NORMAL case mid-session — `jumpTo` refetches a window
      // anchored ~50 events back, so every call issued before that boundary
      // is absent and each of its results arrives unmatched.
      plumbing: false,
      detail: "orphan",
    });
    expect(model.turnIndexBySeq.get(2)).toBe(0);
  });

  it("keeps an orphaned result visible at the default plumbing setting", () => {
    // The window a deep link or a search hit lands in starts mid-turn: the
    // matching tool_use is simply not loaded. Classified as plumbing, the
    // output vanished from the page with nothing saying so.
    nextSeq = 1;
    const model = build([
      ev("user_message", {
        _summary: true,
        blocks: [
          { type: "tool_result", tool_use_id: "issued-before-the-window", text: "42 passed" },
        ],
      }),
      prompt("carry on"),
    ]);

    const { rows } = flattenConversation(model, { showPlumbing: false });
    const markers = rows.flatMap((row) =>
      row.kind === "block" && row.block.kind === "marker" ? [row.block] : [],
    );
    expect(markers).toHaveLength(1);
    expect(markers[0].variant).toBe("orphan_result");
    // The label names the result; the OUTPUT rides on `detail` so the view
    // has something to open onto.
    expect(markers[0].label).toBe("Result without a call · #1");
    expect(markers[0].detail).toBe("42 passed");
  });

  it("never merges two orphan results — each carries different output", () => {
    nextSeq = 1;
    const model = build([
      ev("user_message", {
        _summary: true,
        blocks: [
          { type: "tool_result", tool_use_id: "a", text: "one" },
          { type: "tool_result", tool_use_id: "b", text: "two" },
        ],
      }),
    ]);

    const { rows } = flattenConversation(model, { showPlumbing: false });
    expect(rows).toHaveLength(2);
    expect(rows.map((row) => (row.kind === "block" ? row.block.kind : row.kind))).toEqual([
      "marker",
      "marker",
    ]);
  });

  it("gives every marker on one event a distinct block id", () => {
    // `flattenConversation` turns a block id into the row id, which is both
    // the React key and the virtualizer's measurement key. One event can
    // push several markers — two orphan results is the mid-window case.
    nextSeq = 1;
    const model = build([
      ev("user_message", {
        _summary: true,
        blocks: [
          { type: "tool_result", tool_use_id: "a", text: "one" },
          { type: "tool_result", tool_use_id: "b", text: "two" },
        ],
      }),
    ]);

    const ids = model.turns[0].blocks.map((b) => b.id);
    expect(ids).toHaveLength(2);
    expect(new Set(ids).size).toBe(ids.length);

    const { rows } = flattenConversation(model, { showPlumbing: true });
    const rowIds = rows.map((row) => row.rowId);
    expect(new Set(rowIds).size).toBe(rowIds.length);
  });

  it("does not open a turn for a user_message carrying only tool_results", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("assistant_message", {
        _summary: true,
        blocks: [{ type: "tool_use", id: "t1", name: "Bash", input_summary: "ls" }],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "t1", text: "done" }],
      }),
      prompt("thanks"),
    ]);

    expect(model.turns.map((t) => t.prompt?.text)).toEqual(["go", "thanks"]);
  });

  it("opens a leading prompt-less turn for events before the first prompt", () => {
    nextSeq = 1;
    const model = build([
      ev("session_meta", { cwd: "/work" }),
      prompt("first real prompt"),
    ]);
    expect(model.turns).toHaveLength(2);
    expect(model.turns[0].prompt).toBeNull();
    expect(model.turns[0].blocks[0]).toMatchObject({ kind: "marker", variant: "system" });
  });

  it("flags an injected prompt but not an `unknown` speaker", () => {
    nextSeq = 1;
    const model = build([
      prompt("from the parent", "injected"),
      prompt("from a person", "unknown"),
      prompt("also a person", "human"),
      prompt("no speaker at all"),
    ]);
    expect(model.turns.map((t) => t.prompt?.injected)).toEqual([true, false, false, false]);
  });

  it("treats a teammate and a parent_agent as people, not as harness noise", () => {
    // `teammate` is another engineer's or agent's ACTUAL typed message and
    // `parent_agent` is an orchestrator delegating. Folding all four
    // non-human speakers into `injected` captioned them "injected by the
    // harness", clamped them to three lines, and left them out of the
    // header's "turns a person took" count.
    nextSeq = 1;
    const model = build([
      prompt("from a teammate", "teammate"),
      prompt("from the orchestrator", "parent_agent"),
      prompt("a system reminder", "system"),
      prompt("a harness injection", "injected"),
      prompt("typed by hand", "human"),
    ]);
    expect(model.turns.map((t) => t.prompt?.injected)).toEqual([
      false,
      false,
      true,
      true,
      false,
    ]);
    // Three real turns: teammate, orchestrator, human.
    expect(model.counts.turns).toBe(3);
  });

  it("marks a turn as sidechain only when every event is sidechain", () => {
    nextSeq = 1;
    const sidechain = (text: string) =>
      ev("user_message", { _summary: true, isSidechain: true, blocks: [{ type: "text", text }] });
    const model = build([
      sidechain("subagent prompt"),
      ev("assistant_message", {
        _summary: true,
        isSidechain: true,
        blocks: [{ type: "text", text: "working" }],
      }),
      prompt("main thread prompt"),
      ev("assistant_message", { _summary: true, blocks: [{ type: "text", text: "ok" }] }),
    ]);
    expect(model.turns.map((t) => t.sidechain)).toEqual([true, false]);
  });
});

describe("buildConversation — thinking and markers", () => {
  it("keeps Claude thinking and a Codex reasoning item as thinking blocks", () => {
    nextSeq = 1;
    const model = buildConversation(
      [
        prompt("think about it"),
        ev("assistant_message", {
          uuid: "u1",
          message: {
            content: [
              { type: "thinking", thinking: "weighing options" },
              { type: "text", text: "Here goes." },
            ],
          },
        }),
        ev("reasoning", { payload: { type: "reasoning", text: "codex thought" } }),
      ],
      { tool: "unknown", groupRewinds: true },
    );

    const kinds = model.turns[0].blocks.map((b) => b.kind);
    expect(kinds).toEqual(["thinking", "text", "thinking"]);
    // `reasoning` is PLUMBING in the Events view; here it is conversation.
    expect(model.turns[0].blocks.some((b) => b.kind === "marker")).toBe(false);
    expect(model.counts.plumbing).toBe(0);
  });

  it("marks a compaction boundary as non-plumbing and not a turn boundary", () => {
    nextSeq = 1;
    const model = build([
      prompt("long session"),
      ev("user_message", {
        _summary: true,
        isCompactSummary: true,
        blocks: [{ type: "text", text: "summary of the session so far" }],
      }),
    ]);
    expect(model.turns).toHaveLength(1);
    expect(model.turns[0].blocks[0]).toMatchObject({
      kind: "marker",
      variant: "compaction",
      plumbing: false,
    });
  });

  it("folds a compaction summary into its marker instead of assistant prose", () => {
    nextSeq = 1;
    const summary =
      "Summary of the session so far: a bounded retry around dispatch_webhook.";
    const model = build([
      prompt("long session"),
      ev("user_message", {
        _summary: true,
        isCompactSummary: true,
        blocks: [{ type: "text", text: summary }],
      }),
    ]);

    const markers = model.turns[0].blocks.filter((b) => b.kind === "marker");
    expect(markers).toHaveLength(1);
    expect(markers[0]).toMatchObject({ variant: "compaction", detail: summary });
    // The summary read as something the agent SAID when it was a text block.
    expect(model.turns[0].blocks.some((b) => b.kind === "text")).toBe(false);
  });

  it("leaves a compaction with no summary as a bare rule", () => {
    nextSeq = 1;
    const model = build([prompt("go"), ev("system", { type: "compact_boundary" })]);
    const markers = model.turns[0].blocks.filter((b) => b.kind === "marker");
    expect(markers).toHaveLength(1);
    // Never the subtype read back at the reader as if it were a summary.
    expect(markers[0]).toMatchObject({ variant: "compaction", detail: null });
  });

  it("collapses the boundary and its summary into ONE compaction row", () => {
    nextSeq = 1;
    const model = build([
      prompt("long session"),
      ev("system_message", {
        _summary: true,
        type: "system",
        subtype: "compact_boundary",
        blocks: [{ type: "text", text: "Context compacted at 92% of the window." }],
      }),
      ev("user_message", {
        _summary: true,
        isCompactSummary: true,
        blocks: [{ type: "text", text: "Summary of the session so far: …" }],
      }),
    ]);

    const { rows } = flattenConversation(model, { showPlumbing: false });
    const compactions = rows.filter(
      (row) => row.kind === "block" && row.block.kind === "marker" &&
        row.block.variant === "compaction",
    );
    expect(compactions).toHaveLength(1);
    const [row] = compactions;
    if (row.kind !== "block" || row.block.kind !== "marker") throw new Error("unreachable");
    // Both details survive behind the one rule...
    expect(row.block.detail).toContain("Context compacted at 92%");
    expect(row.block.detail).toContain("Summary of the session so far");
    // ...and the label stays singular: the window was compacted once.
    expect(row.block.mergedCount).toBeUndefined();
    expect(row.mergedCount).toBeUndefined();
  });

  it("counts only the turns a person actually opened", () => {
    nextSeq = 1;
    const events: TelemetryEvent[] = [
      // The leading promptless turn: whatever preceded the first prompt.
      ev("assistant_message", { _summary: true, blocks: [{ type: "text", text: "booting" }] }),
    ];
    for (let i = 0; i < 5; i += 1) events.push(prompt(`human ask ${i}`, "human"));
    events.push(prompt("continue where you left off", "injected"));
    events.push(prompt("system reminder", "system"));

    const model = build(events);
    expect(model.turns).toHaveLength(8);
    expect(model.counts.turns).toBe(5);
  });

  it("shows a blocking hook by default and hides a non-blocking one", () => {
    nextSeq = 1;
    const model = build([
      prompt("edit the file"),
      ev("hook_event", {
        uuid: "h1",
        attachment: { type: "hook_blocking_error", stderr: "feature branch required" },
      }),
      ev("hook_event", { uuid: "h2", attachment: { type: "hook_output", stdout: "ran" } }),
    ]);

    expect(
      model.turns[0].blocks.map((b) =>
        b.kind === "marker" ? [b.variant, b.plumbing, b.detail] : b.kind,
      ),
    ).toEqual([
      ["hook_blocked", false, "feature branch required"],
      ["hook", true, "ran"],
    ]);
    expect(model.counts.plumbing).toBe(1);
  });

  it("still sees a blocking hook through the SUMMARY projection", () => {
    // Summary mode is the only mode the reader requests, and a Claude hook
    // line's top-level `type` is "system" — the attachment is the ONLY thing
    // that says a hook blocked the step. The backend carries it (see
    // `test_summary_payload_carries_a_blocking_hook_attachment`); this is the
    // other half of that contract.
    nextSeq = 1;
    const model = build([
      prompt("edit the file"),
      ev("hook_event", {
        _summary: true,
        type: "system",
        attachment: {
          type: "hook_blocking_error",
          stderr: "PreToolUse hook blocked the edit: feature branch required",
        },
      }),
    ]);

    const markers = model.turns[0].blocks.filter((b) => b.kind === "marker");
    expect(markers).toHaveLength(1);
    expect(markers[0]).toMatchObject({
      variant: "hook_blocked",
      plumbing: false,
      detail: "PreToolUse hook blocked the edit: feature branch required",
    });

    const { rows } = flattenConversation(model, { showPlumbing: false });
    expect(
      rows.some((row) => row.kind === "block" && row.block.kind === "marker"),
    ).toBe(true);
  });

  it("gives each named structural type its own marker variant", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("interruption", { reason: "user pressed escape" }),
      ev("permission_mode_change", { mode: "acceptEdits" }),
      ev("plan_update", { plan: [{ step: "one" }] }),
      ev("tool_denial", { reason: "not allowed" }),
    ]);
    expect(
      model.turns[0].blocks.map((b) => (b.kind === "marker" ? [b.variant, b.plumbing] : b.kind)),
    ).toEqual([
      ["interruption", false],
      ["permission", true],
      ["plan", false],
      ["denial", false],
    ]);
  });

  it("produces a subagent block for a subagent_spawn event", () => {
    nextSeq = 1;
    const model = build([
      prompt("delegate"),
      ev("subagent_spawn", { uuid: "u", isSidechain: true, subagent_type: "backend-testing" }),
    ]);
    expect(model.turns[0].blocks[0]).toMatchObject({
      kind: "subagent",
      subagentType: "backend-testing",
    });
  });
});

describe("buildConversation — rewinds", () => {
  const abandoned = (seq: number, forkId: string) =>
    ev(
      "assistant_message",
      { _summary: true, blocks: [{ type: "text", text: `abandoned ${seq}` }] },
      { seq, branch: "abandoned", fork_id: forkId },
    );

  it("collapses a consecutive abandoned run into one rewind block", () => {
    nextSeq = 1;
    const events = [
      prompt("try something"),
      abandoned(2, "f1"),
      abandoned(3, "f1"),
      abandoned(4, "f1"),
      ev(
        "assistant_message",
        { _summary: true, blocks: [{ type: "text", text: "the kept answer" }] },
        { seq: 5 },
      ),
    ];
    const model = build(events);

    expect(model.turns).toHaveLength(1);
    const [rewind, text] = model.turns[0].blocks;
    expect(rewind).toMatchObject({ kind: "rewind", forkId: "f1", startSeq: 2, endSeq: 4 });
    expect(text.kind).toBe("text");
    expect(model.counts.rewound).toBe(3);
    for (const seq of [2, 3, 4]) expect(model.turnIndexBySeq.get(seq)).toBe(0);
  });

  it("keeps abandoned events inline when groupRewinds is false", () => {
    nextSeq = 1;
    const model = build(
      [prompt("try something"), abandoned(2, "f1"), abandoned(3, "f1")],
      { groupRewinds: false },
    );
    expect(model.turns[0].blocks.map((b) => b.kind)).toEqual(["text", "text"]);
    expect(model.counts.rewound).toBe(0);
  });

  it("folds the abandoned run into blocks a reader can actually read", () => {
    nextSeq = 1;
    const rewound = (
      seq: number,
      payload: Record<string, unknown>,
      type = "assistant_message",
    ) => ev(type, { _summary: true, ...payload }, { seq, branch: "abandoned", fork_id: "f1" });

    const model = build([
      prompt("bound the retry"),
      rewound(2, { blocks: [{ type: "text", text: "try it without a ceiling" }] }, "user_message"),
      rewound(3, { blocks: [{ type: "text", text: "Editing the handler." }] }),
      rewound(4, {
        blocks: [{ type: "tool_use", id: "t1", name: "Edit", input_summary: "webhooks.py" }],
      }),
      rewound(5, { blocks: [{ type: "tool_result", tool_use_id: "t1", text: "applied" }] },
        "user_message"),
      rewound(6, { blocks: [{ type: "text", text: "Done." }] }),
      rewound(7, { blocks: [{ type: "text", text: "…undoing that." }] }),
      ev(
        "assistant_message",
        { _summary: true, blocks: [{ type: "text", text: "the kept answer" }] },
        { seq: 8 },
      ),
    ]);

    const [rewind] = model.turns[0].blocks;
    expect(rewind.kind).toBe("rewind");
    if (rewind.kind !== "rewind") throw new Error("unreachable");
    expect(rewind.blocks.length).toBeGreaterThan(0);
    const kinds = rewind.blocks.map((b) => b.kind);
    expect(kinds).toContain("tool");
    expect(kinds).toContain("text");
    // No second level: the inner pass runs with `groupRewinds: false`.
    expect(kinds).not.toContain("rewind");
    // The prompt the reader rewound away from is not silently dropped.
    expect(
      rewind.blocks.some((b) => b.kind === "text" && b.text === "try it without a ceiling"),
    ).toBe(true);
    // The tool call kept its result, so the disclosure shows the outcome too.
    const tool = rewind.blocks.find((b) => b.kind === "tool");
    expect(tool && tool.kind === "tool" ? tool.result?.text : null).toBe("applied");
    // Still counted in EVENTS, and the inner pass's counts are discarded.
    expect(model.counts.rewound).toBe(6);
    expect(model.counts.tools).toBe(0);
  });

  it("does not open a turn for a prompt inside an abandoned run", () => {
    nextSeq = 1;
    const model = build([
      prompt("kept prompt"),
      ev(
        "user_message",
        { _summary: true, blocks: [{ type: "text", text: "rewound prompt" }] },
        { seq: 2, branch: "abandoned", fork_id: "f1" },
      ),
    ]);
    expect(model.turns).toHaveLength(1);
    expect(model.turns[0].blocks[0].kind).toBe("rewind");
  });
});

describe("buildConversation — other providers", () => {
  it("pairs a Codex call with its output on call_id and carries the exit code", () => {
    nextSeq = 1;
    const model = buildConversation(
      [
        ev("user_message", {
          payload: { type: "user_message", text: "check the tree" },
        }),
        // tests/fixtures/telemetry/codex/tool_call_exec_command.json
        ev("tool_call", {
          type: "response_item",
          payload: {
            type: "function_call",
            name: "exec_command",
            call_id: "call_00000000000000000001",
            arguments: '{"command":"git status --short","workdir":"/work"}',
          },
        }),
        // tests/fixtures/telemetry/codex/tool_result_nonzero_exit.json
        ev("tool_result", {
          type: "response_item",
          payload: {
            type: "function_call_output",
            call_id: "call_00000000000000000001",
            output: "process exited with code 2\nusage: example",
            exit_code: 2,
          },
        }),
      ],
      { tool: "codex", groupRewinds: true },
    );

    const tool = model.turns[model.turns.length - 1].blocks.find(
      (b): b is ConversationToolBlock => b.kind === "tool",
    );
    expect(tool).toMatchObject({
      name: "exec_command",
      toolClass: "shell",
      toolUseId: "call_00000000000000000001",
    });
    expect(tool?.result?.exitCode).toBe(2);
    expect(tool?.result?.isError).toBe(true);
  });

  it("classifies a Grok read_file call as file_read", () => {
    nextSeq = 1;
    // tests/fixtures/telemetry/grok/tool_call_read_file.json
    const model = buildConversation(
      [
        ev("tool_call", {
          tool_name: "read_file",
          arguments: { target_file: "/work/example-repo/src/app.py" },
        }),
      ],
      { tool: "grok", groupRewinds: true },
    );
    expect(model.turns[0].blocks[0]).toMatchObject({
      kind: "tool",
      name: "read_file",
      toolClass: "file_read",
      inputSummary: "/work/example-repo/src/app.py",
    });
  });
});

describe("buildConversation — invariants", () => {
  it("returns an empty model for an empty event list", () => {
    expect(build([])).toEqual({
      turns: [],
      turnIndexBySeq: new Map(),
      counts: { turns: 0, tools: 0, plumbing: 0, rewound: 0, toolErrors: 0 },
    });
  });

  it("maps every input seq to a turn and never mutates the input", () => {
    nextSeq = 1;
    const events = [
      prompt("go"),
      ev("token_usage", { input_tokens: 10 }),
      ev("assistant_message", {
        _summary: true,
        blocks: [{ type: "tool_use", id: "t1", name: "Bash", input_summary: "ls" }],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "t1", text: "ok" }],
      }),
      ev("hook_event", { uuid: "h", attachment: { type: "hook_output", stdout: "ran" } }),
      ev(
        "assistant_message",
        { _summary: true, blocks: [{ type: "text", text: "gone" }] },
        { seq: 6, branch: "abandoned", fork_id: "f1" },
      ),
    ];
    const before = JSON.stringify(events);

    const first = build(events);
    for (const event of events) {
      expect(first.turnIndexBySeq.has(event.seq)).toBe(true);
    }
    expect(JSON.stringify(events)).toBe(before);

    // Pure: same input, structurally equal output.
    const second = build(events);
    expect(second.counts).toEqual(first.counts);
    expect(JSON.stringify(second.turns.map((t) => t.blocks.map((b) => b.kind)))).toBe(
      JSON.stringify(first.turns.map((t) => t.blocks.map((b) => b.kind))),
    );
  });

  it("is not parameterised by showPlumbing", () => {
    expect(buildConversation.length).toBe(2);
  });
});

describe("flattenConversation", () => {
  function fixture() {
    nextSeq = 1;
    return build([
      prompt("go"),
      ev("assistant_message", {
        _summary: true,
        blocks: [{ type: "text", text: "on it" }],
      }),
      ev("token_usage", { input_tokens: 10 }),
      ev("hook_event", { uuid: "h", attachment: { type: "hook_output", stdout: "ran" } }),
    ]);
  }

  it("hides plumbing markers by default and restores them on demand", () => {
    const model = fixture();
    const hidden = flattenConversation(model, { showPlumbing: false });
    const shown = flattenConversation(model, { showPlumbing: true });

    expect(hidden.rows.map((r) => r.kind)).toEqual(["prompt", "block"]);
    // Plumbing comes back inside the tool wall, not as its own rows.
    expect(shown.rows.map((r) => r.kind)).toEqual(["prompt", "block", "wall"]);
    // Turn count is a property of the model, not of the filter.
    expect(new Set(hidden.rows.map((r) => r.turnIndex))).toEqual(
      new Set(shown.rows.map((r) => r.turnIndex)),
    );
    expect(model.turns).toHaveLength(1);
  });

  it("resolves a hidden marker's seq to its turn's prompt row", () => {
    const model = fixture();
    const { rows, rowIndexBySeq } = flattenConversation(model, { showPlumbing: false });
    expect(rows[0].kind).toBe("prompt");
    // seq 3 (token_usage) and seq 4 (non-blocking hook) are both hidden.
    expect(rowIndexBySeq.get(3)).toBe(0);
    expect(rowIndexBySeq.get(4)).toBe(0);
    expect(rowIndexBySeq.get(2)).toBe(1);
  });

  it("resolves a paired result seq and every rewound seq to the row on screen", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("assistant_message", {
        _summary: true,
        blocks: [{ type: "tool_use", id: "t1", name: "Bash", input_summary: "ls" }],
      }),
      ev("user_message", {
        _summary: true,
        blocks: [{ type: "tool_result", tool_use_id: "t1", text: "ok" }],
      }),
      ev(
        "assistant_message",
        { _summary: true, blocks: [{ type: "text", text: "gone" }] },
        { seq: 4, branch: "abandoned", fork_id: "f1" },
      ),
      ev(
        "assistant_message",
        { _summary: true, blocks: [{ type: "text", text: "also gone" }] },
        { seq: 5, branch: "abandoned", fork_id: "f1" },
      ),
    ]);
    const { rows, rowIndexBySeq } = flattenConversation(model, { showPlumbing: false });

    // The tool call and its result share one row.
    expect(rowIndexBySeq.get(2)).toBe(rowIndexBySeq.get(3));
    // Both rewound events land on the rewind block's row.
    expect(rowIndexBySeq.get(4)).toBe(rowIndexBySeq.get(5));
    expect(rows[rowIndexBySeq.get(4)!]).toMatchObject({ kind: "block" });
  });

  it("merges a run of identical markers into one row and keeps every seq", () => {
    // Four `System` lines in a row say nothing four times. The row keeps the
    // FIRST member's id, because `rowId` is the virtualizer's measurement key.
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("system_message", { text: "first note" }),
      ev("system_message", { text: "second note" }),
    ]);

    const { rows, rowIndexBySeq } = flattenConversation(model, { showPlumbing: true });
    const wall = rows.find((row) => row.kind === "wall");
    expect(wall?.kind).toBe("wall");
    if (wall?.kind !== "wall") throw new Error("unreachable");
    expect(wall.wall.entries).toHaveLength(1);
    const entry = wall.wall.entries[0];
    expect(entry.mergedCount).toBe(2);
    expect(entry.block).toMatchObject({ kind: "marker", variant: "system", mergedCount: 2 });
    expect(wall.rowId).toBe(`row-wall-${model.turns[0].blocks[0].id}`);
    // Both details survive behind the one disclosure.
    expect(entry.block.kind === "marker" && entry.block.detail).toBe("first note\n\nsecond note");
    // A deep link to the swallowed seq still lands on the wall.
    const index = rows.indexOf(wall);
    expect(rowIndexBySeq.get(2)).toBe(index);
    expect(rowIndexBySeq.get(3)).toBe(index);
  });

  it("does not merge markers of different variants", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("system_message", { text: "note" }),
      ev("hook_event", { uuid: "h", attachment: { type: "hook_output", stdout: "ran" } }),
    ]);

    const { rows } = flattenConversation(model, { showPlumbing: true });
    const wall = rows.find((row) => row.kind === "wall");
    expect(wall?.kind).toBe("wall");
    if (wall?.kind !== "wall") throw new Error("unreachable");
    // Different variants do not merge, but they do share the tool wall.
    expect(wall.wall.entries).toHaveLength(2);
    expect(wall.wall.entries.every((entry) => entry.mergedCount === undefined)).toBe(true);
  });

  it("flags the first and last visible block of a turn", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("assistant_message", { _summary: true, blocks: [{ type: "text", text: "before" }] }),
      ev("assistant_message", {
        _summary: true,
        blocks: [{ type: "tool_use", id: "t1", name: "Bash", input_summary: "ls" }],
      }),
      ev("assistant_message", { _summary: true, blocks: [{ type: "text", text: "after" }] }),
    ]);
    const { rows } = flattenConversation(model, { showPlumbing: false });
    const blocks = rows.filter((r) => r.kind === "block");
    expect(rows.map((row) => row.kind)).toEqual(["prompt", "block", "wall", "block"]);
    expect(blocks[0]).toMatchObject({ isFirstBlock: true, isLastBlock: false });
    expect(blocks[blocks.length - 1]).toMatchObject({ isFirstBlock: false, isLastBlock: true });
  });
});

describe("foldToolWall", () => {
  function tool(id: string, name = "Bash") {
    return ev("assistant_message", {
      _summary: true,
      blocks: [{ type: "tool_use", id, name, input_summary: "ls" }],
    });
  }

  function result(id: string, durationMs?: number) {
    return ev("user_message", {
      _summary: true,
      ...(durationMs === undefined ? {} : { duration_ms: durationMs }),
      blocks: [{ type: "tool_result", tool_use_id: id, text: "ok" }],
    });
  }

  it("collapses a run of tool calls into one row and keeps every seq", () => {
    nextSeq = 1;
    const events = [prompt("go")];
    for (let index = 0; index < 12; index += 1) {
      events.push(tool(`t${index}`, "Read"));
      events.push(result(`t${index}`, index === 0 ? 4200 : undefined));
    }
    const model = build(events);
    const { rows, rowIndexBySeq } = flattenConversation(model, { showPlumbing: false });
    const wall = rows.find((row) => row.kind === "wall");
    expect(rows.map((row) => row.kind)).toEqual(["prompt", "wall"]);
    expect(wall?.kind === "wall" && wall.wall.label).toBe("12 tool calls · 4.2s");
    expect(wall?.kind === "wall" && wall.wall.toolCount).toBe(12);
    // The call and its result both land on the wall, including the last one.
    expect(rowIndexBySeq.get(2)).toBe(1);
    expect(rowIndexBySeq.get(3)).toBe(1);
    expect(rowIndexBySeq.get(24)).toBe(1);
    expect(rowIndexBySeq.get(25)).toBe(1);
  });

  it("keeps prompts, prose, compaction, and task notifications outside the wall", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("assistant_message", {
        _summary: true,
        blocks: [
          { type: "thinking", text: "hmm", duration_ms: 1000 },
          { type: "text", text: "Reading it." },
        ],
      }),
      tool("t1"),
      ev("system", { type: "compact_boundary" }),
      prompt(
        [
          "<task-notification>",
          "<task-id>abc</task-id>",
          "<status>completed</status>",
          "<summary>done</summary>",
          "</task-notification>",
        ].join(""),
        "task_notification",
      ),
      ev("attachment", { name: "shot.png" }),
    ]);
    const { rows } = flattenConversation(model, { showPlumbing: false });
    expect(rows.map((row) => (row.kind === "block" ? row.block.kind : row.kind))).toEqual([
      "prompt",
      "wall",
      "text",
      "wall",
      "marker",
      "marker",
      "wall",
    ]);
    const walls = rows.filter((row) => row.kind === "wall");
    expect(walls.map((row) => (row.kind === "wall" ? row.wall.label : ""))).toEqual([
      "1 thought",
      "1 tool call",
      "1 attachment",
    ]);
    const markers = rows.filter((row) => row.kind === "block" && row.block.kind === "marker");
    expect(
      markers.map((row) => (row.kind === "block" && row.block.kind === "marker" ? row.block.variant : "")),
    ).toEqual(["compaction", "task_notification"]);
  });

  it("hides plumbing until asked, then folds it into the wall", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      tool("t1"),
      result("t1", 1500),
      ev("token_usage", { input_tokens: 10, duration_ms: 0 }),
      ev("session_meta", { model: "opus" }),
    ]);
    const hidden = flattenConversation(model, { showPlumbing: false });
    const shown = flattenConversation(model, { showPlumbing: true });
    const hiddenWall = hidden.rows.find((row) => row.kind === "wall");
    const shownWall = shown.rows.find((row) => row.kind === "wall");
    expect(hiddenWall?.kind === "wall" && hiddenWall.wall.label).toBe("1 tool call · 1.5s");
    expect(hidden.rows.some((row) => row.kind === "block" && row.block.kind === "marker")).toBe(
      false,
    );
    expect(shown.rows.map((row) => row.kind)).toEqual(["prompt", "wall"]);
    expect(shownWall?.kind === "wall" && shownWall.wall.plumbingCount).toBe(2);
    expect(shownWall?.kind === "wall" && shownWall.wall.label).toBe(
      "1 tool call, 2 events · 1.5s",
    );
    // A plumbing seq resolves to the wall only once it is on screen.
    expect(hidden.rowIndexBySeq.get(4)).toBe(0);
    expect(shown.rowIndexBySeq.get(4)).toBe(1);
  });

  it("labels a plumbing-only run as events, and hides it until asked", () => {
    nextSeq = 1;
    const model = build([
      prompt("go"),
      ev("session_meta", {}),
      ev("token_usage", { input_tokens: 1 }),
    ]);
    const hidden = flattenConversation(model, { showPlumbing: false });
    const shown = flattenConversation(model, { showPlumbing: true });
    const wall = shown.rows.find((row) => row.kind === "wall");
    expect(hidden.rows.map((row) => row.kind)).toEqual(["prompt"]);
    expect(shown.rows.map((row) => row.kind)).toEqual(["prompt", "wall"]);
    expect(wall?.kind === "wall" && wall.wall.label).toBe("2 events");
    expect(wall?.kind === "wall" && wall.wall.plumbingCount).toBe(2);
  });

  it("does not change who counts as a speaker", () => {
    nextSeq = 1;
    const model = build([
      prompt("from the orchestrator", "parent_agent"),
      tool("t1"),
    ]);
    expect(model.turns[0].prompt?.speaker).toBe("parent_agent");
    expect(model.counts.turns).toBe(1);
  });
});

const NOTIFICATION = [
  "<task-notification>",
  "<task-id>bmioxojh2</task-id>",
  "<tool-use-id>toolu_017BWrwJgTuqH13jQu5RvK8o</tool-use-id>",
  "<output-file>/tmp/claude-1000/x/tasks/bmioxojh2.output</output-file>",
  "<status>completed</status>",
  '<summary>Background command "Watch for the Create SR run" completed (exit code 0)</summary>',
  "</task-notification>",
].join("\n");

describe("buildConversation: task notifications", () => {
  it("folds a notification into the running turn as a marker, never a prompt", () => {
    nextSeq = 1;
    const model = build([
      prompt("watch the deploy", "human"),
      ev("assistant_message", { _summary: true, blocks: [{ type: "text", text: "Watching." }] }),
      prompt(NOTIFICATION, "task_notification"),
      ev("assistant_message", { _summary: true, blocks: [{ type: "text", text: "It passed." }] }),
    ]);

    expect(model.turns).toHaveLength(1);
    expect(model.counts.turns).toBe(1);
    const turn = model.turns[0];
    expect(turn.prompt?.text).toBe("watch the deploy");
    expect(turn.endSeq).toBe(4);
    expect(turn.blocks.map((b) => b.kind)).toEqual(["text", "marker", "text"]);
    const marker = turn.blocks[1];
    expect(marker).toMatchObject({
      kind: "marker",
      variant: "task_notification",
      label: "Task notification",
      plumbing: false,
      detail: NOTIFICATION,
      notification: {
        taskId: "bmioxojh2",
        status: "completed",
        summary: 'Background command "Watch for the Create SR run" completed (exit code 0)',
        truncated: false,
      },
    });
    expect(model.turnIndexBySeq.get(3)).toBe(0);
  });

  it("does not count a leading notification as a turn a person took", () => {
    nextSeq = 1;
    const model = build([prompt(NOTIFICATION, "task_notification"), prompt("now fix it", "human")]);
    expect(model.turns).toHaveLength(2);
    expect(model.turns[0].prompt).toBeNull();
    expect(model.turns[0].blocks[0]).toMatchObject({ variant: "task_notification" });
    expect(model.counts.turns).toBe(1);
  });

  it("decides by speaker, not text: a person quoting the tag is still a prompt", () => {
    nextSeq = 1;
    const model = build([prompt(NOTIFICATION, "human")]);
    expect(model.turns[0].prompt?.text).toBe(NOTIFICATION);
    expect(model.counts.turns).toBe(1);
  });

  it("keeps consecutive notifications apart and visible without plumbing", () => {
    nextSeq = 1;
    const model = build([
      prompt("run both", "human"),
      prompt(NOTIFICATION, "task_notification"),
      prompt(NOTIFICATION.replace("completed</status>", "failed</status>"), "task_notification"),
    ]);
    const { rows } = flattenConversation(model, { showPlumbing: false });
    const markers = rows.filter((r) => r.kind === "block" && r.block.kind === "marker");
    expect(markers).toHaveLength(2);
    expect(markers.every((r) => r.kind === "block" && r.mergedCount === undefined)).toBe(true);
    const statuses = markers.map((r) =>
      r.kind === "block" && r.block.kind === "marker" ? r.block.notification?.status : null,
    );
    expect(statuses).toEqual(["completed", "failed"]);
  });

  it("carries the summary payload's clip flag", () => {
    nextSeq = 1;
    const model = build([
      ev(
        "user_message",
        {
          _summary: true,
          blocks: [{ type: "text", text: NOTIFICATION.slice(0, 120), truncated: true }],
        },
        { speaker: "task_notification" },
      ),
    ]);
    const marker = model.turns[0].blocks[0];
    expect(marker.kind === "marker" && marker.notification?.truncated).toBe(true);
  });
});

describe("parseTaskNotification", () => {
  it("reads the envelope's own fields, not a nested result's", () => {
    const text = `${NOTIFICATION.replace(
      "</task-notification>",
      "<result>the agent said <status>failed</status> about a test</result>\n</task-notification>",
    )}`;
    expect(parseTaskNotification(text)).toEqual({
      taskId: "bmioxojh2",
      status: "completed",
      summary: 'Background command "Watch for the Create SR run" completed (exit code 0)',
      truncated: false,
    });
  });

  it("skips the preamble a subagent's notice carries", () => {
    const preamble = "[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated event.";
    const text = `${preamble}\n\n${NOTIFICATION}`;
    expect(parseTaskNotification(text).status).toBe("completed");
    expect(parseTaskNotification(text).summary).toContain("Watch for the Create SR run");
  });

  it("reads a field the summary payload cut off as absent, not as half a sentence", () => {
    const clipped = '<task-notification>\n<status>completed</status>\n<summary>Agent "Raise caps" fini';
    expect(parseTaskNotification(clipped, true)).toMatchObject({
      status: "completed",
      summary: null,
      truncated: true,
    });
  });

  it("never takes a status from a Monitor event's body", () => {
    // Monitor notifications carry no `<status>` of their own; the event they
    // relay is free-form output and can hold anything, an unclosed tag included.
    const monitor = [
      "<task-notification>",
      "<task-id>bogn37rw4</task-id>",
      '<summary>Monitor event: "prod worker redeploy"</summary>',
      "<event>worker=[INITIALIZING] <status>building, see <status>failed</status></event>",
      "</task-notification>",
    ].join("\n");
    expect(parseTaskNotification(monitor)).toEqual({
      taskId: "bogn37rw4",
      status: null,
      summary: 'Monitor event: "prod worker redeploy"',
      truncated: false,
    });
    const unclosed = monitor.replace("</status></event>", "</event>");
    expect(parseTaskNotification(unclosed).status).toBeNull();
  });

  it("drops a status too long to be one", () => {
    const text = `<task-notification>\n<status>${"x".repeat(41)}</status>\n</task-notification>`;
    expect(parseTaskNotification(text).status).toBeNull();
    const ok = `<task-notification>\n<status>${"x".repeat(40)}</status>\n</task-notification>`;
    expect(parseTaskNotification(ok).status).toBe("x".repeat(40));
  });

  it("falls back to the tag-stripped text when there is no summary", () => {
    const codex =
      '<subagent_notification agent="worker">\nreview finished, 2 findings\n</subagent_notification>';
    expect(parseTaskNotification(codex)).toEqual({
      taskId: null,
      status: null,
      summary: "review finished, 2 findings",
      truncated: false,
    });
    expect(parseTaskNotification("")).toEqual({
      taskId: null,
      status: null,
      summary: null,
      truncated: false,
    });
  });
});
