import React, { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

vi.mock("swr", () => ({
  default: () => ({ data: { conversations: [] }, mutate: vi.fn() }),
}));

vi.mock("@/lib/auth/client", () => ({
  useSession: () => ({ data: { user: { name: "Ada" } } }),
}));

import { ChatWorkspace } from "../ChatWorkspace";

let root: Root | null = null;
let host: HTMLDivElement | null = null;

afterEach(() => {
  act(() => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

describe("Chat header actions", () => {
  it("keeps one new-chat control on the laptop and drops the title bubble on the phone", async () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
    await act(async () => {
      root?.render(<ChatWorkspace />);
    });

    const headerNew = host.querySelector("[aria-label='Start new personal chat']");
    expect(headerNew?.className.split(/\s+/) ?? []).toContain("lg:hidden");
    expect(headerNew?.className).toContain("border-foreground/70");
    expect(headerNew?.className).toContain("size-11");

    const title = [...host.querySelectorAll("div")].find(
      (node) => node.textContent === "Chat",
    );
    const scope = title?.parentElement?.querySelector("svg");
    expect(scope?.className.baseVal ?? scope?.getAttribute("class")).toContain("max-lg:hidden");

    const railNew = [...host.querySelectorAll("button")].filter((button) =>
      button.querySelector("svg") && button.closest("aside"),
    );
    expect(railNew.length).toBeGreaterThan(0);
    expect(railNew.some((button) => button.className.includes("lg:hidden"))).toBe(false);
  });
});
