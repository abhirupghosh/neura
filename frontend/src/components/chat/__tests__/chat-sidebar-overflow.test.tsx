import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ChatSidebar } from "../ChatSidebar";
import type { Conversation } from "@/lib/api";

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

function makeConversation(id: number): Conversation {
  return {
    id,
    user_id: "user-1",
    project_id: id % 2 === 0 ? "project-1" : null,
    title: `Chat ${id}`,
  };
}

describe("ChatSidebar overflow", () => {
  it("keeps the rail height-constrained and scrolls only the conversation list", async () => {
    await mount(
      <ChatSidebar
        conversations={Array.from({ length: 40 }, (_, index) =>
          makeConversation(index + 1)
        )}
        activeId={3}
        onSelect={vi.fn()}
        onNew={vi.fn()}
      />
    );

    const rail = container.querySelector("aside");
    const layout = rail?.firstElementChild;
    const nav = container.querySelector("nav[aria-label='Chat conversations']");

    expect(rail).not.toBeNull();
    expect(layout).not.toBeNull();
    expect(nav).not.toBeNull();
    expect(rail!.className).toContain("h-full");
    expect(rail!.className).toContain("min-h-0");
    expect(layout!.className).toContain("h-full");
    expect(layout!.className).toContain("min-h-0");
    expect(layout!.className).toContain("flex-col");
    expect(nav!.className).toContain("min-h-0");
    expect(nav!.className).toContain("flex-1");
    expect(nav!.className).toContain("overflow-y-auto");
    expect(container.querySelectorAll("button")).toHaveLength(41);
  });
});
