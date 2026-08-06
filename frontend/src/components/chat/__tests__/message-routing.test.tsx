/**
 * Coverage for chat tool-call expand defaults.
 *
 * Structured-brief registry routing and automation system banners were
 * product-deleted in deployment-plane PR3; normal markdown chat remains.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { MessageBubble } from "../MessageBubble";
import type { ConversationMessage } from "@/lib/api";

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
    content: "Hello world",
    status: "complete",
    ...overrides,
  };
}

describe("chat message tool-call defaults", () => {
  it("expands tool calls by default on automation chats", async () => {
    const message = makeMessage({
      content: "Investigating",
      tool_calls: [
        {
          tool_name: "github.list_pulls",
          arguments: { repo: "abhirupghosh/neura" },
        },
      ],
    });

    await mount(<MessageBubble message={message} isAutomationChat={true} />);
    const expanded = container.querySelector("pre");
    expect(expanded).not.toBeNull();
    expect(expanded!.textContent).toContain("github.list_pulls");
  });

  it("collapses tool calls by default on regular chats", async () => {
    const message = makeMessage({
      content: "Investigating",
      tool_calls: [
        {
          tool_name: "github.list_pulls",
          arguments: { repo: "abhirupghosh/neura" },
        },
      ],
    });
    await mount(<MessageBubble message={message} isAutomationChat={false} />);
    expect(container.querySelector("pre")).toBeNull();
  });

  it("filters structured_brief envelopes out of the tool-call list", async () => {
    const message = makeMessage({
      content: "Fallback markdown for a legacy brief message.",
      tool_calls: [
        {
          _kind: "structured_brief",
          brief: { blocks: [{ type: "github_ship_brief.ship_summary", headline: "x" }] },
        },
        {
          tool_name: "github.list_pulls",
          arguments: { repo: "abhirupghosh/neura" },
        },
      ],
    });

    await mount(<MessageBubble message={message} isAutomationChat={true} />);
    // Markdown content still renders (no brief product path).
    expect(container.textContent).toContain("Fallback markdown for a legacy brief message.");
    // Envelope is not treated as a tool call (no ship_summary string from JSON).
    expect(container.querySelector('[data-testid="message-brief"]')).toBeNull();
    const expanded = container.querySelector("pre");
    expect(expanded).not.toBeNull();
    expect(expanded!.textContent).toContain("github.list_pulls");
    expect(expanded!.textContent).not.toContain("structured_brief");
  });
});
