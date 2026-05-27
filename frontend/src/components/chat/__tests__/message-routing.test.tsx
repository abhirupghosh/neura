/**
 * Coverage for the chat message variants introduced in project 014
 * Phase 2:
 *
 *   - ``finish_reason='structured_brief'`` routes a message through
 *     the brief registry instead of the markdown renderer.
 *   - ``finish_reason='automation_system'`` renders as an inline
 *     banner instead of a user bubble.
 *   - Tool-call blocks default-open on automation chats.
 *
 * The brief registry side-effects are loaded via the ``../kinds``
 * barrel so the canary triple ``(github_ship_brief, 1, ship_summary)``
 * resolves to a real component.
 */

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import "@/components/brief/kinds";

import { MessageBubble } from "../MessageBubble";
import { MessageList } from "../MessageList";
import type { ConversationMessage } from "@/lib/api";
import type { ShipSummaryBlock } from "@/types/automations";

// MessageList renders ``AutomationRunPill`` which hits SWR. We don't
// pass a runId in tests that don't care about the pill, and the
// banner/brief tests construct messages directly.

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

describe("structured_brief message routing", () => {
  it("routes finish_reason=structured_brief through the brief registry", async () => {
    const briefBlock: ShipSummaryBlock = {
      type: "github_ship_brief.ship_summary",
      headline: "7 PRs merged across 1 repo",
      window_hours: 24,
      pr_count: 7,
      repo_count: 1,
      contributor_count: 2,
    };
    const message = makeMessage({
      finish_reason: "structured_brief",
      // Backend stuffs the envelope inside the tool_calls array per
      // the Phase 1 contract.
      tool_calls: [
        {
          _kind: "structured_brief",
          brief: { blocks: [briefBlock] },
        },
      ],
      automation_kind: "github_ship_brief",
      automation_kind_version: 1,
      // The fallback markdown content sits on .content but should not
      // render when we have a valid brief envelope.
      content: "Fallback markdown that must not be visible.",
    });

    await mount(<MessageBubble message={message} />);
    // Brief container is present.
    expect(container.querySelector('[data-testid="message-brief"]')).not.toBeNull();
    // ShipSummary block resolved against the canary triple.
    const summary = container.querySelector('[data-testid="ship-summary"]');
    expect(summary).not.toBeNull();
    expect(summary!.textContent).toContain("7 PRs merged across 1 repo");
    // The fallback markdown content is NOT in the DOM — proves we
    // routed away from the markdown renderer.
    expect(container.textContent).not.toContain("Fallback markdown that must");
  });

  it("renders automation_system messages as an inline banner, not a user bubble", async () => {
    const message = makeMessage({
      id: 2,
      // Persisted as role=user per the Phase 1 reality note.
      role: "user",
      finish_reason: "automation_system",
      content: "Your brief did not validate. Errors: missing field 'headline'.",
    });
    await mount(
      <MessageList messages={[message]} automationRunId={null} />
    );
    const banner = container.querySelector(
      '[data-testid="automation-system-banner"]'
    );
    expect(banner).not.toBeNull();
    expect(banner!.textContent).toContain("Automation retry");
    expect(banner!.textContent).toContain("missing field 'headline'");
  });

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

    // Mount once with the automation flag on — the <pre> details panel
    // inside ToolCallBlock should render eagerly.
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
    // No <pre> details panel rendered when the call is collapsed.
    expect(container.querySelector("pre")).toBeNull();
  });
});
