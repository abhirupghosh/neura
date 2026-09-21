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
): TelemetryEvent {
  return {
    id: `e${seq}`,
    session_id: "s1",
    seq,
    type,
    payload: { _summary: true, ...payload },
    payload_mode: "summary",
    occurred_at: "2026-06-02T12:00:00Z",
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
  result: { text?: string; isError?: boolean; exitCode?: number } | null = {
    text: "ok\n1 passed",
    exitCode: 0,
  },
): ConversationToolBlock {
  const call: Record<string, unknown> = { type: "tool_use", id: "toolu_1", name };
  if (inputSummary !== null) call.input_summary = inputSummary;
  const events = [ev(2, "assistant_message", { blocks: [call] })];
  if (result) {
    events.push(
      ev(3, "user_message", {
        blocks: [
          {
            type: "tool_result",
            tool_use_id: "toolu_1",
            text: result.text ?? null,
            ...(result.isError ? { is_error: true } : {}),
          },
        ],
        ...(result.exitCode !== undefined ? { exit_code: result.exitCode } : {}),
        duration_ms: 2100,
      }),
    );
  }
  const model = buildConversation(events, { tool: "claude", groupRewinds: true });
  const block = model.turns[0].blocks.find(
    (b): b is ConversationToolBlock => b.kind === "tool",
  );
  if (!block) throw new Error("builder produced no tool block");
  return block;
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
