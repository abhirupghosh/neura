/**
 * Coverage for the interleaved content_blocks rendering path in
 * MessageBubble (chat markdown + tool ordering project):
 *
 *   - text / tool_call / text blocks render in DOM order, with the
 *     tool block BETWEEN the two markdown segments.
 *   - GFM tables in a text block render as a real <table> with headers
 *     and cells (Streamdown bundles remark-gfm).
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { MessageBubble } from "../MessageBubble";
import type { ContentBlock, ConversationMessage } from "@/lib/api";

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

function makeMessage(overrides: Partial<ConversationMessage> = {}): ConversationMessage {
  return {
    id: 1,
    conversation_id: 100,
    role: "assistant",
    content: "",
    status: "complete",
    ...overrides,
  };
}

describe("MessageBubble content_blocks rendering", () => {
  it("renders text / tool_call / text in DOM order with the tool block between", async () => {
    const blocks: ContentBlock[] = [
      { type: "text", text: "First **segment**." },
      {
        type: "tool_call",
        call_id: "c1",
        tool_name: "github.list_pulls",
        arguments: { repo: "abhirupghosh/neura" },
        result: { count: 3 },
        error: null,
      },
      { type: "text", text: "Second segment." },
    ];
    await mount(<MessageBubble message={makeMessage({ content_blocks: blocks })} />);

    // The tool block button carries the tool name.
    const toolButton = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("github.list_pulls")
    );
    expect(toolButton).toBeDefined();

    // Bold markdown rendered (proves Streamdown ran, not raw text).
    // Streamdown v2 emits inline strong as a span with data-streamdown.
    const strong = container.querySelector('[data-streamdown="strong"]');
    expect(strong?.textContent).toBe("segment");

    // DOM order: "First" text → tool button → "Second" text.
    const text = container.textContent || "";
    const firstIdx = text.indexOf("First");
    const toolIdx = text.indexOf("github.list_pulls");
    const secondIdx = text.indexOf("Second segment");
    expect(firstIdx).toBeGreaterThanOrEqual(0);
    expect(toolIdx).toBeGreaterThan(firstIdx);
    expect(secondIdx).toBeGreaterThan(toolIdx);
  });

  it("renders a GFM table from a text block (headers + cells)", async () => {
    const table = [
      "| Name | Count |",
      "| ---- | ----- |",
      "| PRs  | 3     |",
      "| Bugs | 1     |",
    ].join("\n");
    const blocks: ContentBlock[] = [{ type: "text", text: table }];
    await mount(<MessageBubble message={makeMessage({ content_blocks: blocks })} />);

    const tableEl = container.querySelector("table");
    expect(tableEl).not.toBeNull();

    const headers = Array.from(tableEl!.querySelectorAll("th")).map((th) =>
      th.textContent?.trim()
    );
    expect(headers).toContain("Name");
    expect(headers).toContain("Count");

    const cells = Array.from(tableEl!.querySelectorAll("td")).map((td) =>
      td.textContent?.trim()
    );
    expect(cells).toContain("PRs");
    expect(cells).toContain("3");
    expect(cells).toContain("Bugs");
  });

  it("falls back to markdown rendering of content when content_blocks is absent", async () => {
    const message = makeMessage({
      content: "Legacy **bold** message.",
      content_blocks: null,
    });
    await mount(<MessageBubble message={message} />);
    // Markdown rendered (not raw) — bold span present.
    expect(container.querySelector('[data-streamdown="strong"]')?.textContent).toBe("bold");
  });

  it("keeps user messages as plain (non-markdown) text", async () => {
    const message = makeMessage({
      role: "user",
      content: "Raw **not bold** user text.",
    });
    await mount(<MessageBubble message={message} />);
    // No markdown processing for user bubbles.
    expect(container.querySelector("strong")).toBeNull();
    expect(container.textContent).toContain("**not bold**");
  });
});
