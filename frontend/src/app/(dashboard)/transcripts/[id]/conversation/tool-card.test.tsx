/**
 * Coverage for the conversation tool card:
 *
 *   - collapsed by default, and the header is a real button that opens it
 *     on click, Enter and Space — each exactly once;
 *   - status is never colour alone (`error` / `running` are words);
 *   - `toolCardTitle` says the same thing the Events view's summary says,
 *     in the per-class shape the reader scans.
 *
 * Blocks are built by running `buildConversation` over SUMMARY-mode events,
 * not hand-written. Summary mode is the only mode the loader requests, and it
 * ships `input_summary` with the raw `input` dropped — a hand-written block
 * carrying `input` passes a shape production never produces, which is exactly
 * how every card in the browser came to read as a bare verb while this suite
 * stayed green.
 */

import React, { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { TelemetryEvent } from "@/lib/api/telemetry";

import { SubagentCard, ToolCard, subagentCardTitle, toolCardTitle } from "./tool-card";
import { buildConversation } from "./model";
import type { ConversationSubagentBlock, ConversationToolBlock } from "./model";

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
});

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

// ---------------------------------------------------------------------------
// Fixtures — summary-mode events through the real builder
// ---------------------------------------------------------------------------

function ev(
  seq: number,
  type: string,
  payload: Record<string, unknown>,
  occurredAt = "2026-06-02T12:00:00Z",
): TelemetryEvent {
  return {
    id: `e${seq}`,
    session_id: "s1",
    seq,
    type,
    payload: { _summary: true, ...payload },
    payload_mode: "summary",
    occurred_at: occurredAt,
    ingested_at: "2026-06-02T12:00:01Z",
  } as TelemetryEvent;
}

/**
 * One tool call and (optionally) its result, folded by the builder.
 *
 * `inputSummary` is the backend's `key=value` projection verbatim — see
 * `_summarize_tool_input` in `api_telemetry.py`.
 */
function toolBlock(
  name: string,
  inputSummary: string | null,
  result: {
    text?: string;
    isError?: boolean;
    exitCode?: number;
    /** `null` drops `duration_ms` from the payload, as summary mode does. */
    durationMs?: number | null;
    /** The result event's own instant — the other half of a derived duration. */
    at?: string;
  } | null = {
    text: "ok\n1 passed",
    exitCode: 0,
  },
): ConversationToolBlock {
  const call: Record<string, unknown> = { type: "tool_use", id: "toolu_1", name };
  if (inputSummary !== null) call.input_summary = inputSummary;
  const events = [ev(2, "assistant_message", { blocks: [call] })];
  if (result) {
    const durationMs = result.durationMs === undefined ? 2100 : result.durationMs;
    events.push(
      ev(
        3,
        "user_message",
        {
          blocks: [
            {
              type: "tool_result",
              tool_use_id: "toolu_1",
              text: result.text ?? null,
              ...(result.isError ? { is_error: true } : {}),
            },
          ],
          ...(result.exitCode !== undefined ? { exit_code: result.exitCode } : {}),
          ...(durationMs !== null ? { duration_ms: durationMs } : {}),
        },
        result.at,
      ),
    );
  }
  const model = buildConversation(events, { tool: "claude", groupRewinds: true });
  const block = model.turns[0].blocks.find(
    (b): b is ConversationToolBlock => b.kind === "tool",
  );
  if (!block) throw new Error("builder produced no tool block");
  return block;
}

/**
 * A tool call in FULL-payload mode, where the raw arguments survive.
 *
 * The reader does not request this mode today, but `?payload_mode=full` and
 * the fixtures do — and it is the only shape that can carry an edit's
 * `old_string`/`new_string`, which is what the diff pane renders.
 */
function rawToolBlock(name: string, input: Record<string, unknown>): ConversationToolBlock {
  const model = buildConversation(
    [
      {
        id: "e2",
        session_id: "s1",
        seq: 2,
        type: "assistant_message",
        payload: {
          message: {
            role: "assistant",
            content: [{ type: "tool_use", id: "toolu_1", name, input }],
          },
        },
        occurred_at: "2026-06-02T12:00:00Z",
        ingested_at: "2026-06-02T12:00:01Z",
      } as TelemetryEvent,
    ],
    { tool: "claude", groupRewinds: true },
  );
  const block = model.turns[0].blocks.find(
    (b): b is ConversationToolBlock => b.kind === "tool",
  );
  if (!block) throw new Error("builder produced no tool block");
  return block;
}

/**
 * A round of PARALLEL calls: two `tool_use` blocks in one assistant message,
 * answered by two `tool_result` blocks in one user message 3s later.
 *
 * This is the ordinary Claude shape, not an edge case, and it is the one the
 * derived duration cannot speak about: both cards share a `callEvent` and a
 * result event, so the 3s gap belongs to the round.
 */
function parallelToolBlocks(): [ConversationToolBlock, ConversationToolBlock] {
  const model = buildConversation(
    [
      ev(2, "assistant_message", {
        blocks: [
          { type: "tool_use", id: "toolu_1", name: "Grep", input_summary: "pattern=needle" },
          { type: "tool_use", id: "toolu_2", name: "Bash", input_summary: "command=ls" },
        ],
      }),
      ev(
        3,
        "user_message",
        {
          blocks: [
            { type: "tool_result", tool_use_id: "toolu_1", text: "one hit" },
            { type: "tool_result", tool_use_id: "toolu_2", text: "a.py" },
          ],
        },
        "2026-06-02T12:00:03Z",
      ),
    ],
    { tool: "claude", groupRewinds: true },
  );
  const blocks = model.turns[0].blocks.filter(
    (b): b is ConversationToolBlock => b.kind === "tool",
  );
  if (blocks.length !== 2) throw new Error("builder did not produce a parallel pair");
  return [blocks[0], blocks[1]];
}

function subagentBlock(
  payload: Record<string, unknown>,
): ConversationSubagentBlock {
  const model = buildConversation([ev(9, "subagent_spawn", payload)], {
    tool: "claude",
    groupRewinds: true,
  });
  const block = model.turns[0].blocks.find(
    (b): b is ConversationSubagentBlock => b.kind === "subagent",
  );
  if (!block) throw new Error("builder produced no subagent block");
  return block;
}

function header(): HTMLButtonElement {
  const button = container.querySelector("button");
  if (!button) throw new Error("no tool-card header button");
  return button as HTMLButtonElement;
}

async function press(key: string): Promise<void> {
  await act(async () => {
    header().dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  });
}

async function click(): Promise<void> {
  await act(async () => {
    header().dispatchEvent(new MouseEvent("click", { bubbles: true }));
  });
}

describe("ToolCard", () => {
  it("is collapsed by default and reveals the result on click", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=uv run pytest -q")} />);

    expect(header().getAttribute("aria-expanded")).toBe("false");
    expect(container.textContent).not.toContain("1 passed");

    await click();

    expect(header().getAttribute("aria-expanded")).toBe("true");
    expect(container.textContent).toContain("1 passed");
    expect(container.querySelector("pre")).not.toBeNull();
  });

  it("shows the summary-mode arguments as the Input pane", async () => {
    // `input` is `undefined` in summary mode. Reading only it is what left
    // an expanded card with an Output pane and no Input pane at all.
    await mount(<ToolCard block={toolBlock("Bash", "command=uv run pytest -q")} />);
    await click();

    expect(container.textContent).toContain("Input");
    expect(container.querySelector("pre")?.textContent).toContain("uv run pytest -q");
  });

  it("toggles exactly once on Enter and once on Space", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=ls")} />);

    await press("Enter");
    expect(header().getAttribute("aria-expanded")).toBe("true");

    await press("Enter");
    expect(header().getAttribute("aria-expanded")).toBe("false");

    await press(" ");
    expect(header().getAttribute("aria-expanded")).toBe("true");

    await press(" ");
    expect(header().getAttribute("aria-expanded")).toBe("false");
  });

  it("labels a non-zero exit code as an error, in words", async () => {
    await mount(
      <ToolCard
        block={toolBlock("Bash", "command=ls", { text: "boom", isError: true, exitCode: 2 })}
      />,
    );

    expect(container.textContent).toContain("error");
    expect(container.textContent).toContain("exit 2");
  });

  it("shows `running` and no output pane while the result is missing", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=ls", null)} />);

    expect(container.textContent).toContain("running");

    await click();
    // The input still renders; the output pane does not exist yet.
    expect(container.textContent).not.toContain("Output");
    expect(container.textContent).toContain("ls");
  });

  it("says `exit 0` on a successful shell call", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=ls")} />);
    expect(container.textContent).toContain("exit 0");
  });

  it("falls back to the size of the output when nothing else is known", async () => {
    // The production case: a summary payload with no exit code and no
    // `duration_ms`, whose card used to show NOTHING at all on the right.
    const text = Array.from({ length: 40 }, (_, i) => `line ${i}`).join("\n");
    await mount(
      <ToolCard block={toolBlock("Read", "file_path=a.py", { text, durationMs: null })} />,
    );
    expect(container.textContent).toContain("40 lines");
  });

  it("shows a literal duration when the payload carried one", async () => {
    await mount(
      <ToolCard block={toolBlock("Bash", "command=ls", { text: "ok", durationMs: 1234 })} />,
    );
    expect(container.textContent).toContain("1.2s");
  });

  it("derives the duration from the two events' timestamps", async () => {
    // No `duration_ms` anywhere — the call and its result are 1.2s apart, and
    // that IS the duration. No backend field needed.
    await mount(
      <ToolCard
        block={toolBlock("Bash", "command=ls", {
          text: "ok",
          durationMs: null,
          at: "2026-06-02T12:00:01.200Z",
        })}
      />,
    );
    // `~` because nobody measured it: the number is the gap between two
    // events, and the badge must not read like a reported `duration_ms`.
    expect(container.textContent).toContain("~1.2s");
  });

  it("claims no duration for either half of a parallel pair", async () => {
    /*
     * Two calls issued in one assistant message and answered in one batched
     * result share BOTH timestamps, so the gap between them is the round's
     * wall clock. Handed to each card in turn it told a reader hunting slow
     * tool calls that a 40ms grep took three seconds. Nothing beats wrong.
     */
    const [grep, bash] = parallelToolBlocks();
    for (const block of [grep, bash]) {
      await mount(<ToolCard block={block} />);
      expect(container.textContent).not.toContain("3.0s");
      expect(container.textContent).not.toContain("~3.0s");
    }
  });

  it("swallows a clipboard rejection instead of leaving it unhandled", async () => {
    /*
     * `navigator.clipboard` merely EXISTING is not permission to write to it:
     * Chrome rejects with "Document is not focused", a Permissions-Policy can
     * block `clipboard-write`, and Firefox wants a user gesture. Unhandled,
     * that is a console error on a route whose acceptance criterion is a
     * clean console — and the icon must not claim a copy that never happened.
     */
    const rejections: unknown[] = [];
    const onRejection = (event: PromiseRejectionEvent) => {
      event.preventDefault();
      rejections.push(event.reason);
    };
    window.addEventListener("unhandledrejection", onRejection);
    const original = Object.getOwnPropertyDescriptor(navigator, "clipboard");
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: () => Promise.reject(new Error("Document is not focused")) },
    });

    try {
      await mount(<ToolCard block={toolBlock("Bash", "command=ls")} />);
      await click();
      const copy = Array.from(container.querySelectorAll("button")).find((node) =>
        /copy/i.test(node.getAttribute("aria-label") ?? ""),
      )!;
      await act(async () => {
        copy.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      });
      // Let the rejected promise settle and any handler run.
      await act(async () => {
        await Promise.resolve();
      });

      expect(rejections).toEqual([]);
      expect(copy.textContent).not.toContain("Copied");
    } finally {
      if (original) Object.defineProperty(navigator, "clipboard", original);
      else Reflect.deleteProperty(navigator as unknown as Record<string, unknown>, "clipboard");
      window.removeEventListener("unhandledrejection", onRejection);
    }
  });

  it("marks every card root with a status", async () => {
    const cases: [ConversationToolBlock, string][] = [
      [toolBlock("Bash", "command=ls"), "ok"],
      [toolBlock("Bash", "command=ls", { text: "boom", isError: true, exitCode: 2 }), "error"],
      [toolBlock("Bash", "command=ls", null), "running"],
    ];
    for (const [block, expected] of cases) {
      await mount(<ToolCard block={block} />);
      expect(
        container
          .querySelector('[data-testid="conversation-tool-card"]')
          ?.getAttribute("data-status"),
      ).toBe(expected);
    }
  });

  it("shows a shell command as a command, not as `command=`", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=git status --short")} />);
    await click();
    const pre = container.querySelector("pre");
    expect(pre?.textContent?.startsWith("$ ")).toBe(true);
    expect(container.textContent).not.toContain("command=");
  });

  it("renders no Input pane when the title already said every argument", async () => {
    await mount(<ToolCard block={toolBlock("Read", "file_path=a.py offset=10 limit=50")} />);
    await click();
    expect(container.textContent).not.toContain("Input");
    expect(container.textContent).toContain("Output");
  });

  it("renders a diff for an edit that carried its old and new text", async () => {
    await mount(
      <ToolCard
        block={rawToolBlock("Edit", {
          file_path: "a.py",
          old_string: "x\ny",
          new_string: "x\nz\nw",
        })}
      />,
    );
    await click();
    const diff = container.querySelector('[data-testid="conversation-diff-pane"]');
    expect(diff).not.toBeNull();
    expect(diff?.textContent).toContain("-y");
    expect(diff?.textContent).toContain("+w");
  });

  it("offers a copy control on the output", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=ls")} />);
    await click();
    expect(container.querySelector('button[aria-label="Copy output"]')).not.toBeNull();
  });

  it("marks the header with an aria-controls target", async () => {
    await mount(<ToolCard block={toolBlock("Bash", "command=ls")} />);
    const controls = header().getAttribute("aria-controls");
    expect(controls).toBeTruthy();
    expect(container.querySelector(`#${CSS.escape(controls!)}`)).not.toBeNull();
  });
});

describe("toolCardTitle", () => {
  it("names a file read by its path", () => {
    expect(toolCardTitle(toolBlock("Read", "file_path=src/x.py"))).toBe("Read src/x.py");
  });

  it("names a shell call by its command", () => {
    expect(toolCardTitle(toolBlock("Bash", "command=uv run pytest -q"))).toBe(
      "Bash: uv run pytest -q",
    );
  });

  it("names an edit by its path", () => {
    expect(toolCardTitle(toolBlock("Edit", "file_path=foo.ts"))).toBe("Edit foo.ts");
  });

  it("carries a read's line window, inclusive of the last line read", () => {
    // `offset` is the 1-based first line, `limit` is a COUNT: lines 10..59
    // were read. `L10–L60` claimed a line the tool never saw, on every
    // ranged read in the session.
    expect(toolCardTitle(toolBlock("Read", "file_path=a.py offset=10 limit=50"))).toBe(
      "Read a.py · L10–L59",
    );
  });

  it("names no line window at all for a non-positive limit", () => {
    // An inverted range (`L10–L9`) is worse than saying nothing.
    expect(toolCardTitle(toolBlock("Read", "file_path=a.py offset=10 limit=0"))).toBe(
      "Read a.py",
    );
  });

  it("never truncates a shell command at an `offset=`-shaped argument", () => {
    // The card title is what a reader auditing the session reads as "the
    // command that ran".
    expect(
      toolCardTitle(
        toolBlock("Bash", "command=curl -s https://api.example.com/v1 -d offset=0 -d limit=50"),
      ),
    ).toBe("Bash: curl -s https://api.example.com/v1 -d offset=0 -d limit=50");
  });

  it("carries an edit's churn when the harness counted it", () => {
    expect(toolCardTitle(toolBlock("Edit", "file_path=a.py lines_added=12 lines_removed=3"))).toBe(
      "Edit a.py +12 −3",
    );
  });

  it("carries the churn the backend derives for a real Edit", () => {
    /*
     * The exact summary `_summarize_tool_input` now emits for Claude's Edit
     * arguments `{file_path, old_string: "x\ny", new_string: "x\nz\nw"}` —
     * pinned in `test_summarize_tool_input_derives_edit_churn_from_a_real_edit_input`.
     * Nothing in production ever put `lines_added` in a tool input, so before
     * the backend derived it this whole feature was reachable only from a
     * fixture, green in the tests and blank in the browser.
     */
    expect(toolCardTitle(toolBlock("Edit", "file_path=a.py lines_added=3 lines_removed=2"))).toBe(
      "Edit a.py +3 −2",
    );
  });

  it("counts an edit's churn off the raw replacement, replace-style", () => {
    // Every old line out, every new line in — the same count the diff pane
    // renders. An LCS diff would say `+2 −1` here; this item does not build
    // one, and the title must agree with the pane.
    expect(
      toolCardTitle(
        rawToolBlock("Edit", { file_path: "a.py", old_string: "x\ny", new_string: "x\nz\nw" }),
      ),
    ).toBe("Edit a.py +3 −2");
  });

  it("never says `+0 −0` when nothing counted the churn", () => {
    expect(toolCardTitle(toolBlock("Edit", "file_path=a.py"))).toBe("Edit a.py");
  });

  it("quotes a search pattern and keeps its path", () => {
    // Two keys in one summary string, and a value that contains spaces: the
    // only way back is to split on the known keys, never on whitespace.
    expect(toolCardTitle(toolBlock("Grep", "path=src/ pattern=def main"))).toBe(
      'Grep "def main" · src/',
    );
  });

  it("falls back to the raw summary when it is not a key=value projection", () => {
    // `_summarize_tool_input` dumps JSON for arguments carrying none of the
    // keys it knows. Unparseable is still more than a bare verb.
    expect(toolCardTitle(toolBlock("Bash", '{"stdin":"y"}'))).toBe('Bash: {"stdin":"y"}');
  });

  it("degrades to the bare verb only when there are no arguments at all", () => {
    expect(toolCardTitle(toolBlock("Read", null))).toBe("Read");
  });

  it("prefers raw arguments when the payload carried them", () => {
    // Raw (non-summary) mode still works: `input` wins over `inputSummary`.
    const model = buildConversation(
      [
        {
          id: "e2",
          session_id: "s1",
          seq: 2,
          type: "assistant_message",
          payload: {
            message: {
              role: "assistant",
              content: [
                {
                  type: "tool_use",
                  id: "toolu_1",
                  name: "mcp__linear__list_issues",
                  input: { server: "linear" },
                },
              ],
            },
          },
          occurred_at: "2026-06-02T12:00:00Z",
          ingested_at: "2026-06-02T12:00:01Z",
        } as TelemetryEvent,
      ],
      { tool: "claude", groupRewinds: true },
    );
    const block = model.turns[0].blocks.find(
      (b): b is ConversationToolBlock => b.kind === "tool",
    )!;
    expect(toolCardTitle(block)).toBe("MCP: linear");
  });
});

describe("SubagentCard", () => {
  it("names a spawn by its description", () => {
    const block = subagentBlock({
      subagent_type: "backend-testing",
      description: "audit the branch graph",
    });
    expect(subagentCardTitle(block)).toBe("Subagent: audit the branch graph");
  });

  it("falls back to the subagent type when there is no description", () => {
    expect(subagentCardTitle(subagentBlock({ subagent_type: "backend-testing" }))).toBe(
      "Subagent: backend-testing",
    );
  });

  it("does not report a spawn as forever `running`", async () => {
    // A spawn has no paired result in this model — the child's work is a
    // SESSION. Reading a `result` off the block (it has none) reported every
    // finished subagent as still running.
    await mount(<SubagentCard block={subagentBlock({ subagent_type: "reviewer" })} />);
    expect(container.textContent).not.toContain("running");
  });

  it("links to the child transcript only when the caller names one", async () => {
    const block = subagentBlock({ subagent_type: "reviewer" });
    await mount(<SubagentCard block={block} />);
    await click();
    expect(container.querySelector("a")).toBeNull();
  });
});
